"""Daemon process discovery, readiness, spawning, and termination services."""

from __future__ import annotations

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

from stackos.config import Settings, get_settings
from stackos.logging import _open_private_log

from .constants import _LOOPBACK_HOSTS


def _tcp_can_connect(host: str, port: int, timeout: float = 0.5) -> bool:
    """Return True iff a TCP connect to (host, port) succeeds within ``timeout``."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _is_loopback_host(host: str) -> bool:
    if host in _LOOPBACK_HOSTS:
        return True
    try:
        import ipaddress

        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _wait_for_daemon(host: str, port: int, *, timeout: float = 20.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _daemon_health_ok(host, port, timeout=0.25):
            return True
        time.sleep(0.2)
    return _daemon_health_ok(host, port, timeout=0.25)


def _daemon_health_ok(host: str, port: int, *, timeout: float = 0.5) -> bool:
    """Return True iff the daemon's unauthenticated health endpoint is ready."""
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen

    try:
        settings = get_settings()
        suffix = "?readiness=local" if settings.process_role == "runtime" else ""
        request = Request(f"http://{host}:{port}/api/v1/health{suffix}", method="GET")
        with urlopen(request, timeout=timeout) as response:
            if (
                os.environ.get("STACKOS_ENV_FILE")
                or os.environ.get("STACKOS_PROCESS_ROLE") == "runtime"
            ):
                settings = get_settings()
                if settings.process_role == "runtime":
                    body = json.load(response)
                    return (
                        200 <= response.status < 300
                        and (host, port) == (settings.host, settings.port)
                        and isinstance(body, dict)
                        and all(
                            body.get(key) == getattr(settings, key)
                            for key in ("process_role", "environment_id", "server_url")
                        )
                    )
            return 200 <= response.status < 300
    except (HTTPError, OSError, URLError, TimeoutError, ValueError):
        return False


def _daemon_args(host: str, port: int, log_level: str) -> list[str]:
    return [
        sys.executable,
        "-m",
        "stackos",
        "serve",
        "--host",
        host,
        "--port",
        str(port),
        "--log-level",
        log_level,
    ]


def _spawn_detached_daemon(
    settings: Settings,
    host: str,
    port: int,
    *,
    log_level: str,
    log_path: Path,
    cwd: Path,
    ready_timeout: float = 20.0,
) -> tuple[bool, str]:
    if _tcp_can_connect(host, port, timeout=0.25):
        if settings.process_role == "runtime" and not _daemon_health_ok(host, port):
            return False, "selected runtime listener is occupied or belongs to another target"
        return True, "daemon already running"
    if not _is_loopback_host(host):
        return False, f"refusing to start non-loopback daemon host {host!r}"

    settings.ensure_dirs()
    env = os.environ.copy()
    if not env.get("STACKOS_ENV_FILE"):
        env["STACKOS_HOST"] = host
        env["STACKOS_PORT"] = str(port)
        env["STACKOS_LOG_LEVEL"] = log_level
    args = _daemon_args(host, port, log_level)
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = _open_private_log(log_path, nonblock=False)
        try:
            log = os.fdopen(fd, "ab", buffering=0)
        except BaseException:
            os.close(fd)
            raise
        with log:
            process = subprocess.Popen(
                args,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                cwd=str(cwd),
                env=env,
                start_new_session=True,
                close_fds=True,
            )
    except OSError as exc:
        return False, f"failed to spawn daemon: {exc}; log={log_path}"

    if _wait_for_daemon(host, port, timeout=ready_timeout):
        return True, f"started daemon pid={process.pid}; url=http://{host}:{port}; log={log_path}"
    exit_code = process.poll()
    if exit_code is None:
        return False, f"daemon did not become ready on {host}:{port}; log={log_path}"
    return False, f"daemon exited with code {exit_code}; log={log_path}"


def _runtime_context(settings: Settings) -> dict[str, str | int | None]:
    selected = os.environ.get("STACKOS_ENV_FILE")
    return {
        "process_role": settings.process_role,
        "environment_id": settings.environment_id,
        "server_url": settings.server_url,
        "host": settings.host,
        "port": settings.port,
        "data_dir": str(settings.data_dir.resolve()),
        "state_dir": str(settings.state_dir.resolve()),
        "env_file": str(Path(selected).resolve()) if selected is not None else None,
    }


def _write_pid_file(path: Path, pid: int, *, settings: Settings | None = None) -> None:
    if settings is not None and settings.process_role == "runtime":
        from stackos.security_files import write_private_text

        # One process-ownership record, not a work queue or restart journal.
        record = {
            "pid": pid,
            "context": _runtime_context(settings),
            "process_started_at": _pid_start_time(pid),
        }
        write_private_text(path, json.dumps(record) + "\n")
    else:
        path.write_text(f"{pid}\n", encoding="utf-8")


def _remove_pid_file(path: Path, pid: int) -> None:
    current = _read_pid_file(path)
    if current == pid:
        path.unlink(missing_ok=True)


def _read_pid_file(path: Path) -> int | None:
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    try:
        record = json.loads(raw)
    except ValueError:
        return None
    pid = record.get("pid") if isinstance(record, dict) else record
    if type(pid) is not int:
        return None
    return pid if pid > 0 else None


def _pid_start_time(pid: int) -> str | None:
    ps = shutil.which("ps")
    if not ps:
        return None
    try:
        result = subprocess.run(
            [ps, "-p", str(pid), "-o", "lstart="],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() or None if result.returncode == 0 else None


def _runtime_process_owned(settings: Settings, pid: int) -> bool:
    try:
        record = json.loads(settings.pid_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    if not isinstance(record, dict) or (
        type(record.get("pid")) is not int
        or record["pid"] != pid
        or record.get("context") != _runtime_context(settings)
        or not isinstance(record.get("process_started_at"), str)
        or not record["process_started_at"]
    ):
        return False
    return record["process_started_at"] == _pid_start_time(pid) and _command_looks_like_daemon(
        _pid_command(pid)
    )


def _pid_is_running(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return not _pid_is_zombie(pid)


def _pid_is_zombie(pid: int) -> bool:
    ps = shutil.which("ps")
    if not ps:
        return False
    try:
        result = subprocess.run(
            [ps, "-p", str(pid), "-o", "stat="],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    if result.returncode != 0:
        return False
    return result.stdout.strip().startswith("Z")


def _pid_command(pid: int) -> str | None:
    ps = shutil.which("ps")
    if not ps:
        return None
    try:
        result = subprocess.run(
            [ps, "-p", str(pid), "-o", "command="],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    command = result.stdout.strip()
    return command or None


def _command_looks_like_daemon(command: str | None) -> bool:
    if not command:
        return False
    normalized = command.replace("-", "_")
    return "stackos" in normalized and " serve" in f" {normalized} "


def _listener_pids(port: int) -> list[int]:
    lsof = shutil.which("lsof")
    if not lsof:
        return []
    try:
        result = subprocess.run(
            [lsof, f"-tiTCP:{port}", "-sTCP:LISTEN"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if result.returncode not in (0, 1):
        return []

    pids: list[int] = []
    seen: set[int] = set()
    for line in result.stdout.splitlines():
        try:
            pid = int(line.strip())
        except ValueError:
            continue
        if pid > 0 and pid not in seen:
            seen.add(pid)
            pids.append(pid)
    return pids


def _discover_daemon_processes(settings: Settings, port: int) -> tuple[list[int], list[int]]:
    """Return ``(daemon_pids, blocker_pids)`` for the configured daemon port."""
    pid_file_pid = _read_pid_file(settings.pid_path)
    listener_pids = _listener_pids(port)
    daemons: list[int] = []
    blockers: list[int] = []
    seen_daemons: set[int] = set()

    if settings.process_role == "runtime":
        for pid in dict.fromkeys([*listener_pids, *([pid_file_pid] if pid_file_pid else [])]):
            if pid == os.getpid():
                continue
            if not _pid_is_running(pid):
                if pid == pid_file_pid:
                    _remove_pid_file(settings.pid_path, pid)
            elif _runtime_process_owned(settings, pid):
                daemons.append(pid)
            else:
                blockers.append(pid)
        return daemons, blockers

    for pid in listener_pids:
        if pid == os.getpid():
            continue
        command = _pid_command(pid)
        if _command_looks_like_daemon(command) or (command is None and pid == pid_file_pid):
            daemons.append(pid)
            seen_daemons.add(pid)
        else:
            blockers.append(pid)

    if pid_file_pid and pid_file_pid != os.getpid() and pid_file_pid not in seen_daemons:
        if not _pid_is_running(pid_file_pid):
            _remove_pid_file(settings.pid_path, pid_file_pid)
        elif _command_looks_like_daemon(_pid_command(pid_file_pid)):
            daemons.append(pid_file_pid)

    return daemons, blockers


def _wait_for_pids_to_exit(pids: list[int], *, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if all(not _pid_is_running(pid) for pid in pids):
            return True
        time.sleep(0.2)
    return all(not _pid_is_running(pid) for pid in pids)


def _terminate_daemon_processes(
    pids: list[int],
    *,
    timeout: float,
    force: bool,
    settings: Settings | None = None,
) -> tuple[bool, str]:
    if (
        settings is not None
        and settings.process_role == "runtime"
        and any(not _runtime_process_owned(settings, pid) for pid in pids)
    ):
        return False, "runtime process ownership is foreign or uncertain; no process stopped"
    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            continue
        except PermissionError as exc:
            return False, f"permission denied stopping daemon pid={pid}: {exc}"

    if _wait_for_pids_to_exit(pids, timeout=timeout):
        return True, f"stopped daemon pid(s): {', '.join(str(pid) for pid in pids)}"

    if force:
        for pid in pids:
            if not _pid_is_running(pid):
                continue
            if (
                settings is not None
                and settings.process_role == "runtime"
                and not (_runtime_process_owned(settings, pid))
            ):
                return False, "runtime process identity changed; refusing force-stop"
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                continue
            except PermissionError as exc:
                return False, f"permission denied force-stopping daemon pid={pid}: {exc}"
        if _wait_for_pids_to_exit(pids, timeout=timeout):
            return True, f"force-stopped daemon pid(s): {', '.join(str(pid) for pid in pids)}"

    return False, (
        "daemon did not stop before timeout; re-run with `stackos restart --force` "
        "if the process is wedged."
    )


__all__ = [
    "_command_looks_like_daemon",
    "_daemon_args",
    "_daemon_health_ok",
    "_discover_daemon_processes",
    "_is_loopback_host",
    "_listener_pids",
    "_pid_command",
    "_pid_is_running",
    "_pid_is_zombie",
    "_read_pid_file",
    "_remove_pid_file",
    "_spawn_detached_daemon",
    "_tcp_can_connect",
    "_terminate_daemon_processes",
    "_wait_for_daemon",
    "_wait_for_pids_to_exit",
    "_write_pid_file",
]
