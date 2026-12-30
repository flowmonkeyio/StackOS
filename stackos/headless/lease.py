"""PID + Heartbeat Slice Lease Manager and Post-Sleep Reaper (Phase 2).

Prevents Mac sleep / connection drops from permanently orphaning the single-active-slice
lock while never reaping a live PID and never deleting attempt history.
"""

from __future__ import annotations

import fcntl
import json
import os
import socket
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any
from uuid import uuid4

DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 15.0
DEFAULT_STALE_THRESHOLD_MS = 120_000
DEFAULT_WAKE_GRACE_SECONDS = 0.25
DEFAULT_MAX_HISTORY_ENTRIES = 200


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


def _iso_utc(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat()


def _parse_iso_ms(value: str) -> int:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return int(dt.timestamp() * 1000)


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


def is_pid_alive(pid: int, *, expected_start_signature: str | None = None) -> bool:
    """Check process liveness via `os.kill(pid, 0)` plus optional `lstart` PID-reuse guard."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Process exists under another UID on this host.
        return True
    except OSError:
        return False
    if expected_start_signature is not None and os.name == "posix":
        current_sig = inspect_pid_start_signature(pid)
        if current_sig is not None and current_sig != expected_start_signature:
            return False
    return True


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
    issueId: str = ""
    projectId: int | None = None
    repoPath: str | None = None
    taskKey: str | None = None
    phase: str = "delivery"
    attempt: int = 1
    status: str = "active"
    processStartSignature: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> SliceLease:
        return cls(
            pid=int(raw["pid"]),
            host=str(raw["host"]),
            startedAt=str(raw["startedAt"]),
            heartbeatAt=str(raw["heartbeatAt"]),
            worktreePath=str(raw["worktreePath"]),
            leaseId=str(raw.get("leaseId") or uuid4().hex),
            issueId=str(raw.get("issueId") or ""),
            projectId=int(raw["projectId"]) if raw.get("projectId") is not None else None,
            repoPath=str(raw["repoPath"]) if raw.get("repoPath") is not None else None,
            taskKey=str(raw["taskKey"]) if raw.get("taskKey") is not None else None,
            phase=str(raw.get("phase") or "delivery"),
            attempt=int(raw.get("attempt") or 1),
            status=str(raw.get("status") or "active"),
            processStartSignature=(
                str(raw["processStartSignature"])
                if raw.get("processStartSignature") is not None
                else None
            ),
        )


@dataclass(frozen=True)
class ReapOutcome:
    reaped: bool
    reason: str | None
    interrupted_receipt: dict[str, Any] | None = None
    active_lease: SliceLease | None = None


class SliceLeaseConflictError(RuntimeError):
    """Raised when another live slice holds the single-active-slice lock."""


class SliceLeaseManager:
    """Durable single-active-slice lock with 15s heartbeats and post-sleep reaper."""

    def __init__(
        self,
        state_dir: Path,
        *,
        stale_threshold_ms: int = DEFAULT_STALE_THRESHOLD_MS,
        wake_grace_seconds: float = DEFAULT_WAKE_GRACE_SECONDS,
        max_history_entries: int = DEFAULT_MAX_HISTORY_ENTRIES,
        hostname: str | None = None,
        now_fn: Callable[[], datetime] = _utc_now,
        pid_alive_fn: Callable[[int, str | None], bool] | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self.state_dir = Path(state_dir)
        self.store_path = self.state_dir / "slice_leases.json"
        self.lock_path = self.state_dir / "slice_leases.lock"
        self.stale_threshold_ms = stale_threshold_ms
        self.wake_grace_seconds = wake_grace_seconds
        self.max_history_entries = max(1, max_history_entries)
        self.hostname = hostname or socket.gethostname()
        self._now_fn = now_fn
        self._pid_alive_fn = pid_alive_fn or (
            lambda pid, sig: is_pid_alive(pid, expected_start_signature=sig)
        )
        self._sleep_fn = sleep_fn

    @contextmanager
    def _file_lock(self) -> Iterator[None]:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        with self.lock_path.open("a+", encoding="utf-8") as lock_file:
            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    def _read_unlocked(self) -> dict[str, Any]:
        if not self.store_path.is_file():
            return {"schema_version": 1, "active_lease": None, "history": []}
        try:
            payload = json.loads(self.store_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"schema_version": 1, "active_lease": None, "history": []}
        if not isinstance(payload, dict):
            return {"schema_version": 1, "active_lease": None, "history": []}
        payload.setdefault("schema_version", 1)
        payload.setdefault("active_lease", None)
        if not isinstance(payload.get("history"), list):
            payload["history"] = []
        return payload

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
        if not self.store_path.is_file():
            return {"schema_version": 1, "active_lease": None, "history": []}
        with self._file_lock():
            return self._read_unlocked()

    def _persist_worktree_run_receipt(self, lease: SliceLease, receipt: dict[str, Any]) -> None:
        if not lease.repoPath or not lease.issueId:
            return
        runs_dir = Path(lease.repoPath) / ".stackos" / "runs" / lease.issueId
        try:
            runs_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
            history_file = runs_dir / "lease-receipts.json"
            existing: list[dict[str, Any]] = []
            if history_file.is_file():
                loaded = json.loads(history_file.read_text(encoding="utf-8"))
                if isinstance(loaded, list):
                    existing = loaded
            existing.append(receipt)
            if len(existing) > self.max_history_entries:
                existing = existing[-self.max_history_entries :]
            with NamedTemporaryFile(
                "w", dir=runs_dir, prefix="lease.", suffix=".tmp", encoding="utf-8", delete=False
            ) as tmp:
                json.dump(existing, tmp, indent=2, sort_keys=True)
                tmp_path = Path(tmp.name)
            tmp_path.replace(history_file)
        except (OSError, ValueError):
            pass

    def reap_if_stale(self) -> ReapOutcome:
        """Deterministic lease reaper checking `os.kill(pid, 0)` AND staleness (> 120_000 ms).

        Accounts for wake-from-sleep wall-clock jumps via a grace re-check and guards
        against TOCTOU lease replacement across the unlocked grace sleep via `leaseId`.
        """
        if not self.store_path.is_file():
            return ReapOutcome(reaped=False, reason=None, active_lease=None)
        with self._file_lock():
            data = self._read_unlocked()
            raw_active = data.get("active_lease")
            if not isinstance(raw_active, dict):
                return ReapOutcome(reaped=False, reason=None, active_lease=None)
            lease = SliceLease.from_dict(raw_active)
            now_ms = int(self._now_fn().timestamp() * 1000)
            hb_ms = _parse_iso_ms(lease.heartbeatAt)
            age_ms = max(0, now_ms - hb_ms)
            is_stale = age_ms > self.stale_threshold_ms
            same_host = lease.host == self.hostname
            alive = (
                self._pid_alive_fn(lease.pid, lease.processStartSignature) if same_host else False
            )

            if same_host and alive:
                # Live PID is never reaped, even after a macOS sleep wall-clock jump.
                return ReapOutcome(
                    reaped=False,
                    reason="live_pid_wake_grace" if is_stale else "live_pid",
                    active_lease=lease,
                )

            initial_lease_id = lease.leaseId
            initial_hb = lease.heartbeatAt

        # Wake-from-sleep grace re-check outside the file lock before reaping a stale lease
        # when either host differs or heartbeat was stale.
        if self.wake_grace_seconds > 0 and (not same_host or is_stale):
            self._sleep_fn(self.wake_grace_seconds)

        with self._file_lock():
            data = self._read_unlocked()
            raw_active = data.get("active_lease")
            if not isinstance(raw_active, dict):
                return ReapOutcome(reaped=False, reason=None, active_lease=None)
            lease = SliceLease.from_dict(raw_active)
            # TOCTOU guard: if the lease was released and replaced during the sleep window,
            # never reap the newly acquired lease.
            if lease.leaseId != initial_lease_id:
                return ReapOutcome(reaped=False, reason="lease_replaced", active_lease=lease)
            same_host = lease.host == self.hostname
            alive = (
                self._pid_alive_fn(lease.pid, lease.processStartSignature) if same_host else False
            )
            if same_host and alive:
                return ReapOutcome(reaped=False, reason="live_pid", active_lease=lease)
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
            data["active_lease"] = lease.to_dict()
            self._write_unlocked(data)
            return lease

    def release(
        self,
        lease_id: str,
        *,
        final_status: str = "completed",
        summary: dict[str, Any] | None = None,
    ) -> dict[str, Any] | None:
        with self._file_lock():
            data = self._read_unlocked()
            raw_active = data.get("active_lease")
            if not isinstance(raw_active, dict) or raw_active.get("leaseId") != lease_id:
                return None
            lease = SliceLease.from_dict(raw_active)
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


class LeaseHeartbeatMonitor:
    """Emits a lease heartbeat every `interval_seconds` (default 15s) while running."""

    def __init__(
        self,
        manager: SliceLeaseManager,
        lease_id: str,
        *,
        interval_seconds: float = DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
        on_heartbeat: Callable[[SliceLease], None] | None = None,
    ) -> None:
        self._manager = manager
        self._lease_id = lease_id
        self._interval = interval_seconds
        self._on_heartbeat = on_heartbeat
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._current_phase: str | None = None

    def set_phase(self, phase: str) -> None:
        self._current_phase = phase
        updated = self._manager.heartbeat(self._lease_id, phase=phase)
        if updated is not None and self._on_heartbeat is not None:
            self._on_heartbeat(updated)

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            updated = self._manager.heartbeat(self._lease_id, phase=self._current_phase)
            if updated is None:
                return
            if self._on_heartbeat is not None:
                self._on_heartbeat(updated)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run,
            name=f"stackos-slice-heartbeat-{self._lease_id[:8]}",
            daemon=True,
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

    def __enter__(self) -> LeaseHeartbeatMonitor:
        self.start()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.stop()
