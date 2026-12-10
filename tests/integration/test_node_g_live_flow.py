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
import ctypes
import hashlib
import json
import os
import secrets
import shlex
import signal
import socket
import stat
import struct
import subprocess
import sys
import time
import tomllib
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
import tomlkit
from pydantic import SecretStr
from sqlalchemy import delete
from sqlmodel import Session, SQLModel, col, select

from stackos.config import Settings, get_settings
from stackos.db.connection import make_engine, make_settings_engine
from stackos.db.migrate import upgrade_to_head
from stackos.db.model_auth import UserSession
from stackos.db.models import Artifact, Project, TrackerTask
from stackos.execution_context import ExecutionContext
from stackos.host_mcp.adapters import codex as codex_adapter
from stackos.host_mcp.agent_execution import ManagedProcessControl
from stackos.host_mcp.toml_config import read_mcp_config_ref
from stackos.local_runtime.connection import LocalConnectionStore
from stackos.project_cleanup import ProjectCleanupService
from stackos.repositories.projects import ProjectRepository
from stackos.repositories.tracker import TrackerRepository
from stackos.task_delivery import abort_run_plan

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
        ".codex-global-state.json",
        "archived_sessions",
        "history.jsonl",
        "log",
        "logs",
        "session_index.jsonl",
        "sessions",
        "shell_snapshots",
        "thread-writer-locks",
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
            excluded_prefixes=(
                "logs_",
                "memories_",
                "models_cache",
                "state_",
                "thread_history_",
            ),
        ),
        "gemini": _snapshot_tree_entries(
            resolved_home / ".gemini",
            excluded_top_level=_GEMINI_LIVE_TELEMETRY_ENTRIES,
        ),
    }


def _diff_host_home_snapshots(
    before: dict[str, Any],
    after: dict[str, Any],
) -> tuple[list[str], list[str]]:
    """Return ``(mutated_roots, changed_paths)`` comparing two host-home snapshots."""
    mutated_roots: list[str] = []
    changed_paths: list[str] = []
    for root_key in sorted(set(before) | set(after)):
        prev_root = before.get(root_key)
        curr_root = after.get(root_key)
        if prev_root == curr_root:
            continue
        mutated_roots.append(root_key)
        prev_exists = isinstance(prev_root, dict) and bool(prev_root.get("exists"))
        curr_exists = isinstance(curr_root, dict) and bool(curr_root.get("exists"))
        if prev_exists != curr_exists:
            changed_paths.append(f"{root_key}:<root exists {prev_exists}->{curr_exists}>")
        prev_entries = prev_root.get("entries", {}) if isinstance(prev_root, dict) else {}
        curr_entries = curr_root.get("entries", {}) if isinstance(curr_root, dict) else {}
        if not isinstance(prev_entries, dict) or not isinstance(curr_entries, dict):
            changed_paths.append(f"{root_key}:<non-mapping entries>")
            continue
        for rel in sorted(set(prev_entries) | set(curr_entries)):
            if rel not in prev_entries:
                changed_paths.append(f"{root_key}/{rel} (added)")
            elif rel not in curr_entries:
                changed_paths.append(f"{root_key}/{rel} (removed)")
            elif prev_entries[rel] != curr_entries[rel]:
                changed_paths.append(f"{root_key}/{rel} (modified)")
    return mutated_roots, changed_paths


def _extract_automatic_delivery_summary(auto_evidence: dict[str, Any]) -> dict[str, Any]:
    """Extract canonical active/final attempt state from ``automatic_delivery`` evidence.

    ``stackos.task_delivery`` stores the active/final attempt at the top level
    (``attempt``, ``delivery``, ``review``) while ``attempts`` stores prior archived
    attempts (``[]`` when Attempt 1 succeeds on the first try).
    """
    attempt = int(auto_evidence["attempt"])
    prior_attempts = auto_evidence.get("attempts") or []
    assert isinstance(prior_attempts, list)
    prior_count = len(prior_attempts)
    assert attempt == prior_count + 1, (
        f"Expected automatic_delivery attempt ({attempt}) == len(attempts) + 1 ({prior_count + 1})"
    )
    delivery = auto_evidence.get("delivery") or {}
    review = auto_evidence.get("review") or {}
    return {
        "attempt": attempt,
        "prior_attempts": prior_count,
        "delivery_outcome": delivery.get("validated_outcome"),
        "review_outcome": review.get("validated_outcome"),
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


_DARWIN_PROC_PIDTBSDINFO = 3
_DARWIN_PROC_BSDINFO_SIZE = 136
_DARWIN_LIBSYSTEM: Any | None = None


class _ProcessDiscoveryError(RuntimeError):
    """Raised when live process-tree discovery cannot prove an empty descendant set."""


@dataclass(frozen=True)
class _ProcessIdentity:
    """Verified process identity combining pid, ppid, pgid, and start timestamp."""

    pid: int
    ppid: int
    pgid: int
    start_key: str


def _darwin_libsystem() -> Any | None:
    global _DARWIN_LIBSYSTEM
    if sys.platform != "darwin":
        return None
    if _DARWIN_LIBSYSTEM is None:
        try:
            _DARWIN_LIBSYSTEM = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
        except OSError as exc:
            raise _ProcessDiscoveryError(
                f"Unable to load Darwin libSystem for process discovery: {exc}"
            ) from exc
    return _DARWIN_LIBSYSTEM


def _read_process_identity(pid: int) -> _ProcessIdentity | None:
    """Read exact process identity without relying on /bin/ps when native APIs exist."""
    if pid <= 0 or os.name != "posix":
        return None
    if sys.platform == "darwin":
        try:
            lib = _darwin_libsystem()
        except _ProcessDiscoveryError:
            return None
        if lib is not None:
            buf = ctypes.create_string_buffer(_DARWIN_PROC_BSDINFO_SIZE)
            try:
                ret = lib.proc_pidinfo(
                    ctypes.c_int(pid),
                    ctypes.c_int(_DARWIN_PROC_PIDTBSDINFO),
                    ctypes.c_uint64(0),
                    buf,
                    ctypes.c_int(_DARWIN_PROC_BSDINFO_SIZE),
                )
            except OSError:
                return None
            if ret == _DARWIN_PROC_BSDINFO_SIZE:
                pbi_pid, pbi_ppid = struct.unpack_from("=II", buf.raw, 12)
                pbi_pgid = struct.unpack_from("=I", buf.raw, 100)[0]
                start_sec, start_usec = struct.unpack_from("=QQ", buf.raw, 120)
                if pbi_pid == pid:
                    return _ProcessIdentity(
                        pid=int(pbi_pid),
                        ppid=int(pbi_ppid),
                        pgid=int(pbi_pgid),
                        start_key=f"{start_sec}.{start_usec:06d}",
                    )
            return None
    proc_stat = Path(f"/proc/{pid}/stat")
    if proc_stat.is_file():
        try:
            text = proc_stat.read_text(encoding="utf-8", errors="replace")
            tail = text[text.rfind(")") + 2 :].split()
            return _ProcessIdentity(
                pid=pid,
                ppid=int(tail[1]),
                pgid=int(tail[2]),
                start_key=str(tail[19]),
            )
        except (OSError, ValueError, IndexError):
            return None
    try:
        result = subprocess.run(
            ["ps", "-p", str(pid), "-o", "ppid=,pgid=,lstart="],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    parts = result.stdout.strip().split(maxsplit=2)
    if len(parts) < 3:
        return None
    try:
        return _ProcessIdentity(
            pid=pid,
            ppid=int(parts[0]),
            pgid=int(parts[1]),
            start_key=parts[2].strip(),
        )
    except ValueError:
        return None


def _list_child_pids(parent_pid: int) -> list[int]:
    """List direct child PIDs of ``parent_pid``; raise on discovery failure, never guess empty."""
    if parent_pid <= 0:
        raise _ProcessDiscoveryError(f"Invalid parent pid={parent_pid} for child discovery")
    if os.name != "posix":
        raise _ProcessDiscoveryError("Process-tree child discovery requires POSIX")
    if sys.platform == "darwin":
        lib = _darwin_libsystem()
        if lib is None:
            raise _ProcessDiscoveryError("Darwin libSystem unavailable for child discovery")
        capacity = 128
        while capacity <= 16384:
            buf = (ctypes.c_int32 * capacity)()
            ctypes.set_errno(0)
            try:
                count = int(
                    lib.proc_listchildpids(
                        ctypes.c_int(parent_pid),
                        buf,
                        ctypes.sizeof(buf),
                    )
                )
            except OSError as exc:
                raise _ProcessDiscoveryError(
                    f"proc_listchildpids({parent_pid}) failed: {exc}"
                ) from exc
            err = ctypes.get_errno()
            if count < 0 or err != 0:
                raise _ProcessDiscoveryError(
                    f"proc_listchildpids({parent_pid}) failed with code={count}, errno={err}"
                )
            if count == 0:
                return []
            if count < capacity:
                return [int(buf[idx]) for idx in range(count) if int(buf[idx]) > 0]
            capacity *= 2
        raise _ProcessDiscoveryError(
            f"proc_listchildpids({parent_pid}) exceeded max buffer capacity ({capacity})"
        )
    proc_root = Path("/proc")
    if proc_root.is_dir():
        children: list[int] = []
        try:
            entries = list(proc_root.iterdir())
        except OSError as exc:
            raise _ProcessDiscoveryError(f"Unable to enumerate /proc: {exc}") from exc
        for entry in entries:
            if not entry.name.isdigit():
                continue
            ident = _read_process_identity(int(entry.name))
            if ident is not None and ident.ppid == parent_pid:
                children.append(ident.pid)
        return children
    try:
        result = subprocess.run(
            ["ps", "-axo", "pid=,ppid="],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise _ProcessDiscoveryError(f"ps child discovery failed: {exc}") from exc
    if result.returncode != 0:
        raise _ProcessDiscoveryError(
            f"ps child discovery exited with code {result.returncode}: {result.stderr.strip()}"
        )
    discovered: list[int] = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) == 2:
            try:
                pid_val, ppid_val = int(parts[0]), int(parts[1])
            except ValueError:
                continue
            if ppid_val == parent_pid:
                discovered.append(pid_val)
    return discovered


def _ancestor_pids(pid: int) -> frozenset[int]:
    """Collect ``pid`` and its ancestor chain so teardown never signals the test harness."""
    ancestors: set[int] = set()
    current = pid
    for _ in range(64):
        if current <= 1 or current in ancestors:
            break
        ancestors.add(current)
        ident = _read_process_identity(current)
        if ident is None or ident.ppid <= 1:
            break
        current = ident.ppid
    return frozenset(ancestors)


def _collect_descendant_identities(
    root_pid: int,
    *,
    exclude_pids: frozenset[int] = frozenset(),
) -> dict[int, _ProcessIdentity]:
    """Recursively collect only verified descendant process identities of ``root_pid``."""
    protected = exclude_pids | _ancestor_pids(os.getpid())
    discovered: dict[int, _ProcessIdentity] = {}
    queue: deque[int] = deque([root_pid])
    visited: set[int] = {root_pid}
    while queue:
        parent = queue.popleft()
        for child_pid in _list_child_pids(parent):
            if child_pid in visited or child_pid in protected:
                continue
            visited.add(child_pid)
            ident = _read_process_identity(child_pid)
            if ident is None:
                try:
                    os.kill(child_pid, 0)
                except ProcessLookupError:
                    continue
                except PermissionError as exc:
                    raise _ProcessDiscoveryError(
                        f"Permission denied inspecting live child pid={child_pid}: {exc}"
                    ) from exc
                raise _ProcessDiscoveryError(
                    f"Unable to read verified identity for live child pid={child_pid}"
                )
            if ident.ppid != parent:
                continue
            discovered[child_pid] = ident
            queue.append(child_pid)
    return discovered


def _is_process_group_retired(
    pgid: int,
    leader_ident: _ProcessIdentity | None,
    *,
    ps_identity: dict[str, Any] | None = None,
) -> tuple[bool, str | None]:
    """Confirm process group exit fail-closed via ESRCH and identity observation."""
    if ps_identity is not None:
        observed = ManagedProcessControl.observe_identity(ps_identity)
        if observed != "stopped":
            return False, f"pgid={pgid} observed state={observed}"
    if leader_ident is not None:
        try:
            os.kill(leader_ident.pid, 0)
        except ProcessLookupError:
            pass
        except PermissionError as exc:
            return False, f"permission denied probing pid={leader_ident.pid}: {exc}"
        else:
            current = _read_process_identity(leader_ident.pid)
            if current == leader_ident:
                return False, f"leader pid={leader_ident.pid} still alive"
            if current is not None and current.pgid == pgid:
                return False, f"changed_native_owner pid={leader_ident.pid} in pgid={pgid}"
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True, None
    except PermissionError as exc:
        return False, f"permission denied probing pgid={pgid}: {exc}"
    return False, f"surviving process group pgid={pgid}"


def _retire_process_group(
    pgid: int,
    *,
    leader_ident: _ProcessIdentity | None,
    member_idents: list[_ProcessIdentity],
    timeout: float = 5.0,
) -> tuple[bool, str | None]:
    """Retire one verified process group via TERM -> wait -> KILL and confirm ESRCH."""
    if os.name != "posix":
        return False, "process-group retirement requires POSIX"
    if pgid <= 1 or pgid == os.getpgrp():
        return False, f"refusing to signal protected process group pgid={pgid}"

    ps_identity = (
        ManagedProcessControl._identity(leader_ident.pid)
        if leader_ident is not None and leader_ident.pid == pgid
        else None
    )
    retired, detail = _is_process_group_retired(pgid, leader_ident, ps_identity=ps_identity)
    if retired:
        return True, None

    tracked = ([leader_ident] if leader_ident is not None else []) + list(member_idents)

    def _verify_group_ownership() -> tuple[bool, str | None]:
        if leader_ident is not None:
            current_leader = _read_process_identity(leader_ident.pid)
            if current_leader is not None and current_leader != leader_ident:
                return False, f"changed_native_owner pid={leader_ident.pid}; refusing to signal"
            if current_leader == leader_ident:
                return True, None
        for ident in tracked:
            current = _read_process_identity(ident.pid)
            if current == ident:
                return True, None
        return False, f"surviving_native_group pgid={pgid} without verified matching identity"

    last_detail = detail
    for sig, wait_budget in ((signal.SIGTERM, timeout), (signal.SIGKILL, min(timeout, 3.0))):
        retired, last_detail = _is_process_group_retired(
            pgid, leader_ident, ps_identity=ps_identity
        )
        if retired:
            return True, None
        owned, own_err = _verify_group_ownership()
        if not owned:
            return False, own_err
        try:
            os.killpg(pgid, sig)
        except ProcessLookupError:
            pass
        except PermissionError as exc:
            return False, f"permission denied signaling pgid={pgid} with {sig.name}: {exc}"
        deadline = time.monotonic() + wait_budget
        while time.monotonic() < deadline:
            retired, last_detail = _is_process_group_retired(
                pgid, leader_ident, ps_identity=ps_identity
            )
            if retired:
                return True, None
            time.sleep(0.05)

    retired, last_detail = _is_process_group_retired(pgid, leader_ident, ps_identity=ps_identity)
    return retired, None if retired else (last_detail or f"pgid={pgid} did not retire")


def _retire_single_process(
    ident: _ProcessIdentity,
    *,
    timeout: float = 5.0,
) -> tuple[bool, str | None]:
    """Retire one verified PID sharing its parent's process group."""
    if os.name != "posix":
        return False, "process retirement requires POSIX"
    if ident.pid <= 1 or ident.pid in _ancestor_pids(os.getpid()):
        return False, f"refusing to signal protected pid={ident.pid}"

    def _exited() -> tuple[bool, str | None]:
        try:
            os.kill(ident.pid, 0)
        except ProcessLookupError:
            return True, None
        except PermissionError as exc:
            return False, f"permission denied probing pid={ident.pid}: {exc}"
        current = _read_process_identity(ident.pid)
        if current is None:
            return False, f"pid={ident.pid} still present (unreaped/zombie)"
        if current != ident:
            return True, None
        return False, f"pid={ident.pid} still alive"

    done, _detail = _exited()
    if done:
        return True, None
    for sig, wait_budget in ((signal.SIGTERM, timeout), (signal.SIGKILL, min(timeout, 3.0))):
        done, _detail = _exited()
        if done:
            return True, None
        if _read_process_identity(ident.pid) != ident:
            return _exited()
        try:
            os.kill(ident.pid, sig)
        except ProcessLookupError:
            pass
        except PermissionError as exc:
            return False, f"permission denied signaling pid={ident.pid} with {sig.name}: {exc}"
        deadline = time.monotonic() + wait_budget
        while time.monotonic() < deadline:
            done, _detail = _exited()
            if done:
                return True, None
            time.sleep(0.05)
    return _exited()


class _ManagedDaemon:
    """Lifecycle wrapper for an isolated ``stackos serve`` subprocess and its owned descendants."""

    def __init__(
        self,
        *,
        name: str,
        env_file: Path,
        log_path: Path,
        codex_home: Path | None = None,
        command: list[str] | None = None,
        env: dict[str, str] | None = None,
    ) -> None:
        self.name = name
        self.env_file = env_file.resolve()
        self.log_path = log_path
        self.codex_home = codex_home
        self.command = (
            list(command) if command is not None else [sys.executable, "-m", "stackos", "serve"]
        )
        self._explicit_env = dict(env) if env is not None else None
        self.process: subprocess.Popen[bytes] | None = None
        self._daemon_identity: _ProcessIdentity | None = None
        self._tracked_descendants: dict[int, _ProcessIdentity] = {}
        self._last_discovery_error: str | None = None
        self._log_handle: Any | None = None

    def is_running(self) -> bool:
        return self.process is not None and self.process.poll() is None

    def start(self) -> None:
        assert self.process is None or self.process.poll() is not None
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_handle = self.log_path.open("ab")
        proc_env = (
            dict(self._explicit_env)
            if self._explicit_env is not None
            else _clean_subprocess_env(self.env_file, codex_home=self.codex_home)
        )
        self.process = subprocess.Popen(
            self.command,
            env=proc_env,
            stdout=self._log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        self._daemon_identity = _read_process_identity(self.process.pid)
        self._tracked_descendants = {}
        self._last_discovery_error = None

    def snapshot_descendants(
        self,
        *,
        exclude_pids: frozenset[int] = frozenset(),
    ) -> dict[int, _ProcessIdentity]:
        """Record exact identities of verified descendants (never arbitrary argv matches)."""
        proc = self.process
        if proc is not None and proc.poll() is None:
            try:
                tree = _collect_descendant_identities(proc.pid, exclude_pids=exclude_pids)
            except (_ProcessDiscoveryError, OSError) as exc:
                self._last_discovery_error = str(exc)
                raise _ProcessDiscoveryError(
                    f"{self.name} descendant discovery failed: {exc}"
                ) from exc
            if proc.poll() is not None:
                msg = (
                    f"{self.name} exited (code={proc.returncode}) during descendant discovery; "
                    "cannot prove final descendant set"
                )
                self._last_discovery_error = msg
                raise _ProcessDiscoveryError(msg)
            self._last_discovery_error = None
            self._tracked_descendants.update(tree)
        return dict(self._tracked_descendants)

    def _retire_snapshot(
        self,
        snapshot: dict[int, _ProcessIdentity],
        *,
        daemon_pid: int | None,
        daemon_pgid: int | None,
        timeout: float,
    ) -> list[str]:
        separate_groups: dict[int, list[_ProcessIdentity]] = {}
        same_group: list[_ProcessIdentity] = []
        for ident in snapshot.values():
            if daemon_pid is not None and ident.pid == daemon_pid:
                continue
            if ident.pgid != daemon_pgid and ident.pgid != os.getpgrp():
                separate_groups.setdefault(ident.pgid, []).append(ident)
            else:
                same_group.append(ident)

        pass_errors: list[str] = []
        for pgid, members in sorted(separate_groups.items()):
            leader = next((m for m in members if m.pid == pgid), None)
            retired, err = _retire_process_group(
                pgid,
                leader_ident=leader,
                member_idents=members,
                timeout=timeout,
            )
            if retired:
                for member in members:
                    self._tracked_descendants.pop(member.pid, None)
            else:
                pass_errors.append(
                    f"{self.name} descendant group pgid={pgid}: {err or 'unconfirmed'}"
                )

        for ident in same_group:
            retired, err = _retire_single_process(ident, timeout=timeout)
            if retired:
                self._tracked_descendants.pop(ident.pid, None)
            else:
                pass_errors.append(
                    f"{self.name} descendant pid={ident.pid}: {err or 'unconfirmed'}"
                )

        return pass_errors

    def retire_descendants(
        self,
        *,
        timeout: float = 8.0,
        exclude_pids: frozenset[int] = frozenset(),
    ) -> tuple[bool, str | None]:
        """Retire all verified owned descendants; fail closed on discovery unavailability."""
        daemon_pid = self.process.pid if self.process is not None else None
        daemon_pgid = (
            self._daemon_identity.pgid if self._daemon_identity is not None else daemon_pid
        )
        errors: list[str] = []
        discovery_errors: list[str] = []
        deadline = time.monotonic() + timeout

        if self.process is not None and self.process.poll() is not None:
            discovery_errors.append(
                f"{self.name} exited unexpectedly (code={self.process.returncode}) "
                "before final descendant inspection"
            )
        if self._last_discovery_error is not None and (
            self.process is None or self.process.poll() is not None
        ):
            discovery_errors.append(
                f"{self.name} prior descendant discovery failed: {self._last_discovery_error}"
            )

        while True:
            try:
                snapshot = self.snapshot_descendants(exclude_pids=exclude_pids)
            except (_ProcessDiscoveryError, OSError) as exc:
                discovery_errors.append(str(exc))
                if self._tracked_descendants:
                    remaining_budget = max(0.5, min(deadline - time.monotonic(), 4.0))
                    errors.extend(
                        self._retire_snapshot(
                            dict(self._tracked_descendants),
                            daemon_pid=daemon_pid,
                            daemon_pgid=daemon_pgid,
                            timeout=remaining_budget,
                        )
                    )
                return False, "; ".join([*discovery_errors, *errors])

            if not snapshot:
                combined = [*discovery_errors, *errors]
                return (len(combined) == 0, "; ".join(combined) or None)

            remaining_budget = max(0.5, min(deadline - time.monotonic(), 4.0))
            pass_errors = self._retire_snapshot(
                snapshot,
                daemon_pid=daemon_pid,
                daemon_pgid=daemon_pgid,
                timeout=remaining_budget,
            )
            if pass_errors:
                errors.extend(pass_errors)
                return False, "; ".join([*discovery_errors, *errors])

            # Rescan once to confirm no late-forked descendant survived.
            try:
                remaining = self.snapshot_descendants(exclude_pids=exclude_pids)
            except (_ProcessDiscoveryError, OSError) as exc:
                discovery_errors.append(str(exc))
                return False, "; ".join([*discovery_errors, *errors])

            if not remaining:
                combined = [*discovery_errors, *errors]
                return (len(combined) == 0, "; ".join(combined) or None)
            if time.monotonic() >= deadline:
                leftover = sorted(self._tracked_descendants.keys())
                return (
                    False,
                    f"{self.name} descendants still present after timeout: pids={leftover}",
                )

    def stop(
        self,
        *,
        timeout: float = 15.0,
        exclude_pids: frozenset[int] = frozenset(),
    ) -> tuple[bool, str | None]:
        """Retire verified owned descendants and the daemon's own process group."""
        errors: list[str] = []
        proc = self.process

        # Capture verified descendants BEFORE signaling the daemon so ppid lineage is intact.
        exited_unexpectedly = proc is not None and proc.poll() is not None
        if exited_unexpectedly and proc is not None:
            errors.append(f"{self.name} exited unexpectedly (code={proc.returncode}) before stop()")
        try:
            captured_before_stop = self.snapshot_descendants(exclude_pids=exclude_pids)
        except (_ProcessDiscoveryError, OSError) as exc:
            errors.append(f"{self.name} pre-stop descendant discovery failed: {exc}")
            captured_before_stop = dict(self._tracked_descendants)

        if self._tracked_descendants:
            # First pass stops active separate-session children; any unreaped zombie is
            # re-verified below after the parent daemon exits and PID 1 reaps it.
            self.retire_descendants(
                timeout=min(timeout / 2.0, 5.0),
                exclude_pids=exclude_pids,
            )

        if proc is not None:
            daemon_ident = self._daemon_identity or _read_process_identity(proc.pid)
            pgid = daemon_ident.pgid if daemon_ident is not None else proc.pid
            same_group_members = [
                ident for ident in captured_before_stop.values() if ident.pgid == pgid
            ]
            if proc.poll() is None:
                try:
                    if pgid > 1 and pgid != os.getpgrp():
                        os.killpg(pgid, signal.SIGTERM)
                    else:
                        proc.send_signal(signal.SIGTERM)
                except ProcessLookupError:
                    pass
                except OSError as exc:
                    errors.append(f"{self.name} SIGTERM failed: {exc}")
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    try:
                        if pgid > 1 and pgid != os.getpgrp():
                            os.killpg(pgid, signal.SIGKILL)
                        else:
                            proc.kill()
                    except ProcessLookupError:
                        pass
                    except OSError as exc:
                        errors.append(f"{self.name} SIGKILL failed: {exc}")
                    with suppress(subprocess.TimeoutExpired):
                        proc.wait(timeout=5.0)

            if proc.poll() is None:
                errors.append(f"{self.name} root pid={proc.pid} did not exit")
            elif pgid > 1 and pgid != os.getpgrp():
                group_members = [
                    *([daemon_ident] if daemon_ident is not None else []),
                    *same_group_members,
                ]
                retired, err = _retire_process_group(
                    pgid,
                    leader_ident=daemon_ident,
                    member_idents=group_members,
                    timeout=min(timeout / 2.0, 5.0),
                )
                if not retired:
                    errors.append(f"{self.name} group pgid={pgid}: {err or 'unconfirmed'}")

            if proc.poll() is not None:
                self.process = None
                self._daemon_identity = None

        # Final verification of all tracked separate-session descendants after daemon exit.
        if self._tracked_descendants:
            desc_ok, desc_err = self.retire_descendants(
                timeout=min(timeout / 2.0, 5.0),
                exclude_pids=exclude_pids,
            )
            if not desc_ok:
                errors.append(desc_err or f"{self.name} descendant retirement unconfirmed")

        if self._last_discovery_error is not None and not any(
            self._last_discovery_error in entry for entry in errors
        ):
            errors.append(
                f"{self.name} descendant discovery unconfirmed: {self._last_discovery_error}"
            )

        if self.process is None and self._log_handle is not None:
            with suppress(OSError):
                self._log_handle.close()
            self._log_handle = None

        return (len(errors) == 0, "; ".join(errors) or None)

    def assert_stopped(self, *, timeout: float = 15.0) -> None:
        retired, err = self.stop(timeout=timeout)
        assert retired, err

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
            with suppress(_ProcessDiscoveryError):
                daemon.snapshot_descendants()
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


def _delete_supabase_user(
    settings: Settings,
    user_id: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> None:
    """Delete a synthetic Supabase Auth user and fail closed on transport or HTTP errors."""
    if settings.supabase_url is None or settings.supabase_service_role_key is None:
        raise RuntimeError(
            f"Cannot delete Supabase Auth user {user_id}: Supabase admin settings are missing"
        )
    service_key = settings.supabase_service_role_key.get_secret_value()
    try:
        with httpx.Client(timeout=15.0, trust_env=False, transport=transport) as client:
            response = client.delete(
                f"{settings.supabase_url}/auth/v1/admin/users/{user_id}",
                headers={
                    "apikey": service_key,
                    "Authorization": f"Bearer {service_key}",
                },
            )
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Transport error deleting Supabase Auth user {user_id}: {exc}") from exc
    if response.status_code not in {200, 204, 404}:
        raise RuntimeError(
            f"Supabase Auth user {user_id} deletion failed with HTTP "
            f"{response.status_code}: {response.text[:300]}"
        )


def _has_active_delivery_tasks(engine: Any, project_ids: list[int]) -> list[tuple[int, str, str]]:
    """Read-only check for active delivery state; never mutates tracker rows."""
    if not project_ids:
        return []
    active: list[tuple[int, str, str]] = []
    with Session(engine) as session:
        rows = session.exec(
            select(TrackerTask).where(col(TrackerTask.project_id).in_(project_ids))
        ).all()
        for task_row in rows:
            delivery = (task_row.metadata_json or {}).get("delivery")
            if isinstance(delivery, dict):
                status = delivery.get("status")
                if status in {"queued", "running"}:
                    active.append((task_row.project_id, task_row.key, str(status)))
    return active


def _run_live_teardown(
    *,
    server_settings: Settings,
    engine: Any,
    server_daemon: _ManagedDaemon,
    runtime_daemon: _ManagedDaemon,
    runtime_env: Path,
    runtime_state: Path,
    codex_home: Path | None,
    created_projects: list[tuple[int, str]],
    created_user_ids: list[str],
    owner_project_id: int | None,
    upload_plan_id: int | None,
    owner_server_client: httpx.Client | None,
    foreign_server_client: httpx.Client | None,
    home_before: dict[str, Any],
    forbidden_sqlite_paths: tuple[Path, ...] = (),
    primary_error: BaseException | None = None,
    settle_timeout: float = 15.0,
    auth_transport: httpx.BaseTransport | None = None,
    delete_project_fn: Callable[[Session, Settings, int, str], Any] | None = None,
    disconnect_fn: Callable[[int], subprocess.CompletedProcess[str]] | None = None,
    snapshot_host_homes_fn: Callable[[], dict[str, Any]] = _snapshot_host_homes,
) -> None:
    """Run every teardown phase independently, never masking unconfirmed active work."""
    teardown_errors: list[str] = []
    upload_plan_aborted = upload_plan_id is None
    server_pid = server_daemon.process.pid if server_daemon.process is not None else None
    server_exclude = frozenset({server_pid}) if server_pid is not None else frozenset()

    def _safe_is_running(daemon: _ManagedDaemon) -> bool:
        try:
            return daemon.is_running()
        except Exception as exc:
            teardown_errors.append(
                f"Checking {daemon.name} liveness failed: {type(exc).__name__}: {exc}"
            )
            return False

    # Phase 1: Retire active work through canonical owners BEFORE disconnecting or stopping.
    if (
        owner_server_client is not None
        and owner_project_id is not None
        and upload_plan_id is not None
        and _safe_is_running(server_daemon)
    ):
        try:
            abort_resp = owner_server_client.post(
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
            if abort_resp.status_code == 200:
                upload_plan_aborted = True
            else:
                teardown_errors.append(
                    f"HTTP runPlan.abort({upload_plan_id}) failed with "
                    f"status={abort_resp.status_code}: {abort_resp.text[:300]}"
                )
        except Exception as exc:
            teardown_errors.append(
                f"HTTP runPlan.abort({upload_plan_id}) raised {type(exc).__name__}: {exc}"
            )

    native_retired_ok = True
    native_retire_err: str | None = None
    project_ids = [pid for pid, _ in created_projects]
    settle_deadline = time.monotonic() + settle_timeout
    while True:
        try:
            native_retired_ok, native_retire_err = runtime_daemon.retire_descendants(
                timeout=min(settle_timeout, 6.0),
                exclude_pids=server_exclude,
            )
        except Exception as exc:
            native_retired_ok = False
            native_retire_err = f"{type(exc).__name__}: {exc}"
            break
        if not native_retired_ok:
            break
        if not _safe_is_running(server_daemon) or not project_ids:
            break
        try:
            active_deliveries = _has_active_delivery_tasks(engine, project_ids)
        except Exception as exc:
            teardown_errors.append(
                f"Active delivery inspection failed during teardown: {type(exc).__name__}: {exc}"
            )
            break
        if not active_deliveries:
            break
        if time.monotonic() >= settle_deadline:
            break
        time.sleep(0.25)

    if not native_retired_ok:
        teardown_errors.append(
            f"Active native child retirement unconfirmed: {native_retire_err or 'unknown'}"
        )

    for client_name, client in (
        ("owner_server_client", owner_server_client),
        ("foreign_server_client", foreign_server_client),
    ):
        if client is not None:
            try:
                client.close()
            except Exception as exc:
                teardown_errors.append(f"Closing {client_name} failed: {type(exc).__name__}: {exc}")

    # Phase 2: Disconnect binding only after native retirement is confirmed.
    connection_file = runtime_state / "connection.json"
    connection_exists = False
    if owner_project_id is not None:
        try:
            connection_exists = connection_file.exists()
        except OSError as exc:
            teardown_errors.append(
                f"Checking local connection file {connection_file} failed: "
                f"{type(exc).__name__}: {exc}"
            )
    if owner_project_id is not None and connection_exists:
        if not native_retired_ok:
            teardown_errors.append(
                "Skipped stackos disconnect because native child retirement was unconfirmed"
            )
        elif not _safe_is_running(server_daemon):
            teardown_errors.append(
                "Skipped stackos disconnect because server daemon was not running; "
                "local connection.json remained"
            )
        else:
            try:
                if disconnect_fn is not None:
                    disc_result = disconnect_fn(owner_project_id)
                else:
                    disc_result = subprocess.run(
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
                if disc_result.returncode != 0:
                    detail = (disc_result.stderr or disc_result.stdout or "").strip()[:300]
                    teardown_errors.append(
                        f"stackos disconnect exited with code {disc_result.returncode}: {detail}"
                    )
            except Exception as exc:
                teardown_errors.append(f"stackos disconnect failed: {type(exc).__name__}: {exc}")

    # Phase 3: Stop both daemons independently with exception isolation.
    try:
        runtime_ok, runtime_err = runtime_daemon.stop(exclude_pids=server_exclude)
    except Exception as exc:
        runtime_ok = False
        runtime_err = f"{type(exc).__name__}: {exc}"
    if not runtime_ok:
        teardown_errors.append(f"runtime daemon stop unconfirmed: {runtime_err}")

    try:
        server_ok, server_err = server_daemon.stop()
    except Exception as exc:
        server_ok = False
        server_err = f"{type(exc).__name__}: {exc}"
    if not server_ok:
        teardown_errors.append(f"server daemon stop unconfirmed: {server_err}")
    processes_retired = native_retired_ok and runtime_ok and server_ok

    # Phase 4: Honest database cleanup — NEVER mask blockers with metadata/status rewrites.
    try:
        if not processes_retired:
            if created_projects:
                teardown_errors.append(
                    "Retained project state because daemon or native child retirement "
                    "was unconfirmed"
                )
        else:
            if (
                owner_project_id is not None
                and upload_plan_id is not None
                and not upload_plan_aborted
            ):
                try:
                    with Session(engine) as session:
                        row = session.get(Project, owner_project_id)
                        if row is not None and row.owner_user_id and row.environment_id:
                            ExecutionContext.for_verified_user(
                                user_id=row.owner_user_id,
                                environment_id=row.environment_id,
                                session=session,
                            )
                        elif (
                            server_settings.process_role == "server"
                            and server_settings.environment_id
                        ):
                            ExecutionContext.for_system(
                                purpose="node_g_teardown_abort",
                                process_role="server",
                                environment_id=server_settings.environment_id,
                                session=session,
                            )
                        abort_run_plan(
                            session,
                            run_plan_id=upload_plan_id,
                            project_id=owner_project_id,
                            reason="Node G live E2E teardown",
                        )
                        upload_plan_aborted = True
                except Exception as exc:
                    teardown_errors.append(
                        f"Canonical abort_run_plan({upload_plan_id}) failed: "
                        f"{type(exc).__name__}: {exc}"
                    )

            for project_id, slug in created_projects:
                try:
                    with Session(engine) as session:
                        if delete_project_fn is not None:
                            cleanup_result = delete_project_fn(
                                session, server_settings, project_id, slug
                            )
                        else:
                            row = session.get(Project, project_id)
                            if row is not None and row.owner_user_id and row.environment_id:
                                ExecutionContext.for_verified_user(
                                    user_id=row.owner_user_id,
                                    environment_id=row.environment_id,
                                    session=session,
                                )
                            elif (
                                server_settings.process_role == "server"
                                and server_settings.environment_id
                            ):
                                ExecutionContext.for_system(
                                    purpose="node_g_teardown_cleanup",
                                    process_role="server",
                                    environment_id=server_settings.environment_id,
                                    session=session,
                                )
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
                    if cleanup_result.status not in {"deleted", "missing"}:
                        teardown_errors.append(
                            f"Project {project_id} ({slug}) cleanup did not delete "
                            f"(state retained): status={cleanup_result.status}, "
                            f"blockers={cleanup_result.blockers}, "
                            f"error_code={cleanup_result.error_code}"
                        )
                except Exception as exc:
                    teardown_errors.append(
                        f"Project {project_id} ({slug}) cleanup failed: {type(exc).__name__}: {exc}"
                    )

        if created_user_ids:
            try:
                with engine.begin() as connection:
                    connection.execute(
                        delete(UserSession).where(col(UserSession.user_id).in_(created_user_ids))
                    )
            except Exception as exc:
                teardown_errors.append(f"UserSession cleanup failed: {type(exc).__name__}: {exc}")
    finally:
        try:
            engine.dispose()
        except Exception as exc:
            teardown_errors.append(f"Engine dispose failed: {type(exc).__name__}: {exc}")

    # Phase 5: Always delete EVERY synthetic Supabase Auth user and verify status.
    for user_id in created_user_ids:
        try:
            _delete_supabase_user(server_settings, user_id, transport=auth_transport)
        except Exception as exc:
            teardown_errors.append(str(exc))

    # Phase 6: Always verify forbidden SQLite files and host home integrity.
    for db_path in forbidden_sqlite_paths:
        try:
            if db_path.exists():
                teardown_errors.append(f"Unexpected SQLite database exists at {db_path}")
        except Exception as exc:
            teardown_errors.append(
                f"Checking SQLite absence at {db_path} failed: {type(exc).__name__}: {exc}"
            )

    try:
        home_after = snapshot_host_homes_fn()
        if home_after != home_before:
            changed_roots, changed_paths = _diff_host_home_snapshots(home_before, home_after)
            path_detail = ""
            if changed_paths:
                shown = changed_paths[:20]
                extra = f" (+{len(changed_paths) - 20} more)" if len(changed_paths) > 20 else ""
                path_detail = f"; changed_paths={shown}{extra}"
            teardown_errors.append(
                f"Host home integrity violated; mutated roots={changed_roots}{path_detail}"
            )
    except Exception as exc:
        teardown_errors.append(f"Host home integrity check failed: {type(exc).__name__}: {exc}")

    # Phase 7: Surface every accumulated teardown failure cleanly.
    if teardown_errors:
        numbered = "\n".join(
            f"  {index}. {message}" for index, message in enumerate(teardown_errors, start=1)
        )
        summary = f"Node G live teardown failed with {len(teardown_errors)} error(s):\n{numbered}"
        if primary_error is not None:
            raise AssertionError(summary) from primary_error
        raise AssertionError(summary)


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
    primary_error: BaseException | None = None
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
            auto_summary = _extract_automatic_delivery_summary(auto_evidence)
            assert auto_summary["delivery_outcome"] == "success"
            assert auto_summary["review_outcome"] == "success"
            completed_attempt = auto_summary["attempt"]
            completed_prior_attempts = auto_summary["prior_attempts"]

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
            server_daemon.assert_stopped()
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
            after_summary = _extract_automatic_delivery_summary(after_auto)
            assert after_summary["attempt"] == completed_attempt
            assert after_summary["prior_attempts"] == completed_prior_attempts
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
            runtime_daemon.assert_stopped()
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
                    assert server_settings.environment_id is not None
                    ExecutionContext.for_verified_user(
                        user_id=owner_user_id,
                        environment_id=server_settings.environment_id,
                        session=session,
                    )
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
            runtime_daemon.assert_stopped()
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
            final_auto = final_primary["tickets"][0]["completion_evidence_json"][
                "automatic_delivery"
            ]
            final_summary = _extract_automatic_delivery_summary(final_auto)
            assert final_summary["attempt"] == completed_attempt
            assert final_summary["prior_attempts"] == completed_prior_attempts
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
    except BaseException as exc:
        primary_error = exc
        raise
    finally:
        _run_live_teardown(
            server_settings=server_settings,
            engine=engine,
            server_daemon=server_daemon,
            runtime_daemon=runtime_daemon,
            runtime_env=runtime_env,
            runtime_state=runtime_state,
            codex_home=codex_home,
            created_projects=created_projects,
            created_user_ids=created_user_ids,
            owner_project_id=owner_project_id,
            upload_plan_id=upload_plan_id,
            owner_server_client=owner_server_client,
            foreign_server_client=foreign_server_client,
            home_before=home_before,
            forbidden_sqlite_paths=(
                server_settings.data_dir / "stackos.db",
                runtime_data / "stackos.db",
            ),
            primary_error=primary_error,
        )


def _dummy_supabase_settings(root: Path) -> Settings:
    base = Settings(data_dir=(root / "data").resolve(), state_dir=(root / "state").resolve())
    values = base.model_dump()
    values["supabase_url"] = "http://127.0.0.1:54321"
    values["supabase_service_role_key"] = SecretStr("service-role-test-key")
    return Settings.model_construct(**values)


def _recording_auth_transport(
    recorded: list[str],
    *,
    status_code: int = 204,
) -> httpx.MockTransport:
    def _handle(request: httpx.Request) -> httpx.Response:
        recorded.append(request.url.path.rsplit("/", 1)[-1])
        return httpx.Response(status_code)

    return httpx.MockTransport(_handle)


def _dummy_user_session(user_id: str, token_digest: str) -> UserSession:
    return UserSession(
        token_digest=token_digest,
        environment_id="node-g-unit",
        server_origin="http://127.0.0.1:5299",
        user_id=user_id,
        csrf_digest=f"csrf-{token_digest}",
        encrypted_payload=b"ciphertext",
        nonce=b"123456789012",
        expires_at=int(time.time()) + 3600,
    )


def test_teardown_retires_separate_session_native_child_and_reports_unconfirmed(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bounded sandbox proof for F1: separate-session child retirement and zero metadata masking."""
    runtime_env = _write_private_file(tmp_path / "runtime.env", "STACKOS_PROCESS_ROLE=runtime\n")
    runtime_state = tmp_path / "runtime-state"
    runtime_state.mkdir(parents=True, exist_ok=True)
    connection_file = _write_private_file(runtime_state / "connection.json", "{}")
    home_snapshot = {
        "codex": {"exists": False, "entries": {}},
        "gemini": {"exists": False, "entries": {}},
    }

    # Part A: Real parent daemon spawns a start_new_session=True native child + grandchild,
    # while an unrelated sibling referencing the exact fixture paths stays excluded (F1a).
    pid_file = tmp_path / "spawned-pids.txt"
    parent_script = (
        "import pathlib, subprocess, sys, time\n"
        "child_code = (\n"
        "    'import pathlib, subprocess, sys, time; '\n"
        '    \'gc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"]); \'\n'
        '    \'pathlib.Path(sys.argv[1]).write_text(f"{gc.pid}", encoding="utf-8"); \'\n'
        "    'time.sleep(60)'\n"
        ")\n"
        "gc_file = pathlib.Path(sys.argv[1]).with_suffix('.gc')\n"
        "child = subprocess.Popen(\n"
        "    [sys.executable, '-c', child_code, str(gc_file)],\n"
        "    start_new_session=True,\n"
        ")\n"
        "deadline = time.monotonic() + 10.0\n"
        "while not gc_file.is_file() and time.monotonic() < deadline:\n"
        "    time.sleep(0.05)\n"
        "gc_pid = gc_file.read_text(encoding='utf-8').strip()\n"
        "pathlib.Path(sys.argv[1]).write_text(f'{child.pid} {gc_pid}', encoding='utf-8')\n"
        "child.wait()\n"
        "time.sleep(60)\n"
    )
    runtime_daemon = _ManagedDaemon(
        name="sandbox-runtime",
        env_file=runtime_env,
        log_path=tmp_path / "logs" / "sandbox-runtime.log",
        command=[sys.executable, "-c", parent_script, str(pid_file)],
        env=dict(os.environ),
    )
    server_daemon = _ManagedDaemon(
        name="sandbox-server",
        env_file=runtime_env,
        log_path=tmp_path / "logs" / "sandbox-server.log",
        command=[sys.executable, "-c", "import time; time.sleep(60)"],
        env=dict(os.environ),
    )
    unrelated_sibling = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import time; time.sleep(60)",
            "--unrelated-observer",
            str(runtime_env),
            str(tmp_path),
        ],
        start_new_session=True,
    )
    settings_a = _dummy_supabase_settings(tmp_path / "case-a")
    settings_a.ensure_dirs()
    engine_a = make_engine(settings_a.db_path)
    SQLModel.metadata.create_all(engine_a)

    server_daemon.start()
    runtime_daemon.start()
    try:
        _wait_until(
            "separate-session child and grandchild spawn",
            lambda: pid_file.is_file() and len(pid_file.read_text(encoding="utf-8").split()) == 2,
            timeout=10.0,
            interval=0.05,
            daemons=(server_daemon, runtime_daemon),
        )
        child_pid, grandchild_pid = (
            int(part) for part in pid_file.read_text(encoding="utf-8").split()
        )
        assert runtime_daemon.process is not None
        parent_pid = runtime_daemon.process.pid
        assert os.getpgid(child_pid) == child_pid
        assert child_pid != parent_pid
        assert os.getpgid(grandchild_pid) == child_pid

        # F1a: Unrelated sibling referencing fixture paths must never enter tracked descendants.
        tracked_now = runtime_daemon.snapshot_descendants()
        assert child_pid in tracked_now
        assert grandchild_pid in tracked_now
        assert unrelated_sibling.pid not in tracked_now

        disconnect_observed_child_dead: list[bool] = []

        def fake_disconnect(_project_id: int) -> subprocess.CompletedProcess[str]:
            # Native child MUST already be retired with ESRCH before disconnect runs.
            try:
                os.killpg(child_pid, 0)
            except ProcessLookupError:
                disconnect_observed_child_dead.append(True)
            else:
                disconnect_observed_child_dead.append(False)
            connection_file.unlink(missing_ok=True)
            return subprocess.CompletedProcess(args=["stackos", "disconnect"], returncode=0)

        deleted_auth: list[str] = []
        ok_transport = _recording_auth_transport(deleted_auth, status_code=204)

        _run_live_teardown(
            server_settings=settings_a,
            engine=engine_a,
            server_daemon=server_daemon,
            runtime_daemon=runtime_daemon,
            runtime_env=runtime_env,
            runtime_state=runtime_state,
            codex_home=None,
            created_projects=[],
            created_user_ids=["user-a"],
            owner_project_id=1,
            upload_plan_id=None,
            owner_server_client=None,
            foreign_server_client=None,
            home_before=home_snapshot,
            settle_timeout=5.0,
            auth_transport=ok_transport,
            disconnect_fn=fake_disconnect,
            snapshot_host_homes_fn=lambda: home_snapshot,
        )

        assert disconnect_observed_child_dead == [True]
        assert deleted_auth == ["user-a"]
        for retired_pgid in (child_pid, parent_pid):
            with pytest.raises(ProcessLookupError):
                os.killpg(retired_pgid, 0)
        with pytest.raises(ProcessLookupError):
            os.kill(grandchild_pid, 0)
        # F1a: Unrelated sibling referencing runtime.env & tmp_path stayed alive and untouched.
        assert unrelated_sibling.poll() is None
        os.kill(unrelated_sibling.pid, 0)
    finally:
        with suppress(ProcessLookupError):
            os.killpg(unrelated_sibling.pid, signal.SIGKILL)
        with suppress(subprocess.TimeoutExpired):
            unrelated_sibling.wait(timeout=5.0)
        server_daemon.stop(timeout=3.0)
        runtime_daemon.stop(timeout=3.0)
        engine_a.dispose()

    # Part B: Daemon stop() also retires an unreaped separate-session child cleanly.
    unreaped_pid_file = tmp_path / "unreaped-child.txt"
    unreaped_script = (
        "import pathlib, subprocess, sys, time\n"
        "child = subprocess.Popen(\n"
        "    [sys.executable, '-c', 'import time; time.sleep(60)'],\n"
        "    start_new_session=True,\n"
        ")\n"
        "pathlib.Path(sys.argv[1]).write_text(str(child.pid), encoding='utf-8')\n"
        "time.sleep(60)\n"
    )
    unreaped_daemon = _ManagedDaemon(
        name="sandbox-unreaped",
        env_file=runtime_env,
        log_path=tmp_path / "logs" / "sandbox-unreaped.log",
        command=[sys.executable, "-c", unreaped_script, str(unreaped_pid_file)],
        env=dict(os.environ),
    )
    unreaped_daemon.start()
    try:
        _wait_until(
            "unreaped separate-session child spawn",
            lambda: (
                unreaped_pid_file.is_file()
                and unreaped_pid_file.read_text(encoding="utf-8").strip().isdigit()
            ),
            timeout=10.0,
            interval=0.05,
            daemons=(unreaped_daemon,),
        )
        unreaped_child_pid = int(unreaped_pid_file.read_text(encoding="utf-8").strip())
        assert unreaped_daemon.process is not None
        unreaped_parent_pid = unreaped_daemon.process.pid
        assert os.getpgid(unreaped_child_pid) == unreaped_child_pid
        assert unreaped_child_pid != unreaped_parent_pid

        stopped_ok, stop_err = unreaped_daemon.stop(timeout=5.0)
        assert stopped_ok, stop_err
        with pytest.raises(ProcessLookupError):
            os.killpg(unreaped_child_pid, 0)
        with pytest.raises(ProcessLookupError):
            os.killpg(unreaped_parent_pid, 0)
    finally:
        unreaped_daemon.stop(timeout=3.0)

    # Part C: Unconfirmed native retirement and blocked ProjectCleanupService NEVER mask
    # active delivery metadata; both retain project state, run remaining cleanup, and fail loudly.
    settings_c = _dummy_supabase_settings(tmp_path / "case-c")
    settings_c.ensure_dirs()
    engine_c = make_engine(settings_c.db_path)
    SQLModel.metadata.create_all(engine_c)
    with Session(engine_c) as session:
        project = (
            ProjectRepository(session)
            .create(
                slug="mid-delivery-blocked",
                name="Mid Delivery Blocked",
                domain="example.test",
            )
            .data
        )
        TrackerRepository(session).create_task(
            project_id=project.id,
            key="active-task-1",
            title="Active Mid-Delivery Task",
        )
        task_row = session.exec(
            select(TrackerTask).where(
                TrackerTask.project_id == project.id,
                TrackerTask.key == "active-task-1",
            )
        ).one()
        task_row.metadata_json = {"delivery": {"status": "running", "handoff_id": "handoff-live"}}
        session.add(task_row)
        session.add(_dummy_user_session("user-c1", "tok-mid-1"))
        session.commit()
        project_id = project.id
        project_slug = project.slug
        assert task_row.id is not None
        task_id = task_row.id

    _write_private_file(connection_file, "{}")
    idle_server = _ManagedDaemon(
        name="idle-server", env_file=runtime_env, log_path=tmp_path / "logs" / "idle-s.log"
    )
    idle_runtime = _ManagedDaemon(
        name="idle-runtime", env_file=runtime_env, log_path=tmp_path / "logs" / "idle-r.log"
    )

    # C1: Unconfirmed native retirement skips disconnect & project deletion while running Auth/home.
    disconnect_called: list[int] = []
    auth_calls_c1: list[str] = []
    home_checked_c1 = False

    def check_home_c1() -> dict[str, Any]:
        nonlocal home_checked_c1
        home_checked_c1 = True
        return home_snapshot

    def record_disconnect(pid: int) -> subprocess.CompletedProcess[str]:
        disconnect_called.append(pid)
        return subprocess.CompletedProcess(args=["disconnect"], returncode=0)

    with monkeypatch.context() as patch:
        patch.setattr(
            idle_runtime,
            "retire_descendants",
            lambda **_: (False, "surviving_native_group pgid=999999"),
        )
        with pytest.raises(AssertionError) as exc_c1:
            _run_live_teardown(
                server_settings=settings_c,
                engine=engine_c,
                server_daemon=idle_server,
                runtime_daemon=idle_runtime,
                runtime_env=runtime_env,
                runtime_state=runtime_state,
                codex_home=None,
                created_projects=[(project_id, project_slug)],
                created_user_ids=["user-c1"],
                owner_project_id=project_id,
                upload_plan_id=None,
                owner_server_client=None,
                foreign_server_client=None,
                home_before=home_snapshot,
                settle_timeout=1.0,
                auth_transport=_recording_auth_transport(auth_calls_c1, status_code=204),
                disconnect_fn=record_disconnect,
                snapshot_host_homes_fn=check_home_c1,
            )

    err_c1 = str(exc_c1.value)
    assert "Active native child retirement unconfirmed" in err_c1
    assert "Skipped stackos disconnect" in err_c1
    assert "Retained project state" in err_c1
    assert disconnect_called == []
    assert auth_calls_c1 == ["user-c1"]
    assert home_checked_c1 is True

    # Verify DB state was NOT masked or deleted, while UserSession cleanup still succeeded.
    engine_c_verify = make_engine(settings_c.db_path)
    try:
        with Session(engine_c_verify) as session:
            retained_project = session.get(Project, project_id)
            retained_task = session.get(TrackerTask, task_id)
            assert retained_project is not None
            assert retained_task is not None
            assert (retained_task.metadata_json or {})["delivery"]["status"] == "running"
            assert (
                session.exec(select(UserSession).where(UserSession.user_id == "user-c1")).first()
                is None
            )

            # Re-add a UserSession for C2 so we prove real ProjectCleanupService blocked path.
            session.add(_dummy_user_session("user-c2", "tok-mid-2"))
            session.commit()

        # C2: Confirmed process retirement + real ProjectCleanupService blocked by active delivery.
        connection_file.unlink(missing_ok=True)
        auth_calls_c2: list[str] = []
        home_checked_c2 = False

        def check_home_c2() -> dict[str, Any]:
            nonlocal home_checked_c2
            home_checked_c2 = True
            return home_snapshot

        with pytest.raises(AssertionError) as exc_c2:
            _run_live_teardown(
                server_settings=settings_c,
                engine=engine_c_verify,
                server_daemon=idle_server,
                runtime_daemon=idle_runtime,
                runtime_env=runtime_env,
                runtime_state=runtime_state,
                codex_home=None,
                created_projects=[(project_id, project_slug)],
                created_user_ids=["user-c2"],
                owner_project_id=project_id,
                upload_plan_id=None,
                owner_server_client=None,
                foreign_server_client=None,
                home_before=home_snapshot,
                settle_timeout=1.0,
                auth_transport=_recording_auth_transport(auth_calls_c2, status_code=200),
                snapshot_host_homes_fn=check_home_c2,
            )

        err_c2 = str(exc_c2.value)
        assert "status=blocked" in err_c2
        assert "admitted_delivery" in err_c2
        assert auth_calls_c2 == ["user-c2"]
        assert home_checked_c2 is True
    finally:
        engine_c_verify.dispose()

    # Final check: Project and active delivery metadata remained untouched (never rewritten).
    engine_c_final = make_engine(settings_c.db_path)
    try:
        with Session(engine_c_final) as session:
            retained_project = session.get(Project, project_id)
            retained_task = session.get(TrackerTask, task_id)
            assert retained_project is not None
            assert retained_task is not None
            assert (retained_task.metadata_json or {})["delivery"]["status"] == "running"
            assert (
                session.exec(select(UserSession).where(UserSession.user_id == "user-c2")).first()
                is None
            )
    finally:
        engine_c_final.dispose()

    # Part D (F1b): Discovery unavailability MUST fail closed (never treated as empty set),
    # retain dependent state, and still execute independent cleanup with a surviving child.
    if sys.platform == "darwin":

        class _FailingLib:
            @staticmethod
            def proc_listchildpids(*_args: Any) -> int:
                return -1

        with monkeypatch.context() as patch:
            patch.setattr(sys.modules[__name__], "_darwin_libsystem", lambda: _FailingLib())
            with pytest.raises(_ProcessDiscoveryError, match="code=-1"):
                _list_child_pids(os.getpid())

    with monkeypatch.context() as patch:
        patch.setattr(sys, "platform", "freebsd")
        patch.setattr(Path, "is_dir", lambda _self: False)
        patch.setattr(
            subprocess,
            "run",
            lambda *_a, **_kw: (_ for _ in ()).throw(PermissionError("ps denied")),
        )
        with pytest.raises(_ProcessDiscoveryError, match="ps child discovery failed"):
            _list_child_pids(os.getpid())

    disc_pid_file = tmp_path / "disc-fail-child.txt"
    disc_daemon = _ManagedDaemon(
        name="sandbox-disc-fail",
        env_file=runtime_env,
        log_path=tmp_path / "logs" / "sandbox-disc-fail.log",
        command=[sys.executable, "-c", unreaped_script, str(disc_pid_file)],
        env=dict(os.environ),
    )
    disc_server = _ManagedDaemon(
        name="sandbox-disc-server",
        env_file=runtime_env,
        log_path=tmp_path / "logs" / "sandbox-disc-server.log",
        command=[sys.executable, "-c", "import time; time.sleep(60)"],
        env=dict(os.environ),
    )
    settings_d = _dummy_supabase_settings(tmp_path / "case-d")
    settings_d.ensure_dirs()
    engine_d = make_engine(settings_d.db_path)
    SQLModel.metadata.create_all(engine_d)
    with Session(engine_d) as session:
        proj_d = (
            ProjectRepository(session)
            .create(slug="disc-fail-retained", name="Disc Fail Retained", domain="example.test")
            .data
        )
        session.add(_dummy_user_session("user-d1", "tok-disc-1"))
        session.commit()
        proj_d_id, proj_d_slug = proj_d.id, proj_d.slug

    _write_private_file(connection_file, "{}")
    disc_child_pid: int | None = None
    disc_server.start()
    disc_daemon.start()
    try:
        # Wait for the separate-session child WITHOUT passing disc_daemon to daemons=
        # so _tracked_descendants stays empty before the simulated discovery failure.
        _wait_until(
            "separate-session child spawn for F1b",
            lambda: (
                disc_pid_file.is_file()
                and disc_pid_file.read_text(encoding="utf-8").strip().isdigit()
            ),
            timeout=10.0,
            interval=0.05,
        )
        disc_child_pid = int(disc_pid_file.read_text(encoding="utf-8").strip())
        assert os.getpgid(disc_child_pid) == disc_child_pid

        disc_disconnect_calls: list[int] = []
        disc_auth_calls: list[str] = []
        disc_home_checked = False

        def check_home_d() -> dict[str, Any]:
            nonlocal disc_home_checked
            disc_home_checked = True
            return home_snapshot

        def record_disc_disconnect(pid: int) -> subprocess.CompletedProcess[str]:
            disc_disconnect_calls.append(pid)
            return subprocess.CompletedProcess(args=["disconnect"], returncode=0)

        def fail_list_children(_parent_pid: int) -> list[int]:
            raise _ProcessDiscoveryError("simulated proc_listchildpids failure")

        with monkeypatch.context() as patch:
            patch.setattr(sys.modules[__name__], "_list_child_pids", fail_list_children)
            retire_ok, retire_err = disc_daemon.retire_descendants(timeout=1.0)
            assert retire_ok is False
            assert retire_err is not None
            assert "simulated proc_listchildpids failure" in retire_err
            os.killpg(disc_child_pid, 0)  # Child is genuinely still alive!

            with pytest.raises(AssertionError) as exc_d:
                _run_live_teardown(
                    server_settings=settings_d,
                    engine=engine_d,
                    server_daemon=disc_server,
                    runtime_daemon=disc_daemon,
                    runtime_env=runtime_env,
                    runtime_state=runtime_state,
                    codex_home=None,
                    created_projects=[(proj_d_id, proj_d_slug)],
                    created_user_ids=["user-d1"],
                    owner_project_id=proj_d_id,
                    upload_plan_id=None,
                    owner_server_client=None,
                    foreign_server_client=None,
                    home_before=home_snapshot,
                    settle_timeout=1.0,
                    auth_transport=_recording_auth_transport(disc_auth_calls, status_code=204),
                    disconnect_fn=record_disc_disconnect,
                    snapshot_host_homes_fn=check_home_d,
                )

        err_d = str(exc_d.value)
        assert "simulated proc_listchildpids failure" in err_d
        assert "Skipped stackos disconnect" in err_d
        assert "Retained project state" in err_d
        assert disc_disconnect_calls == []
        assert disc_auth_calls == ["user-d1"]
        assert disc_home_checked is True
        assert disc_server.is_running() is False

        verify_d = make_engine(settings_d.db_path)
        try:
            with Session(verify_d) as session:
                assert session.get(Project, proj_d_id) is not None
                assert (
                    session.exec(
                        select(UserSession).where(UserSession.user_id == "user-d1")
                    ).first()
                    is None
                )
        finally:
            verify_d.dispose()
    finally:
        if disc_child_pid is not None:
            with suppress(ProcessLookupError):
                os.killpg(disc_child_pid, signal.SIGKILL)
        disc_server.stop(timeout=3.0)
        disc_daemon.stop(timeout=3.0)
        engine_d.dispose()


def test_delete_supabase_user_verifies_status_and_teardown_accumulates_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Bounded sandbox proof for F2: strict Auth cleanup verification and error accumulation."""
    settings = _dummy_supabase_settings(tmp_path / "auth-unit")
    settings.ensure_dirs()

    # Accepted terminal responses: 200, 204, 404.
    for status_code in (200, 204, 404):
        _delete_supabase_user(
            settings,
            f"user-{status_code}",
            transport=httpx.MockTransport(lambda _req, code=status_code: httpx.Response(code)),
        )

    # Non-success HTTP statuses must fail loudly instead of being ignored.
    for status_code in (401, 403, 500):
        with pytest.raises(RuntimeError, match=f"HTTP {status_code}"):
            _delete_supabase_user(
                settings,
                f"user-{status_code}",
                transport=httpx.MockTransport(
                    lambda _req, code=status_code: httpx.Response(code, text="admin error")
                ),
            )

    # Transport errors must fail loudly instead of being suppressed.
    def raise_connect_error(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with pytest.raises(RuntimeError, match="Transport error deleting Supabase Auth user user-net"):
        _delete_supabase_user(
            settings,
            "user-net",
            transport=httpx.MockTransport(raise_connect_error),
        )

    # Missing Supabase admin settings must fail loudly.
    missing_settings = Settings(data_dir=tmp_path / "m-data", state_dir=tmp_path / "m-state")
    with pytest.raises(RuntimeError, match="Supabase admin settings are missing"):
        _delete_supabase_user(missing_settings, "user-missing")

    # Teardown must continue running UserSession cleanup, engine.dispose, ALL Auth deletions,
    # forbidden SQLite check, and host home integrity even after project cleanup raises.
    engine = make_engine(settings.db_path)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(_dummy_user_session("user-ok-204", "tok-acc-1"))
        session.commit()

    runtime_env = _write_private_file(tmp_path / "runtime.env", "STACKOS_PROCESS_ROLE=runtime\n")
    runtime_state = tmp_path / "runtime-state"
    runtime_state.mkdir(parents=True, exist_ok=True)
    stray_sqlite = _write_private_file(tmp_path / "stray-stackos.db", b"sqlite-stub")
    idle_server = _ManagedDaemon(
        name="acc-server", env_file=runtime_env, log_path=tmp_path / "logs" / "acc-s.log"
    )
    idle_runtime = _ManagedDaemon(
        name="acc-runtime", env_file=runtime_env, log_path=tmp_path / "logs" / "acc-r.log"
    )

    attempted_auth_deletes: list[str] = []

    def mixed_auth_handler(request: httpx.Request) -> httpx.Response:
        user_id = request.url.path.rsplit("/", 1)[-1]
        attempted_auth_deletes.append(user_id)
        if user_id == "user-fail-500":
            return httpx.Response(500, text="internal server error")
        if user_id == "user-conn-err":
            raise httpx.ConnectError("auth unreachable", request=request)
        return httpx.Response(204)

    def failing_project_delete(
        _session: Session, _settings: Settings, project_id: int, slug: str
    ) -> Any:
        raise RuntimeError(f"simulated pg cleanup crash for {project_id}/{slug}")

    home_before = {
        "codex": {"exists": True, "entries": {"config.toml": {"sha256": "aaa"}}},
        "gemini": {"exists": True, "entries": {}},
    }
    home_mutated = {
        "codex": {"exists": True, "entries": {"config.toml": {"sha256": "bbb"}}},
        "gemini": {"exists": True, "entries": {}},
    }
    primary_exc = RuntimeError("primary live assertion failed")

    with pytest.raises(AssertionError) as exc_info:
        _run_live_teardown(
            server_settings=settings,
            engine=engine,
            server_daemon=idle_server,
            runtime_daemon=idle_runtime,
            runtime_env=runtime_env,
            runtime_state=runtime_state,
            codex_home=None,
            created_projects=[(42, "node-g-crash")],
            created_user_ids=["user-fail-500", "user-ok-204", "user-conn-err"],
            owner_project_id=42,
            upload_plan_id=None,
            owner_server_client=None,
            foreign_server_client=None,
            home_before=home_before,
            forbidden_sqlite_paths=(stray_sqlite,),
            primary_error=primary_exc,
            settle_timeout=1.0,
            auth_transport=httpx.MockTransport(mixed_auth_handler),
            delete_project_fn=failing_project_delete,
            snapshot_host_homes_fn=lambda: home_mutated,
        )

    assert exc_info.value.__cause__ is primary_exc
    assert attempted_auth_deletes == ["user-fail-500", "user-ok-204", "user-conn-err"]
    message = str(exc_info.value)
    assert "simulated pg cleanup crash for 42/node-g-crash" in message
    assert "HTTP 500" in message
    assert "Transport error deleting Supabase Auth user user-conn-err" in message
    assert f"Unexpected SQLite database exists at {stray_sqlite}" in message
    assert (
        "Host home integrity violated; mutated roots=['codex']; "
        "changed_paths=['codex/config.toml (modified)']"
    ) in message

    # Confirm UserSession cleanup still executed despite project cleanup raising earlier.
    verify_engine = make_engine(settings.db_path)
    try:
        with Session(verify_engine) as session:
            assert (
                session.exec(
                    select(UserSession).where(UserSession.user_id == "user-ok-204")
                ).first()
                is None
            )
    finally:
        verify_engine.dispose()

    # F2 process-phase exception isolation: raised OSError from retire_descendants and raised
    # PermissionError from runtime.stop MUST NOT abort server.stop, engine.dispose, Auth
    # deletions, or host-home integrity checks.
    def _assert_process_exception_isolation(
        failure_kind: str,
        exc_to_raise: Exception,
        target_method: str,
    ) -> None:
        case_settings = _dummy_supabase_settings(tmp_path / f"proc-exc-{failure_kind}")
        case_settings.ensure_dirs()
        case_engine = make_engine(case_settings.db_path)
        SQLModel.metadata.create_all(case_engine)
        with Session(case_engine) as session:
            session.add(_dummy_user_session(f"user-{failure_kind}", f"tok-{failure_kind}"))
            session.commit()

        case_state = tmp_path / f"state-{failure_kind}"
        case_state.mkdir(parents=True, exist_ok=True)
        _write_private_file(case_state / "connection.json", "{}")

        case_runtime = _ManagedDaemon(
            name=f"rt-{failure_kind}",
            env_file=runtime_env,
            log_path=tmp_path / "logs" / f"rt-{failure_kind}.log",
        )
        case_server = _ManagedDaemon(
            name=f"srv-{failure_kind}",
            env_file=runtime_env,
            log_path=tmp_path / "logs" / f"srv-{failure_kind}.log",
        )

        observed_events: list[str] = []

        def _raise_exc(*_args: Any, **_kwargs: Any) -> Any:
            observed_events.append(f"raised:{target_method}")
            raise exc_to_raise

        def _record_rt_stop(*_args: Any, **_kwargs: Any) -> tuple[bool, str | None]:
            observed_events.append("runtime.stop")
            return True, None

        def _record_srv_stop(*_args: Any, **_kwargs: Any) -> tuple[bool, str | None]:
            observed_events.append("server.stop")
            return True, None

        def _record_project_delete(
            _session: Session, _settings: Settings, _pid: int, _slug: str
        ) -> Any:
            observed_events.append("project.delete")
            raise AssertionError("project.delete must not run when process retirement failed")

        def _record_disconnect(_pid: int) -> subprocess.CompletedProcess[str]:
            observed_events.append("disconnect")
            return subprocess.CompletedProcess(args=["disconnect"], returncode=0)

        def _record_home() -> dict[str, Any]:
            observed_events.append("home.check")
            return home_before

        auth_deleted: list[str] = []
        with monkeypatch.context() as patch:
            if target_method == "retire_descendants":
                patch.setattr(case_runtime, "retire_descendants", _raise_exc)
                patch.setattr(case_runtime, "stop", _record_rt_stop)
            else:
                patch.setattr(case_runtime, "stop", _raise_exc)
            patch.setattr(case_server, "stop", _record_srv_stop)

            with pytest.raises(AssertionError) as proc_exc_info:
                _run_live_teardown(
                    server_settings=case_settings,
                    engine=case_engine,
                    server_daemon=case_server,
                    runtime_daemon=case_runtime,
                    runtime_env=runtime_env,
                    runtime_state=case_state,
                    codex_home=None,
                    created_projects=[(77, f"retained-{failure_kind}")],
                    created_user_ids=[f"user-{failure_kind}"],
                    owner_project_id=77,
                    upload_plan_id=None,
                    owner_server_client=None,
                    foreign_server_client=None,
                    home_before=home_before,
                    settle_timeout=1.0,
                    auth_transport=_recording_auth_transport(auth_deleted, status_code=204),
                    delete_project_fn=_record_project_delete,
                    disconnect_fn=_record_disconnect,
                    snapshot_host_homes_fn=_record_home,
                )

        proc_err_msg = str(proc_exc_info.value)
        assert str(exc_to_raise) in proc_err_msg
        assert "Retained project state" in proc_err_msg
        assert "server.stop" in observed_events
        assert "home.check" in observed_events
        assert "project.delete" not in observed_events
        if target_method == "retire_descendants":
            assert "runtime.stop" in observed_events
            assert "disconnect" not in observed_events
        assert auth_deleted == [f"user-{failure_kind}"]

        verify_case = make_engine(case_settings.db_path)
        try:
            with Session(verify_case) as session:
                assert (
                    session.exec(
                        select(UserSession).where(UserSession.user_id == f"user-{failure_kind}")
                    ).first()
                    is None
                )
        finally:
            verify_case.dispose()

    _assert_process_exception_isolation(
        "retire_oserror",
        OSError("simulated discovery OSError"),
        "retire_descendants",
    )
    _assert_process_exception_isolation(
        "stop_eperm",
        PermissionError("simulated stop EPERM"),
        "stop",
    )


def test_automatic_delivery_schema_and_codex_telemetry_exclusions(tmp_path: Path) -> None:
    """Verify first-attempt vs repaired automatic_delivery extraction and Codex 0.174 exclusions."""
    # First-attempt success: top-level delivery/review hold Attempt 1; archived attempts is [].
    first_try = {
        "attempt": 1,
        "attempts": [],
        "delivery": {"validated_outcome": "success", "thread_id": "t-del-1"},
        "review": {"validated_outcome": "success", "thread_id": "t-rev-1"},
    }
    first_summary = _extract_automatic_delivery_summary(first_try)
    assert first_summary == {
        "attempt": 1,
        "prior_attempts": 0,
        "delivery_outcome": "success",
        "review_outcome": "success",
    }

    # First-attempt success when attempts key is absent before any repair archiving.
    first_try_no_archive_key = {
        "attempt": 1,
        "delivery": {"validated_outcome": "success"},
        "review": {"validated_outcome": "success"},
    }
    assert _extract_automatic_delivery_summary(first_try_no_archive_key) == first_summary

    # Repaired-attempt success: Attempt 1 archived in attempts[0], Attempt 2 at top level.
    repaired = {
        "attempt": 2,
        "attempts": [
            {
                "attempt": 1,
                "delivery": {"validated_outcome": "success"},
                "review": {"validated_outcome": "repair"},
            }
        ],
        "delivery": {"validated_outcome": "success", "thread_id": "t-del-1"},
        "review": {"validated_outcome": "success", "thread_id": "t-rev-1"},
    }
    assert _extract_automatic_delivery_summary(repaired) == {
        "attempt": 2,
        "prior_attempts": 1,
        "delivery_outcome": "success",
        "review_outcome": "success",
    }

    # Inconsistent attempt counter vs archived attempts fails closed.
    with pytest.raises(AssertionError, match=r"attempt \(3\) == len\(attempts\) \+ 1 \(1\)"):
        _extract_automatic_delivery_summary(
            {
                "attempt": 3,
                "attempts": [],
                "delivery": {"validated_outcome": "success"},
                "review": {"validated_outcome": "success"},
            }
        )

    # Codex 0.174 / Codex Desktop live telemetry files must not trigger false-positive home drift,
    # while any mutation to config, auth, agents, skills, plugins, or ~/.gemini MUST be detected
    # with exact changed paths.
    fake_home = tmp_path / "host-home"
    codex_dir = fake_home / ".codex"
    gemini_dir = fake_home / ".gemini"
    (codex_dir / "agents").mkdir(parents=True)
    (codex_dir / "skills" / "demo").mkdir(parents=True)
    (codex_dir / "plugins").mkdir(parents=True)
    gemini_dir.mkdir(parents=True)

    (codex_dir / "config.toml").write_text('model = "gpt-5"\n', encoding="utf-8")
    (codex_dir / "auth.json").write_text('{"token":"redacted"}\n', encoding="utf-8")
    (codex_dir / "agents" / "reviewer.toml").write_text('name = "rev"\n', encoding="utf-8")
    (codex_dir / "skills" / "demo" / "SKILL.md").write_text("# Demo\n", encoding="utf-8")
    (codex_dir / "plugins" / "manifest.json").write_text("{}\n", encoding="utf-8")
    (gemini_dir / "settings.json").write_text("{}\n", encoding="utf-8")

    before = _snapshot_host_homes(fake_home)

    # Create and mutate live Codex 0.174 telemetry SQLite/WAL/lock/state entries.
    (codex_dir / "thread_history_1.sqlite").write_bytes(b"sqlite-history-v1")
    (codex_dir / "thread_history_1.sqlite-wal").write_bytes(b"wal-bytes")
    (codex_dir / "logs_1.sqlite").write_bytes(b"logs-sqlite")
    (codex_dir / "memories_1.sqlite").write_bytes(b"memories-sqlite")
    (codex_dir / "session_index.jsonl").write_text('{"id":"s1"}\n', encoding="utf-8")
    (codex_dir / "thread-writer-locks").mkdir()
    (codex_dir / "thread-writer-locks" / "t1.lock").write_text("1234", encoding="utf-8")
    (codex_dir / ".codex-global-state.json").write_text('{"open":true}\n', encoding="utf-8")
    (codex_dir / "state_5.sqlite").write_bytes(b"state-db")
    (codex_dir / "models_cache.json").write_text("{}\n", encoding="utf-8")

    assert _snapshot_host_homes(fake_home) == before

    # Now mutate real config/skills/gemini files and verify exact changed paths are reported.
    (codex_dir / "config.toml").write_text('model = "mutated"\n', encoding="utf-8")
    (codex_dir / "skills" / "demo" / "extra.md").write_text("added\n", encoding="utf-8")
    (gemini_dir / "settings.json").unlink()

    after = _snapshot_host_homes(fake_home)
    assert after != before
    mutated_roots, changed_paths = _diff_host_home_snapshots(before, after)
    assert mutated_roots == ["codex", "gemini"]
    assert changed_paths == [
        "codex/config.toml (modified)",
        "codex/skills/demo/extra.md (added)",
        "gemini/settings.json (removed)",
    ]
