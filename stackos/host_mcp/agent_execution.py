"""Shared native process and structured-result boundary; adapters own CLI syntax."""

from __future__ import annotations

import ctypes
import json
import os
import signal
import struct
import subprocess
import sys
from collections.abc import Callable, Mapping
from contextlib import suppress
from pathlib import Path
from threading import Event, RLock
from time import asctime, gmtime, monotonic, sleep
from typing import Any

from stackos.host_mcp.discovery import subprocess_env_for_cli
from stackos.host_mcp.result import AgentRunResult, validate_agent_result

# Only short launch/abort/acceptance boundaries hold this lock, never native I/O.
managed_launch_lock = RLock()


def _darwin_identity(pid: int) -> tuple[int, str] | None:
    """Read group and birth time together even when Seatbelt denies /bin/ps."""
    # <sys/proc_info.h> PROC_PIDTBSDINFO (3), struct proc_bsdinfo.
    # pbi_pid, pbi_pgid, pbi_start_tvsec at offsets 12, 100 and 120.
    layout = struct.Struct("=12xI84xI16xQ8x")
    data = ctypes.create_string_buffer(layout.size)
    with suppress(OSError, AttributeError, OverflowError, ValueError):
        proc = ctypes.CDLL("/usr/lib/libproc.dylib")
        if proc.proc_pidinfo(pid, 3, ctypes.c_uint64(0), data, layout.size) == layout.size:
            observed, pgid, seconds = layout.unpack(data)
            if observed == pid and seconds > 0:
                # Match existing C-locale UTC lease stamps, including single-digit days.
                return pgid, " ".join(asctime(gmtime(seconds)).split())
    return None


def process_started(pid: int) -> str | None:
    """Return when a live process started, None once it is gone, or raise OSError.

    A platform must report the same stamp regardless of sandbox or time zone.
    """
    if sys.platform == "darwin" and (identity := _darwin_identity(pid)):
        return identity[1]
    with suppress(
        FileNotFoundError,
        PermissionError,
        ProcessLookupError,
        IndexError,
        subprocess.TimeoutExpired,
    ):
        if sys.platform == "linux":
            # Clock ticks since boot. The date `ps` derives from them can shift by a second.
            stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
            return stat.rpartition(")")[2].split()[19]
        # A fixed zone keeps a live process recognizable after travel or a clock change.
        env = {**os.environ, "TZ": "UTC", "LC_ALL": "C"}
        command = ["ps", "-p", str(pid), "-o", "lstart="]
        probe = subprocess.run(
            command, capture_output=True, text=True, timeout=5, env=env, check=False
        )
        if started := " ".join(probe.stdout.split()):
            return started
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    raise OSError(f"Cannot inspect process {pid}")


class InvocationCancelled(Exception):
    """The recorded invocation was fenced before native launch."""


class ManagedProcessControl:
    """Private handle for one scoped launch; never reconstruct ownership from a PID."""

    publication_root: Path | None = None

    def __init__(
        self,
        launch_allowed: Callable[[], bool] | None = None,
        on_spawn: Callable[[], None] | None = None,
    ):
        self.cancelled = Event()
        self._closed = Event()
        self.account_switch = False
        self._process: subprocess.Popen[str] | None = None
        self._launch_allowed = launch_allowed
        self._on_spawn = on_spawn
        self.identity: dict[str, Any] | None = None
        self._stop_lock = RLock()
        self.stop_error: str | None = None

    @property
    def pid(self) -> int | None:
        """The launched process. On POSIX it leads a process group of the same number."""
        return self._process.pid if self._process else None

    def launch_env(self, env: Mapping[str, str]) -> dict[str, str]:
        """Apply the same publication restrictions to capability probes and actual children."""
        from stackos.host_mcp.discovery import unattended_env

        return unattended_env(env, self.publication_root) if self.publication_root else dict(env)

    def spawn(self, command: list[str], **kwargs: Any) -> subprocess.Popen[str]:
        # Scoped workflow tools keep their native route. Only the controller may publish.
        if self.publication_root is not None:
            kwargs["env"] = self.launch_env(kwargs.get("env") or os.environ)
        spawned = False
        try:
            with managed_launch_lock:
                if (
                    self.cancelled.is_set()
                    or self._closed.is_set()
                    or (self._launch_allowed is not None and not self._launch_allowed())
                ):
                    self.cancelled.set()
                    raise InvocationCancelled("Invocation cancelled before launch")
                if self._process is not None:
                    raise RuntimeError("Managed invocation already launched")
                self._process = subprocess.Popen(
                    command, start_new_session=os.name == "posix", **kwargs
                )
                spawned = True
                self.identity = self._identity(self._process.pid)
                if self._on_spawn is not None:
                    self._on_spawn()
                return self._process
        except BaseException:
            # Stop takes its retirement lock before the launch lock. Release
            # launch ownership before cleanup to preserve that lock ordering.
            if spawned:
                self.stop()
            raise

    @staticmethod
    def _identity(pid: int) -> dict[str, Any] | None:
        """No argv/env in receipts. Recovery observes identity; it never signals a PID."""
        if os.name != "posix":
            return None
        try:
            if sys.platform == "darwin" and (identity := _darwin_identity(pid)):
                pgid, started = identity
            else:
                result = subprocess.run(
                    ["ps", "-p", str(pid), "-o", "pgid=,lstart="],
                    capture_output=True,
                    text=True,
                    timeout=2,
                    check=False,
                    env={**os.environ, "TZ": "UTC", "LC_ALL": "C"}
                    if sys.platform == "darwin"
                    else None,
                )
                group, started = result.stdout.strip().split(maxsplit=1)
                if result.returncode:
                    return None
                pgid = int(group)
                if sys.platform == "darwin":
                    started = " ".join(started.split())
            if pgid != pid:
                return None
            return {"schema_version": 1, "pid": pid, "pgid": pid, "started": started}
        except (OSError, ValueError, subprocess.TimeoutExpired):
            return None

    @classmethod
    def observe_identity(cls, identity: Any) -> str:
        """Fail closed on PID reuse, missing identity, or a surviving descendant."""
        if (
            os.name != "posix"
            or not isinstance(identity, dict)
            or identity.get("schema_version") != 1
            or type(identity.get("pid")) is not int
            or identity["pid"] <= 0
            or identity.get("pgid") != identity["pid"]
            or not identity.get("started")
        ):
            return "unknown_native_owner"
        try:
            os.kill(identity["pid"], 0)
        except ProcessLookupError:
            try:
                os.killpg(identity["pgid"], 0)
            except ProcessLookupError:
                return "stopped"
            except OSError:
                return "unknown_native_owner"
            return "surviving_native_group"
        except OSError:
            return "unknown_native_owner"
        observed = cls._identity(identity["pid"])
        if observed is None:
            return "unknown_native_owner"
        return "surviving_native_owner" if observed == identity else "changed_native_owner"

    @staticmethod
    def _group_exit_observation(process: subprocess.Popen[str]) -> tuple[bool, str | None]:
        process.poll()
        try:
            os.killpg(process.pid, 0)
        except ProcessLookupError:
            return process.returncode is not None, None
        except PermissionError as error:
            return False, f"{type(error).__name__} (errno {error.errno})"
        return False, None

    def retirement_status(self) -> str:
        """Observe only our exact handle/group; a returned result is not exit proof."""
        with self._stop_lock:
            with managed_launch_lock:
                process = self._process
            if process is None:
                return "prevented"
            if os.name != "posix":
                return "unconfirmed"
            try:
                exited, _ = self._group_exit_observation(process)
            except OSError:
                return "unconfirmed"
            return "stopped" if exited else "unconfirmed"

    def stop(self, timeout: float = 1.5, *, cancel: bool = True) -> str:
        """TERM then KILL only our launch group, with bounded confirmation."""
        # A completed root may leave descendants to retire. Cleanup still fences
        # launch, but must not manufacture cancellation of its completed result.
        self._closed.set()
        if cancel:
            self.cancelled.set()
        with self._stop_lock:
            self.stop_error = None
            with managed_launch_lock:
                process = self._process
                # Trust our handle, not an adapter's returned exit code. A live
                # or failed root cannot become successful through cleanup.
                if not cancel and process is not None and process.poll() != 0:
                    self.cancelled.set()
            if process is None:
                return "prevented"
            if os.name != "posix":
                self.stop_error = "Owned process-group termination is unsupported on this platform"
                return "unconfirmed"

            last_probe_error: str | None = None

            def exited() -> bool:
                nonlocal last_probe_error
                confirmed, probe_error = self._group_exit_observation(process)
                if probe_error:
                    # Keep the deadline through transient permission failures;
                    # only ESRCH plus root exit confirms group retirement.
                    last_probe_error = probe_error
                return confirmed

            try:
                for sig in (signal.SIGTERM, signal.SIGKILL):
                    if exited():
                        return "stopped"
                    with suppress(ProcessLookupError):
                        os.killpg(process.pid, sig)
                    deadline = monotonic() + timeout
                    while monotonic() < deadline:
                        if exited():
                            return "stopped"
                        sleep(0.02)
                if exited():
                    return "stopped"
                self.stop_error = "Owned process-group exit was not observed before the deadline"
                if last_probe_error:
                    self.stop_error += f"; last group probe: {last_probe_error}"
                return "unconfirmed"
            except OSError as error:
                self.stop_error = (
                    f"Owned process-group {process.pid}: "
                    f"{type(error).__name__} (errno {error.errno})"
                )
                return "unconfirmed"


def json_object(text: str) -> dict[str, Any]:
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def structured_prompt(prompt: str, schema: dict[str, Any]) -> str:
    return (
        prompt
        + "\nReturn only a JSON object matching this schema: "
        + json.dumps(schema)
        + "\nIf native permissions deny required work, report that failure in the result and stop."
    )


def execute_json_agent(
    command: list[str],
    project_dir: Path,
    prompt: str,
    schema: dict[str, Any],
    host: str,
    decode: Callable[[str], AgentRunResult],
    env: Mapping[str, str] | None = None,
    pass_fds: tuple[int, ...] = (),
    /,
    *,
    process_control: ManagedProcessControl | None = None,
    timeout: float | None = None,
    stderr_error: Callable[[str], str | None] | None = None,
    on_output_line: Callable[[str], None] | None = None,
    usage_requires_complete_output: bool = False,
) -> AgentRunResult:
    native_env = subprocess_env_for_cli(command[0]) if env is None else env
    # A native print timeout need not bound authentication or child startup.
    # Reuse the same owned group boundary for callers without a managed scope.
    if timeout is not None and process_control is None:
        process_control = ManagedProcessControl()
    process_error = None
    try:
        if on_output_line is not None:
            from stackos.host_mcp.progress import NativeStreamError, run_stream_process

            try:
                process = run_stream_process(
                    command,
                    input=prompt,
                    cwd=project_dir,
                    env=native_env,
                    on_output_line=on_output_line,
                    process_control=process_control,
                    pass_fds=pass_fds,
                    timeout=timeout,
                )
            except NativeStreamError as exc:
                process = exc.process
                process_error = str(exc)
        elif process_control is not None:
            child = process_control.spawn(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=project_dir,
                env=native_env,
                text=True,
                pass_fds=pass_fds,
            )
            try:
                if timeout is None:
                    stdout, stderr = child.communicate(prompt)
                else:
                    try:
                        stdout, stderr = child.communicate(prompt, timeout=timeout)
                    except subprocess.TimeoutExpired as exc:
                        retirement = process_control.stop()
                        process_error = (
                            f"{host} exceeded its external deadline; retirement {retirement}."
                        )
                        try:
                            stdout, stderr = child.communicate(timeout=2)
                        except subprocess.TimeoutExpired as drain_exc:
                            # An unconfirmed descendant may still hold a pipe.
                            # Keep only observed bytes and return bounded failure.
                            raw_stdout = drain_exc.output or exc.output or ""
                            raw_stderr = drain_exc.stderr or exc.stderr or ""
                            stdout = (
                                raw_stdout.decode("utf-8", errors="replace")
                                if isinstance(raw_stdout, bytes)
                                else raw_stdout
                            )
                            stderr = (
                                raw_stderr.decode("utf-8", errors="replace")
                                if isinstance(raw_stderr, bytes)
                                else raw_stderr
                            )
                            for pipe in (child.stdin, child.stdout, child.stderr):
                                if pipe is not None:
                                    pipe.close()
            except BaseException:
                process_control.stop()
                raise
            process = subprocess.CompletedProcess(command, child.returncode, stdout, stderr)
        else:
            process = subprocess.run(
                command,
                input=prompt,
                capture_output=True,
                check=False,
                cwd=project_dir,
                env=native_env,
                text=True,
                pass_fds=pass_fds,
            )
    except InvocationCancelled as exc:
        return AgentRunResult(None, error=str(exc))
    except OSError as exc:
        return AgentRunResult(None, error=f"Could not launch {host}: {exc}")
    try:
        native = decode(process.stdout)
    except (ValueError, KeyError, TypeError) as exc:
        detail = process.stderr.strip() or process.stdout.strip() or str(exc)
        return AgentRunResult(
            process.returncode,
            error=f"Invalid {host} result: {detail}",
        )
    # A host may use this hook to revoke unsupported counters even when another
    # error already explains the result. Diagnostics must always be consumed.
    diagnostic_error = stderr_error(process.stderr) if stderr_error is not None else None
    result = AgentRunResult(
        process.returncode,
        thread_id=native.thread_id,
        result=native.result,
        # Some native formats signal incomplete counters only on stderr. A
        # failed output read cannot establish completeness for those formats.
        usage=None if usage_requires_complete_output and process_error else native.usage,
        model_observation=native.model_observation,
        diagnostics=native.diagnostics,
        quota_reset_at=(
            native.quota_reset_at
            if process.returncode == 1 and not process_error and not diagnostic_error
            else None
        ),
        error=process_error
        or native.error
        or diagnostic_error
        or (
            process.stderr.strip() or process.stdout.strip() or f"{host} exited unsuccessfully."
            if process.returncode
            else None
        ),
    )
    return validate_agent_result(result, schema, host)
