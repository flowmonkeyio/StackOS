"""Explicitly gated live Node G E2E integration suite.

Exercises the complete real Node G flow against a disposable local Supabase
fixture (Supabase Auth + PostgreSQL 17), real ``stackos serve`` server and
connected-runtime processes, ``stackos connect``, real isolated Codex delivery
and independent Codex review, connected ``mcp-bridge`` ``artifact.upload``,
Desktop Catalogue SHA-256 download, transient server outage + runtime reconnect
without replay, ``needs_attention`` + ``localRuntime.reconcile`` without replay,
foreign-user zero-mutation denials across all five surfaces, session-switch
cleanup, and clean teardown.

Skipped cleanly unless ``STACKOS_TEST_POSTGRES_ENV_FILE`` points to an
explicitly prepared disposable local Supabase ``server.env`` file so default
``pytest`` and sandboxed test runs require no Docker, Supabase, or network.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import shlex
import signal
import socket
import stat
import subprocess
import sys
import time
import tomllib
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
import tomlkit
from sqlalchemy import delete
from sqlmodel import Session, col, select

from stackos.config import Settings, get_settings
from stackos.db.connection import make_settings_engine
from stackos.db.migrate import upgrade_to_head
from stackos.db.model_auth import UserSession
from stackos.db.models import Artifact, Run, RunStatus, TrackerTask
from stackos.host_mcp.adapters import codex as codex_adapter
from stackos.host_mcp.toml_config import read_mcp_config_ref
from stackos.local_runtime.connection import LocalConnectionStore
from stackos.project_cleanup import ProjectCleanupService
from stackos.repositories.tracker import TrackerRepository

_SETTINGS_FIELD_ENV_KEYS: frozenset[str] = frozenset(
    f"STACKOS_{name.upper()}" for name in Settings.model_fields
)
_STRIPPED_SUBPROCESS_ENV_KEYS: frozenset[str] = _SETTINGS_FIELD_ENV_KEYS | frozenset(
    {
        "STACKOS_ENV_FILE",
        "STACKOS_WORKSPACE_ROOT",
        "STACKOS_PACKAGED_CLI",
        "STACKOS_MCP_BRIDGE_COMMAND",
        "CLAUDE_PROJECT_DIR",
        "PYTHONHOME",
        "PYTHONPATH",
    }
)
# Exclude only live parent-harness session/transcript telemetry directories so
# running this suite inside an active Antigravity or Codex session does not
# false-fail while still hashing every host config, auth, skill, and plugin file.
_CODEX_LIVE_TELEMETRY_ENTRIES: frozenset[str] = frozenset(
    {
        "archived_sessions",
        "history.jsonl",
        "log",
        "logs",
        "sessions",
        "shell_snapshots",
        "tmp",
    }
)
_GEMINI_LIVE_TELEMETRY_ENTRIES: frozenset[str] = frozenset(
    {
        "antigravity-cli",
        "logs",
        "tmp",
    }
)


def _pick_free_loopback_port(excluded: set[int]) -> int:
    for _ in range(50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            port = int(listener.getsockname()[1])
        if 1024 <= port <= 65535 and port not in excluded:
            return port
    raise RuntimeError("Unable to allocate an unused loopback port for isolated runtime")


def _write_private_file(path: Path, content: bytes | str) -> Path:
    data = content.encode("utf-8") if isinstance(content, str) else content
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        with suppress(OSError):
            path.unlink()
        raise
    os.chmod(path, 0o600)
    return path


def _clean_subprocess_env(
    env_file: Path,
    *,
    codex_home: Path | None = None,
) -> dict[str, str]:
    """Build a subprocess env with STACKOS_ENV_FILE only and zero STACKOS_* field overrides."""
    env = {
        key: value for key, value in os.environ.items() if key not in _STRIPPED_SUBPROCESS_ENV_KEYS
    }
    env["STACKOS_ENV_FILE"] = str(env_file.resolve())
    if codex_home is not None:
        env["CODEX_HOME"] = str(codex_home.resolve())
    return env


def _snapshot_tree_entries(
    root: Path,
    *,
    excluded_top_level: frozenset[str],
    excluded_prefixes: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Capture deterministic metadata and content digests without reading atime."""
    if not root.exists():
        return {"exists": False, "entries": {}}
    entries: dict[str, Any] = {}

    def walk(current: Path) -> None:
        for child in sorted(current.iterdir(), key=lambda item: item.name):
            rel = str(child.relative_to(root))
            top = child.relative_to(root).parts[0]
            if top in excluded_top_level or any(top.startswith(p) for p in excluded_prefixes):
                continue
            info = child.lstat()
            if stat.S_ISLNK(info.st_mode):
                entries[rel] = {"kind": "symlink", "target": os.readlink(child)}
            elif stat.S_ISDIR(info.st_mode):
                entries[rel] = {"kind": "dir", "mode": stat.S_IMODE(info.st_mode)}
                walk(child)
            elif stat.S_ISREG(info.st_mode):
                entries[rel] = {
                    "kind": "file",
                    "mode": stat.S_IMODE(info.st_mode),
                    "size": info.st_size,
                    "mtime_ns": info.st_mtime_ns,
                    "sha256": hashlib.sha256(child.read_bytes()).hexdigest(),
                }
            else:
                entries[rel] = {"kind": "other", "mode": stat.S_IMODE(info.st_mode)}

    walk(root)
    return {"exists": True, "entries": entries}


def _snapshot_host_homes(home: Path | None = None) -> dict[str, Any]:
    """Snapshot ~/.codex and ~/.gemini host config/auth/skills/plugins before and after."""
    resolved_home = (home or Path.home()).expanduser().resolve()
    return {
        "codex": _snapshot_tree_entries(
            resolved_home / ".codex",
            excluded_top_level=_CODEX_LIVE_TELEMETRY_ENTRIES,
            excluded_prefixes=("state_", "models_cache"),
        ),
        "gemini": _snapshot_tree_entries(
            resolved_home / ".gemini",
            excluded_top_level=_GEMINI_LIVE_TELEMETRY_ENTRIES,
        ),
    }


def _init_disposable_git_repo(
    repo_dir: Path, proof_name: str, proof_bytes: bytes
) -> tuple[Path, str]:
    """Create a clean disposable Git repo with an initial committed proof file."""
    repo_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    proof_file = repo_dir / proof_name
    proof_file.write_bytes(proof_bytes)
    (repo_dir / "README.md").write_text("# Disposable Node G Live Fixture\n", encoding="utf-8")

    def run_git(*args: str) -> str:
        result = subprocess.run(
            ["git", "-C", str(repo_dir), *args],
            capture_output=True,
            text=True,
            check=False,
        )
        if result.returncode != 0:
            raise RuntimeError(f"git {' '.join(args)} failed: {result.stderr.strip()}")
        return result.stdout.strip()

    run_git("init")
    run_git("config", "user.name", "StackOS Node G Test")
    run_git("config", "user.email", "node-g-test@example.test")
    run_git("add", "README.md", proof_name)
    run_git("commit", "-m", "Initial disposable Node G fixture commit")
    base_commit_sha = run_git("rev-parse", "HEAD")
    assert run_git("status", "--porcelain", "--untracked-files=all") == ""
    return proof_file.resolve(), base_commit_sha


def _prepare_isolated_runtime_and_codex(
    root: Path,
    *,
    server_settings: Settings,
    repo_dir: Path,
    runtime_port: int,
    source_codex_home: Path | None = None,
) -> dict[str, Any]:
    """Prepare isolated temp CODEX_HOME, clean mcp_config_ref TOML, and 0600 runtime.env.

    Implements readiness repairs R3 and R4:
    - R3: Writes STACKOS_NATIVE_MCP_CONFIG_REF inside private 0600 runtime.env,
      never as a process environment override alongside STACKOS_ENV_FILE.
    - R4: Initializes isolated temp CODEX_HOME/config.toml with base
      [mcp_servers.stackos], points mcp_config_ref TOML at [mcp_servers.stackos]
      overriding args/cwd cleanly (no command or forbidden env vars), and copies
      only read-only auth.json credentials if present.
    """
    resolved_root = root.resolve()
    resolved_repo = repo_dir.resolve()
    runtime_data = (resolved_root / "runtime-data").resolve()
    runtime_state = (resolved_root / "runtime-state").resolve()
    runtime_data.mkdir(mode=0o700, parents=True, exist_ok=True)
    runtime_state.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(runtime_data, 0o700)
    os.chmod(runtime_state, 0o700)

    runtime_env = (resolved_root / "runtime.env").resolve()
    bridge_args = [
        "-m",
        "stackos",
        "mcp-bridge",
        "--env-file",
        str(runtime_env),
        "--workspace-root",
        str(resolved_repo),
        "--runtime",
        "codex",
    ]

    # Isolated temp CODEX_HOME with read-only copy of auth.json (if present) and base config.toml.
    codex_home = (resolved_root / "codex-home").resolve()
    codex_home.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(codex_home, 0o700)

    default_source = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex")).expanduser()
    auth_source = (source_codex_home or default_source) / "auth.json"
    copied_auth = False
    if auth_source.is_file():
        _write_private_file(codex_home / "auth.json", auth_source.read_bytes())
        copied_auth = True

    codex_doc = tomlkit.document()
    if copied_auth:
        codex_doc["cli_auth_credentials_store"] = "file"
    codex_servers = tomlkit.table(is_super_table=True)
    stackos_entry = tomlkit.table()
    stackos_entry["command"] = sys.executable
    stackos_entry["args"] = list(bridge_args)
    stackos_entry["enabled"] = True
    codex_servers["stackos"] = stackos_entry
    codex_doc["mcp_servers"] = codex_servers
    codex_config_path = _write_private_file(
        codex_home / "config.toml",
        tomlkit.dumps(codex_doc),
    )

    # Clean mcp_config_ref TOML overriding only args and cwd (no command or forbidden env vars).
    route_doc = tomlkit.document()
    route_servers = tomlkit.table(is_super_table=True)
    route_entry = tomlkit.table()
    route_entry["args"] = list(bridge_args)
    route_entry["cwd"] = str(resolved_repo)
    route_servers["stackos"] = route_entry
    route_doc["mcp_servers"] = route_servers
    mcp_route_path = _write_private_file(
        resolved_root / "mcp-route.toml",
        tomlkit.dumps(route_doc),
    )
    mcp_route_bytes = mcp_route_path.read_bytes()
    mcp_config_ref = {
        "path": str(mcp_route_path),
        "sha256": hashlib.sha256(mcp_route_bytes).hexdigest(),
    }

    # Validate clean mcp_config_ref against the canonical parser (toml_config.py:45-98).
    validated_identity, validated_routes = read_mcp_config_ref(mcp_config_ref)
    assert validated_identity == mcp_config_ref
    assert set(validated_routes) == {"stackos"}
    assert set(validated_routes["stackos"]) == {"args", "cwd"}
    assert "command" not in validated_routes["stackos"]
    assert "env" not in validated_routes["stackos"]

    # Validate base CODEX_HOME/config.toml parses cleanly.
    parsed_codex_cfg = tomllib.loads(codex_config_path.read_text(encoding="utf-8"))
    assert parsed_codex_cfg["mcp_servers"]["stackos"]["command"] == sys.executable
    assert parsed_codex_cfg["mcp_servers"]["stackos"]["args"] == bridge_args

    # R3: Write STACKOS_NATIVE_MCP_CONFIG_REF inside disposable 0600 runtime.env.
    assert server_settings.environment_id is not None
    assert server_settings.server_url is not None
    runtime_env_values = {
        "STACKOS_PROCESS_ROLE": "runtime",
        "STACKOS_ENVIRONMENT_ID": server_settings.environment_id,
        "STACKOS_SERVER_URL": server_settings.server_url,
        "STACKOS_HOST": "127.0.0.1",
        "STACKOS_PORT": str(runtime_port),
        "STACKOS_DATA_DIR": str(runtime_data),
        "STACKOS_STATE_DIR": str(runtime_state),
        "STACKOS_NATIVE_MCP_CONFIG_REF": json.dumps(mcp_config_ref, separators=(",", ":")),
    }
    _write_private_file(
        runtime_env,
        "".join(f"{key}={shlex.quote(value)}\n" for key, value in runtime_env_values.items()),
    )
    assert stat.S_IMODE(runtime_env.stat().st_mode) == 0o600

    return {
        "runtime_env": runtime_env,
        "runtime_data": runtime_data,
        "runtime_state": runtime_state,
        "codex_home": codex_home,
        "codex_config_path": codex_config_path,
        "mcp_route_path": mcp_route_path,
        "mcp_config_ref": mcp_config_ref,
        "catalogue_origin": f"http://127.0.0.1:{runtime_port}",
        "copied_auth": copied_auth,
    }


def _load_settings_from_env_file(
    env_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Settings:
    with monkeypatch.context() as patch:
        for key in _STRIPPED_SUBPROCESS_ENV_KEYS:
            patch.delenv(key, raising=False)
        patch.setenv("STACKOS_ENV_FILE", str(env_file.resolve()))
        return get_settings()


class _ManagedDaemon:
    """Lifecycle wrapper for an isolated ``stackos serve`` subprocess."""

    def __init__(
        self,
        *,
        name: str,
        env_file: Path,
        log_path: Path,
        codex_home: Path | None = None,
    ) -> None:
        self.name = name
        self.env_file = env_file.resolve()
        self.log_path = log_path
        self.codex_home = codex_home
        self.process: subprocess.Popen[bytes] | None = None
        self._log_handle: Any | None = None

    def start(self) -> None:
        assert self.process is None or self.process.poll() is not None
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_handle = self.log_path.open("ab")
        self.process = subprocess.Popen(
            [sys.executable, "-m", "stackos", "serve"],
            env=_clean_subprocess_env(self.env_file, codex_home=self.codex_home),
            stdout=self._log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    def stop(self, *, timeout: float = 15.0) -> None:
        proc = self.process
        if proc is not None and proc.poll() is None:
            with suppress(ProcessLookupError):
                proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    proc.kill()
                with suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=5.0)
        self.process = None
        if self._log_handle is not None:
            with suppress(OSError):
                self._log_handle.close()
            self._log_handle = None

    def tail_log(self, max_chars: int = 4000) -> str:
        if not self.log_path.is_file():
            return ""
        text = self.log_path.read_text(encoding="utf-8", errors="replace")
        return text[-max_chars:]


def _wait_until(
    description: str,
    predicate: Callable[[], Any],
    *,
    timeout: float,
    interval: float = 0.25,
    daemons: tuple[_ManagedDaemon, ...] = (),
) -> Any:
    deadline = time.monotonic() + timeout
    last_error: str | None = None
    while time.monotonic() < deadline:
        for daemon in daemons:
            if daemon.process is not None and daemon.process.poll() is not None:
                raise AssertionError(
                    f"{daemon.name} exited unexpectedly (code={daemon.process.returncode}) "
                    f"while waiting for {description}.\nLog tail:\n{daemon.tail_log()}"
                )
        try:
            value = predicate()
        except Exception as exc:  # pragma: no cover - live polling diagnostics
            last_error = f"{type(exc).__name__}: {exc}"
        else:
            if value:
                return value
        time.sleep(interval)
    logs = "\n\n".join(f"--- {d.name} ---\n{d.tail_log()}" for d in daemons)
    raise AssertionError(
        f"Timed out after {timeout:.1f}s waiting for {description}"
        + (f" (last_error={last_error})" if last_error else "")
        + (f"\n{logs}" if logs else "")
    )


def _uploads_files(settings: Settings, project_id: int) -> list[tuple[str, bytes]]:
    base = settings.generated_assets_dir / "projects" / str(project_id) / "uploads"
    if not base.exists():
        return []
    return sorted(
        (str(path.relative_to(base)), path.read_bytes())
        for path in base.rglob("*")
        if path.is_file()
    )


def _create_supabase_user(
    settings: Settings,
    *,
    email: str,
    password: str,
) -> str:
    assert settings.supabase_url is not None
    assert settings.supabase_service_role_key is not None
    service_key = settings.supabase_service_role_key.get_secret_value()
    with httpx.Client(timeout=15.0, trust_env=False) as client:
        response = client.post(
            f"{settings.supabase_url}/auth/v1/admin/users",
            headers={
                "apikey": service_key,
                "Authorization": f"Bearer {service_key}",
            },
            json={"email": email, "password": password, "email_confirm": True},
        )
    assert response.status_code == 200, response.text
    return str(response.json()["id"])


def _delete_supabase_user(settings: Settings, user_id: str) -> None:
    if settings.supabase_url is None or settings.supabase_service_role_key is None:
        return
    service_key = settings.supabase_service_role_key.get_secret_value()
    with suppress(httpx.HTTPError), httpx.Client(timeout=15.0, trust_env=False) as client:
        client.delete(
            f"{settings.supabase_url}/auth/v1/admin/users/{user_id}",
            headers={
                "apikey": service_key,
                "Authorization": f"Bearer {service_key}",
            },
        )


def _server_login_client(server_url: str, email: str, password: str) -> tuple[httpx.Client, str]:
    client = httpx.Client(
        base_url=server_url,
        timeout=30.0,
        follow_redirects=False,
        trust_env=False,
    )
    login = client.post(
        "/api/v1/auth/login",
        headers={"Origin": server_url},
        json={"email": email, "password": password},
    )
    assert login.status_code == 200, login.text
    csrf = str(login.json()["csrf_token"])
    client.headers["Origin"] = server_url
    client.headers["X-CSRF-Token"] = csrf
    return client, csrf


def _catalogue_headers(catalogue_origin: str, csrf: str) -> dict[str, str]:
    return {"Origin": catalogue_origin, "X-CSRF-Token": csrf}


def _catalogue_login(
    client: httpx.Client,
    catalogue_origin: str,
    email: str,
    password: str,
) -> dict[str, Any]:
    response = client.post(
        "/api/v1/auth/login",
        headers={"Origin": catalogue_origin},
        json={"email": email, "password": password},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "authenticated"
    assert body["client_mode"] == "desktop-catalogue"
    return body


def _catalogue_logout(
    client: httpx.Client,
    catalogue_origin: str,
    csrf: str,
) -> dict[str, Any]:
    response = client.post(
        "/api/v1/auth/logout",
        headers=_catalogue_headers(catalogue_origin, csrf),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "signed_out"
    assert body["client_mode"] == "desktop-catalogue"
    return body


def _delivery_agent_instructions(
    *,
    task_key: str,
    upload_run_id: int,
    proof_file: Path,
    upload_idempotency_key: str,
) -> str:
    return (
        "You are executing a bounded StackOS Node G live verification ticket.\n"
        "Rules:\n"
        "- This is proof-only artifact publication work. Do NOT create, modify, or delete "
        "any files in the repository, and do NOT run git commit.\n"
        "- Omit BOTH outputs.commit_sha and outputs.candidate from your final JSON outputs.\n"
        "Steps:\n"
        "1. Call StackOS MCP tool `workspace.startSession` with `{}`.\n"
        "2. Call StackOS MCP tool `toolbox.call` with EXACT top-level keys:\n"
        '   - `tool_name`: `"artifact.upload"`\n'
        f"   - `run_id`: {upload_run_id} (MUST be at the top level of `toolbox.call`, "
        "NEVER inside `arguments`)\n"
        "   - `arguments`: {\n"
        f'       "source_path": "{proof_file}",\n'
        '       "kind": "document",\n'
        '       "name": "Delivery Proof.png",\n'
        '       "mime_type": "image/png",\n'
        f'       "provenance_json": {{"task_key": "{task_key}"}},\n'
        f'       "idempotency_key": "{upload_idempotency_key}",\n'
        '       "response_mode": "raw"\n'
        "     }\n"
        "3. Confirm the upload succeeded and read `data.artifact_id` and `data.sha256` from "
        "the response.\n"
        '4. Return the strict result JSON with `status: "success"`, a concise `summary`, '
        '`outputs` as a JSON-encoded string `{"artifact_id": <int>, "sha256": "<hex>"}` '
        "(omitting `commit_sha` and `candidate`), and `followups: []`.\n"
    )


def _review_agent_instructions(
    *,
    task_key: str,
    expected_sha256: str,
) -> str:
    return (
        "You are executing an independent read-only StackOS Node G live verification review.\n"
        "Rules:\n"
        "- This is proof-only artifact publication work. Do NOT modify files. "
        "Omit BOTH outputs.commit_sha and outputs.candidate from your final JSON outputs.\n"
        "Steps:\n"
        "1. Call StackOS MCP tool `workspace.startSession` with `{}`.\n"
        "2. Call StackOS MCP tool `toolbox.call` with:\n"
        '   - `tool_name`: `"tracker.taskResults"`\n'
        f'   - `arguments`: {{"task_key": "{task_key}", "source_kind": "artifact", '
        '"response_mode": "raw"}\n'
        "3. Verify that an artifact item exists for this task with "
        f"`provenance_json.task_key == {task_key!r}` and `data.metadata_json.sha256 == "
        f"{expected_sha256!r}`, matching the delivery agent's `artifact_id`.\n"
        '4. If verified, return `status: "success"`, a concise `summary`, `outputs` as a '
        'JSON-encoded string `{"artifact_id": <int>, "sha256": "<hex>", "verified": true}` '
        "(omitting `commit_sha` and `candidate`), and `followups: []`. Otherwise return "
        '`status: "failed"` explaining the mismatch.\n'
    )


def test_node_g_live_end_to_end_flow(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full live Node G E2E journey over isolated Supabase Auth + PG17 + real Codex."""
    selected_file = os.environ.get("STACKOS_TEST_POSTGRES_ENV_FILE")
    if not selected_file:
        pytest.skip("requires explicit disposable STACKOS_TEST_POSTGRES_ENV_FILE")

    server_env_path = Path(selected_file).expanduser().resolve(strict=True)
    server_settings = _load_settings_from_env_file(server_env_path, monkeypatch)
    assert server_settings.process_role == "server"
    assert server_settings.server_url is not None
    assert server_settings.environment_id is not None
    assert server_settings.supabase_url is not None
    assert server_settings.supabase_anon_key is not None
    assert server_settings.supabase_service_role_key is not None

    home_before = _snapshot_host_homes()
    codex_bin = codex_adapter._select_codex_bin()
    assert codex_bin is not None, "Live Node G E2E requires an installed runnable Codex CLI"

    work_root = tmp_path.resolve()
    repo_dir = (work_root / "repo").resolve()
    proof_bytes = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4 + b"node-g-live-verified-payload"
    expected_sha256 = hashlib.sha256(proof_bytes).hexdigest()
    proof_file, base_commit_sha = _init_disposable_git_repo(
        repo_dir, "delivery-proof.png", proof_bytes
    )

    runtime_port = _pick_free_loopback_port({5180, server_settings.port})
    isolated = _prepare_isolated_runtime_and_codex(
        work_root,
        server_settings=server_settings,
        repo_dir=repo_dir,
        runtime_port=runtime_port,
    )
    runtime_env: Path = isolated["runtime_env"]
    runtime_data: Path = isolated["runtime_data"]
    runtime_state: Path = isolated["runtime_state"]
    codex_home: Path = isolated["codex_home"]
    catalogue_origin: str = isolated["catalogue_origin"]

    # Verify R3 via real Settings loader without any STACKOS_* field env overrides.
    runtime_settings = _load_settings_from_env_file(runtime_env, monkeypatch)
    assert runtime_settings.process_role == "runtime"
    assert runtime_settings.native_mcp_config_ref == isolated["mcp_config_ref"]

    server_daemon = _ManagedDaemon(
        name="stackos-server",
        env_file=server_env_path,
        log_path=work_root / "logs" / "server.log",
    )
    runtime_daemon = _ManagedDaemon(
        name="stackos-runtime",
        env_file=runtime_env,
        log_path=work_root / "logs" / "runtime.log",
        codex_home=codex_home,
    )

    suffix = uuid4().hex[:10]
    owner_email = f"node-g-owner-{suffix}@example.test"
    owner_password = f"NodeG!Owner-{secrets.token_urlsafe(12)}"
    foreign_email = f"node-g-foreign-{suffix}@example.test"
    foreign_password = f"NodeG!Foreign-{secrets.token_urlsafe(12)}"

    created_user_ids: list[str] = []
    created_projects: list[tuple[int, str]] = []
    owner_project_id: int | None = None
    upload_plan_id: int | None = None
    owner_server_client: httpx.Client | None = None
    foreign_server_client: httpx.Client | None = None

    upgrade_to_head(server_settings)
    engine = make_settings_engine(server_settings)
    try:
        assert engine.dialect.name == "postgresql"
        assert not (server_settings.data_dir / "stackos.db").exists()

        # 1. Start real isolated server against PG17 + Supabase Auth.
        server_daemon.start()

        def server_healthy() -> bool:
            with httpx.Client(timeout=5.0, trust_env=False) as probe:
                resp = probe.get(f"{server_settings.server_url}/api/v1/health")
                return resp.status_code == 200 and resp.json().get("db_status") == "ok"

        _wait_until("server health", server_healthy, timeout=30.0, daemons=(server_daemon,))

        # 2. Provision real isolated Supabase Auth users (owner and foreign).
        owner_user_id = _create_supabase_user(
            server_settings, email=owner_email, password=owner_password
        )
        created_user_ids.append(owner_user_id)
        foreign_user_id = _create_supabase_user(
            server_settings, email=foreign_email, password=foreign_password
        )
        created_user_ids.append(foreign_user_id)

        # 3. Start real connected-runtime service with isolated CODEX_HOME + 0600 runtime.env.
        runtime_daemon.start()

        def runtime_local_healthy() -> bool:
            with httpx.Client(timeout=5.0, trust_env=False) as probe:
                resp = probe.get(f"{catalogue_origin}/api/v1/health?readiness=local")
                return resp.status_code == 200 and resp.json().get("process_role") == "runtime"

        _wait_until(
            "runtime local readiness",
            runtime_local_healthy,
            timeout=30.0,
            daemons=(server_daemon, runtime_daemon),
        )

        # 4. Sign in via Desktop Catalogue as owner and create private project on server.
        with httpx.Client(
            base_url=catalogue_origin,
            timeout=30.0,
            follow_redirects=False,
            trust_env=False,
        ) as catalogue:
            owner_login = _catalogue_login(catalogue, catalogue_origin, owner_email, owner_password)
            owner_csrf = str(owner_login["csrf_token"])
            assert owner_login["user_id"] == owner_user_id
            session_file = runtime_state / "client-session.json"
            assert session_file.is_file()
            assert stat.S_IMODE(session_file.stat().st_mode) == 0o600

            owner_server_client, _ = _server_login_client(
                server_settings.server_url, owner_email, owner_password
            )
            foreign_server_client, _ = _server_login_client(
                server_settings.server_url, foreign_email, foreign_password
            )

            owner_slug = f"node-g-live-{suffix}"
            created_proj = owner_server_client.post(
                "/api/v1/projects",
                json={
                    "slug": owner_slug,
                    "name": f"Node G Live {suffix}",
                    "domain": "example.test",
                },
            )
            assert created_proj.status_code == 201, created_proj.text
            owner_project_id = int(created_proj.json()["data"]["id"])
            created_projects.append((owner_project_id, owner_slug))

            # Confirm Desktop Catalogue lists the owner's private project.
            listed_projects = catalogue.get(
                "/api/v1/projects",
                headers=_catalogue_headers(catalogue_origin, owner_csrf),
            )
            assert listed_projects.status_code == 200, listed_projects.text
            listed_ids = [int(item["id"]) for item in listed_projects.json()["items"]]
            assert owner_project_id in listed_ids

            # 5. Bind disposable repo via real CLI `stackos connect`.
            connect_proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "stackos",
                    "connect",
                    "--project-id",
                    str(owner_project_id),
                    "--folder",
                    str(repo_dir),
                ],
                env=_clean_subprocess_env(runtime_env, codex_home=codex_home),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            assert connect_proc.returncode == 0, connect_proc.stderr or connect_proc.stdout
            connection_file = runtime_state / "connection.json"
            assert connection_file.is_file()
            assert stat.S_IMODE(connection_file.stat().st_mode) == 0o600

            binding = LocalConnectionStore(runtime_state).resolve(project_id=owner_project_id)
            assert binding is not None
            assert Path(binding.root).resolve() == repo_dir

            # Wait for the live runtime consumer to poll and report connected/authorized.
            def runtime_connected() -> dict[str, Any] | None:
                listed = catalogue.post(
                    "/api/v1/operations/localRuntime.list/call",
                    headers=_catalogue_headers(catalogue_origin, owner_csrf),
                    json={"arguments": {"project_id": owner_project_id, "response_mode": "raw"}},
                )
                if listed.status_code != 200:
                    return None
                for item in listed.json().get("items", []):
                    if (
                        item.get("connection_id") == binding.connection_id
                        and item.get("connection_state") == "connected"
                    ):
                        return item
                return None

            _wait_until(
                "connected computer poll",
                runtime_connected,
                timeout=30.0,
                daemons=(server_daemon, runtime_daemon),
            )
            runtime_health = catalogue.get("/api/v1/health")
            assert runtime_health.status_code == 200, runtime_health.text
            assert runtime_health.json()["connection_state"] == "authorized"

            # 6. Create task via Desktop Catalogue + ticket + separate upload run_plan (R5).
            task_key = f"node-g-live-{suffix}"
            ticket_key = f"node-g-ticket-{suffix}"
            created_task = catalogue.post(
                "/api/v1/operations/tracker.createTask/call",
                headers=_catalogue_headers(catalogue_origin, owner_csrf),
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "key": task_key,
                        "title": "Node G Live Delivery & Artifact Upload",
                        "create_default_ticket": False,
                        "response_mode": "raw",
                    }
                },
            )
            assert created_task.status_code == 200, created_task.text

            # R5: Create, start, and claim a separate single-step run_plan granting artifact.upload.
            plan_created = owner_server_client.post(
                "/api/v1/operations/runPlan.create/call",
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "run_plan_json": {
                            "schema_version": "stackos.run-plan.v1",
                            "key": f"node-g-upload-{suffix}",
                            "title": "Node G Live Upload Grant",
                            "grants": {"step_tools": {"upload": ["artifact.upload"]}},
                            "steps": [{"id": "upload", "title": "Upload Proof Artifact"}],
                        },
                        "response_mode": "raw",
                    }
                },
            )
            assert plan_created.status_code == 200, plan_created.text
            upload_plan_id = int(plan_created.json()["data"]["id"])

            plan_started = owner_server_client.post(
                "/api/v1/operations/runPlan.start/call",
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "run_plan_id": upload_plan_id,
                        "response_mode": "raw",
                    }
                },
            )
            assert plan_started.status_code == 200, plan_started.text
            upload_run_id = int(plan_started.json()["data"]["run_id"])
            upload_run_token = str(plan_started.json()["data"]["run_token"])

            step_claimed = owner_server_client.post(
                "/api/v1/operations/runPlan.claimStep/call",
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "run_plan_id": upload_plan_id,
                        "step_id": "upload",
                        "run_token": upload_run_token,
                        "response_mode": "raw",
                    }
                },
            )
            assert step_claimed.status_code == 200, step_claimed.text

            upload_idem_key = f"node-g-live-upload-{suffix}"
            created_ticket = owner_server_client.post(
                "/api/v1/operations/tracker.createTicket/call",
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "task_key": task_key,
                        "key": ticket_key,
                        "title": "Upload proof artifact via connected mcp-bridge",
                        "goal": (
                            f"Upload {proof_file} via toolbox.call(tool_name='artifact.upload', "
                            f"run_id={upload_run_id}, ...) with task_key provenance {task_key!r}."
                        ),
                        "definition_of_done_json": [
                            "Uploaded artifact appears in tracker.taskResults with exact SHA-256.",
                            "Repository remains clean with no git commit deliverable.",
                        ],
                        "response_mode": "raw",
                    }
                },
            )
            assert created_ticket.status_code == 200, created_ticket.text

            # 7. Verify AC-2 live: missing delivery_agent returns reviewed 422 literal.
            missing_agent = catalogue.post(
                "/api/v1/operations/tracker.startDelivery/call",
                headers=_catalogue_headers(catalogue_origin, owner_csrf),
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "task_key": task_key,
                        "connection_id": binding.connection_id,
                        "base_commit_sha": base_commit_sha,
                        "response_mode": "raw",
                    }
                },
            )
            assert missing_agent.status_code == 422, missing_agent.text
            assert (
                missing_agent.json()["detail"]
                == "Selected delivery_agent is missing or invalid; provide name and instructions."
            )

            # 8. Start real Codex delivery & independent review (no run_plan_id attached).
            live_model = os.environ.get("STACKOS_TEST_LIVE_CODEX_MODEL") or None
            delivery_agent_cfg: dict[str, Any] = {
                "name": "node-g-live-builder",
                "host_key": "codex",
                "instructions": _delivery_agent_instructions(
                    task_key=task_key,
                    upload_run_id=upload_run_id,
                    proof_file=proof_file,
                    upload_idempotency_key=upload_idem_key,
                ),
            }
            review_agent_cfg: dict[str, Any] = {
                "name": "node-g-live-reviewer",
                "host_key": "codex",
                "instructions": _review_agent_instructions(
                    task_key=task_key,
                    expected_sha256=expected_sha256,
                ),
            }
            if live_model is not None:
                delivery_agent_cfg["model"] = live_model
                review_agent_cfg["model"] = live_model

            started = catalogue.post(
                "/api/v1/operations/tracker.startDelivery/call",
                headers=_catalogue_headers(catalogue_origin, owner_csrf),
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "task_key": task_key,
                        "connection_id": binding.connection_id,
                        "base_commit_sha": base_commit_sha,
                        "delivery_agent": delivery_agent_cfg,
                        "review_agent": review_agent_cfg,
                        "response_mode": "raw",
                    }
                },
            )
            assert started.status_code == 200, started.text

            def read_focused_task(target_task_key: str, csrf_token: str) -> dict[str, Any]:
                resp = catalogue.post(
                    "/api/v1/operations/tracker.get/call",
                    headers=_catalogue_headers(catalogue_origin, csrf_token),
                    json={
                        "arguments": {
                            "project_id": owner_project_id,
                            "task_key": target_task_key,
                            "projection": "full",
                            "task_index_only": False,
                            "include_graph": False,
                            "response_mode": "raw",
                        }
                    },
                )
                assert resp.status_code == 200, resp.text
                return resp.json()

            def primary_delivery_finished() -> dict[str, Any] | None:
                snap = read_focused_task(task_key, owner_csrf)
                delivery = (snap["tasks"][0].get("metadata_json") or {}).get("delivery") or {}
                status = delivery.get("status")
                if status in {"complete", "stopped", "failed", "aborted"}:
                    return snap
                return None

            completed_snap = _wait_until(
                "real Codex delivery and independent review completion",
                primary_delivery_finished,
                timeout=360.0,
                interval=1.0,
                daemons=(server_daemon, runtime_daemon),
            )
            task_delivery = (completed_snap["tasks"][0].get("metadata_json") or {}).get(
                "delivery"
            ) or {}
            ticket_row = completed_snap["tickets"][0]
            assert task_delivery.get("status") == "complete", json.dumps(
                {"delivery": task_delivery, "ticket": ticket_row}, indent=2
            )
            assert ticket_row["status"] == "complete", json.dumps(ticket_row, indent=2)

            auto_evidence = ticket_row["completion_evidence_json"]["automatic_delivery"]
            sessions = auto_evidence["sessions"]
            delivery_thread = sessions["delivery"]["thread_id"]
            review_thread = sessions["review"]["thread_id"]
            assert delivery_thread and review_thread and delivery_thread != review_thread
            latest_attempt = auto_evidence["attempts"][-1]
            assert latest_attempt["delivery"]["validated_outcome"] == "success"
            assert latest_attempt["review"]["validated_outcome"] == "success"
            completed_attempt_count = len(auto_evidence["attempts"])

            # Verify disposable git repo stayed clean at base_commit_sha (proof-only work).
            git_status = subprocess.run(
                ["git", "-C", str(repo_dir), "status", "--porcelain", "--untracked-files=all"],
                capture_output=True,
                text=True,
                check=True,
            )
            assert git_status.stdout.strip() == ""
            git_head = subprocess.run(
                ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
                capture_output=True,
                text=True,
                check=True,
            )
            assert git_head.stdout.strip() == base_commit_sha

            # 9. Verify artifact via Desktop Catalogue tracker.taskResults & SHA-256 download.
            results_resp = catalogue.post(
                "/api/v1/operations/tracker.taskResults/call",
                headers=_catalogue_headers(catalogue_origin, owner_csrf),
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "task_key": task_key,
                        "source_kind": "artifact",
                        "response_mode": "raw",
                    }
                },
            )
            assert results_resp.status_code == 200, results_resp.text
            result_items = results_resp.json()["items"]
            assert len(result_items) == 1, result_items
            artifact_id = int(result_items[0]["source_id"])
            assert result_items[0]["data"]["provenance_json"]["task_key"] == task_key
            assert result_items[0]["data"]["provenance_json"]["run_id"] == upload_run_id

            downloaded = catalogue.get(
                f"/api/v1/projects/{owner_project_id}/files/artifact/{artifact_id}",
                headers=_catalogue_headers(catalogue_origin, owner_csrf),
            )
            assert downloaded.status_code == 200, downloaded.text
            assert downloaded.content == proof_bytes
            assert hashlib.sha256(downloaded.content).hexdigest() == expected_sha256
            assert downloaded.headers["content-type"] == "image/png"
            assert downloaded.headers["content-disposition"].startswith("attachment")
            assert downloaded.headers["x-content-type-options"] == "nosniff"
            assert downloaded.headers["cache-control"] == "no-store"
            assert downloaded.headers["referrer-policy"] == "no-referrer"

            disk_uploads = _uploads_files(server_settings, owner_project_id)
            assert len(disk_uploads) == 1
            assert disk_uploads[0][1] == proof_bytes

            # 10. Transient server outage -> local readiness survives -> reconnect without replay.
            connection_bytes_before = connection_file.read_bytes()
            server_daemon.stop()
            local_during_outage = catalogue.get("/api/v1/health?readiness=local")
            assert local_during_outage.status_code == 200, local_during_outage.text
            assert local_during_outage.json()["connection_state"] == "configured"
            assert catalogue.get("/api/v1/health").status_code == 503
            assert connection_file.read_bytes() == connection_bytes_before

            server_daemon.start()
            _wait_until(
                "server health after restart",
                server_healthy,
                timeout=30.0,
                daemons=(server_daemon, runtime_daemon),
            )
            _wait_until(
                "runtime reconnect after server restart",
                runtime_connected,
                timeout=30.0,
                daemons=(server_daemon, runtime_daemon),
            )
            assert catalogue.get("/api/v1/health").json()["connection_state"] == "authorized"
            assert connection_file.read_bytes() == connection_bytes_before

            # Confirm completed delivery and uploaded artifact were NOT replayed.
            after_reconnect_snap = read_focused_task(task_key, owner_csrf)
            after_auto = after_reconnect_snap["tickets"][0]["completion_evidence_json"][
                "automatic_delivery"
            ]
            assert len(after_auto["attempts"]) == completed_attempt_count
            assert len(_uploads_files(server_settings, owner_project_id)) == 1

            # 11. Trigger deterministic needs_attention -> reconnect stays fenced -> no replay.
            reconcile_task_key = f"node-g-reconcile-{suffix}"
            reconcile_ticket_key = f"node-g-rec-ticket-{suffix}"
            rec_task = catalogue.post(
                "/api/v1/operations/tracker.createTask/call",
                headers=_catalogue_headers(catalogue_origin, owner_csrf),
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "key": reconcile_task_key,
                        "title": "Node G Live Reconcile Target",
                        "create_default_ticket": False,
                        "response_mode": "raw",
                    }
                },
            )
            assert rec_task.status_code == 200, rec_task.text
            rec_ticket = owner_server_client.post(
                "/api/v1/operations/tracker.createTicket/call",
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "task_key": reconcile_task_key,
                        "key": reconcile_ticket_key,
                        "title": "Exercise uncertain invocation fence",
                        "response_mode": "raw",
                    }
                },
            )
            assert rec_ticket.status_code == 200, rec_ticket.text

            # Supplying an unreachable base_commit_sha causes check_codex_source on the
            # real connected runtime to fail before launching Codex, so OutboundWorker
            # reports state="unknown" cleanly without spawning an orphan process.
            uncertain_start = catalogue.post(
                "/api/v1/operations/tracker.startDelivery/call",
                headers=_catalogue_headers(catalogue_origin, owner_csrf),
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "task_key": reconcile_task_key,
                        "connection_id": binding.connection_id,
                        "base_commit_sha": "0" * 40,
                        "delivery_agent": {
                            "name": "node-g-rec-builder",
                            "host_key": "codex",
                            "instructions": "Build",
                        },
                        "review_agent": {
                            "name": "node-g-rec-reviewer",
                            "host_key": "codex",
                            "instructions": "Review",
                        },
                        "response_mode": "raw",
                    }
                },
            )
            assert uncertain_start.status_code == 200, uncertain_start.text

            def needs_attention_stopped() -> dict[str, Any] | None:
                listed = catalogue.post(
                    "/api/v1/operations/localRuntime.list/call",
                    headers=_catalogue_headers(catalogue_origin, owner_csrf),
                    json={"arguments": {"project_id": owner_project_id, "response_mode": "raw"}},
                )
                if listed.status_code != 200:
                    return None
                items = listed.json().get("items", [])
                if not items or items[0].get("connection_state") != "needs_attention":
                    return None
                unresolved = [
                    u
                    for u in items[0].get("unresolved_tasks", [])
                    if u.get("task_key") == reconcile_task_key
                ]
                if not unresolved:
                    return None
                snap = read_focused_task(reconcile_task_key, owner_csrf)
                delivery = (snap["tasks"][0].get("metadata_json") or {}).get("delivery") or {}
                if delivery.get("status") != "stopped":
                    return None
                if snap["tickets"][0]["status"] != "failed":
                    return None
                return unresolved[0]

            pending_unresolved = _wait_until(
                "needs_attention fence on live runtime",
                needs_attention_stopped,
                timeout=45.0,
                interval=0.5,
                daemons=(server_daemon, runtime_daemon),
            )
            assert pending_unresolved["handoff_id"]
            assert pending_unresolved["invocation_id"]

            # New admission on the fenced computer is refused with 409 for an unrelated task.
            fenced_task_key = f"node-g-fenced-{suffix}"
            fenced_task = catalogue.post(
                "/api/v1/operations/tracker.createTask/call",
                headers=_catalogue_headers(catalogue_origin, owner_csrf),
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "key": fenced_task_key,
                        "title": "Node G Live Fenced Admission Check",
                        "create_default_ticket": True,
                        "response_mode": "raw",
                    }
                },
            )
            assert fenced_task.status_code == 200, fenced_task.text
            fenced_start = catalogue.post(
                "/api/v1/operations/tracker.startDelivery/call",
                headers=_catalogue_headers(catalogue_origin, owner_csrf),
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "task_key": fenced_task_key,
                        "connection_id": binding.connection_id,
                        "base_commit_sha": base_commit_sha,
                        "delivery_agent": {
                            "name": "node-g-fenced-builder",
                            "host_key": "codex",
                            "instructions": "Build",
                        },
                        "review_agent": {
                            "name": "node-g-fenced-reviewer",
                            "host_key": "codex",
                            "instructions": "Review",
                        },
                        "response_mode": "raw",
                    }
                },
            )
            assert fenced_start.status_code == 409, fenced_start.text

            # Restart runtime while needs_attention is active: stays fenced with zero replay.
            runtime_daemon.stop()
            runtime_daemon.start()
            _wait_until(
                "runtime restart while fenced",
                runtime_local_healthy,
                timeout=30.0,
                daemons=(server_daemon, runtime_daemon),
            )
            still_fenced = catalogue.post(
                "/api/v1/operations/localRuntime.list/call",
                headers=_catalogue_headers(catalogue_origin, owner_csrf),
                json={"arguments": {"project_id": owner_project_id, "response_mode": "raw"}},
            )
            assert still_fenced.status_code == 200, still_fenced.text
            assert still_fenced.json()["items"][0]["connection_state"] == "needs_attention"
            assert still_fenced.json()["items"][0]["needs_attention"] is True

            # 12. Snapshot PG17 + disk state before foreign-user denials and session switch.
            def snapshot_pg_and_disk() -> dict[str, Any]:
                with Session(engine) as session:
                    repo = TrackerRepository(session)
                    return {
                        "primary_task": repo.get(
                            project_id=owner_project_id, task_key=task_key
                        ).model_dump(mode="json"),
                        "reconcile_task": repo.get(
                            project_id=owner_project_id, task_key=reconcile_task_key
                        ).model_dump(mode="json"),
                        "artifacts": [
                            row.id
                            for row in session.exec(
                                select(Artifact).where(Artifact.project_id == owner_project_id)
                            ).all()
                        ],
                        "uploads": _uploads_files(server_settings, owner_project_id),
                    }

            before_foreign = snapshot_pg_and_disk()

            # 13. Session-switch cleanup (owner -> foreign).
            _catalogue_logout(catalogue, catalogue_origin, owner_csrf)
            assert not session_file.exists()
            assert (
                catalogue.get(
                    "/api/v1/projects",
                    headers=_catalogue_headers(catalogue_origin, owner_csrf),
                ).status_code
                == 401
            )
            assert (
                catalogue.get(
                    f"/api/v1/projects/{owner_project_id}/files/artifact/{artifact_id}",
                    headers=_catalogue_headers(catalogue_origin, owner_csrf),
                ).status_code
                == 401
            )

            foreign_login = _catalogue_login(
                catalogue, catalogue_origin, foreign_email, foreign_password
            )
            foreign_csrf = str(foreign_login["csrf_token"])
            assert foreign_login["user_id"] == foreign_user_id
            assert session_file.is_file()
            assert stat.S_IMODE(session_file.stat().st_mode) == 0o600
            # Stale owner CSRF is rejected after session switch.
            assert (
                catalogue.get(
                    "/api/v1/projects",
                    headers=_catalogue_headers(catalogue_origin, owner_csrf),
                ).status_code
                == 401
            )
            # Foreign user cannot see owner's project in Desktop Catalogue.
            foreign_projects = catalogue.get(
                "/api/v1/projects",
                headers=_catalogue_headers(catalogue_origin, foreign_csrf),
            )
            assert foreign_projects.status_code == 200, foreign_projects.text
            assert owner_project_id not in [
                int(item["id"]) for item in foreign_projects.json()["items"]
            ]

            # 14. Foreign-user zero-mutation denials across all 5 surfaces.
            # Surface 1: tracker.startDelivery -> 404.
            foreign_start = catalogue.post(
                "/api/v1/operations/tracker.startDelivery/call",
                headers=_catalogue_headers(catalogue_origin, foreign_csrf),
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "task_key": task_key,
                        "connection_id": binding.connection_id,
                        "base_commit_sha": base_commit_sha,
                        "delivery_agent": {
                            "name": "foreign-builder",
                            "host_key": "codex",
                            "instructions": "Build",
                        },
                        "review_agent": {
                            "name": "foreign-reviewer",
                            "host_key": "codex",
                            "instructions": "Review",
                        },
                        "response_mode": "raw",
                    }
                },
            )
            assert foreign_start.status_code == 404, foreign_start.text

            # Surface 2: direct server upload (with & without stolen run_token) -> 404,
            # plus connected mcp-bridge fails closed on mismatched signed-in identity.
            for extra_data in ({}, {"run_token": upload_run_token}):
                foreign_upload = foreign_server_client.post(
                    f"/api/v1/projects/{owner_project_id}/files/upload",
                    files={"file": ("foreign.bin", b"foreign-bytes", "application/octet-stream")},
                    data={"kind": "document", **extra_data},
                )
                assert foreign_upload.status_code == 404, foreign_upload.text

            foreign_bridge = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "stackos",
                    "mcp-bridge",
                    "--env-file",
                    str(runtime_env),
                    "--workspace-root",
                    str(repo_dir),
                    "--runtime",
                    "codex",
                ],
                env=_clean_subprocess_env(runtime_env, codex_home=codex_home),
                input=(
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "id": 1,
                            "method": "initialize",
                            "params": {
                                "protocolVersion": "2024-11-05",
                                "capabilities": {},
                                "clientInfo": {"name": "foreign-probe", "version": "1"},
                            },
                        }
                    )
                    + "\n"
                ),
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            assert foreign_bridge.returncode != 0

            # Surface 3: tracker.taskResults -> 404.
            foreign_results = catalogue.post(
                "/api/v1/operations/tracker.taskResults/call",
                headers=_catalogue_headers(catalogue_origin, foreign_csrf),
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "task_key": task_key,
                        "response_mode": "raw",
                    }
                },
            )
            assert foreign_results.status_code == 404, foreign_results.text

            # Surface 4: Desktop Catalogue artifact download -> 404, zero bytes leaked.
            foreign_download = catalogue.get(
                f"/api/v1/projects/{owner_project_id}/files/artifact/{artifact_id}",
                headers=_catalogue_headers(catalogue_origin, foreign_csrf),
            )
            assert foreign_download.status_code == 404, foreign_download.text
            assert foreign_download.json() == {"detail": {"code": "artifact_not_found"}}
            assert proof_bytes not in foreign_download.content

            # Surface 5: localRuntime.reconcile -> 404.
            foreign_reconcile = catalogue.post(
                "/api/v1/operations/localRuntime.reconcile/call",
                headers=_catalogue_headers(catalogue_origin, foreign_csrf),
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "connection_id": binding.connection_id,
                        "task_key": reconcile_task_key,
                        "handoff_id": pending_unresolved["handoff_id"],
                        "invocation_id": pending_unresolved["invocation_id"],
                        "confirmed_stopped": True,
                        "outcome_note": "Unauthorized foreign reconcile attempt",
                        "response_mode": "raw",
                    }
                },
            )
            assert foreign_reconcile.status_code == 404, foreign_reconcile.text

            # Assert zero mutations in PG17 and on disk.
            assert snapshot_pg_and_disk() == before_foreign

            # 15. Session-switch cleanup (foreign -> owner) and explicit owner reconcile.
            _catalogue_logout(catalogue, catalogue_origin, foreign_csrf)
            assert not session_file.exists()
            assert (
                catalogue.get(
                    "/api/v1/projects",
                    headers=_catalogue_headers(catalogue_origin, foreign_csrf),
                ).status_code
                == 401
            )

            owner_login_2 = _catalogue_login(
                catalogue, catalogue_origin, owner_email, owner_password
            )
            owner_csrf_2 = str(owner_login_2["csrf_token"])
            assert owner_login_2["user_id"] == owner_user_id
            assert (
                catalogue.get(
                    "/api/v1/projects",
                    headers=_catalogue_headers(catalogue_origin, foreign_csrf),
                ).status_code
                == 401
            )
            assert (
                catalogue.get(
                    "/api/v1/projects",
                    headers=_catalogue_headers(catalogue_origin, owner_csrf),
                ).status_code
                == 401
            )

            reconciled = catalogue.post(
                "/api/v1/operations/localRuntime.reconcile/call",
                headers=_catalogue_headers(catalogue_origin, owner_csrf_2),
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "connection_id": binding.connection_id,
                        "task_key": reconcile_task_key,
                        "handoff_id": pending_unresolved["handoff_id"],
                        "invocation_id": pending_unresolved["invocation_id"],
                        "confirmed_stopped": True,
                        "outcome_note": "Confirmed stopped in live Node G E2E; clearing fence.",
                        "response_mode": "raw",
                    }
                },
            )
            assert reconciled.status_code == 200, reconciled.text
            assert reconciled.json()["reconciled"] is True

            # Ticket stays failed (reconcile never self-accepts) and reconciliation is persisted.
            reconciled_snap = read_focused_task(reconcile_task_key, owner_csrf_2)
            assert reconciled_snap["tickets"][0]["status"] == "failed"
            rec_delivery = reconciled_snap["tasks"][0]["metadata_json"]["delivery"]
            assert (
                rec_delivery["reconciliation"]["invocation_id"]
                == pending_unresolved["invocation_id"]
            )
            assert not rec_delivery.get("uncertain_invocation")

            # Restart runtime after reconciliation -> returns to connected/idle with zero replay.
            runtime_daemon.stop()
            runtime_daemon.start()
            _wait_until(
                "runtime local readiness after reconcile",
                runtime_local_healthy,
                timeout=30.0,
                daemons=(server_daemon, runtime_daemon),
            )

            def runtime_reconnected_clean() -> bool:
                listed = catalogue.post(
                    "/api/v1/operations/localRuntime.list/call",
                    headers=_catalogue_headers(catalogue_origin, owner_csrf_2),
                    json={"arguments": {"project_id": owner_project_id, "response_mode": "raw"}},
                )
                if listed.status_code != 200:
                    return False
                items = listed.json().get("items", [])
                return bool(
                    items
                    and items[0].get("connection_state") == "connected"
                    and items[0].get("needs_attention") is False
                    and items[0].get("unresolved_tasks") == []
                )

            _wait_until(
                "connected state after reconcile",
                runtime_reconnected_clean,
                timeout=30.0,
                daemons=(server_daemon, runtime_daemon),
            )

            # Confirm completed primary task and failed reconciled task were not replayed.
            final_primary = read_focused_task(task_key, owner_csrf_2)
            assert (
                len(
                    final_primary["tickets"][0]["completion_evidence_json"]["automatic_delivery"][
                        "attempts"
                    ]
                )
                == completed_attempt_count
            )
            assert read_focused_task(reconcile_task_key, owner_csrf_2)["tickets"][0]["status"] == (
                "failed"
            )

            # Cleanly abort the separate upload-grant run_plan before teardown.
            aborted_plan = catalogue.post(
                "/api/v1/operations/runPlan.abort/call",
                headers=_catalogue_headers(catalogue_origin, owner_csrf_2),
                json={
                    "arguments": {
                        "project_id": owner_project_id,
                        "run_plan_id": upload_plan_id,
                        "reason": "Node G live E2E complete",
                        "response_mode": "raw",
                    }
                },
            )
            assert aborted_plan.status_code == 200, aborted_plan.text
            upload_plan_id = None

            # Cleanly disconnect computer via CLI while server is still up.
            disconnect_proc = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "stackos",
                    "disconnect",
                    "--project-id",
                    str(owner_project_id),
                ],
                env=_clean_subprocess_env(runtime_env, codex_home=codex_home),
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            assert disconnect_proc.returncode == 0, disconnect_proc.stderr or disconnect_proc.stdout
            assert not connection_file.exists()

            _catalogue_logout(catalogue, catalogue_origin, owner_csrf_2)
            assert not session_file.exists()
    finally:
        if owner_server_client is not None:
            if owner_project_id is not None and upload_plan_id is not None:
                with suppress(httpx.HTTPError):
                    owner_server_client.post(
                        "/api/v1/operations/runPlan.abort/call",
                        json={
                            "arguments": {
                                "project_id": owner_project_id,
                                "run_plan_id": upload_plan_id,
                                "reason": "Node G live E2E teardown",
                                "response_mode": "raw",
                            }
                        },
                    )
            owner_server_client.close()
        if foreign_server_client is not None:
            foreign_server_client.close()

        if owner_project_id is not None and (runtime_state / "connection.json").exists():
            with suppress(OSError, subprocess.SubprocessError):
                subprocess.run(
                    [
                        sys.executable,
                        "-m",
                        "stackos",
                        "disconnect",
                        "--project-id",
                        str(owner_project_id),
                    ],
                    env=_clean_subprocess_env(runtime_env, codex_home=codex_home),
                    capture_output=True,
                    text=True,
                    timeout=15,
                    check=False,
                )

        runtime_daemon.stop()
        server_daemon.stop()

        try:
            for project_id, slug in created_projects:
                with Session(engine) as session:
                    # Retire any synthetic running Run rows or active delivery metadata if
                    # the test aborted mid-flight so ProjectCleanupService always deletes cleanly.
                    for task_row in session.exec(
                        select(TrackerTask).where(TrackerTask.project_id == project_id)
                    ).all():
                        meta = dict(task_row.metadata_json or {})
                        delivery = meta.get("delivery")
                        if isinstance(delivery, dict) and delivery.get("status") in {
                            "queued",
                            "running",
                        }:
                            meta["delivery"] = {**delivery, "status": "stopped"}
                            task_row.metadata_json = meta
                            session.add(task_row)
                    for run_row in session.exec(
                        select(Run).where(
                            Run.project_id == project_id,
                            Run.status == RunStatus.RUNNING,
                        )
                    ).all():
                        run_row.status = RunStatus.ABORTED
                        session.add(run_row)
                    session.commit()
                    cleanup_result = asyncio.run(
                        ProjectCleanupService(session, server_settings).delete(
                            project_id,
                            confirmation={
                                "permanent": True,
                                "project_id": project_id,
                                "project_slug": slug,
                            },
                        )
                    )
                    assert cleanup_result.status in {"deleted", "missing"}, cleanup_result
            if created_user_ids:
                with engine.begin() as connection:
                    connection.execute(
                        delete(UserSession).where(col(UserSession.user_id).in_(created_user_ids))
                    )
        finally:
            engine.dispose()

        for user_id in created_user_ids:
            _delete_supabase_user(server_settings, user_id)

        assert not (server_settings.data_dir / "stackos.db").exists()
        assert not (runtime_data / "stackos.db").exists()
        assert _snapshot_host_homes() == home_before
