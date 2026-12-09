"""Connected service startup through the existing CLI/install owners."""

from __future__ import annotations

import asyncio
import io
import json
import os
import plistlib
import signal
import socket
import subprocess
import sys
import time
import types
from pathlib import Path

import httpx
import pytest
import typer
from fastapi import Request
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from stackos.cli import app, daemon_commands, daemon_processes, launchd
from stackos.config import Settings, get_settings
from stackos.host_mcp.bridge import resolve_bridge_command
from stackos.local_runtime.connection import LocalBinding, LocalConnectionStore
from stackos.local_runtime.service import create_app


@pytest.fixture
def saved_binding(selected):
    settings = get_settings()
    folder = selected.parent / "bound-folder"
    folder.mkdir()
    info = folder.stat()
    binding = LocalBinding(
        server_url=settings.server_url,
        environment_id=settings.environment_id,
        user_id="synthetic-owner",
        project_id=1,
        connection_id="synthetic-computer",
        credential="synthetic-only",
        root=str(folder),
        root_device=info.st_dev,
        root_inode=info.st_ino,
    )
    store = LocalConnectionStore(settings.state_dir)
    with store.reserve() as stream:
        stream.write(binding.model_dump_json().replace('"**********"', '"synthetic-only"'))
    return settings, binding, store


@pytest.mark.parametrize("outage", ["refused", "timeout", 502, 503, 504])
def test_bound_outage_lifespan_local_readiness_and_recovery(saved_binding, monkeypatch, outage):
    from stackos.local_runtime import service

    settings, binding, store = saved_binding
    before = store.path.read_bytes()
    calls = []
    online = False
    original_client = httpx.Client

    def respond(request):
        calls.append(request.url.path)
        if not online:
            if outage == "refused":
                raise httpx.ConnectError("synthetic refusal")
            if outage == "timeout":
                raise httpx.ReadTimeout("synthetic delayed transport")
            return httpx.Response(outage)
        return httpx.Response(
            200,
            json={
                key: getattr(binding, key)
                for key in (
                    "server_url",
                    "environment_id",
                    "user_id",
                    "project_id",
                    "connection_id",
                )
            }
            | {"status": "authorized"},
        )

    monkeypatch.setattr(
        service.httpx,
        "Client",
        lambda **kw: original_client(**kw, transport=httpx.MockTransport(respond)),
    )
    monkeypatch.setattr(service, "consume_invocations", lambda *_: None)
    for _ in range(2):  # A second actual lifespan models bound relaunch, not unbound startup.
        with TestClient(
            create_app(settings), base_url=f"http://{settings.host}:{settings.port}"
        ) as client:
            count = len(calls)
            assert (
                client.get("/api/v1/health?readiness=local").json()["connection_state"]
                == "configured"
            )
            assert len(calls) == count  # Local readiness cannot inherit upstream latency.
            assert client.get("/").status_code == 200
            assert client.get("/api/v1/health").status_code == 503
            assert client.get("/api/v1/health?readiness=unknown").status_code == 400
            assert client.get("/api/v1/health?readiness=local&extra=1").status_code == 400
            online = True
            assert client.get("/api/v1/health").json()["connection_state"] == "authorized"
            assert store.path.read_bytes() == before
            online = False
    assert not (settings.data_dir / "stackos.db").exists()


def test_multi_binding_health_and_doctor(saved_binding, monkeypatch):
    from stackos.local_runtime import service

    settings, a, store = saved_binding
    root = Path(a.root).parent / "b"
    root.mkdir()
    info = root.stat()
    b = a.model_copy(
        update={
            "project_id": 2,
            "connection_id": "b",
            "root": str(root),
            "root_device": info.st_dev,
            "root_inode": info.st_ino,
            "credential": __import__("pydantic").SecretStr("b-secret"),
        }
    )
    with store.mutation():
        store.replace([a, b])
    calls = []

    def check(client, binding):
        calls.append(binding.connection_id)
        if binding == b:
            raise ValueError("revoked B")
        return {"status": "authorized"}

    monkeypatch.setattr(service, "check_connection", check)
    monkeypatch.setattr(service, "consume_invocations", lambda *_: None)
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/v1/health")
        assert response.status_code == 503
        assert "project_id" not in response.json()
        assert response.json()["connections"][1]["connection_state"] == "needs_attention"
        before = len(calls)
        response = client.get("/api/v1/health?readiness=local")
        assert response.status_code == 200
        assert response.json()["connection_count"] == 2
        assert len(calls) == before
        exact = client.get("/api/v1/health", params={"connection_id": a.connection_id})
        assert exact.status_code == 200
        assert exact.json()["connection_id"] == a.connection_id
        assert exact.json()["connection_state"] == "authorized"
        before = len(calls)
        assert client.get("/api/v1/health?connection_id=missing").status_code == 503
        for query in (
            "connection_id=",
            "connection_id=b&readiness=local",
            "connection_id=b&connection_id=b",
        ):
            assert client.get("/api/v1/health?" + query).status_code == 400
        assert len(calls) == before
        root.rmdir()
        response = client.get("/api/v1/health?readiness=local")
        assert response.status_code == 200
        assert response.json()["connections"][1]["connection_state"] == "needs_attention"
    monkeypatch.setattr(
        "stackos.cli.doctor_commands.daemon_processes._daemon_health_ok", lambda *_: True
    )
    result = CliRunner().invoke(app, ["doctor", "--json"])
    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["info"]["connection_count"] == 2
    assert payload["info"]["connections"][0]["connection_state"] == "authorized"


@pytest.mark.parametrize("reply", [401, 403, 404, 302, "malformed", "foreign"])
def test_bound_startup_does_not_convert_semantic_refusal_to_availability(
    saved_binding, monkeypatch, reply
):
    from stackos.local_runtime import service

    settings, _binding, store = saved_binding
    before = store.path.read_bytes()
    original_client = httpx.Client

    def respond(request):
        if isinstance(reply, int):
            return httpx.Response(reply)
        return httpx.Response(200, json=[] if reply == "malformed" else {"status": "authorized"})

    monkeypatch.setattr(
        service.httpx,
        "Client",
        lambda **kw: original_client(**kw, transport=httpx.MockTransport(respond)),
    )
    with pytest.raises(ValueError), TestClient(create_app(settings)):
        pass
    assert store.path.read_bytes() == before


@pytest.mark.parametrize("damage", ["mode", "root", "malformed", "environment", "server"])
def test_local_readiness_retains_binding_custody(saved_binding, monkeypatch, damage):
    from stackos.local_runtime import service

    settings, binding, store = saved_binding
    monkeypatch.setattr(service, "consume_invocations", lambda *_: None)
    monkeypatch.setattr(service, "check_connection", lambda *_: None)
    with TestClient(create_app(settings)) as client:
        if damage == "mode":
            store.path.chmod(0o644)
        elif damage == "root":
            Path(binding.root).rename(Path(binding.root).with_name("old-root"))
            Path(binding.root).mkdir()
        elif damage == "malformed":
            store.path.write_text("{invalid")
        else:
            data = json.loads(store.path.read_text())
            data["environment_id" if damage == "environment" else "server_url"] = (
                "foreign" if damage == "environment" else "http://127.0.0.1:19999"
            )
            store.path.write_text(json.dumps(data))
        before = store.path.read_bytes()
        assert client.get("/api/v1/health?readiness=local").status_code == 503
        assert store.path.read_bytes() == before


@pytest.mark.parametrize("outage", ["refused", "timeout", "maintenance"])
def test_bound_cold_cli_and_desktop_local_readiness_within_launch_budget(
    saved_binding, selected, outage
):
    import socketserver
    from threading import Thread

    settings, binding, store = saved_binding

    class Unavailable(socketserver.BaseRequestHandler):
        def handle(self):
            self.request.recv(8192)
            if outage == "timeout":
                time.sleep(6)  # Real read timeout at the retained 5s upstream boundary.
            else:
                self.request.sendall(b"HTTP/1.1 503 Unavailable\r\nContent-Length: 0\r\n\r\n")

    class Server(socketserver.ThreadingTCPServer):
        daemon_threads = True

    upstream = Server(("127.0.0.1", 0), Unavailable)
    server_port = upstream.server_address[1]
    if outage == "refused":
        upstream.server_close()
    else:
        Thread(target=upstream.serve_forever, daemon=True).start()
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    selected.write_text(
        selected.read_text().replace("19811", str(port)).replace("19810", str(server_port))
    )
    binding = binding.model_copy(update={"server_url": f"http://127.0.0.1:{server_port}"})
    store.path.write_text(binding.model_dump_json().replace('"**********"', '"synthetic-only"'))
    before = store.path.read_bytes()
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("STACKOS_", "PYTHON"))
    }
    env["STACKOS_ENV_FILE"] = str(selected)
    repo = Path(__file__).resolve().parents[2]
    try:
        started = time.monotonic()
        result = subprocess.run(
            [sys.executable, "-m", "stackos", "start"],
            cwd=repo,
            env=env,
            capture_output=True,
            text=True,
            timeout=25,
        )
        elapsed = time.monotonic() - started
        assert result.returncode == 0, result.stdout + result.stderr + settings.log_path.read_text()
        assert elapsed < 20, f"unchanged launch budget exceeded: {elapsed}"
        with httpx.Client(trust_env=False, timeout=1) as client:
            probe_start = time.monotonic()
            response = client.get(f"http://127.0.0.1:{port}/api/v1/health?readiness=local")
            assert response.json()["connection_state"] == "configured"
            assert time.monotonic() - probe_start < 1
            assert client.get(f"http://127.0.0.1:{port}/").status_code == 200
        script = """
const assert = require('node:assert/strict');
const service = require('./desktop/src/service');
(async () => {
  await service.configureSelectedRuntime();
  assert.equal(service.APP_URL, 'http://127.0.0.1:PORT/');
  assert.equal(service.HEALTH_URL, service.APP_URL + 'api/v1/health?readiness=local');
  assert.equal((await service.checkHealth()).ok, true);
})().catch(error => { console.error(error); process.exitCode=1; });
""".replace("PORT", str(port))
        desktop = subprocess.run(
            ["node", "-e", script], cwd=repo, env=env, capture_output=True, text=True, timeout=10
        )
        assert desktop.returncode == 0, desktop.stdout + desktop.stderr
        print(
            json.dumps(
                {
                    "bound_cold_outage": outage,
                    "cli_start_seconds": elapsed,
                    "launch_budget_seconds": 20,
                    "desktop_health_ok": True,
                }
            )
        )
        assert store.path.read_bytes() == before
        assert not (settings.data_dir / "stackos.db").exists()
    finally:
        subprocess.run(
            [sys.executable, "-m", "stackos", "stop"],
            cwd=repo,
            env=env,
            capture_output=True,
            timeout=25,
        )
        if outage != "refused":
            upstream.shutdown()
            upstream.server_close()


@pytest.fixture
def selected(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("STACKOS_HOME", str(home))
    env_file = tmp_path / "runtime.env"
    env_file.write_text(
        "STACKOS_PROCESS_ROLE=runtime\nSTACKOS_ENVIRONMENT_ID=startup-proof\n"
        "STACKOS_SERVER_URL=http://127.0.0.1:19810\nSTACKOS_HOST=127.0.0.1\n"
        f"STACKOS_PORT=19811\nSTACKOS_DATA_DIR={tmp_path / 'data'}\n"
        f"STACKOS_STATE_DIR={tmp_path / 'state'}\n"
    )
    env_file.chmod(0o600)
    monkeypatch.setenv("STACKOS_ENV_FILE", str(env_file))
    return env_file


def test_cold_canonical_runtime_cli_serves_local_ui_without_application_state(selected, tmp_path):
    # A fresh CLI process must import the runtime before server/registry tests
    # can accidentally warm the circular dependency that prevented startup.
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    selected.write_text(selected.read_text().replace("STACKOS_PORT=19811", f"STACKOS_PORT={port}"))
    settings = get_settings()
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("STACKOS_", "PYTHON"))
    }
    env["STACKOS_ENV_FILE"] = str(selected)
    log = tmp_path / "cold-runtime.log"
    with log.open("w") as stream:
        process = subprocess.Popen(
            [sys.executable, "-m", "stackos", "serve"],
            cwd=Path(__file__).resolve().parents[2],
            env=env,
            stdout=stream,
            stderr=subprocess.STDOUT,
        )
        try:
            with httpx.Client(
                base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=1
            ) as client:
                deadline = time.monotonic() + 15
                while True:
                    assert process.poll() is None, log.read_text()
                    try:
                        health = client.get("/api/v1/health")
                        if health.status_code == 200:
                            break
                    except httpx.TransportError:
                        pass
                    assert time.monotonic() < deadline, log.read_text()
                    time.sleep(0.05)
                assert health.json()["process_role"] == "runtime"
                assert health.json()["environment_id"] == "startup-proof"
                assert client.get("/").status_code == 200
                bootstrap = client.get("/api/v1/auth/ui-token")
                assert bootstrap.status_code == 401
                assert bootstrap.json()["detail"]["client_mode"] == "desktop-catalogue"
        finally:
            process.terminate()
            process.wait(timeout=10)
    assert process.returncode in (0, -signal.SIGTERM), log.read_text()
    assert not (settings.data_dir / "stackos.db").exists()
    assert not settings.seed_path.exists()


def test_desktop_run_stackos_uses_real_selected_parser_and_retains_user_conflicts(selected):
    # Exercise the source desktop caller and the actual CLI parser together.
    # Mocking spawn with successful runtime-config JSON masked generated overrides.
    script = r"""
const assert = require('node:assert/strict');
const service = require('./desktop/src/service.js');
(async () => {
  const first = await service.runStackos(['runtime-config']);
  assert.equal(first.commandMode, 'repo-venv');
  assert.equal(first.ok, true, 'first file-selected runtime-config must succeed');
  assert.equal(JSON.parse(first.stdout).port, 19811);
  await service.configureSelectedRuntime();
  assert.equal(service.DAEMON_URL, 'http://127.0.0.1:19811/');
  assert.equal(service.APP_URL, service.DAEMON_URL);
  assert.equal(service.HEALTH_URL, service.DAEMON_URL + 'api/v1/health?readiness=local');
  const later = await service.runStackos(['runtime-config']);
  assert.equal(later.ok, true, 'later file-selected CLI calls must remain valid');
  assert.equal(JSON.parse(later.stdout).port, 19811);
  for (const [key, value] of [['STACKOS_HOST', '127.0.0.1'], ['STACKOS_PORT', '19811']]) {
    process.env[key] = value;
    const conflict = await service.runStackos(['runtime-config']);
    assert.equal(conflict.ok, false, 'genuine caller overrides must reach canonical rejection');
    assert.equal(conflict.exitCode, 1);
    assert.match(conflict.stderr, /selected settings file cannot be mixed/);
    assert.equal(process.env[key], value);
    delete process.env[key];
  }
  console.log('Real source desktop caller and selected settings parser checks passed');
})().catch(() => {
  console.error('Desktop selected settings regression failed'); process.exitCode = 1;
});
"""
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("STACKOS_", "PYTHON"))
    }
    env["STACKOS_ENV_FILE"] = str(selected)
    result = subprocess.run(
        ["node", "-e", script],
        cwd=Path(__file__).resolve().parents[2],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr


def test_serve_preserves_selection_and_uses_execution_app(selected, monkeypatch):
    settings = get_settings()
    calls = []

    def run(target, **kwargs):
        calls.append(target)
        assert target == "stackos.local_runtime.service:create_app"
        assert kwargs["port"] == 19811
        assert get_settings() == settings
        assert daemon_processes._read_pid_file(settings.pid_path) == os.getpid()
        assert (
            json.loads(settings.pid_path.read_text())["context"]["environment_id"]
            == "startup-proof"
        )

    class Config:
        backlog = 128

        def __init__(self, target, **kwargs):
            self.target, self.options = target, kwargs

    class Server:
        started = True

        def __init__(self, config):
            self.config = config

        def run(self, *, sockets):
            assert sockets and all(sock.getsockname()[1] == 19811 for sock in sockets)
            run(self.config.target, **self.config.options)

    monkeypatch.setitem(sys.modules, "uvicorn", types.SimpleNamespace(Config=Config, Server=Server))
    result = CliRunner().invoke(app, ["serve"], catch_exceptions=False)
    assert result.exit_code == 0 and len(calls) == 1
    assert not settings.pid_path.exists()
    assert not (settings.data_dir / "stackos.db").exists()


def test_desktop_configuration_read_is_safe_and_creates_no_state(selected):
    result = CliRunner().invoke(app, ["runtime-config"], catch_exceptions=False)
    assert result.exit_code == 0
    config = json.loads(result.output)
    assert config["process_role"] == "runtime" and config["port"] == 19811
    assert config["server_url"] == "http://127.0.0.1:19810"
    assert set(config) == {
        "process_role",
        "environment_id",
        "server_url",
        "host",
        "port",
        "state_dir",
    }
    assert not get_settings().state_dir.exists()
    assert not get_settings().data_dir.exists()


@pytest.mark.parametrize("command", ["serve", "start", "stop", "restart"])
def test_selected_listener_cannot_be_overridden(selected, command, monkeypatch):
    monkeypatch.setattr(
        daemon_processes,
        "_discover_daemon_processes",
        lambda *_: pytest.fail("must reject before inspecting or controlling another listener"),
    )
    result = CliRunner().invoke(app, [command, "--port", "19812"])
    assert result.exit_code == 2
    assert "cannot be overridden" in result.output


def test_detached_spawn_keeps_file_without_mixed_overrides(selected, monkeypatch):
    settings = get_settings()
    observed = []
    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *a, **kw: False)
    monkeypatch.setattr(daemon_processes, "_wait_for_daemon", lambda *a, **kw: True)

    def spawn(args, **kwargs):
        observed.append(kwargs["env"])
        assert args[3:] == [
            "serve",
            "--host",
            "127.0.0.1",
            "--port",
            "19811",
            "--log-level",
            "INFO",
        ]
        return types.SimpleNamespace(pid=123)

    monkeypatch.setattr(daemon_processes.subprocess, "Popen", spawn)
    ok, _ = daemon_processes._spawn_detached_daemon(
        settings,
        settings.host,
        settings.port,
        log_level="INFO",
        log_path=settings.log_path,
        cwd=selected.parent,
    )
    assert ok
    assert observed[0]["STACKOS_ENV_FILE"] == str(selected)
    assert not any(f"STACKOS_{name.upper()}" in observed[0] for name in Settings.model_fields)


def test_launchd_roundtrip_matches_exact_selected_file(selected, monkeypatch):
    settings = get_settings()
    home = Path.home()
    payload = launchd._launchd_plist_content(
        settings, home=home, host=settings.host, port=settings.port, log_level="INFO"
    )
    environment = plistlib.loads(payload)["EnvironmentVariables"]
    assert environment["STACKOS_ENV_FILE"] == str(selected)
    assert not any(f"STACKOS_{name.upper()}" in environment for name in Settings.model_fields)
    target = launchd._launchd_plist_path(home)
    target.parent.mkdir(parents=True)
    target.write_bytes(payload)
    assert launchd._launchd_context_ownership(
        home, settings=settings, host=settings.host, port=settings.port
    ).matches
    installed = []
    monkeypatch.setattr(launchd, "_launchd_install_context_error", lambda *a, **kw: None)
    monkeypatch.setattr(
        launchd,
        "_install_launchd_autostart",
        lambda current, **kw: (installed.append(current) or True, "Runtime wiring refreshed"),
    )
    result = CliRunner().invoke(app, ["autostart", "install"], catch_exceptions=False)
    assert result.exit_code == 0 and installed == [settings]
    assert not (settings.data_dir / "stackos.db").exists()
    other = selected.with_name("other.env")
    other.write_bytes(selected.read_bytes())
    other.chmod(0o600)
    monkeypatch.setenv("STACKOS_ENV_FILE", str(other))
    assert not launchd._launchd_context_ownership(
        home, settings=get_settings(), host=settings.host, port=settings.port
    ).matches


def test_host_registration_preserves_file_and_host_label(selected):
    command = resolve_bridge_command(runtime="codex")
    assert command[-4:] == ["--env-file", str(selected), "--runtime", "codex"]
    assert "--state-dir" not in command and "--port" not in command
    selected.chmod(0o644)
    with pytest.raises(ValueError, match="private"):
        resolve_bridge_command(runtime="codex")


def test_real_host_config_write_preserves_sibling_tools(selected, monkeypatch):
    from stackos.host_mcp.adapters import claude_desktop

    settings = get_settings()
    settings.ensure_dirs()
    settings.token_path.write_text("synthetic-local-token")
    settings.token_path.chmod(0o600)
    target = claude_desktop.config_path(Path.home())
    target.parent.mkdir(parents=True)
    sibling = {"command": "existing-native-tool", "env": {"LOCAL_VALUE": "preserve"}}
    target.write_text(
        json.dumps({"mcpServers": {"existing": sibling}, "preferences": {"keep": True}})
    )
    monkeypatch.setattr(claude_desktop, "_available", lambda *_: True)
    monkeypatch.setattr(claude_desktop, "_claude_desktop_running", lambda: "not_running")
    result = claude_desktop.register(Path.home())
    assert result.ok, result.message
    saved = json.loads(target.read_text())
    assert saved["mcpServers"]["existing"] == sibling
    assert saved["preferences"] == {"keep": True}
    managed = saved["mcpServers"]["stackos"]
    assert managed["args"][-4:] == ["--env-file", str(selected), "--runtime", "claude-desktop"]
    assert "synthetic-local-token" not in target.read_text()
    assert claude_desktop.register(Path.home()).ok


def test_runtime_bridge_requires_server_login_and_refuses_overlay(selected, monkeypatch):
    settings = get_settings()
    settings.ensure_dirs()
    settings.token_path.write_text("synthetic-local-token")
    settings.token_path.chmod(0o600)
    monkeypatch.delenv("STACKOS_ENV_FILE")
    observed = []

    def proxy(**kwargs):
        observed.append(kwargs)
        return types.SimpleNamespace()

    monkeypatch.setattr(daemon_commands, "AgentBridgeProxy", proxy)
    result = CliRunner().invoke(app, ["mcp-bridge", "--env-file", str(selected)], input="")
    assert result.exit_code == 1
    assert observed == []  # A runtime daemon token never authorizes server MCP.
    result = CliRunner().invoke(app, ["mcp-bridge", "--env-file", str(selected), "--port", "19812"])
    assert result.exit_code == 2 and "cannot be mixed" in result.output


def test_mcp_bridge_env_file_canonicalizes_symlink_aliases_and_rejects_invalid_inputs(
    selected, tmp_path, monkeypatch
):
    import tempfile

    canonical_selected = selected.expanduser().resolve(strict=False)
    alias_dir = tmp_path / "env-alias-dir"
    alias_dir.symlink_to(selected.parent)
    alias_env = alias_dir / selected.name

    observed_env_files: list[str | None] = []
    real_get_settings = daemon_commands.get_settings

    def capture_settings():
        observed_env_files.append(os.environ.get("STACKOS_ENV_FILE"))
        return real_get_settings()

    monkeypatch.setattr(daemon_commands, "get_settings", capture_settings)
    monkeypatch.setattr(
        daemon_commands,
        "AgentBridgeProxy",
        lambda **kwargs: pytest.fail("must not launch proxy without server login"),
    )

    # 1. Symlink directory alias matches canonical env file and stores resolved path.
    for env_value, flag_value in (
        (str(alias_env), str(canonical_selected)),
        (str(canonical_selected), str(alias_env)),
        (None, str(alias_env)),
    ):
        monkeypatch.delenv("STACKOS_ENV_FILE", raising=False)
        if env_value is not None:
            monkeypatch.setenv("STACKOS_ENV_FILE", env_value)
        observed_env_files.clear()
        result = CliRunner().invoke(app, ["mcp-bridge", "--env-file", flag_value], input="")
        assert result.exit_code == 1, result.output
        assert observed_env_files == [str(canonical_selected)]
        assert os.environ.get("STACKOS_ENV_FILE") == str(canonical_selected)

    # 2. macOS /tmp vs /private/tmp symlink alias match (when /tmp resolves to /private/tmp).
    if Path("/tmp").resolve() == Path("/private/tmp"):
        with tempfile.TemporaryDirectory(
            prefix="stackos-bridge-env-alias-", dir="/private/tmp"
        ) as raw_dir:
            private_env = Path(raw_dir) / "runtime.env"
            private_env.write_text(selected.read_text(), encoding="utf-8")
            private_env.chmod(0o600)
            tmp_alias = Path("/tmp") / Path(raw_dir).name / "runtime.env"
            for env_value, flag_value in (
                (str(tmp_alias), str(private_env)),
                (str(private_env), str(tmp_alias)),
            ):
                monkeypatch.setenv("STACKOS_ENV_FILE", env_value)
                observed_env_files.clear()
                result = CliRunner().invoke(app, ["mcp-bridge", "--env-file", flag_value], input="")
                assert result.exit_code == 1, result.output
                assert observed_env_files == [str(private_env)]
                assert os.environ.get("STACKOS_ENV_FILE") == str(private_env)

    # 3. Distinct files reject with exit code 2 without mutating STACKOS_ENV_FILE.
    other = tmp_path / "other.env"
    other.write_text(selected.read_text(), encoding="utf-8")
    other.chmod(0o600)
    monkeypatch.setenv("STACKOS_ENV_FILE", str(canonical_selected))
    observed_env_files.clear()
    conflict = CliRunner().invoke(app, ["mcp-bridge", "--env-file", str(other)], input="")
    assert conflict.exit_code == 2, conflict.output
    assert "conflicting selected environment files" in conflict.output
    assert observed_env_files == []
    assert os.environ.get("STACKOS_ENV_FILE") == str(canonical_selected)

    # 4. Empty and relative paths reject (both flag and inherited STACKOS_ENV_FILE).
    for bad_flag in ("", "runtime.env", "./runtime.env", "../runtime.env"):
        monkeypatch.delenv("STACKOS_ENV_FILE", raising=False)
        res = CliRunner().invoke(app, ["mcp-bridge", "--env-file", bad_flag], input="")
        assert res.exit_code == 2, (bad_flag, res.output)
        assert observed_env_files == []
        assert "STACKOS_ENV_FILE" not in os.environ

    for bad_env in ("", "runtime.env", "./runtime.env"):
        monkeypatch.setenv("STACKOS_ENV_FILE", bad_env)
        res = CliRunner().invoke(
            app, ["mcp-bridge", "--env-file", str(canonical_selected)], input=""
        )
        assert res.exit_code == 2, (bad_env, res.output)
        assert observed_env_files == []
        assert os.environ.get("STACKOS_ENV_FILE") == bad_env

    # 5. Resolution OSError / RuntimeError converts cleanly to BadParameter (exit 2).
    for exc_factory in (
        lambda: OSError("resolution failed"),
        lambda: RuntimeError("symlink loop"),
    ):
        with monkeypatch.context() as patch:
            patch.setattr(
                Path,
                "resolve",
                lambda self, strict=False, _make=exc_factory: (_ for _ in ()).throw(_make()),
            )
            monkeypatch.delenv("STACKOS_ENV_FILE", raising=False)
            err_res = CliRunner().invoke(
                app, ["mcp-bridge", "--env-file", str(canonical_selected)], input=""
            )
            assert err_res.exit_code == 2, err_res.output
            assert observed_env_files == []

    # 6. Mixed direct flags (--host, --port, --data-dir, --state-dir) reject without env mutation.
    for extra_flags in (
        ["--host", "127.0.0.1"],
        ["--port", "19812"],
        ["--data-dir", str(tmp_path / "d")],
        ["--state-dir", str(tmp_path / "s")],
    ):
        monkeypatch.delenv("STACKOS_ENV_FILE", raising=False)
        res_flag = CliRunner().invoke(
            app, ["mcp-bridge", "--env-file", str(canonical_selected), *extra_flags], input=""
        )
        assert res_flag.exit_code == 2 and "cannot be mixed" in res_flag.output
        assert "STACKOS_ENV_FILE" not in os.environ
        assert observed_env_files == []

        monkeypatch.setenv("STACKOS_ENV_FILE", str(canonical_selected))
        res_env = CliRunner().invoke(app, ["mcp-bridge", *extra_flags], input="")
        assert res_env.exit_code == 2 and "cannot be mixed" in res_env.output
        assert observed_env_files == []


def test_runtime_app_has_no_canonical_routes_database_or_scheduler(selected):
    settings = get_settings()
    from stackos.server import create_app as public_factory

    application = public_factory(settings)
    with TestClient(application) as client:
        response = client.get("/api/v1/health")
        assert response.json() == {
            "status": "ok",
            "process_role": "runtime",
            "environment_id": "startup-proof",
            "server_url": settings.server_url,
            "connection_state": "not_connected",
            "connection_count": 0,
            "connections": [],
        }
        for route in ("/mcp", "/api/v1/projects/1", "/api/v1/tasks"):
            assert (
                client.get(route, headers={"Host": f"{settings.host}:{settings.port}"}).status_code
                == 404
            )
        local = {"Host": f"{settings.host}:{settings.port}"}
        assert client.get("/", headers=local).status_code == 200
        assert client.get("/api/v1/projects", headers=local).status_code == 401
        bootstrap = client.get("/api/v1/auth/ui-token", headers=local)
        assert bootstrap.status_code == 401
        assert bootstrap.json()["detail"]["client_mode"] == "desktop-catalogue"
        assert not hasattr(application.state, "engine")
        assert not hasattr(application.state, "scheduler")
    assert not (settings.data_dir / "stackos.db").exists()
    assert not settings.seed_path.exists()
    # Native availability uses a local-only disk token; it never authorizes
    # server MCP or creates an application database.
    assert settings.token_path.exists()
    assert settings.token_path.stat().st_mode & 0o077 == 0


def test_runtime_availability_requires_local_token_and_existing_binding(selected):
    settings = get_settings()
    with TestClient(create_app(settings)) as client:
        path = "/api/v1/desktop/availability"
        assert client.post(path).status_code == 403
        assert client.post(path, headers={"Authorization": "Bearer wrong"}).status_code == 403
        assert (
            client.post(
                path, headers={"Authorization": "Bearer " + settings.token_path.read_text().strip()}
            ).status_code
            == 503
        )


@pytest.mark.asyncio
async def test_native_proxy_retires_upstream_when_downstream_dies_before_body(
    selected, tmp_path, monkeypatch
):
    settings = get_settings()
    root = tmp_path / "folder"
    root.mkdir()
    info = root.stat()
    binding = LocalBinding(
        server_url=settings.server_url,
        environment_id=settings.environment_id,
        user_id="owner",
        project_id=1,
        connection_id="connection",
        credential="synthetic",
        root=str(root),
        root_device=info.st_dev,
        root_inode=info.st_ino,
    )
    store = LocalConnectionStore(settings.state_dir)
    with store.reserve() as stream:
        stream.write(binding.model_dump_json().replace('"**********"', '"synthetic"'))
    closed = []

    class Upstream:
        def raise_for_status(self):
            pass

        async def aclose(self):
            closed.append("upstream")

        async def aiter_bytes(self):
            pytest.fail("downstream fails before body iteration")
            yield b""

    class Client:
        def __init__(self, **kwargs):
            pass

        def build_request(self, method, url, **kwargs):
            assert kwargs["headers"]["Origin"] == settings.server_url
            return None

        async def send(self, request, **kwargs):
            return Upstream()

        async def aclose(self):
            closed.append("client")

    monkeypatch.setattr("stackos.local_runtime.service.httpx.AsyncClient", Client)
    application = create_app(settings)
    application.state.token = "native-token"
    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.0"},
        "method": "POST",
        "path": "/api/v1/desktop/availability",
        "app": application,
        "headers": [(b"authorization", b"Bearer native-token")],
    }
    endpoint = next(route.endpoint for route in application.routes if route.path == scope["path"])
    response = await endpoint(Request(scope))

    async def send(message):
        raise RuntimeError("downstream gone")

    async def receive():
        await asyncio.Event().wait()

    with pytest.raises((RuntimeError, ExceptionGroup)):
        await response(scope, receive, send)
    assert closed == ["upstream", "client"]


@pytest.mark.asyncio
async def test_multi_binding_native_availability_fanout_and_generation(saved_binding, monkeypatch):
    from stackos.local_runtime import service

    settings, a, store = saved_binding
    folder = Path(a.root).parent / "b"
    folder.mkdir()
    info = folder.stat()
    b = a.model_copy(
        update={
            "project_id": 2,
            "connection_id": "b",
            "root": str(folder),
            "root_device": info.st_dev,
            "root_inode": info.st_ino,
            "credential": __import__("pydantic").SecretStr("b-secret"),
        }
    )
    opened = []
    fail_a = asyncio.Event()

    class Upstream:
        def __init__(self, key):
            self.key, self.closed = key, False

        def raise_for_status(self):
            if self.key == a.connection_id and fail_a.is_set():
                raise httpx.HTTPStatusError(
                    "revoked",
                    request=httpx.Request("POST", settings.server_url),
                    response=httpx.Response(403),
                )

        async def aclose(self):
            self.closed = True

        async def aiter_bytes(self):
            if self.key == a.connection_id:
                await fail_a.wait()
                raise httpx.ReadError("lost A")
            await asyncio.Event().wait()
            yield b""

    class Client:
        def __init__(self, **kwargs):
            pass

        def build_request(self, method, url, **kwargs):
            credential = kwargs["headers"]["Authorization"]
            return (
                a.connection_id
                if credential.endswith(a.credential.get_secret_value())
                else b.connection_id
            )

        async def send(self, key, **kwargs):
            response = Upstream(key)
            opened.append(response)
            return response

        async def aclose(self):
            pass

    monkeypatch.setattr(service.httpx, "AsyncClient", Client)
    application = create_app(settings)
    application.state.token = "native"
    endpoint = next(
        r.endpoint for r in application.routes if r.path == "/api/v1/desktop/availability"
    )

    def request():
        return Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/v1/desktop/availability",
                "headers": [(b"authorization", b"Bearer native")],
                "app": application,
            }
        )

    old = await endpoint(request())
    iterator = old.body_iterator
    assert await anext(iterator) == b": presence\n\n"
    with store.mutation():
        store.replace([a, b])
    await anext(iterator)
    assert [r.key for r in opened] == [a.connection_id, b.connection_id]
    old_b = opened[1]
    fail_a.set()
    await asyncio.sleep(0)
    await anext(iterator)
    assert not old_b.closed
    newer = await endpoint(request())
    new_b = opened[-1]
    assert new_b.key == b.connection_id and new_b is not old_b
    newer_iterator = newer.body_iterator
    await anext(newer_iterator)
    await iterator.aclose()
    assert old_b.closed and not new_b.closed
    await newer_iterator.aclose()
    assert new_b.closed


def test_foreign_saved_binding_refuses_startup_without_rebinding(selected):
    settings = get_settings()
    settings.ensure_dirs()
    folder = selected.parent / "folder"
    folder.mkdir()
    stat = folder.stat()
    binding = LocalBinding(
        server_url=settings.server_url,
        environment_id="another-environment",
        user_id="user",
        project_id=1,
        connection_id="computer",
        credential="synthetic-computer-token",
        root=str(folder),
        root_device=stat.st_dev,
        root_inode=stat.st_ino,
    )
    store = LocalConnectionStore(settings.state_dir)
    with store.reserve() as stream:
        stream.write(binding.model_dump_json())
    before = store.path.read_bytes()
    with pytest.raises(ValueError, match="differs"), TestClient(create_app(settings)):
        pass
    assert store.path.read_bytes() == before


def test_runtime_install_keeps_native_setup_and_skips_application_bootstrap(selected, monkeypatch):
    import stackos.db.migrate as migrations
    import stackos.install as installer

    settings = get_settings()
    native = Path.home() / "native-subscription-settings"
    native.write_text("preserve existing tools and credentials")
    for name in ("copy_skills", "copy_plugins", "ensure_browser_launcher", "ensure_gstack_runtime"):
        monkeypatch.setattr(
            installer, name, lambda *a, **kw: pytest.fail("native setup must be preserved")
        )
    monkeypatch.setattr(
        migrations, "upgrade_to_head", lambda *_: pytest.fail("no application database")
    )
    observed = []
    monkeypatch.setattr(
        installer,
        "repair_mcp_hosts",
        lambda **kw: (observed.append(resolve_bridge_command(runtime="codex")) or True, []),
    )
    result = CliRunner().invoke(app, ["install", "--skip-doctor"], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    assert len(observed) == 1 and str(selected) in observed[0]
    assert not settings.seed_path.exists() and not (settings.data_dir / "stackos.db").exists()
    assert native.read_text() == "preserve existing tools and credentials"


def test_runtime_doctor_does_not_probe_local_application_state(selected, monkeypatch):
    monkeypatch.setattr(daemon_processes, "_daemon_health_ok", lambda *a, **kw: True)
    result = CliRunner().invoke(app, ["doctor", "--json"], catch_exceptions=False)
    payload = json.loads(result.output)
    assert payload["ok"] and payload["info"]["process_role"] == "runtime"
    assert payload["info"]["application_database"] is False
    assert payload["info"]["workflow_scheduler"] is False


@pytest.mark.parametrize(
    "change",
    [
        {},
        {"process_role": "standalone"},
        {"environment_id": "foreign"},
        {"server_url": "http://127.0.0.1:19812"},
    ],
)
def test_runtime_health_requires_selected_identity(selected, monkeypatch, change):
    import urllib.request

    body = {
        "process_role": "runtime",
        "environment_id": "startup-proof",
        "server_url": "http://127.0.0.1:19810",
    } | change
    response = io.BytesIO(json.dumps(body).encode())
    response.status = 200
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **kw: response)
    assert daemon_processes._daemon_health_ok("127.0.0.1", 19811) is (not change)


@pytest.mark.parametrize("replaced", [False, True])
def test_stop_cleans_only_the_observed_terminated_pid(selected, monkeypatch, replaced):
    settings = get_settings()
    settings.ensure_dirs()
    settings.pid_path.write_text("1234\n")
    monkeypatch.setattr(
        daemon_commands, "_launchd_plist_for_requested_context", lambda *a, **kw: None
    )
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *a: ([1234], []))

    def terminate(*args, **kwargs):
        if replaced:
            settings.pid_path.write_text("5678\n")
        return True, "owned process termination observed"

    monkeypatch.setattr(daemon_processes, "_terminate_daemon_processes", terminate)
    result = CliRunner().invoke(app, ["stop"], catch_exceptions=False)
    assert result.exit_code == 0
    if replaced:
        assert settings.pid_path.read_text() == "5678\n"
    else:
        assert not settings.pid_path.exists()


def test_runtime_discovery_refuses_foreign_listener_without_selected_pid(selected, monkeypatch):
    settings = get_settings()
    settings.ensure_dirs()
    monkeypatch.setattr(daemon_processes, "_listener_pids", lambda *_: [12345])
    monkeypatch.setattr(daemon_processes, "_pid_command", lambda *_: "python -m stackos serve")
    monkeypatch.setattr(daemon_processes, "_pid_is_running", lambda *_: True)
    assert daemon_processes._discover_daemon_processes(settings, settings.port) == ([], [12345])


@pytest.mark.parametrize("command", ["stop", "restart"])
def test_foreign_runtime_blocks_launchd_control(selected, monkeypatch, command):
    monkeypatch.setattr(
        daemon_commands, "_launchd_plist_for_requested_context", lambda *a, **kw: selected
    )
    monkeypatch.setattr(launchd, "_loaded_launchd_plist", lambda *_: selected)
    monkeypatch.setattr(launchd, "_launchd_loaded", lambda: (True, "loaded"))
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *a: ([], [12345]))
    monkeypatch.setattr(launchd, "_launchd_bootout", lambda *a, **kw: pytest.fail("foreign unload"))
    monkeypatch.setattr(
        daemon_processes,
        "_terminate_daemon_processes",
        lambda *a, **kw: pytest.fail("foreign signal"),
    )
    monkeypatch.setattr(
        daemon_processes, "_spawn_detached_daemon", lambda *a, **kw: pytest.fail("foreign takeover")
    )
    result = CliRunner().invoke(app, [command, "--force"], catch_exceptions=False)
    assert result.exit_code != 0


def _owned_runtime(selected, monkeypatch):
    settings = get_settings()
    settings.ensure_dirs()
    monkeypatch.setattr(daemon_processes, "_listener_pids", lambda *_: [12345])
    monkeypatch.setattr(daemon_processes, "_pid_command", lambda *_: "python -m stackos serve")
    monkeypatch.setattr(daemon_processes, "_pid_is_running", lambda *_: True)
    monkeypatch.setattr(daemon_processes, "_pid_start_time", lambda *_: "process-birth-A")
    daemon_processes._write_pid_file(settings.pid_path, 12345, settings=settings)
    return settings


@pytest.mark.parametrize(
    "mismatch",
    [
        "environment_id",
        "server_url",
        "data_dir",
        "state_dir",
        "env_file",
        "process_birth",
        "legacy_pid",
        "missing_birth",
        "unknown_command",
    ],
)
def test_runtime_ownership_refuses_foreign_or_uncertain_identity(selected, monkeypatch, mismatch):
    settings = _owned_runtime(selected, monkeypatch)
    assert daemon_processes._discover_daemon_processes(settings, settings.port) == ([12345], [])
    record = json.loads(settings.pid_path.read_text())
    if mismatch in record["context"]:
        record["context"][mismatch] = "different-selected-context"
    elif mismatch == "process_birth":
        monkeypatch.setattr(daemon_processes, "_pid_start_time", lambda *_: "process-birth-B")
    elif mismatch == "missing_birth":
        record["process_started_at"] = None
    elif mismatch == "legacy_pid":
        record = 12345
    else:
        monkeypatch.setattr(daemon_processes, "_pid_command", lambda *_: None)
    settings.pid_path.write_text(json.dumps(record))
    assert daemon_processes._discover_daemon_processes(settings, settings.port) == ([], [12345])


def test_owned_wedged_runtime_can_restart_without_health(selected, monkeypatch):
    import signal

    _owned_runtime(selected, monkeypatch)
    signals = []
    monkeypatch.setattr(daemon_processes.os, "kill", lambda pid, sig: signals.append((pid, sig)))
    monkeypatch.setattr(daemon_processes, "_wait_for_pids_to_exit", lambda *a, **kw: True)
    monkeypatch.setattr(
        daemon_processes,
        "_daemon_health_ok",
        lambda *a, **kw: pytest.fail("wedged health is not ownership"),
    )
    monkeypatch.setattr(
        daemon_processes,
        "_spawn_detached_daemon",
        lambda *a, **kw: (True, "started selected runtime"),
    )
    result = CliRunner().invoke(app, ["restart"], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    assert signals == [(12345, signal.SIGTERM)]


def test_reused_runtime_pid_is_rechecked_before_signals(selected, monkeypatch):
    settings = _owned_runtime(selected, monkeypatch)
    assert daemon_processes._runtime_process_owned(settings, 12345)
    monkeypatch.setattr(daemon_processes, "_pid_start_time", lambda *_: "reused-process")
    monkeypatch.setattr(
        daemon_processes.os, "kill", lambda *a: pytest.fail("foreign process signaled")
    )
    ok, message = daemon_processes._terminate_daemon_processes(
        [12345], timeout=0, force=True, settings=settings
    )
    assert not ok and "ownership" in message


def test_runtime_force_stop_rechecks_process_after_wait(selected, monkeypatch):
    import signal

    settings = _owned_runtime(selected, monkeypatch)
    signals = []
    monkeypatch.setattr(daemon_processes.os, "kill", lambda pid, sig: signals.append((pid, sig)))

    def wait(*args, **kwargs):
        monkeypatch.setattr(daemon_processes, "_pid_start_time", lambda *_: "reused-process")
        return False

    monkeypatch.setattr(daemon_processes, "_wait_for_pids_to_exit", wait)
    ok, message = daemon_processes._terminate_daemon_processes(
        [12345], timeout=0, force=True, settings=settings
    )
    assert not ok and "identity changed" in message
    assert signals == [(12345, signal.SIGTERM)]


@pytest.mark.parametrize("command", ["stop", "restart"])
def test_foreign_loaded_job_is_not_unloaded_for_owned_listener(selected, monkeypatch, command):
    _owned_runtime(selected, monkeypatch)
    monkeypatch.setattr(
        daemon_commands, "_launchd_plist_for_requested_context", lambda *a, **kw: selected
    )
    monkeypatch.setattr(launchd, "_loaded_launchd_plist", lambda *_: selected)
    monkeypatch.setattr(launchd, "_launchd_loaded", lambda: (True, "job = {\n\tpid = 67890\n}"))
    monkeypatch.setattr(
        launchd, "_launchd_bootout", lambda *a, **kw: pytest.fail("foreign job unload")
    )
    monkeypatch.setattr(
        daemon_processes,
        "_terminate_daemon_processes",
        lambda *a, **kw: pytest.fail("foreign signal"),
    )
    result = CliRunner().invoke(app, [command], catch_exceptions=False)
    assert result.exit_code != 0 and "job ownership is uncertain" in result.output


@pytest.mark.parametrize("reported", ["pid = 12345", "missing", "pid = 12345\npid = 67890"])
def test_runtime_launchd_control_requires_one_confirmed_owned_job_pid(
    selected, monkeypatch, reported
):
    settings = _owned_runtime(selected, monkeypatch)
    monkeypatch.setattr(launchd, "_launchd_loaded", lambda: (True, reported))
    if reported == "pid = 12345":
        daemon_commands._require_runtime_launchd_process(settings, [12345])
    else:
        with pytest.raises(typer.Exit) as exc:
            daemon_commands._require_runtime_launchd_process(settings, [12345])
        assert exc.value.exit_code == 1
