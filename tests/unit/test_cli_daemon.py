from __future__ import annotations

import errno
import os
import plistlib
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from typer.testing import CliRunner

import stackos.cli.daemon_commands as daemon_cli
import stackos.cli.daemon_processes as daemon_processes
import stackos.cli.launchd as launchd_cli
import stackos.cli.upgrade_commands as upgrade_cli
from stackos.cli import app
from stackos.config import Settings


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Mock process lifecycle and its quiescent preparation prerequisite together."""
    home = tmp_path / "home"
    data = home / ".local" / "share" / "stackos"
    state = home / ".local" / "state" / "stackos"
    state.mkdir(parents=True)

    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("STACKOS_HOME", str(home))
    monkeypatch.setenv("STACKOS_DATA_DIR", str(data))
    monkeypatch.setenv("STACKOS_STATE_DIR", str(state))
    # These unit cases exercise process/launchd recovery. Real preparation and
    # source rejection belong to test_upgrade_callers, not the operator's port.
    monkeypatch.setattr(
        upgrade_cli,
        "prepare_for_upgrade",
        lambda _settings, _target, **_kwargs: {"status": "quiescent-bootstrap", "fenced": False},
    )
    return home


def _write_launchd_plist(
    home: Path,
    settings: Settings,
    *,
    host: str = "127.0.0.1",
    port: int = 5180,
) -> Path:
    plist = home / "Library" / "LaunchAgents" / "com.stackos.daemon.plist"
    plist.parent.mkdir(parents=True, exist_ok=True)
    plist.write_bytes(
        launchd_cli._launchd_plist_content(
            settings,
            home=home,
            host=host,
            port=port,
            log_level="INFO",
        )
    )
    return plist


@pytest.mark.parametrize("host", ["127.0.0.1", "::1", "localhost"])
@pytest.mark.parametrize("startup_failure", [False, True])
def test_serve_writes_and_removes_pid_file(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
    host: str,
    startup_failure: bool,
) -> None:
    import uvicorn
    from fastapi import FastAPI

    import stackos.server

    pid_path = sandbox / ".local" / "state" / "stackos" / "daemon.pid"
    events = []
    sockets = []
    create_server = socket.create_server
    previous_env = {
        key: os.environ.get(key) for key in ("STACKOS_HOST", "STACKOS_PORT", "STACKOS_LOG_LEVEL")
    }

    def observe_bind(*args, **kwargs):
        sock = create_server(*args, **kwargs)
        sockets.append(sock)
        return sock

    @asynccontextmanager
    async def lifespan(_app):
        events.append("startup")
        if startup_failure:
            raise RuntimeError("Fixture startup failure")
        yield
        events.append("shutdown")

    def factory():
        assert pid_path.read_text(encoding="utf-8") == f"{os.getpid()}\n"
        expected = {
            address[4][0] for address in socket.getaddrinfo(host, 0, type=socket.SOCK_STREAM)
        }
        assert {sock.getsockname()[0] for sock in sockets} == expected
        for sock in sockets:
            with socket.create_connection(sock.getsockname()[:2], timeout=1):
                pass
        events.append("factory")
        return FastAPI(lifespan=lifespan)

    async def finish(server):
        assert server.started
        assert server.config.host == host and server.config.port == 0
        # Callback query values must never enter Uvicorn's access log. The
        # application-owned timing logger records method/path only.
        assert server.config.access_log is False
        events.append("serve")

    monkeypatch.setattr(socket, "create_server", observe_bind)
    monkeypatch.setattr(uvicorn.Server, "main_loop", finish)
    monkeypatch.setattr(stackos.server, "create_app", factory)

    result = CliRunner().invoke(
        app,
        ["serve", "--host", host, "--port", "0"],
        catch_exceptions=False,
    )

    assert result.exit_code == (3 if startup_failure else 0), result.output
    assert events == (
        ["factory", "startup"] if startup_failure else ["factory", "startup", "serve", "shutdown"]
    )
    assert not pid_path.exists()
    assert sockets and all(sock.fileno() == -1 for sock in sockets)
    assert {key: os.environ.get(key) for key in previous_env} == previous_env


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
def test_serve_duplicate_rejects_before_factory_and_preserves_incumbent(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, host: str
) -> None:
    from fastapi import FastAPI

    import stackos.server

    pid_path = sandbox / ".local" / "state" / "stackos" / "daemon.pid"
    pid_path.write_text("424242\n")
    events = []

    @asynccontextmanager
    async def lifespan(_app):
        events.append("recovery")
        raise RuntimeError("Duplicate must not start recovery")
        yield  # pragma: no cover

    def factory():
        events.append("factory")
        return FastAPI(lifespan=lifespan)

    monkeypatch.setattr(stackos.server, "create_app", factory)
    previous_env = {
        key: os.environ.get(key) for key in ("STACKOS_HOST", "STACKOS_PORT", "STACKOS_LOG_LEVEL")
    }
    with socket.create_server(("127.0.0.1", 0)) as incumbent:
        port = incumbent.getsockname()[1]
        result = CliRunner().invoke(
            app, ["serve", "--host", host, "--port", str(port)], catch_exceptions=False
        )
        assert result.exit_code == 3, result.output
        assert events == []
        assert pid_path.read_text() == "424242\n"
        with socket.create_connection(incumbent.getsockname(), timeout=1):
            pass
    assert {key: os.environ.get(key) for key in previous_env} == previous_env


@pytest.mark.parametrize("host, expected_exit", [("localhost", 0), ("::1", 3)])
def test_serve_unavailable_family_only_falls_back_for_localhost(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, host: str, expected_exit: int
) -> None:
    import uvicorn
    from fastapi import FastAPI

    import stackos.server

    create_server = socket.create_server
    factories = []

    def reserve(address, *, family, **kwargs):
        if family == socket.AF_INET6:
            raise OSError(errno.EADDRNOTAVAIL, "Fixture unavailable IPv6")
        return create_server(address, family=family, **kwargs)

    def factory():
        factories.append(True)
        return FastAPI()

    async def finish(_server):
        pass

    monkeypatch.setattr(socket, "create_server", reserve)
    monkeypatch.setattr(stackos.server, "create_app", factory)
    monkeypatch.setattr(uvicorn.Server, "main_loop", finish)
    result = CliRunner().invoke(
        app, ["serve", "--host", host, "--port", "0"], catch_exceptions=False
    )
    assert result.exit_code == expected_exit, result.output
    assert factories == ([True] if host == "localhost" else [])
    assert not (sandbox / ".local" / "state" / "stackos" / "daemon.pid").exists()


def test_discover_daemon_processes_classifies_listener_pids(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        data_dir=sandbox / ".local" / "share" / "stackos",
        state_dir=sandbox / ".local" / "state" / "stackos",
    )
    settings.ensure_dirs()
    settings.pid_path.write_text("123\n", encoding="utf-8")

    commands = {
        123: f"{sys.executable} -m stackos serve --port 5180",
        456: "/usr/bin/python3 -m something_else serve --port 5180",
    }
    monkeypatch.setattr(daemon_processes, "_listener_pids", lambda _port: [123, 456])
    monkeypatch.setattr(daemon_processes, "_pid_command", lambda pid: commands.get(pid))
    monkeypatch.setattr(daemon_processes, "_pid_is_running", lambda _pid: True)

    daemons, blockers = daemon_processes._discover_daemon_processes(settings, 5180)

    assert daemons == [123]
    assert blockers == [456]


def test_discover_daemon_processes_removes_stale_pid_file(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(
        data_dir=sandbox / ".local" / "share" / "stackos",
        state_dir=sandbox / ".local" / "state" / "stackos",
    )
    settings.ensure_dirs()
    settings.pid_path.write_text("123\n", encoding="utf-8")

    monkeypatch.setattr(daemon_processes, "_listener_pids", lambda _port: [])
    monkeypatch.setattr(daemon_processes, "_pid_is_running", lambda _pid: False)

    daemons, blockers = daemon_processes._discover_daemon_processes(settings, 5180)

    assert daemons == []
    assert blockers == []
    assert not settings.pid_path.exists()


def test_wait_for_daemon_uses_health_endpoint(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, int, float]] = []
    sleeps: list[float] = []

    def fake_health(host: str, port: int, *, timeout: float) -> bool:
        calls.append((host, port, timeout))
        return len(calls) == 4

    monkeypatch.setattr(daemon_processes, "_daemon_health_ok", fake_health)
    monkeypatch.setattr(daemon_processes.time, "sleep", lambda seconds: sleeps.append(seconds))

    assert daemon_processes._wait_for_daemon("127.0.0.1", 5180, timeout=5.0) is True
    assert len(calls) == 4
    assert all(host == "127.0.0.1" and port == 5180 and 0.25 < t <= 2.0 for host, port, t in calls)
    assert [round(s, 2) for s in sleeps] == [0.05, 0.10, 0.20]


def test_wait_for_daemon_succeeds_when_health_response_exceeds_250ms(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import urllib.request

    observed_timeouts: list[float] = []

    class _SlowHealthyResponse:
        status = 200

        def __enter__(self) -> _SlowHealthyResponse:
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

    def fake_urlopen(_req: object, timeout: float = 0.25) -> _SlowHealthyResponse:
        observed_timeouts.append(timeout)
        if timeout <= 0.30:
            raise TimeoutError("health took 350ms")
        return _SlowHealthyResponse()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)

    outcome = daemon_processes._wait_for_daemon_with_diagnostics("127.0.0.1", 5180, timeout=2.0)
    assert outcome.ok is True
    assert outcome.attempts == 1
    assert observed_timeouts and observed_timeouts[0] >= 1.5


def test_spawn_detached_daemon_fails_fast_when_child_exits_immediately(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import time as real_time

    settings = Settings(
        data_dir=sandbox / ".local" / "share" / "stackos",
        state_dir=sandbox / ".local" / "state" / "stackos",
    )
    settings.ensure_dirs()
    polls = 0

    class _CrashingChild:
        pid = 98765

        def poll(self) -> int | None:
            nonlocal polls
            polls += 1
            return 3 if polls >= 1 else None

    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *_a, **_k: False)
    monkeypatch.setattr(
        daemon_processes,
        "_probe_daemon_health",
        lambda *_a, **_k: daemon_processes._HealthProbeOutcome(
            ok=False,
            category="port_unreachable",
        ),
    )
    monkeypatch.setattr(
        daemon_processes.subprocess,
        "Popen",
        lambda *_a, **_k: _CrashingChild(),
    )

    t0 = real_time.monotonic()
    ok, msg = daemon_processes._spawn_detached_daemon(
        settings,
        "127.0.0.1",
        5180,
        log_level="INFO",
        log_path=settings.log_path,
        cwd=sandbox,
        ready_timeout=20.0,
    )
    elapsed = real_time.monotonic() - t0
    assert ok is False
    assert "daemon exited with code 3" in msg
    assert elapsed < 1.0


def test_mcp_bridge_workspace_hints_rejects_filesystem_root(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("STACKOS_WORKSPACE_ROOT", raising=False)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)

    assert daemon_cli._mcp_bridge_workspace_hints(Path("/")) == {}


@pytest.mark.parametrize("source", ["cwd", "explicit", "env", "claude"])
def test_mcp_bridge_workspace_hints_rejects_app_bundle_roots(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    source: str,
) -> None:
    app_resources = tmp_path / "StackOS.app" / "Contents" / "Resources"
    app_resources.mkdir(parents=True)
    safe_root = tmp_path / "safe-project"
    safe_root.mkdir()
    monkeypatch.delenv("STACKOS_WORKSPACE_ROOT", raising=False)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    cwd = app_resources if source == "cwd" else safe_root
    explicit_root = app_resources if source == "explicit" else None
    if source == "env":
        monkeypatch.setenv("STACKOS_WORKSPACE_ROOT", str(app_resources))
    if source == "claude":
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(app_resources))

    hints = daemon_cli._mcp_bridge_workspace_hints(cwd, workspace_root=explicit_root)

    assert hints == {}


def test_mcp_bridge_workspace_hints_prefers_claude_project_dir(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_dir = tmp_path / "site"
    project_dir.mkdir()
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project_dir))
    monkeypatch.setattr(daemon_cli, "_git_output", lambda *_args: None)

    hints = daemon_cli._mcp_bridge_workspace_hints(Path("/"))

    assert hints["cwd"] == str(project_dir.resolve())
    assert hints["repo_fingerprint"].startswith("path:")
    assert hints["deliberate_workspace_root"] is False


def test_mcp_bridge_workspace_hints_prefers_explicit_workspace_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    explicit_root = tmp_path / "chosen-workspace"
    explicit_root.mkdir()
    claude_root = tmp_path / "claude-workspace"
    claude_root.mkdir()
    monkeypatch.setenv("STACKOS_WORKSPACE_ROOT", str(claude_root))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(claude_root))
    monkeypatch.setattr(daemon_cli, "_git_output", lambda *_args: None)

    hints = daemon_cli._mcp_bridge_workspace_hints(
        Path("/"),
        workspace_root=explicit_root,
    )

    assert hints["cwd"] == str(explicit_root.resolve())
    assert hints["deliberate_workspace_root"] is True


def test_mcp_bridge_workspace_hints_uses_env_workspace_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project_dir = tmp_path / "operator-selected"
    project_dir.mkdir()
    monkeypatch.setenv("STACKOS_WORKSPACE_ROOT", str(project_dir))
    monkeypatch.setattr(daemon_cli, "_git_output", lambda *_args: None)

    hints = daemon_cli._mcp_bridge_workspace_hints(Path("/"))

    assert hints["cwd"] == str(project_dir.resolve())
    assert hints["deliberate_workspace_root"] is True


def test_launchd_bootout_waits_until_job_is_unloaded(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plist = sandbox / "Library" / "LaunchAgents" / "com.stackos.daemon.plist"
    loaded_sequence = iter([(True, "loaded"), (True, "loaded"), (False, "not loaded")])
    events: list[list[str]] = []

    def fake_loaded() -> tuple[bool, str]:
        return next(loaded_sequence)

    def fake_launchctl(args: list[str]) -> tuple[bool, str]:
        events.append(args)
        return True, "booted out"

    monkeypatch.setattr(launchd_cli, "_launchd_loaded", fake_loaded)
    monkeypatch.setattr(launchd_cli, "_launchd_service", lambda: "gui/501/com.stackos.daemon")
    monkeypatch.setattr(launchd_cli, "_launchctl", fake_launchctl)
    monkeypatch.setattr(launchd_cli.time, "sleep", lambda _seconds: None)

    ok, message = launchd_cli._launchd_bootout(plist)

    assert ok is True
    assert message == "booted out"
    assert events == [["bootout", "gui/501/com.stackos.daemon"]]


def test_launchd_bootout_uses_caller_timeout_for_slow_launchd_handoff(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plist = sandbox / "Library" / "LaunchAgents" / "com.stackos.daemon.plist"
    observed: list[float] = []

    monkeypatch.setattr(launchd_cli, "_launchd_loaded", lambda: (True, "loaded"))
    monkeypatch.setattr(launchd_cli, "_launchd_service", lambda: "gui/501/com.stackos.daemon")
    monkeypatch.setattr(launchd_cli, "_launchctl", lambda _args: (True, "booted out"))
    monkeypatch.setattr(
        launchd_cli,
        "_wait_for_launchd_unloaded",
        lambda *, timeout: observed.append(timeout) or True,
    )

    ok, message = launchd_cli._launchd_bootout(plist, wait_timeout=20.0)

    assert ok is True
    assert message == "booted out"
    assert observed == [20.0]


def test_cli_restart_stops_existing_daemon_and_starts_new(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[tuple[str, object]] = []

    def fake_terminate(
        pids: list[int],
        *,
        timeout: float,
        force: bool,
    ) -> tuple[bool, str]:
        events.append(("terminate", {"pids": pids, "timeout": timeout, "force": force}))
        return True, "stopped daemon pid(s): 111"

    def fake_spawn(
        _settings: Settings,
        host: str,
        port: int,
        *,
        log_level: str,
        log_path: Path,
        cwd: Path,
        ready_timeout: float,
    ) -> tuple[bool, str]:
        events.append(
            (
                "spawn",
                {
                    "host": host,
                    "port": port,
                    "log_level": log_level,
                    "log_path": log_path,
                    "cwd": cwd,
                    "ready_timeout": ready_timeout,
                },
            )
        )
        return True, "started daemon pid=222; url=http://127.0.0.1:5180; log=/tmp/daemon.log"

    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *_args: ([111], []))
    monkeypatch.setattr(daemon_processes, "_terminate_daemon_processes", fake_terminate)
    monkeypatch.setattr(daemon_processes, "_spawn_detached_daemon", fake_spawn)

    result = CliRunner().invoke(
        app,
        ["restart", "--timeout", "0.5"],
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stdout
    assert "stopped daemon pid(s): 111" in result.stdout
    assert "started daemon pid=222" in result.stdout
    assert events[0] == ("terminate", {"pids": [111], "timeout": 0.5, "force": False})
    assert events[1][0] == "spawn"


def test_cli_stop_stops_existing_daemon(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[dict[str, object]] = []

    def fake_terminate(
        pids: list[int],
        *,
        timeout: float,
        force: bool,
    ) -> tuple[bool, str]:
        events.append({"pids": pids, "timeout": timeout, "force": force})
        return True, "stopped daemon pid(s): 111"

    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *_args: ([111], []))
    monkeypatch.setattr(daemon_processes, "_terminate_daemon_processes", fake_terminate)

    result = CliRunner().invoke(
        app,
        ["stop", "--timeout", "0.5"],
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stdout
    assert "stop: stopped daemon pid(s): 111" in result.stdout
    assert events == [{"pids": [111], "timeout": 0.5, "force": False}]


def test_cli_stop_boots_out_loaded_launchd_before_stopping(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plist = _write_launchd_plist(sandbox, Settings())
    events: list[tuple[str, object]] = []

    def fake_bootout(path: Path, *, wait_timeout: float) -> tuple[bool, str]:
        assert wait_timeout == 0.5
        events.append(("bootout", path))
        return True, "launchd job unloaded"

    monkeypatch.setattr(launchd_cli, "_loaded_launchd_plist", lambda _home: plist)
    monkeypatch.setattr(launchd_cli, "_launchd_bootout", fake_bootout)
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *_args: ([], []))
    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *_args, **_kwargs: False)

    result = CliRunner().invoke(
        app,
        ["stop", "--timeout", "0.5"],
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stdout
    assert "stop: unloaded launchd job" in result.stdout
    assert events == [("bootout", plist)]


@pytest.mark.parametrize(
    ("variable", "directory"),
    [
        ("STACKOS_DATA_DIR", "isolated-data"),
        ("STACKOS_STATE_DIR", "isolated-state"),
    ],
)
def test_cli_stop_rejects_same_port_mismatched_launchd_context(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
    variable: str,
    directory: str,
) -> None:
    _write_launchd_plist(sandbox, Settings())
    monkeypatch.setenv(variable, str(sandbox / directory))

    def fail_bootout(*_args: object, **_kwargs: object) -> tuple[bool, str]:
        raise AssertionError("mismatched launchd context must not be booted out")

    def fail_discover(*_args: object, **_kwargs: object) -> tuple[list[int], list[int]]:
        raise AssertionError("same-port mismatch must reject before process discovery")

    monkeypatch.setattr(launchd_cli, "_launchd_bootout", fail_bootout)
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", fail_discover)

    result = CliRunner().invoke(
        app,
        ["stop", "--host", "127.0.0.1", "--port", "5180"],
        catch_exceptions=False,
    )

    assert result.exit_code == 1
    assert "does not match the requested daemon context" in result.stderr


def test_cli_stop_no_running_daemon_is_ok(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = sandbox
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *_args: ([], []))
    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *_args, **_kwargs: False)

    result = CliRunner().invoke(app, ["stop"], catch_exceptions=False)

    assert result.exit_code == 0, result.stdout
    assert "stop: no running daemon found" in result.stdout


def test_cli_restart_uses_detached_daemon_for_different_port_launchd_context(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_launchd_plist(sandbox, Settings())
    isolated_data = sandbox / "isolated-data"
    isolated_state = sandbox / "isolated-state"
    monkeypatch.setenv("STACKOS_DATA_DIR", str(isolated_data))
    monkeypatch.setenv("STACKOS_STATE_DIR", str(isolated_state))
    events: list[tuple[str, object]] = []

    def fail_launchd(*_args: object, **_kwargs: object) -> tuple[bool, str]:
        raise AssertionError("different-port context must not control launchd")

    def fake_spawn(
        settings: Settings,
        host: str,
        port: int,
        *,
        log_level: str,
        log_path: Path,
        cwd: Path,
        ready_timeout: float,
    ) -> tuple[bool, str]:
        events.append(("spawn", (settings.data_dir, settings.state_dir, host, port)))
        return True, "started daemon pid=222; url=http://127.0.0.1:5199; log=/tmp/daemon.log"

    monkeypatch.setattr(launchd_cli, "_launchd_loaded", fail_launchd)
    monkeypatch.setattr(launchd_cli, "_launchd_bootout", fail_launchd)
    monkeypatch.setattr(launchd_cli, "_launchd_bootstrap", fail_launchd)
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *_args: ([], []))
    monkeypatch.setattr(daemon_processes, "_spawn_detached_daemon", fake_spawn)

    result = CliRunner().invoke(
        app,
        ["restart", "--host", "127.0.0.1", "--port", "5199", "--timeout", "0.5"],
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stdout
    assert events == [("spawn", (isolated_data, isolated_state, "127.0.0.1", 5199))]


def test_cli_restart_rejects_malformed_launchd_context_before_process_discovery(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plist = _write_launchd_plist(sandbox, Settings())
    payload = plistlib.loads(plist.read_bytes())
    payload["ProgramArguments"][7] = "not-a-port"
    plist.write_bytes(plistlib.dumps(payload))

    def fail_launchd(*_args: object, **_kwargs: object) -> tuple[bool, str]:
        raise AssertionError("malformed launchd context must not control launchd")

    def fail_discover(*_args: object, **_kwargs: object) -> tuple[list[int], list[int]]:
        raise AssertionError("malformed launchd context must reject before process discovery")

    monkeypatch.setattr(launchd_cli, "_launchd_loaded", fail_launchd)
    monkeypatch.setattr(launchd_cli, "_launchd_bootout", fail_launchd)
    monkeypatch.setattr(launchd_cli, "_launchd_bootstrap", fail_launchd)
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", fail_discover)

    result = CliRunner().invoke(app, ["restart"], catch_exceptions=False)

    assert result.exit_code == 1
    assert "malformed or incomplete" in result.stderr


def test_cli_restart_rejects_invalid_xml_launchd_context_before_process_discovery(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plist = _write_launchd_plist(sandbox, Settings())
    plist.write_bytes(b'<?xml version="1.0"?><plist><dict>')

    def fail_launchd(*_args: object, **_kwargs: object) -> tuple[bool, str]:
        raise AssertionError("invalid launchd XML must not control launchd")

    def fail_discover(*_args: object, **_kwargs: object) -> tuple[list[int], list[int]]:
        raise AssertionError("invalid launchd XML must reject before process discovery")

    monkeypatch.setattr(launchd_cli, "_launchd_loaded", fail_launchd)
    monkeypatch.setattr(launchd_cli, "_launchd_bootout", fail_launchd)
    monkeypatch.setattr(launchd_cli, "_launchd_bootstrap", fail_launchd)
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", fail_discover)

    result = CliRunner().invoke(app, ["restart"], catch_exceptions=False)

    assert result.exit_code == 1
    assert "malformed or incomplete" in result.stderr


def test_cli_restart_rejects_conflicting_launchd_arguments_and_environment(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plist = _write_launchd_plist(sandbox, Settings())
    payload = plistlib.loads(plist.read_bytes())
    payload["EnvironmentVariables"]["STACKOS_PORT"] = "5199"
    plist.write_bytes(plistlib.dumps(payload))

    def fail_launchd(*_args: object, **_kwargs: object) -> tuple[bool, str]:
        raise AssertionError("contradictory launchd context must not control launchd")

    def fail_discover(*_args: object, **_kwargs: object) -> tuple[list[int], list[int]]:
        raise AssertionError("contradictory context must reject before process discovery")

    monkeypatch.setattr(launchd_cli, "_launchd_loaded", fail_launchd)
    monkeypatch.setattr(launchd_cli, "_launchd_bootout", fail_launchd)
    monkeypatch.setattr(launchd_cli, "_launchd_bootstrap", fail_launchd)
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", fail_discover)

    result = CliRunner().invoke(app, ["restart"], catch_exceptions=False)

    assert result.exit_code == 1
    assert "malformed or incomplete" in result.stderr


def test_cli_restart_uses_loaded_launchd_job(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plist = _write_launchd_plist(sandbox, Settings())
    events: list[tuple[str, object]] = []

    def fake_bootout(path: Path, *, wait_timeout: float) -> tuple[bool, str]:
        assert wait_timeout == 0.5
        events.append(("bootout", path))
        return True, "launchd job unloaded"

    def fake_terminate(
        pids: list[int],
        *,
        timeout: float,
        force: bool,
    ) -> tuple[bool, str]:
        events.append(("terminate", {"pids": pids, "timeout": timeout, "force": force}))
        return True, "stopped daemon pid(s): 111"

    def fake_bootstrap(path: Path) -> tuple[bool, str]:
        events.append(("bootstrap", path))
        return True, "launchd job loaded"

    def fail_spawn(*_args: object, **_kwargs: object) -> tuple[bool, str]:
        raise AssertionError("launchd-owned restart should not spawn detached daemon")

    monkeypatch.setattr(launchd_cli, "_launchd_loaded", lambda: (True, "launchd job loaded"))
    monkeypatch.setattr(launchd_cli, "_launchd_bootout", fake_bootout)
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *_args: ([111], []))
    monkeypatch.setattr(daemon_processes, "_terminate_daemon_processes", fake_terminate)
    monkeypatch.setattr(launchd_cli, "_launchd_bootstrap", fake_bootstrap)
    monkeypatch.setattr(daemon_processes, "_wait_for_daemon", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(daemon_processes, "_spawn_detached_daemon", fail_spawn)

    result = CliRunner().invoke(
        app,
        ["restart", "--timeout", "0.5"],
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stdout
    assert "restart: unloaded launchd job" in result.stdout
    assert "restart: stopped daemon pid(s): 111" in result.stdout
    assert "restart: launchd job loaded; url=http://127.0.0.1:5180" in result.stdout
    assert events == [
        ("bootout", plist),
        ("terminate", {"pids": [111], "timeout": 0.5, "force": False}),
        ("bootstrap", plist),
    ]


def test_cli_restart_ignores_stale_zombie_pid_before_launchd_bootstrap(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plist = _write_launchd_plist(sandbox, Settings())
    pid_path = sandbox / ".local" / "state" / "stackos" / "daemon.pid"
    pid_path.write_text("123\n", encoding="utf-8")
    events: list[tuple[str, object]] = []

    def fake_bootout(path: Path, *, wait_timeout: float) -> tuple[bool, str]:
        assert wait_timeout == 0.5
        events.append(("bootout", path))
        return True, "launchd job unloaded"

    def fake_bootstrap(path: Path) -> tuple[bool, str]:
        events.append(("bootstrap", path))
        return True, "launchd job loaded"

    def fail_terminate(*_args: object, **_kwargs: object) -> tuple[bool, str]:
        raise AssertionError("stale zombie pid must not be terminated")

    def fail_spawn(*_args: object, **_kwargs: object) -> tuple[bool, str]:
        raise AssertionError("launchd-owned restart should not spawn detached daemon")

    monkeypatch.setattr(launchd_cli, "_launchd_loaded", lambda: (True, "launchd job loaded"))
    monkeypatch.setattr(launchd_cli, "_launchd_bootout", fake_bootout)
    monkeypatch.setattr(launchd_cli, "_launchd_bootstrap", fake_bootstrap)
    monkeypatch.setattr(daemon_processes, "_listener_pids", lambda _port: [])
    monkeypatch.setattr(daemon_processes.os, "kill", lambda _pid, _signal: None)
    monkeypatch.setattr(daemon_processes, "_pid_is_zombie", lambda _pid: True)
    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *_args, **_kwargs: False)
    monkeypatch.setattr(daemon_processes, "_terminate_daemon_processes", fail_terminate)
    monkeypatch.setattr(daemon_processes, "_wait_for_daemon", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(daemon_processes, "_spawn_detached_daemon", fail_spawn)

    result = CliRunner().invoke(
        app,
        ["restart", "--timeout", "0.5"],
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stdout
    assert "restart: unloaded launchd job" in result.stdout
    assert "restart: launchd job loaded; url=http://127.0.0.1:5180" in result.stdout
    assert events == [("bootout", plist), ("bootstrap", plist)]
    assert not pid_path.exists()


def test_cli_restart_hands_off_detached_daemon_to_installed_launchd(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plist = _write_launchd_plist(sandbox, Settings())
    events: list[tuple[str, object]] = []
    discover_calls = 0

    def fake_discover(*_args: object) -> tuple[list[int], list[int]]:
        nonlocal discover_calls
        discover_calls += 1
        return ([111], [])

    def fake_terminate(
        pids: list[int],
        *,
        timeout: float,
        force: bool,
    ) -> tuple[bool, str]:
        events.append(("terminate", {"pids": pids, "timeout": timeout, "force": force}))
        return True, "stopped daemon pid(s): 111"

    def fake_bootout(_path: Path, **_kwargs: object) -> tuple[bool, str]:
        raise AssertionError("unloaded launchd job must not be booted out")

    def fake_bootstrap(path: Path) -> tuple[bool, str]:
        events.append(("bootstrap", path))
        return True, "launchd job loaded"

    def fail_spawn(*_args: object, **_kwargs: object) -> tuple[bool, str]:
        raise AssertionError("packaged launchd lifecycle must not spawn detached daemon")

    monkeypatch.setattr(launchd_cli, "_launchd_loaded", lambda: (False, "not loaded"))
    monkeypatch.setattr(launchd_cli, "_launchd_bootout", fake_bootout)
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", fake_discover)
    monkeypatch.setattr(daemon_processes, "_terminate_daemon_processes", fake_terminate)
    monkeypatch.setattr(launchd_cli, "_launchd_bootstrap", fake_bootstrap)
    monkeypatch.setattr(daemon_processes, "_wait_for_daemon", lambda *_args, **_kwargs: True)
    monkeypatch.setattr(daemon_processes, "_spawn_detached_daemon", fail_spawn)

    result = CliRunner().invoke(
        app,
        ["restart", "--timeout", "0.5"],
        catch_exceptions=False,
    )

    assert result.exit_code == 0, result.stdout
    assert "restart: stopped daemon pid(s): 111" in result.stdout
    assert "restart: launchd job loaded; url=http://127.0.0.1:5180" in result.stdout
    assert discover_calls == 1
    assert events == [
        ("terminate", {"pids": [111], "timeout": 0.5, "force": False}),
        ("bootstrap", plist),
    ]


def test_cli_restart_refuses_launchd_blocker_before_bootout(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write_launchd_plist(sandbox, Settings())

    def fail_bootout(_path: Path, **_kwargs: object) -> tuple[bool, str]:
        raise AssertionError("restart must not unload launchd when a blocker is already known")

    monkeypatch.setattr(launchd_cli, "_launchd_loaded", lambda: (True, "launchd job loaded"))
    monkeypatch.setattr(launchd_cli, "_launchd_bootout", fail_bootout)
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *_args: ([], [999]))

    result = CliRunner().invoke(app, ["restart"], catch_exceptions=False)

    assert result.exit_code == 1
    assert "non-StackOS process pid(s): 999" in result.stderr


def test_cli_restart_restores_launchd_when_termination_fails(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    plist = _write_launchd_plist(sandbox, Settings())
    events: list[tuple[str, object]] = []

    def fake_bootout(path: Path, **_kwargs: object) -> tuple[bool, str]:
        events.append(("bootout", path))
        return True, "launchd job unloaded"

    def fake_bootstrap(path: Path) -> tuple[bool, str]:
        events.append(("bootstrap", path))
        return True, "launchd job loaded"

    def fake_terminate(
        pids: list[int],
        *,
        timeout: float,
        force: bool,
    ) -> tuple[bool, str]:
        events.append(("terminate", {"pids": pids, "timeout": timeout, "force": force}))
        return False, "daemon did not stop before timeout"

    monkeypatch.setattr(launchd_cli, "_launchd_loaded", lambda: (True, "launchd job loaded"))
    monkeypatch.setattr(launchd_cli, "_launchd_bootout", fake_bootout)
    monkeypatch.setattr(launchd_cli, "_launchd_bootstrap", fake_bootstrap)
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *_args: ([111], []))
    monkeypatch.setattr(daemon_processes, "_terminate_daemon_processes", fake_terminate)

    result = CliRunner().invoke(
        app,
        ["restart", "--timeout", "0.5"],
        catch_exceptions=False,
    )

    assert result.exit_code == 1
    assert "restart: daemon did not stop before timeout" in result.stderr
    assert "restart: restored launchd job after failed restart" in result.stderr
    assert events == [
        ("bootout", plist),
        ("terminate", {"pids": [111], "timeout": 0.5, "force": False}),
        ("bootstrap", plist),
    ]


def test_cli_restart_refuses_non_stackos_listener(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _ = sandbox
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *_args: ([], [999]))

    result = CliRunner().invoke(app, ["restart"])

    assert result.exit_code == 1
    assert "non-StackOS process pid(s): 999" in result.stderr


def test_launchd_runtime_summary_sanitizes_private_paths_and_env() -> None:
    raw = """
gui/501/com.stackos.daemon = {
    active count = 0
    path = /Users/private-engineer/Library/LaunchAgents/com.stackos.daemon.plist
    type = LaunchAgent
    state = spawn scheduled
    program = /Applications/StackOS.app/Contents/Resources/stackos/.venv/bin/python
    arguments = {
        /Applications/StackOS.app/Contents/Resources/stackos/.venv/bin/python
        -m
        stackos
        serve
    }
    environment = {
        HOME => /Users/private-engineer
        SECRET_MARKER => super-secret-value
    }
    runs = 2
    pid = 84059
    last exit code = 3
}
"""
    summary = launchd_cli._launchd_runtime_summary(raw)
    assert summary == {
        "loaded": True,
        "state": "spawn scheduled",
        "pid": 84059,
        "runs": 2,
        "last_exit_code": "3",
    }
    rendered = str(summary)
    assert "private-engineer" not in rendered
    assert "super-secret-value" not in rendered

    ex_config_summary = launchd_cli._launchd_runtime_summary(
        "gui/501/com.stackos.daemon = {\n"
        "    state = spawn scheduled\n"
        "    runs = 0\n"
        "    last exit code = 78: EX_CONFIG\n"
        "}\n"
    )
    assert ex_config_summary == {
        "loaded": True,
        "state": "spawn scheduled",
        "pid": None,
        "runs": 0,
        "last_exit_code": "78: EX_CONFIG",
    }


@pytest.mark.parametrize(
    ("mode", "expected_fragment"),
    [
        ("crash", "daemon exited before becoming ready"),
        ("ex_config", "daemon exited before becoming ready"),
        ("port_closed", "port 127.0.0.1:5180 not yet listening"),
        ("probe_timeout", "port 127.0.0.1:5180 listening, health probe timed out"),
    ],
)
def test_cli_restart_launchd_diagnostics_and_fenced_upgrade_guidance(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    expected_fragment: str,
) -> None:
    _write_launchd_plist(sandbox, Settings())
    monkeypatch.setattr(
        upgrade_cli,
        "prepare_for_upgrade",
        lambda *_a, **_k: {
            "status": "quiesced",
            "fenced": True,
            "upgrade_id": "upgrade-fenced-123",
        },
    )
    monkeypatch.setattr(launchd_cli, "_launchd_loaded", lambda: (False, "not loaded"))
    monkeypatch.setattr(launchd_cli, "_launchd_bootstrap", lambda _p: (True, "launchd job loaded"))
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *_a: ([], []))
    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *_a, **_k: False)
    monkeypatch.setattr(daemon_processes.time, "sleep", lambda _s: None)

    if mode in {"crash", "ex_config"}:
        monkeypatch.setattr(
            launchd_cli,
            "_launchd_runtime_summary",
            lambda *_a, **_k: {
                "loaded": True,
                "state": "spawn scheduled",
                "pid": None,
                "runs": 0 if mode == "ex_config" else 1,
                "last_exit_code": "78: EX_CONFIG" if mode == "ex_config" else "3",
            },
        )
        monkeypatch.setattr(
            daemon_processes,
            "_probe_daemon_health",
            lambda *_a, **_k: daemon_processes._HealthProbeOutcome(
                ok=False,
                category="port_unreachable",
            ),
        )
    else:
        cat = "port_unreachable" if mode == "port_closed" else "health_timeout"
        monkeypatch.setattr(
            launchd_cli,
            "_launchd_runtime_summary",
            lambda *_a, **_k: {
                "loaded": True,
                "state": "running",
                "pid": 84059,
                "runs": 1,
                "last_exit_code": "(never exited)",
            },
        )
        monkeypatch.setattr(
            daemon_processes,
            "_wait_for_daemon_with_diagnostics",
            lambda *_a, **_k: daemon_processes._WaitReadinessOutcome(
                ok=False,
                attempts=5,
                elapsed_ms=500.0,
                last_category=cat,  # type: ignore[arg-type]
            ),
        )

    result = CliRunner().invoke(app, ["restart", "--timeout", "0.4"])
    assert result.exit_code == 1
    assert expected_fragment in result.stderr
    if mode == "crash":
        assert "last_exit_code=3" in result.stderr
    elif mode == "ex_config":
        assert "last_exit_code=78: EX_CONFIG" in result.stderr
        assert "runs=0" in result.stderr
    else:
        assert "state=running, pid=84059, runs=1" in result.stderr
    assert "stackos finish-upgrade --upgrade-id upgrade-fenced-123" in result.stderr


@pytest.mark.parametrize("scenario", ["ready", "timeout", "exited", "unknown", "foreign"])
def test_start_waits_only_for_an_existing_stackos_daemon(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
    scenario: str,
) -> None:
    """A launchd process can own the socket before it starts serving HTTP."""
    from types import SimpleNamespace

    pids = [] if scenario in {"foreign", "unknown"} else [4242]
    blockers = [4422] if scenario == "foreign" else []
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *_: (pids, blockers))
    monkeypatch.setattr(daemon_processes, "_pid_is_running", lambda _: scenario != "exited")
    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *a, **kw: True)
    monkeypatch.setattr(
        daemon_processes,
        "_spawn_detached_daemon",
        lambda *a, **kw: pytest.fail("start must not launch a competing daemon"),
    )

    now = 0.0
    probes: list[float] = []

    def advance(seconds: float) -> None:
        nonlocal now
        now += seconds

    def probe(host: str, port: int, *, timeout: float) -> bool:
        probes.append(timeout)
        advance(timeout)
        return scenario == "ready" and len(probes) == 2

    clock = SimpleNamespace(monotonic=lambda: now, sleep=advance)
    monkeypatch.setattr(daemon_processes, "time", clock)
    monkeypatch.setattr(daemon_processes, "_daemon_health_ok", probe)
    result = CliRunner().invoke(app, ["start", "--timeout", "3"], catch_exceptions=False)
    assert now <= 3.0
    assert result.exit_code == (0 if scenario == "ready" else 1)
    if scenario in {"ready", "timeout"}:
        assert probes == pytest.approx([2.0, 0.95])
        if scenario == "ready":
            assert "daemon already running" in result.stdout
        else:
            assert result.stderr.startswith("start: existing StackOS daemon did not become ready")
    else:
        assert "did not become ready" not in result.stderr
        if scenario == "exited":
            assert "daemon exited before becoming ready" in result.stderr
            assert now < 3.0
        elif scenario == "unknown":
            assert "run `stackos restart`" in result.stderr
            assert len(probes) <= 1
        else:
            assert "non-StackOS process" in result.stderr
            assert not probes


def test_start_and_upgrade_postflight_accept_750ms_healthy_daemon(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Audit P2-1 & P2-2: 750ms health responses must pass `start` and `finish-upgrade`."""
    import urllib.request

    observed_timeouts: list[float] = []

    class _Slow750MsHealthResponse:
        status = 200

        def read(self, _n: int = -1) -> bytes:
            return (
                b'{"db_status":"ok","scheduler_running":true,"version":"3.0.5","milestone":"M10"}'
            )

        def __enter__(self) -> _Slow750MsHealthResponse:
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

    def fake_urlopen(req: object, timeout: float = 0.25) -> _Slow750MsHealthResponse:
        observed_timeouts.append(timeout)
        if timeout < 0.75:
            raise TimeoutError("simulated 750ms health response exceeded short probe timeout")
        return _Slow750MsHealthResponse()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *_a: ([4242], []))

    start_res = CliRunner().invoke(app, ["start", "--timeout", "5"])
    assert start_res.exit_code == 0, start_res.output
    assert "daemon already running" in start_res.stdout

    # Managed-upgrade postflight calls _daemon_health_ok(host, port) without kwargs.
    monkeypatch.setattr(upgrade_cli, "runtime_identity", lambda: "3.0.5:test", raising=False)
    import stackos.operations.maintenance as maint_mod

    monkeypatch.setattr(maint_mod, "runtime_identity", lambda: "3.0.5:test")
    monkeypatch.setattr(upgrade_cli, "run_target_doctor", lambda _s: "/tmp/doctor-receipt.json")

    def fake_call(_settings: Settings, name: str, _args: dict | None = None, **_kw: object) -> dict:
        if name == "upgradeStatus":
            return {
                "upgrade_id": "upgrade-750ms",
                "status": "quiesced",
                "revision": 1,
                "target_identity": "3.0.5:test",
                "runtime": {
                    "running_identity": "3.0.5:test",
                    "daemon_generation": "gen-1",
                },
            }
        assert name == "finishUpgrade"
        return {"data": {"upgrade_id": "upgrade-750ms", "status": "continued", "fenced": False}}

    monkeypatch.setattr(upgrade_cli, "_call", fake_call)
    finished = upgrade_cli.finish_pending_upgrade(Settings(), upgrade_id="upgrade-750ms")
    assert finished is not None and finished["status"] == "continued"
    assert all(t >= 1.5 for t in observed_timeouts)


def test_probe_daemon_health_brackets_ipv6_and_rejects_unreachable_db(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import urllib.request

    seen_urls: list[str] = []

    class _UnreachableDbResponse:
        status = 200

        def read(self, _n: int = -1) -> bytes:
            return b'{"db_status":"unreachable"}'

        def __enter__(self) -> _UnreachableDbResponse:
            return self

        def __exit__(self, *_exc: object) -> None:
            return None

    def fake_urlopen(req: urllib.request.Request, timeout: float = 2.0) -> _UnreachableDbResponse:
        seen_urls.append(req.full_url)
        return _UnreachableDbResponse()

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    outcome = daemon_processes._probe_daemon_health("::1", 5180)
    assert seen_urls == ["http://[::1]:5180/api/v1/health"]
    assert outcome.ok is False
    assert outcome.category == "http_status"


@pytest.mark.parametrize(
    "mode", ["ready", "ordinary", "crash", "unhealthy", "changed", "generation", "completed"]
)
def test_restart_gates_doctor_until_target_is_ready_and_cleans_up(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    import json
    from contextlib import contextmanager

    from stackos.operations import maintenance

    _write_launchd_plist(sandbox, Settings())
    monkeypatch.setattr(maintenance, "runtime_identity", lambda: "target")
    monkeypatch.setattr(launchd_cli, "_launchd_loaded", lambda: (False, "not loaded"))
    monkeypatch.setattr(launchd_cli, "_launchd_bootstrap", lambda _p: (True, "loaded"))
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *_a: ([], []))
    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *_a, **_k: False)
    prepared = {"status": "quiesced", "fenced": True, "upgrade_id": "upgrade-target"}
    if mode != "ordinary":
        monkeypatch.setattr(upgrade_cli, "prepare_for_upgrade", lambda *_a, **_k: prepared)

    children = []
    events = []
    permit = sandbox / "received"
    original_preload = upgrade_cli.preload_target_doctor

    @contextmanager
    def observe(settings):
        with original_preload(settings) as child:
            if child is not None:
                children.append(child)
            yield child

    def wait_for_health(*args, **kwargs):
        if mode != "ordinary":
            assert len(children) == 1 and children[0].poll() is None
        events.append("probe")
        return daemon_processes._WaitReadinessOutcome(
            ok=mode != "crash",
            attempts=1,
            elapsed_ms=1,
            last_category="port_unreachable" if mode == "crash" else "ok",
            early_exit_reason="crash" if mode == "crash" else None,
        )

    def call(_settings, name, arguments):
        events.append(name)
        if name == "finishUpgrade":
            assert permit.read_text() == "run\n"
            return {"data": {"status": "continued", "fenced": False}}
        assert not permit.exists()
        changed = mode == "generation" and events.count("upgradeStatus") == 2
        return {
            **prepared,
            "status": "continued" if mode == "completed" else "quiesced",
            "target_identity": "other" if mode == "changed" else "target",
            "revision": 1,
            "runtime": {"running_identity": "target", "daemon_generation": "b" if changed else "a"},
        }

    report = {"ok": True, "code": 0, "checks": {}, "installation": {"ok": True, "code": 0}}
    script = (
        "import sys, pathlib\n"
        "line = sys.stdin.readline()\n"
        "if line:\n"
        f"    pathlib.Path({str(permit)!r}).write_text(line)\n"
        f"    print({json.dumps(report)!r})\n"
    )
    monkeypatch.setattr(upgrade_cli, "preload_target_doctor", observe)
    monkeypatch.setattr(
        upgrade_cli, "_doctor_invocation", lambda _: ([sys.executable, "-c", script], {})
    )
    monkeypatch.setattr(daemon_processes, "_wait_for_daemon_with_diagnostics", wait_for_health)
    monkeypatch.setattr(upgrade_cli, "_call", call)
    monkeypatch.setattr(
        upgrade_cli,
        "_daemon_health_ok",
        lambda *args: events.append("health") or mode != "unhealthy",
    )
    result = CliRunner().invoke(app, ["restart"], catch_exceptions=False)
    assert result.exit_code == (0 if mode in {"ready", "ordinary", "completed"} else 1)
    assert len(children) == (0 if mode == "ordinary" else 1)
    assert all(child.poll() is not None for child in children)
    if mode == "ready":
        assert events == ["probe", "upgradeStatus", "health", "upgradeStatus", "finishUpgrade"]
    else:
        assert "finishUpgrade" not in events and not permit.exists()


def test_preloaded_doctor_eof_aborts_before_probes(sandbox: Path) -> None:
    with upgrade_cli.preload_target_doctor(Settings()) as process:
        assert process is not None
        stdout, stderr = process.communicate(input="", timeout=30)
        assert process.returncode == 1 and not stdout, stderr


def test_preloaded_doctor_deadline_reaps_hung_host_worker(
    sandbox: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import json
    import time

    script = (
        "from concurrent.futures import ThreadPoolExecutor\n"
        "import sys, time\n"
        "if sys.stdin.readline() == 'run\\n':\n"
        "    with ThreadPoolExecutor(1) as workers:\n"
        "        workers.submit(time.sleep, 15)\n"
        "        print('worker blocked', file=sys.stderr, flush=True)\n"
    )
    settings = Settings()
    command = [sys.executable, "-c", script]
    monkeypatch.setattr(upgrade_cli, "_doctor_invocation", lambda _: (command, {}))
    monkeypatch.setattr(upgrade_cli, "_DOCTOR_TIMEOUT", 1.0)
    started = time.monotonic()
    with upgrade_cli.preload_target_doctor(settings) as process:
        assert process is not None
        with pytest.raises(upgrade_cli.typer.Exit):
            upgrade_cli.run_target_doctor(settings, process)
    assert process.poll() is not None and time.monotonic() - started < 5
    (path,) = settings.state_dir.glob("managed-upgrade-doctor-*.json")
    assert path.stat().st_mode & 0o777 == 0o600
    receipt = json.loads(path.read_text())
    assert receipt["command"] == command and receipt["preloaded"] is True
    assert receipt["error_type"] == "TimeoutExpired" and receipt["exit_code"] != 0
    assert receipt["stderr"] == "worker blocked\n"


def test_restart_omits_prior_exit_code_while_running_and_bounds_blocking_launchctl(
    sandbox: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Audit P2-3 & P2-4: running daemon omits prior exit code; blocking launchctl is bounded."""
    import subprocess as std_subprocess
    import time as real_time

    _write_launchd_plist(sandbox, Settings())
    monkeypatch.setattr(upgrade_cli, "prepare_for_upgrade", lambda *_a, **_k: None)
    monkeypatch.setattr(launchd_cli, "_launchd_loaded", lambda: (False, "not loaded"))
    monkeypatch.setattr(launchd_cli, "_launchd_bootstrap", lambda _p: (True, "launchd job loaded"))
    monkeypatch.setattr(daemon_processes, "_discover_daemon_processes", lambda *_a: ([], []))
    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *_a, **_k: False)
    monkeypatch.setattr(
        daemon_processes,
        "_probe_daemon_health",
        lambda *_a, **_k: daemon_processes._HealthProbeOutcome(
            ok=False,
            category="port_unreachable",
        ),
    )

    # Part A (P2-3): replacement is running, but launchd retains last_exit_code=1 from an older run.
    orig_runtime_summary = launchd_cli._launchd_runtime_summary
    monkeypatch.setattr(
        launchd_cli,
        "_launchd_runtime_summary",
        lambda *_a, **_k: {
            "loaded": True,
            "state": "running",
            "pid": 91234,
            "runs": 2,
            "last_exit_code": "1",
        },
    )
    running_res = CliRunner().invoke(app, ["restart", "--timeout", "0.3"])
    assert running_res.exit_code == 1
    assert "did not become ready" in running_res.stderr
    assert "exited before becoming ready" not in running_res.stderr
    assert "state=running, pid=91234, runs=2" in running_res.stderr
    assert "last_exit_code=" not in running_res.stderr

    # Part B (P2-4): restore real _launchd_runtime_summary/_launchd_loaded; simulate wedged print.
    monkeypatch.setattr(launchd_cli, "_launchd_runtime_summary", orig_runtime_summary)
    monkeypatch.setattr(launchd_cli, "_launchd_loaded", launchd_cli._DEFAULT_LAUNCHD_LOADED)
    monkeypatch.setattr(launchd_cli.shutil, "which", lambda _cmd: "/bin/launchctl")

    call_count = 0

    def slow_subprocess_run(cmd: list[str], *args: object, **kwargs: object) -> object:
        nonlocal call_count
        if len(cmd) >= 2 and cmd[1] == "print":
            call_count += 1
            if call_count == 1:
                # Initial restart _launchd_loaded() check before bootstrap
                return std_subprocess.CompletedProcess(cmd, 1, "", "not loaded")
            req_timeout = float(kwargs.get("timeout", 10.0))  # type: ignore[arg-type]
            real_time.sleep(min(req_timeout, 2.0))
            raise std_subprocess.TimeoutExpired(cmd=cmd, timeout=req_timeout)
        return std_subprocess.CompletedProcess(cmd, 0, "", "")

    monkeypatch.setattr(launchd_cli.subprocess, "run", slow_subprocess_run)

    t0 = real_time.monotonic()
    wedged_res = CliRunner().invoke(app, ["restart", "--timeout", "1.2"])
    elapsed = real_time.monotonic() - t0
    assert wedged_res.exit_code == 1
    assert "did not become ready" in wedged_res.stderr
    assert elapsed < 1.8, f"wedged launchctl stretched 1.2s deadline to {elapsed:.2f}s"
    assert call_count == 2, "wedged launchctl print must be tripped once, not retried on every poll"
