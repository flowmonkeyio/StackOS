"""PID + Heartbeat Slice Lease Manager, Child-Group Registry, and Post-Sleep Reaper (Phase 2).

Prevents Mac sleep / connection drops from permanently orphaning the single-active-slice
lock while never reaping a live or unknown-status PID, failing closed on corrupt storage,
persisting machine identity across DHCP hostname drift, and requiring confirmed retirement
of spawned child process groups before releasing slice ownership.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import fcntl
import hashlib
import json
import os
import socket
import stat
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Literal
from uuid import uuid4

from stackos.host_mcp.agent_execution import InvocationCancelled, ManagedProcessControl

DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 15.0
DEFAULT_STALE_THRESHOLD_MS = 120_000
DEFAULT_WAKE_GRACE_SECONDS = 0.25
DEFAULT_MAX_HISTORY_ENTRIES = 200

PidLiveness = Literal["alive", "dead", "unknown"]


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat()


def _parse_iso_ms(value: str) -> int:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Expected non-empty ISO-8601 timestamp")
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp() * 1000)


def _darwin_sysctl_str(name: bytes) -> str | None:
    try:
        lib_path = ctypes.util.find_library("c")
        if not lib_path:
            return None
        libc = ctypes.CDLL(lib_path, use_errno=True)
        buf = ctypes.create_string_buffer(128)
        size = ctypes.c_size_t(len(buf))
        rc = libc.sysctlbyname(name, buf, ctypes.byref(size), None, 0)
        if rc != 0:
            return None
        val = buf.value.decode("utf-8", errors="replace").strip()
        return val or None
    except Exception:
        return None


def detect_host_id() -> str | None:
    """Return a DHCP/Bonjour-stable machine identifier without spawning privileged tools."""
    if os.uname().sysname == "Darwin":
        boot_uuid = _darwin_sysctl_str(b"kern.bootuuid")
        if boot_uuid:
            return f"darwin-bootuuid:{boot_uuid}"
        session_uuid = _darwin_sysctl_str(b"kern.bootsessionuuid")
        if session_uuid:
            return f"darwin-bootsession:{session_uuid}"
    for candidate in ("/etc/machine-id", "/var/lib/dbus/machine-id"):
        p = Path(candidate)
        try:
            if p.is_file():
                raw = p.read_text(encoding="utf-8").strip()
                if raw:
                    return f"machine-id:{raw}"
        except OSError:
            continue
    return None


def detect_boot_session_id() -> str | None:
    """Return current OS boot-session UUID when available."""
    if os.uname().sysname == "Darwin":
        return _darwin_sysctl_str(b"kern.bootsessionuuid")
    boot_id_path = Path("/proc/sys/kernel/random/boot_id")
    try:
        if boot_id_path.is_file():
            val = boot_id_path.read_text(encoding="utf-8").strip()
            return val or None
    except OSError:
        pass
    return None


def inspect_pid_start_signature(pid: int) -> str | None:
    """Return locale/TZ-stable OS process start timestamp (`ps -p <pid> -o lstart=`)."""
    if pid <= 0 or os.name != "posix":
        return None
    try:
        proc = subprocess.run(
            ["ps", "-p", str(pid), "-o", "lstart="],
            env={**os.environ, "LC_ALL": "C", "TZ": "UTC"},
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
        out = proc.stdout.strip()
        return out if proc.returncode == 0 and out else None
    except (OSError, subprocess.SubprocessError):
        return None


def probe_pid_liveness(pid: int, *, expected_start_signature: str | None = None) -> PidLiveness:
    """Tri-state process liveness probe (`alive`, `dead`, or conservative `unknown`)."""
    if type(pid) is not int or pid <= 0:
        return "dead"
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return "dead"
    except PermissionError:
        # Process exists under another UID or sandbox domain on this host.
        return "alive"
    except OSError:
        return "unknown"
    if expected_start_signature is not None and os.name == "posix":
        current_sig = inspect_pid_start_signature(pid)
        if current_sig is None:
            # Cannot confirm PID start signature (e.g. ps blocked by sandbox); never assume dead.
            return "unknown"
        if current_sig != expected_start_signature:
            return "dead"
    return "alive"


def is_pid_alive(pid: int, *, expected_start_signature: str | None = None) -> bool:
    """Boolean liveness wrapper treating `unknown` probe outcomes conservatively as alive."""
    return probe_pid_liveness(pid, expected_start_signature=expected_start_signature) != "dead"


def observe_child_group_record(record: dict[str, Any]) -> str:
    """Observe retirement of a persisted child process-group entry fail-closed."""
    if bool(record.get("retired")):
        return "stopped"
    if os.name != "posix":
        return "unknown_native_owner"
    pid = record.get("pid")
    pgid = record.get("pgid")
    if type(pid) is not int or pid <= 0 or type(pgid) is not int or pgid != pid:
        return "unknown_native_owner"
    started = record.get("started")
    if isinstance(started, str) and started.strip():
        return ManagedProcessControl.observe_identity(
            {
                "schema_version": 1,
                "pid": pid,
                "pgid": pgid,
                "started": started,
            }
        )
    # Degraded spawn receipt without `ps` lstart (e.g. Seatbelt): only doubly-confirmed ESRCH
    # on both leader PID and PGID proves the group is currently absent; anything else fails closed.
    try:
        os.kill(pid, 0)
        return "unknown_native_owner"
    except ProcessLookupError:
        pass
    except OSError:
        return "unknown_native_owner"
    try:
        os.killpg(pgid, 0)
        return "surviving_native_group"
    except ProcessLookupError:
        return "stopped"
    except OSError:
        return "unknown_native_owner"


def inspect_worktree_git_receipt(worktree_path: str | Path) -> dict[str, Any]:
    """Capture `git status --porcelain` and `HEAD` SHA without mutating the worktree."""
    wt = Path(worktree_path)
    if not wt.is_dir():
        return {
            "worktreeExists": False,
            "headSha": None,
            "gitStatusPorcelain": None,
        }
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    head_sha: str | None = None
    porcelain: str | None = None
    try:
        head_proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=wt,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if head_proc.returncode == 0:
            head_sha = head_proc.stdout.strip() or None
        status_proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=wt,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if status_proc.returncode == 0:
            porcelain = status_proc.stdout.rstrip("\n")
    except (OSError, subprocess.SubprocessError):
        pass
    return {
        "worktreeExists": True,
        "headSha": head_sha,
        "gitStatusPorcelain": porcelain,
    }


@dataclass
class SliceLease:
    pid: int
    host: str
    startedAt: str
    heartbeatAt: str
    worktreePath: str
    leaseId: str = field(default_factory=lambda: uuid4().hex)
    hostId: str | None = None
    bootSessionId: str | None = None
    issueId: str = ""
    projectId: int | None = None
    repoPath: str | None = None
    taskKey: str | None = None
    phase: str = "delivery"
    attempt: int = 1
    status: str = "active"
    processStartSignature: str | None = None
    childGroups: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> SliceLease:
        if not isinstance(raw, dict):
            raise ValueError("active_lease must be a JSON object")
        raw_pid = raw.get("pid")
        if type(raw_pid) is not int or raw_pid <= 0:
            raise ValueError(f"Invalid lease pid: {raw_pid!r}")
        raw_host = raw.get("host")
        if not isinstance(raw_host, str) or not raw_host.strip():
            raise ValueError("Invalid lease host")
        raw_started = raw.get("startedAt")
        raw_hb = raw.get("heartbeatAt")
        if not isinstance(raw_started, str) or not isinstance(raw_hb, str):
            raise ValueError("Lease timestamps must be ISO strings")
        _parse_iso_ms(raw_started)
        _parse_iso_ms(raw_hb)
        raw_wt = raw.get("worktreePath")
        if not isinstance(raw_wt, str) or not raw_wt.strip():
            raise ValueError("Lease worktreePath must be a non-empty string")
        raw_lease_id = raw.get("leaseId")
        if raw_lease_id is not None and (
            not isinstance(raw_lease_id, str) or not raw_lease_id.strip()
        ):
            raise ValueError("Invalid leaseId")
        raw_project_id = raw.get("projectId")
        if raw_project_id is not None and (type(raw_project_id) is not int or raw_project_id <= 0):
            raise ValueError(f"Invalid lease projectId: {raw_project_id!r}")
        raw_attempt = raw.get("attempt", 1)
        if type(raw_attempt) is not int or raw_attempt < 1:
            raise ValueError(f"Invalid lease attempt: {raw_attempt!r}")
        raw_children = raw.get("childGroups")
        child_groups: list[dict[str, Any]] = []
        if raw_children is not None:
            if not isinstance(raw_children, list) or not all(
                isinstance(item, dict) for item in raw_children
            ):
                raise ValueError("Lease childGroups must be a list of objects")
            child_groups = [dict(item) for item in raw_children]

        return cls(
            pid=raw_pid,
            host=raw_host.strip(),
            startedAt=raw_started,
            heartbeatAt=raw_hb,
            worktreePath=raw_wt,
            leaseId=raw_lease_id.strip() if isinstance(raw_lease_id, str) else uuid4().hex,
            hostId=str(raw["hostId"]) if isinstance(raw.get("hostId"), str) else None,
            bootSessionId=(
                str(raw["bootSessionId"]) if isinstance(raw.get("bootSessionId"), str) else None
            ),
            issueId=str(raw.get("issueId") or ""),
            projectId=raw_project_id,
            repoPath=str(raw["repoPath"]) if raw.get("repoPath") is not None else None,
            taskKey=str(raw["taskKey"]) if raw.get("taskKey") is not None else None,
            phase=str(raw.get("phase") or "delivery"),
            attempt=raw_attempt,
            status=str(raw.get("status") or "active"),
            processStartSignature=(
                str(raw["processStartSignature"])
                if raw.get("processStartSignature") is not None
                else None
            ),
            childGroups=child_groups,
        )


@dataclass(frozen=True)
class ReapOutcome:
    reaped: bool
    reason: str | None
    interrupted_receipt: dict[str, Any] | None = None
    active_lease: SliceLease | None = None


class SliceLeaseConflictError(RuntimeError):
    """Raised when another live slice holds the single-active-slice lock."""


class SliceLeaseCorruptError(SliceLeaseConflictError):
    """Raised when `slice_leases.json` is unreadable or structurally corrupt (fail-closed)."""


class SliceLeaseManager:
    """Durable single-active-slice lock with 15s heartbeats, child-group tracking, and reaper."""

    def __init__(
        self,
        state_dir: Path,
        *,
        stale_threshold_ms: int = DEFAULT_STALE_THRESHOLD_MS,
        wake_grace_seconds: float = DEFAULT_WAKE_GRACE_SECONDS,
        max_history_entries: int = DEFAULT_MAX_HISTORY_ENTRIES,
        hostname: str | None = None,
        host_id: str | None = None,
        boot_session_id: str | None = None,
        now_fn: Callable[[], datetime] = _utc_now,
        pid_alive_fn: Callable[[int, str | None], bool] | None = None,
        pid_probe_fn: Callable[[int, str | None], PidLiveness] | None = None,
        child_observer_fn: Callable[[dict[str, Any]], str] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.store_path = self.state_dir / "slice_leases.json"
        self.lock_path = self.state_dir / "slice_leases.lock"
        self.stale_threshold_ms = stale_threshold_ms
        self.wake_grace_seconds = wake_grace_seconds
        self.max_history_entries = max(1, max_history_entries)
        self.hostname = hostname or socket.gethostname()
        self.host_id = (
            host_id if host_id is not None else (detect_host_id() if hostname is None else None)
        )
        self.boot_session_id = (
            boot_session_id
            if boot_session_id is not None
            else (detect_boot_session_id() if hostname is None else None)
        )
        self._now_fn = now_fn
        if pid_probe_fn is not None:
            self._pid_probe_fn = pid_probe_fn
        elif pid_alive_fn is not None:
            self._pid_probe_fn = lambda pid, sig: "alive" if pid_alive_fn(pid, sig) else "dead"
        else:
            self._pid_probe_fn = lambda pid, sig: probe_pid_liveness(
                pid, expected_start_signature=sig
            )
        self._child_observer_fn = child_observer_fn or observe_child_group_record
        self._sleep_fn = sleep_fn

    def is_same_host(self, lease: SliceLease) -> bool:
        """Compare stable machine `hostId` first across DHCP/Bonjour hostname drift."""
        if lease.hostId and self.host_id:
            return lease.hostId == self.host_id
        return lease.host == self.hostname

    @contextmanager
    def _file_lock(self) -> Iterator[None]:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _preserve_corrupt_snapshot(self, raw_bytes: bytes | None, detail: str) -> None:
        if raw_bytes is not None:
            digest = hashlib.sha256(raw_bytes).hexdigest()[:16]
            backup = self.state_dir / f"slice_leases.corrupt.{digest}.json"
            if not backup.exists():
                try:
                    with NamedTemporaryFile(
                        "wb",
                        dir=self.state_dir,
                        prefix="slice_leases.corrupt.",
                        suffix=".tmp",
                        delete=False,
                    ) as tmp:
                        tmp.write(raw_bytes)
                        tmp.flush()
                        os.fsync(tmp.fileno())
                        tmp_path = Path(tmp.name)
                    os.chmod(tmp_path, 0o600)
                    tmp_path.replace(backup)
                except OSError:
                    pass
        raise SliceLeaseCorruptError(
            f"Slice lease store {self.store_path} is unreadable or corrupt ({detail}). "
            "Refusing to assume lock is vacant."
        )

    def _read_unlocked(self) -> dict[str, Any]:
        try:
            st = os.lstat(self.store_path)
        except FileNotFoundError:
            return {"schema_version": 1, "active_lease": None, "history": []}
        except OSError as exc:
            self._preserve_corrupt_snapshot(None, f"lstat failed: {exc}")
            raise AssertionError("unreachable") from exc

        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            self._preserve_corrupt_snapshot(None, "store path is a symlink or non-regular file")

        raw_bytes: bytes | None = None
        try:
            raw_bytes = self.store_path.read_bytes()
            payload = json.loads(raw_bytes.decode("utf-8"))
        except (OSError, UnicodeDecodeError, ValueError) as exc:
            self._preserve_corrupt_snapshot(raw_bytes, str(exc))
            raise AssertionError("unreachable") from exc

        if not isinstance(payload, dict):
            self._preserve_corrupt_snapshot(raw_bytes, "top-level JSON must be an object")

        version = payload.get("schema_version", 1)
        if type(version) is not int or version != 1:
            self._preserve_corrupt_snapshot(raw_bytes, f"unsupported schema_version={version!r}")

        history = payload.get("history", [])
        if not isinstance(history, list) or not all(isinstance(item, dict) for item in history):
            self._preserve_corrupt_snapshot(raw_bytes, "history must be a list of objects")

        raw_active = payload.get("active_lease")
        if raw_active is not None:
            try:
                SliceLease.from_dict(raw_active)
            except (TypeError, ValueError, KeyError) as exc:
                self._preserve_corrupt_snapshot(raw_bytes, f"invalid active_lease: {exc}")

        return {
            "schema_version": 1,
            "active_lease": raw_active,
            "history": list(history),
        }

    def _append_bounded_history(self, data: dict[str, Any], receipt: dict[str, Any]) -> None:
        history = list(data.get("history") or [])
        history.append(receipt)
        if len(history) > self.max_history_entries:
            history = history[-self.max_history_entries :]
        data["history"] = history

    def _write_unlocked(self, payload: dict[str, Any]) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            "w",
            dir=self.state_dir,
            prefix="slice_leases.",
            suffix=".tmp",
            encoding="utf-8",
            delete=False,
        ) as tmp:
            json.dump(payload, tmp, indent=2, sort_keys=True)
            tmp.flush()
            os.fsync(tmp.fileno())
            tmp_path = Path(tmp.name)
        os.chmod(tmp_path, 0o600)
        tmp_path.replace(self.store_path)

    def inspect(self) -> dict[str, Any]:
        try:
            os.lstat(self.store_path)
        except FileNotFoundError:
            return {"schema_version": 1, "active_lease": None, "history": []}
        with self._file_lock():
            return self._read_unlocked()

    def _persist_worktree_run_receipt(self, lease: SliceLease, receipt: dict[str, Any]) -> None:
        if not lease.repoPath or not lease.issueId:
            return
        run_dir = Path(lease.repoPath) / ".stackos" / "runs" / lease.issueId
        try:
            run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            history_file = run_dir / "lease-receipts.json"
            existing: list[dict[str, Any]] = []
            if history_file.is_file():
                parsed = json.loads(history_file.read_text(encoding="utf-8"))
                if isinstance(parsed, list):
                    existing = parsed
            existing.append(receipt)
            if len(existing) > self.max_history_entries:
                existing = existing[-self.max_history_entries :]
            with NamedTemporaryFile(
                "w",
                dir=run_dir,
                prefix="lease-receipts.",
                suffix=".tmp",
                encoding="utf-8",
                delete=False,
            ) as tmp:
                json.dump(existing, tmp, indent=2, sort_keys=True)
                tmp_path = Path(tmp.name)
            tmp_path.replace(history_file)
        except (OSError, ValueError):
            pass

    def _unretired_child_groups_status(self, lease: SliceLease) -> str | None:
        """Return first non-retired child-group observation (`surviving_*` or `unknown_*`)."""
        for entry in lease.childGroups:
            if bool(entry.get("retired")):
                continue
            obs = self._child_observer_fn(entry)
            if obs not in {"stopped", "changed_native_owner"}:
                return obs
        return None

    def reap_if_stale(self) -> ReapOutcome:
        """Deterministic lease reaper checking tri-state liveness, child groups, and staleness."""
        try:
            os.lstat(self.store_path)
        except FileNotFoundError:
            return ReapOutcome(reaped=False, reason=None, active_lease=None)

        with self._file_lock():
            data = self._read_unlocked()
            raw_active = data.get("active_lease")
            if raw_active is None:
                return ReapOutcome(reaped=False, reason=None, active_lease=None)
            lease = SliceLease.from_dict(raw_active)
            now_ms = int(self._now_fn().timestamp() * 1000)
            hb_ms = _parse_iso_ms(lease.heartbeatAt)
            age_ms = max(0, now_ms - hb_ms)
            is_stale = age_ms > self.stale_threshold_ms
            same_host = self.is_same_host(lease)
            liveness: PidLiveness = (
                self._pid_probe_fn(lease.pid, lease.processStartSignature) if same_host else "dead"
            )

            if same_host and liveness == "alive":
                return ReapOutcome(
                    reaped=False,
                    reason="live_pid_wake_grace" if is_stale else "live_pid",
                    active_lease=lease,
                )
            if same_host and liveness == "unknown":
                return ReapOutcome(
                    reaped=False,
                    reason="unknown_pid_probe",
                    active_lease=lease,
                )
            if same_host:
                child_obs = self._unretired_child_groups_status(lease)
                if child_obs is not None:
                    return ReapOutcome(
                        reaped=False,
                        reason=f"unretired_child_group:{child_obs}",
                        active_lease=lease,
                    )

            initial_lease_id = lease.leaseId
            initial_hb = lease.heartbeatAt

        if self.wake_grace_seconds > 0 and (not same_host or is_stale):
            self._sleep_fn(self.wake_grace_seconds)

        with self._file_lock():
            data = self._read_unlocked()
            raw_active = data.get("active_lease")
            if raw_active is None:
                return ReapOutcome(reaped=False, reason=None, active_lease=None)
            lease = SliceLease.from_dict(raw_active)
            if lease.leaseId != initial_lease_id:
                return ReapOutcome(reaped=False, reason="lease_replaced", active_lease=lease)
            same_host = self.is_same_host(lease)
            liveness = (
                self._pid_probe_fn(lease.pid, lease.processStartSignature) if same_host else "dead"
            )
            if same_host and liveness == "alive":
                return ReapOutcome(reaped=False, reason="live_pid", active_lease=lease)
            if same_host and liveness == "unknown":
                return ReapOutcome(reaped=False, reason="unknown_pid_probe", active_lease=lease)
            if same_host:
                child_obs = self._unretired_child_groups_status(lease)
                if child_obs is not None:
                    return ReapOutcome(
                        reaped=False,
                        reason=f"unretired_child_group:{child_obs}",
                        active_lease=lease,
                    )

            if not same_host:
                now_ms = int(self._now_fn().timestamp() * 1000)
                age_ms = max(0, now_ms - _parse_iso_ms(lease.heartbeatAt))
                if lease.heartbeatAt != initial_hb or age_ms <= self.stale_threshold_ms:
                    return ReapOutcome(
                        reaped=False, reason="remote_heartbeat_fresh", active_lease=lease
                    )
                reap_reason = f"remote_host_heartbeat_stale_{age_ms}ms"
            else:
                now_ms = int(self._now_fn().timestamp() * 1000)
                age_ms = max(0, now_ms - _parse_iso_ms(lease.heartbeatAt))
                reap_reason = (
                    f"dead_pid_and_stale_heartbeat_{age_ms}ms"
                    if age_ms > self.stale_threshold_ms
                    else "dead_pid"
                )

            git_state = inspect_worktree_git_receipt(lease.worktreePath)
            interrupted_at = _iso_utc(self._now_fn())
            receipt: dict[str, Any] = {
                **lease.to_dict(),
                "status": "interrupted",
                "interruptedAt": interrupted_at,
                "reapReason": reap_reason,
                "worktreePreserved": True,
                "worktreeExists": git_state["worktreeExists"],
                "worktreeHeadSha": git_state["headSha"],
                "worktreeGitStatus": git_state["gitStatusPorcelain"],
            }
            self._append_bounded_history(data, receipt)
            data["active_lease"] = None
            self._write_unlocked(data)
            self._persist_worktree_run_receipt(lease, receipt)
            return ReapOutcome(
                reaped=True,
                reason=reap_reason,
                interrupted_receipt=receipt,
                active_lease=None,
            )

    def acquire(
        self,
        *,
        issue_id: str,
        worktree_path: str | Path,
        project_id: int | None = None,
        repo_path: str | Path | None = None,
        task_key: str | None = None,
        phase: str = "delivery",
        attempt: int = 1,
        pid: int | None = None,
    ) -> SliceLease:
        """Reap any dead/stale orphan first, then acquire the single-active-slice lease."""
        self.reap_if_stale()
        owner_pid = pid if pid is not None else os.getpid()
        with self._file_lock():
            data = self._read_unlocked()
            raw_active = data.get("active_lease")
            if isinstance(raw_active, dict):
                active = SliceLease.from_dict(raw_active)
                raise SliceLeaseConflictError(
                    f"Active slice lock is held by {active.issueId or active.leaseId} "
                    f"(pid={active.pid}, host={active.host}, heartbeatAt={active.heartbeatAt})"
                )
            now_iso = _iso_utc(self._now_fn())
            sig = inspect_pid_start_signature(owner_pid) if os.name == "posix" else None
            lease = SliceLease(
                pid=owner_pid,
                host=self.hostname,
                hostId=self.host_id,
                bootSessionId=self.boot_session_id,
                startedAt=now_iso,
                heartbeatAt=now_iso,
                worktreePath=str(Path(worktree_path)),
                issueId=issue_id,
                projectId=project_id,
                repoPath=str(Path(repo_path)) if repo_path is not None else None,
                taskKey=task_key,
                phase=phase,
                attempt=attempt,
                status="active",
                processStartSignature=sig,
            )
            data["active_lease"] = lease.to_dict()
            self._write_unlocked(data)
            return lease

    def heartbeat(
        self,
        lease_id: str,
        *,
        pid: int | None = None,
        phase: str | None = None,
        worktree_path: str | Path | None = None,
    ) -> SliceLease | None:
        with self._file_lock():
            data = self._read_unlocked()
            raw_active = data.get("active_lease")
            if not isinstance(raw_active, dict) or raw_active.get("leaseId") != lease_id:
                return None
            lease = SliceLease.from_dict(raw_active)
            lease.heartbeatAt = _iso_utc(self._now_fn())
            if pid is not None and pid > 0 and pid != lease.pid:
                lease.pid = pid
                lease.processStartSignature = inspect_pid_start_signature(pid)
            if phase is not None:
                lease.phase = phase
            if worktree_path is not None:
                lease.worktreePath = str(Path(worktree_path))
            data["active_lease"] = lease.to_dict()
            self._write_unlocked(data)
            return lease

    def register_child_group(self, lease_id: str, group_record: dict[str, Any]) -> bool:
        """Persist a spawned child process-group receipt under `lease_id` before native I/O."""
        with self._file_lock():
            data = self._read_unlocked()
            raw_active = data.get("active_lease")
            if not isinstance(raw_active, dict) or raw_active.get("leaseId") != lease_id:
                return False
            lease = SliceLease.from_dict(raw_active)
            lease.childGroups.append(dict(group_record))
            lease.heartbeatAt = _iso_utc(self._now_fn())
            data["active_lease"] = lease.to_dict()
            self._write_unlocked(data)
            return True

    def mark_child_group_retired(self, lease_id: str, *, token: str) -> bool:
        """Record confirmed process-group retirement for `token` under `lease_id`."""
        with self._file_lock():
            data = self._read_unlocked()
            raw_active = data.get("active_lease")
            if not isinstance(raw_active, dict) or raw_active.get("leaseId") != lease_id:
                return False
            lease = SliceLease.from_dict(raw_active)
            retired_at = _iso_utc(self._now_fn())
            updated = False
            for entry in lease.childGroups:
                if entry.get("token") == token:
                    entry["retired"] = True
                    entry["retiredAt"] = retired_at
                    updated = True
            if updated:
                data["active_lease"] = lease.to_dict()
                self._write_unlocked(data)
            return updated

    def release(
        self,
        lease_id: str,
        *,
        final_status: str = "completed",
        summary: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        """Release `lease_id` only after confirming all recorded child process groups retired."""
        with self._file_lock():
            data = self._read_unlocked()
            raw_active = data.get("active_lease")
            if not isinstance(raw_active, dict) or raw_active.get("leaseId") != lease_id:
                return None
            lease = SliceLease.from_dict(raw_active)
            unretired = self._unretired_child_groups_status(lease)
            if unretired is not None:
                lease.status = "unretired_children"
                lease.heartbeatAt = _iso_utc(self._now_fn())
                data["active_lease"] = lease.to_dict()
                self._write_unlocked(data)
                raise SliceLeaseConflictError(
                    f"Refusing to release lease {lease_id}: child process group retirement "
                    f"unconfirmed ({unretired})"
                )
            git_state = inspect_worktree_git_receipt(lease.worktreePath)
            finished_at = _iso_utc(self._now_fn())
            receipt: dict[str, Any] = {
                **lease.to_dict(),
                "status": final_status,
                "finishedAt": finished_at,
                "worktreeExists": git_state["worktreeExists"],
                "worktreeHeadSha": git_state["headSha"],
                "worktreeGitStatus": git_state["gitStatusPorcelain"],
                **({"summary": summary} if summary else {}),
            }
            self._append_bounded_history(data, receipt)
            data["active_lease"] = None
            self._write_unlocked(data)
            self._persist_worktree_run_receipt(lease, receipt)
            return receipt


class HeadlessExecutionFence:
    """Tracks spawned `ManagedProcessControl` groups under a lease and fences execution on loss."""

    def __init__(self, manager: SliceLeaseManager, lease_id: str) -> None:
        self._manager = manager
        self.lease_id = lease_id
        self._lost = threading.Event()
        self._lock = threading.RLock()
        self._active: dict[str, ManagedProcessControl] = {}

    def is_lease_held(self) -> bool:
        return not self._lost.is_set()

    def fence_lost_lease(self) -> None:
        """Immediately stop all active child process groups when lease ownership is lost."""
        self._lost.set()
        with self._lock:
            controls = list(self._active.values())
        for control in controls:
            control.stop(cancel=True)

    def register_spawned_control(self, label: str, control: ManagedProcessControl) -> str:
        """Persist `control` process-group identity into `slice_leases.json` on spawn."""
        if self._lost.is_set():
            control.stop(cancel=True)
            raise InvocationCancelled("Slice lease ownership lost before child registration")
        token = uuid4().hex
        proc = control._process
        pid = proc.pid if proc is not None else -1
        identity = control.identity
        record: dict[str, Any] = {
            "token": token,
            "schema_version": 1,
            "label": label,
            "pid": identity["pid"] if isinstance(identity, dict) else pid,
            "pgid": identity["pgid"] if isinstance(identity, dict) else pid,
            "started": identity.get("started") if isinstance(identity, dict) else None,
            "spawnedAt": _iso_utc(_utc_now()),
            "retired": False,
        }
        with self._lock:
            self._active[token] = control
        if not self._manager.register_child_group(self.lease_id, record):
            self.fence_lost_lease()
            raise InvocationCancelled(
                f"Failed to persist child group for {label}: lease {self.lease_id} no longer active"
            )
        return token

    def retire_control(
        self, token: str, control: ManagedProcessControl, *, cancel: bool = False
    ) -> str:
        """Verify or enforce process-group exit before marking `token` retired in lease state."""
        status = control.retirement_status()
        if status != "stopped":
            status = control.stop(cancel=cancel)
        with self._lock:
            self._active.pop(token, None)
        if status == "stopped":
            self._manager.mark_child_group_retired(self.lease_id, token=token)
            return "stopped"
        raise SliceLeaseConflictError(
            f"Child process-group retirement unconfirmed ({status}: {control.stop_error})"
        )

    def retire_all_active(self) -> None:
        with self._lock:
            items = list(self._active.items())
        first_error: Exception | None = None
        for token, control in items:
            try:
                self.retire_control(token, control, cancel=True)
            except Exception as exc:
                if first_error is None:
                    first_error = exc
        if first_error is not None:
            raise first_error


def read_active_lease_for_daemon(state_dir: Path) -> dict[str, Any] | None:
    """Shared strict non-sleeping lease reader used by daemon `task_delivery` mutual exclusion."""
    store_file = Path(state_dir) / "slice_leases.json"
    try:
        os.lstat(store_file)
    except FileNotFoundError:
        return None
    except OSError:
        return {"_corrupt_store": True, "issueId": "corrupt-slice-lease-store"}

    try:
        mgr = SliceLeaseManager(state_dir)
        snapshot = mgr.inspect()
        raw_active = snapshot.get("active_lease")
        if raw_active is None:
            return None
        lease = SliceLease.from_dict(raw_active)
        if mgr.is_same_host(lease):
            liveness = probe_pid_liveness(
                lease.pid, expected_start_signature=lease.processStartSignature
            )
            if liveness in {"alive", "unknown"}:
                return lease.to_dict()
            # Controller PID is dead; verify all recorded child groups are confirmed retired too.
            if mgr._unretired_child_groups_status(lease) is not None:
                return lease.to_dict()
            return None
        return lease.to_dict()
    except SliceLeaseCorruptError:
        return {"_corrupt_store": True, "issueId": "corrupt-slice-lease-store"}
    except Exception:
        return {"_corrupt_store": True, "issueId": "corrupt-slice-lease-store"}


class LeaseHeartbeatMonitor:
    """Emits a lease heartbeat every `interval_seconds` (default 15s) and fences on lease loss."""

    def __init__(
        self,
        manager: SliceLeaseManager,
        lease_id: str,
        *,
        interval_seconds: float = DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
        on_heartbeat: Callable[[SliceLease], None] | None = None,
        on_lease_lost: Callable[[], None] | None = None,
    ) -> None:
        self._manager = manager
        self._lease_id = lease_id
        self._interval = interval_seconds
        self._on_heartbeat = on_heartbeat
        self._on_lease_lost = on_lease_lost
        self._stop = threading.Event()
        self.lost_event = threading.Event()
        self._phase: str | None = None
        self._thread: threading.Thread | None = None

    def _trigger_lease_lost(self) -> None:
        if not self.lost_event.is_set():
            self.lost_event.set()
            if self._on_lease_lost is not None:
                self._on_lease_lost()
        self._stop.set()

    def set_phase(self, phase: str) -> None:
        self.check_healthy()
        self._phase = phase
        try:
            updated = self._manager.heartbeat(self._lease_id, phase=phase)
        except SliceLeaseCorruptError:
            self._trigger_lease_lost()
            raise
        if updated is None:
            self._trigger_lease_lost()
            raise SliceLeaseConflictError(
                f"Slice lease {self._lease_id} was lost before entering phase {phase!r}"
            )
        if self._on_heartbeat is not None:
            self._on_heartbeat(updated)

    def check_healthy(self) -> None:
        if self.lost_event.is_set():
            raise SliceLeaseConflictError(
                f"Slice lease {self._lease_id} ownership was lost during execution"
            )

    def _loop(self) -> None:
        while not self._stop.wait(self._interval):
            try:
                updated = self._manager.heartbeat(self._lease_id, phase=self._phase)
            except SliceLeaseCorruptError:
                self._trigger_lease_lost()
                return
            if updated is None:
                self._trigger_lease_lost()
                return
            if self._on_heartbeat is not None:
                self._on_heartbeat(updated)

    def __enter__(self) -> LeaseHeartbeatMonitor:
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name=f"stackos-slice-hb-{self._lease_id[:8]}",
            daemon=True,
        )
        self._thread.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
