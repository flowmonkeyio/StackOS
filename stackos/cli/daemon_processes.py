"""Daemon process discovery, readiness, spawning, and termination services."""

from __future__ import annotations

import errno
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from stackos.config import Settings

from .constants import _LOOPBACK_HOSTS

ProbeCategory = Literal[
    "ok",
    "port_unreachable",
    "health_timeout",
    "http_status",
    "probe_error",
]

_WAIT_POLL_BACKOFF_SECONDS: tuple[float, ...] = (0.05, 0.10, 0.20)
_MIN_PROBE_TIMEOUT_SECONDS = 0.25
_MAX_PROBE_TIMEOUT_SECONDS = 2.0
_UNREACHABLE_ERRNOS = frozenset(
    {
        errno.ECONNREFUSED,
        errno.EADDRNOTAVAIL,
        errno.ENETUNREACH,
        errno.EHOSTUNREACH,
    }
)


@dataclass(frozen=True)
class _HealthProbeOutcome:
    ok: bool
    category: ProbeCategory
    status_code: int | None = None
    duration_ms: float = 0.0


@dataclass(frozen=True)
class _WaitReadinessOutcome:
    ok: bool
    attempts: int
    elapsed_ms: float
    last_category: ProbeCategory
    last_status_code: int | None = None
    last_probe_ms: float = 0.0
    early_exit_reason: str | None = None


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


def _probe_daemon_health(
    host: str,
    port: int,
    *,
    timeout: float = _MAX_PROBE_TIMEOUT_SECONDS,
) -> _HealthProbeOutcome:
    """Probe the unauthenticated health endpoint and classify failure mode."""
    import json
    from urllib.error import HTTPError, URLError
    from urllib.request import Request, urlopen

    t0 = time.monotonic()
    url_host = f"[{host}]" if ":" in host and not host.startswith("[") else host
    request = Request(f"http://{url_host}:{port}/api/v1/health", method="GET")
    try:
        with urlopen(request, timeout=timeout) as response:
            raw_body = b""
            reader = getattr(response, "read", None)
            if callable(reader):
                raw_body = reader(4096)
            dt = round((time.monotonic() - t0) * 1000, 2)
            if 200 <= response.status < 300:
                if raw_body:
                    try:
                        parsed = json.loads(raw_body.decode("utf-8"))
                    except (UnicodeDecodeError, ValueError):
                        parsed = None
                    if isinstance(parsed, dict) and parsed.get("db_status") == "unreachable":
                        return _HealthProbeOutcome(
                            ok=False,
                            category="http_status",
                            status_code=503,
                            duration_ms=dt,
                        )
                return _HealthProbeOutcome(
                    ok=True,
                    category="ok",
                    status_code=response.status,
                    duration_ms=dt,
                )
            return _HealthProbeOutcome(
                ok=False,
                category="http_status",
                status_code=response.status,
                duration_ms=dt,
            )
    except HTTPError as exc:
        return _HealthProbeOutcome(
            ok=False,
            category="http_status",
            status_code=exc.code,
            duration_ms=round((time.monotonic() - t0) * 1000, 2),
        )
    except TimeoutError:
        return _HealthProbeOutcome(
            ok=False,
            category="health_timeout",
            duration_ms=round((time.monotonic() - t0) * 1000, 2),
        )
    except URLError as exc:
        dt = round((time.monotonic() - t0) * 1000, 2)
        reason = exc.reason
        if isinstance(reason, TimeoutError):
            return _HealthProbeOutcome(ok=False, category="health_timeout", duration_ms=dt)
        if isinstance(reason, ConnectionRefusedError) or (
            isinstance(reason, OSError) and reason.errno in _UNREACHABLE_ERRNOS
        ):
            return _HealthProbeOutcome(ok=False, category="port_unreachable", duration_ms=dt)
        return _HealthProbeOutcome(ok=False, category="probe_error", duration_ms=dt)
    except ConnectionRefusedError:
        return _HealthProbeOutcome(
            ok=False,
            category="port_unreachable",
            duration_ms=round((time.monotonic() - t0) * 1000, 2),
        )
    except OSError as exc:
        dt = round((time.monotonic() - t0) * 1000, 2)
        if exc.errno in _UNREACHABLE_ERRNOS:
            return _HealthProbeOutcome(ok=False, category="port_unreachable", duration_ms=dt)
        return _HealthProbeOutcome(ok=False, category="probe_error", duration_ms=dt)


def _daemon_health_ok(
    host: str,
    port: int,
    *,
    timeout: float = _MAX_PROBE_TIMEOUT_SECONDS,
) -> bool:
    """Return True iff the daemon's unauthenticated health endpoint is ready."""
    return _probe_daemon_health(host, port, timeout=timeout).ok


_DEFAULT_DAEMON_HEALTH_OK = _daemon_health_ok


def _describe_readiness_failure(
    outcome: _WaitReadinessOutcome,
    *,
    host: str,
    port: int,
) -> str:
    """Render a sanitized diagnostic describing the final readiness probe state."""
    if outcome.last_category == "port_unreachable":
        return f"port {host}:{port} not yet listening"
    if outcome.last_category == "health_timeout":
        return f"port {host}:{port} listening, health probe timed out"
    if outcome.last_category == "http_status" and outcome.last_status_code is not None:
        return f"health endpoint on {host}:{port} returned HTTP {outcome.last_status_code}"
    return f"health probe failed on {host}:{port}"


def _wait_for_daemon_with_diagnostics(
    host: str,
    port: int,
    *,
    timeout: float = 20.0,
    abort_check: Callable[[], str | None] | None = None,
) -> _WaitReadinessOutcome:
    """Poll daemon health with fast backoff, adaptive probe timeouts, and early-exit checks."""
    if _wait_for_daemon is not _DEFAULT_WAIT_FOR_DAEMON:
        t0 = time.monotonic()
        ok = _wait_for_daemon(host, port, timeout=timeout)
        return _WaitReadinessOutcome(
            ok=ok,
            attempts=1,
            elapsed_ms=round((time.monotonic() - t0) * 1000, 2),
            last_category="ok" if ok else "port_unreachable",
            last_status_code=200 if ok else None,
        )

    started_at = time.monotonic()
    deadline = started_at + max(0.0, timeout)
    attempts = 0
    last = _HealthProbeOutcome(ok=False, category="port_unreachable")

    def _run_probe(probe_timeout: float) -> _HealthProbeOutcome:
        if _daemon_health_ok is not _DEFAULT_DAEMON_HEALTH_OK:
            t_probe = time.monotonic()
            ok = _daemon_health_ok(host, port, timeout=probe_timeout)
            return _HealthProbeOutcome(
                ok=ok,
                category="ok" if ok else "port_unreachable",
                status_code=200 if ok else None,
                duration_ms=round((time.monotonic() - t_probe) * 1000, 2),
            )
        return _probe_daemon_health(host, port, timeout=probe_timeout)

    while True:
        remaining = deadline - time.monotonic()
        if attempts > 0 and remaining <= 0:
            break
        probe_timeout = (
            min(_MAX_PROBE_TIMEOUT_SECONDS, max(0.05, remaining))
            if remaining > 0
            else _MIN_PROBE_TIMEOUT_SECONDS
        )
        attempts += 1
        last = _run_probe(probe_timeout)
        if last.ok:
            return _WaitReadinessOutcome(
                ok=True,
                attempts=attempts,
                elapsed_ms=round((time.monotonic() - started_at) * 1000, 2),
                last_category="ok",
                last_status_code=last.status_code,
                last_probe_ms=last.duration_ms,
            )
        if time.monotonic() >= deadline:
            break
        if abort_check is not None and (reason := abort_check()):
            final_rem = deadline - time.monotonic()
            final_timeout = (
                min(_MIN_PROBE_TIMEOUT_SECONDS, max(0.05, final_rem)) if final_rem > 0 else 0.05
            )
            final_check = _run_probe(final_timeout)
            if final_check.ok:
                return _WaitReadinessOutcome(
                    ok=True,
                    attempts=attempts + 1,
                    elapsed_ms=round((time.monotonic() - started_at) * 1000, 2),
                    last_category="ok",
                    last_status_code=final_check.status_code,
                    last_probe_ms=final_check.duration_ms,
                )
            return _WaitReadinessOutcome(
                ok=False,
                attempts=attempts,
                elapsed_ms=round((time.monotonic() - started_at) * 1000, 2),
                last_category=last.category,
                last_status_code=last.status_code,
                last_probe_ms=last.duration_ms,
                early_exit_reason=reason,
            )
        now = time.monotonic()
        if now >= deadline:
            break
        backoff = _WAIT_POLL_BACKOFF_SECONDS[min(attempts - 1, len(_WAIT_POLL_BACKOFF_SECONDS) - 1)]
        sleep_for = min(backoff, max(0.0, deadline - now))
        if sleep_for > 0:
            time.sleep(sleep_for)

    return _WaitReadinessOutcome(
        ok=False,
        attempts=attempts,
        elapsed_ms=round((time.monotonic() - started_at) * 1000, 2),
        last_category=last.category,
        last_status_code=last.status_code,
        last_probe_ms=last.duration_ms,
    )


def _wait_for_daemon(host: str, port: int, *, timeout: float = 20.0) -> bool:
    return _wait_for_daemon_with_diagnostics(host, port, timeout=timeout).ok


_DEFAULT_WAIT_FOR_DAEMON = _wait_for_daemon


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
        return True, "daemon already running"
    if not _is_loopback_host(host):
        return False, f"refusing to start non-loopback daemon host {host!r}"

    settings.ensure_dirs()
    env = os.environ.copy()
    env["STACKOS_HOST"] = host
    env["STACKOS_PORT"] = str(port)
    env["STACKOS_LOG_LEVEL"] = log_level
    args = _daemon_args(host, port, log_level)
    try:
        with log_path.open("ab", buffering=0) as log:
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

    outcome = _wait_for_daemon_with_diagnostics(
        host,
        port,
        timeout=ready_timeout,
        abort_check=lambda: (
            f"daemon exited with code {rc}" if (rc := process.poll()) is not None else None
        ),
    )
    if outcome.ok:
        return True, f"started daemon pid={process.pid}; url=http://{host}:{port}; log={log_path}"
    exit_code = process.poll()
    if exit_code is None:
        detail = _describe_readiness_failure(outcome, host=host, port=port)
        return False, f"daemon did not become ready on {host}:{port} ({detail}); log={log_path}"
    return False, f"daemon exited with code {exit_code}; log={log_path}"


def _write_pid_file(path: Path, pid: int) -> None:
    from stackos.serve_runner import write_pid_file

    write_pid_file(path, pid)


def _remove_pid_file(path: Path, pid: int) -> None:
    from stackos.serve_runner import remove_pid_file

    remove_pid_file(path, pid)


def _read_pid_file(path: Path) -> int | None:
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return None
    try:
        pid = int(raw)
    except ValueError:
        return None
    return pid if pid > 0 else None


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
) -> tuple[bool, str]:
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
