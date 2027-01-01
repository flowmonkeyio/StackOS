"""One fenced lease per repository, so unattended runs never overlap or leave orphans."""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from functools import lru_cache, partial
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from stackos.backups.filesystem import atomic_json, private_directory, read_regular
from stackos.backups.models import BackupError
from stackos.host_mcp.agent_execution import ManagedProcessControl, process_started

Json = dict[str, Any]

HEARTBEAT_SECONDS, STALE_SECONDS, _STORE_LIMIT = 15.0, 180.0, 16 * 1024 * 1024
# Leases this process has finished with, so a long watch never waits for itself.
_ENDED: set[str] = set()


class Row(BaseModel):
    """Stored state is trusted only when it has exactly the expected shape."""

    model_config = ConfigDict(strict=True, extra="forbid")


class _Child(Row):
    pid: int = Field(gt=1)
    pgid: int = Field(gt=1)
    started: str


class _Lease(Row):
    scope: str
    issue: str
    projectId: int
    pid: int = Field(gt=1)
    started: str
    hostId: str
    heartbeatAt: float
    heartbeatMono: float
    children: list[_Child]


class SliceLeaseError(RuntimeError):
    """The lease could not be used safely."""


class SliceLeaseConflictError(SliceLeaseError):
    """Another run may still own this repository."""


class SliceLeaseCorruptError(SliceLeaseError):
    """Stored ownership is unreadable, so nobody can be proven gone."""


class LockedJson:
    """Private JSON rows, serialized by a sibling flock and replaced atomically."""

    def __init__(self, path: Path, row: type[Row]):
        self.path = path
        self._rows = TypeAdapter(dict[str, row])  # type: ignore[valid-type]

    @contextmanager
    def edit(self) -> Iterator[Json]:
        """Yield the current rows and save them if the caller changed them."""
        flags = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            private_directory(self.path.parent)
            descriptor = os.open(self.path.with_suffix(".lock"), flags, 0o600)
        except (BackupError, OSError) as exc:
            if isinstance(exc, OSError) and exc.errno != errno.ELOOP:
                raise  # A busy machine is not a damaged store.
            raise SliceLeaseCorruptError(f"Cannot lock {self.path.name}: {exc}") from None
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX)
            data = self._load()
            before = json.dumps(data, sort_keys=True)
            yield data
            if json.dumps(data, sort_keys=True) != before:
                atomic_json(self.path, data)
        finally:
            os.close(descriptor)

    def _load(self) -> Json:
        raw = b""
        with suppress(BackupError, ValidationError, ValueError):
            if self.path.is_symlink():
                raw = f"link to {os.readlink(self.path)}".encode()
            elif not self.path.exists():
                return {}
            raw = raw or read_regular(self.path, limit=_STORE_LIMIT)
            data: Json = json.loads(raw)
            self._rows.validate_python(data)
            return data
        # The original stays in place, so later runs stop too until a person has looked.
        digest = hashlib.sha256(raw).hexdigest()
        archive = self.path.with_name(f"{self.path.stem}.corrupt.{digest}.json")
        private = partial(os.open, mode=0o600)
        with suppress(FileExistsError), open(archive, "xb", opener=private) as copy:
            copy.write(raw)
        advice = "Confirm that no run is active, then remove the original"
        raise SliceLeaseCorruptError(f"{self.path} is not usable; see {archive.name}. {advice}")


_UNKNOWN_BOOT = "unknown-boot"


@lru_cache(maxsize=1)
def host_id() -> str:
    """Identify this boot of this machine. No recorded process outlives it."""
    darwin = ["/usr/sbin/sysctl", "-n", "kern.bootuuid", "kern.bootsessionuuid"]
    cmd = darwin if sys.platform == "darwin" else ["/bin/cat", "/proc/sys/kernel/random/boot_id"]
    try:
        probe = subprocess.run(cmd, capture_output=True, text=True, timeout=5)
    except PermissionError:
        if sys.platform == "darwin":
            return _UNKNOWN_BOOT
        raise
    value = probe.stdout.strip()
    if sys.platform == "darwin" and (probe.returncode or len(value.split()) != 2):
        # Seatbelt can hide either UUID. Partial data cannot prove a reboot.
        return _UNKNOWN_BOOT
    if not value:
        raise SliceLeaseError("This machine's boot identity is unavailable")
    return value


def _group_running(child: Json) -> bool:
    try:
        with suppress(PermissionError):
            os.killpg(child["pgid"], 0)
    except ProcessLookupError:
        return False
    # Another leader means the whole earlier group is gone. No leader means descendants survive.
    return process_started(child["pid"]) in {None, child["started"]}


def _blocked_by(lease_id: str, record: Json) -> str | None:
    """Explain why a record must be kept, or None when its run is provably over."""
    owner = f"{record['issue']} (process {record['pid']})"
    boot = host_id()
    if record["hostId"] != boot:
        # A shared state folder can contain a recent heartbeat from another machine.
        if abs(time.time() - record["heartbeatAt"]) < STALE_SECONDS:
            return f"{owner} reported from another boot moments ago"
        # Unknown boot identity must never let a stale heartbeat trump a live local PID.
        if _UNKNOWN_BOOT not in (boot, record["hostId"]):
            return None
    try:
        if lease_id not in _ENDED and process_started(record["pid"]) == record["started"]:
            # Sleep does not count: the monotonic clock stops with the machine.
            age = time.monotonic() - record["heartbeatMono"]
            return f"{owner} is running; last heartbeat {age:.0f}s ago"
        for child in record["children"]:
            if _group_running(child):
                return f"{owner} ended but its process group {child['pgid']} is still running"
    except OSError as exc:
        return f"{owner}: {exc}"
    return None


class SliceLeases:
    def __init__(self, state_dir: Path):
        self.store = LockedJson(state_dir / "headless" / "slice_leases.json", _Lease)

    def reap_if_stale(self, scope: Path) -> bool:
        """Drop a finished run's lease. Raise while anything it owned may still run."""
        with self.store.edit() as leases:
            return self._reap(leases, scope)

    @staticmethod
    def _reap(leases: Json, scope: Path) -> bool:
        there = {key: Path(record["scope"]) for key, record in leases.items()}
        mine = [key for key, path in there.items() if path.exists() and path.samefile(scope)]
        for lease_id in mine:
            if reason := _blocked_by(lease_id, leases[lease_id]):
                raise SliceLeaseConflictError(f"Repository is in use: {reason}")
            del leases[lease_id]
        return bool(mine)

    def acquire(self, scope: Path, issue: str, project_id: int) -> SliceLease:
        lease_id, pid = uuid4().hex, os.getpid()
        row: Json = {"scope": str(scope), "issue": issue, "projectId": project_id, "pid": pid}
        row.update(started=process_started(pid), hostId=host_id(), children=[])
        with self.store.edit() as leases:
            self._reap(leases, scope)
            leases[lease_id] = row | {"heartbeatAt": time.time(), "heartbeatMono": time.monotonic()}
        return SliceLease(self.store, lease_id)


class ChildGuard:
    def __init__(self) -> None:
        self.controls: list[ManagedProcessControl] = []
        self.timed_out = False

    def expire(self) -> None:
        self.timed_out, _ = True, self.stop()

    def stop(self) -> bool:
        # macOS refuses a signal to a group that has just exited; asking again confirms it.
        attempts = ([control.stop(), control.stop()] for control in self.controls)
        return all([set(outcome) != {"unconfirmed"} for outcome in attempts])


class SliceLease:
    """A held lease. Use as a context manager to keep it alive and release it."""

    def __init__(self, store: LockedJson, lease_id: str):
        self._store, self.lease_id = store, lease_id
        self.slept_seconds, self._done = 0.0, threading.Event()
        self._lost: str | None = None
        self._guards: list[ChildGuard] = []
        self._last_beat = (time.time(), time.monotonic())
        self._thread = threading.Thread(target=self._keep_alive, name="slice-lease", daemon=True)

    def __enter__(self) -> SliceLease:
        self._thread.start()
        return self

    def __exit__(self, _kind: object, error: BaseException | None, _trace: object) -> None:
        self._done.set()
        for guard in list(self._guards):
            guard.stop()
        self._thread.join(timeout=HEARTBEAT_SECONDS)
        _ENDED.add(self.lease_id)
        try:
            self.release()
        except (SliceLeaseError, OSError):
            # The record stays, so the repository stays locked and the next run says why.
            if error is None:
                raise

    @property
    def held(self) -> bool:
        return self._lost is None and not self._done.is_set()

    def check(self) -> None:
        """Confirm ownership in the store before an effect that cannot be undone."""
        if self._lost is None:
            self.beat()
        if self._lost is not None:
            raise SliceLeaseError(self._lost)

    def beat(self) -> None:
        """Renew once. A failed renewal is tolerated only within the stale limit."""
        wall, mono = time.time(), time.monotonic()
        awake = mono - self._last_beat[1]
        # The monotonic clock stops during sleep, so the difference is time asleep.
        asleep = max(0.0, (wall - self._last_beat[0]) - awake)
        try:
            with self._store.edit() as leases:
                if record := leases.get(self.lease_id):
                    record.update(heartbeatAt=wall, heartbeatMono=mono)
            if record is None:  # Stopping children needs the store, so it must be unlocked.
                self._lose("Another run took over this repository")
        except SliceLeaseCorruptError as exc:
            self._lose(str(exc))
        except OSError as exc:
            if awake > STALE_SECONDS:
                self._lose(f"The lease could not be renewed: {type(exc).__name__}")
        else:
            self.slept_seconds += asleep if asleep > HEARTBEAT_SECONDS else 0.0
            self._last_beat = (wall, mono)

    def _keep_alive(self) -> None:
        while not self._done.wait(HEARTBEAT_SECONDS) and self.held:
            self.beat()

    def _lose(self, reason: str) -> None:
        self._lost = reason
        for guard in list(self._guards):
            guard.stop()

    @contextmanager
    def children(self, timeout: float) -> Iterator[ChildGuard]:
        """Fence every process group a stage starts; none may outlive the block."""
        self.check()
        guard = ChildGuard()
        self._guards.append(guard)
        timer = threading.Timer(timeout, guard.expire)
        timer.daemon = True
        timer.start()
        try:
            yield guard
        finally:
            timer.cancel()
            if stopped := guard.stop():
                self._guards.remove(guard)
                pids = {control.pid for control in guard.controls}
                with self._store.edit() as leases:
                    if record := leases.get(self.lease_id):
                        record["children"] = [c for c in record["children"] if c["pid"] not in pids]
        if not stopped:
            raise SliceLeaseError("A process group of this stage could not be stopped")

    def control(self, guard: ChildGuard) -> ManagedProcessControl:
        control = ManagedProcessControl(lambda: self.held, lambda: self.track(guard, control))
        return control

    def track(self, guard: ChildGuard, control: ManagedProcessControl) -> None:
        """Record a new process group before its work begins, or raise to stop it."""
        guard.controls.append(control)
        started = None
        with suppress(OSError):  # An app adapter would report that as an app that cannot start.
            started = process_started(control.pid or 0)
        if started is None:
            raise SliceLeaseError("The new process group could not be identified")
        with self._store.edit() as leases:
            record = leases.get(self.lease_id)
            if record is None or not self.held or guard.timed_out:
                raise SliceLeaseError("The lease ended while a process was starting")
            child = {"pid": control.pid, "pgid": control.pid, "started": started}
            record["children"].append(child)

    def release(self) -> None:
        """Give the repository back. Refuse while a recorded process group runs."""
        with self._store.edit() as leases:
            record = leases.get(self.lease_id) or {"children": []}
            if running := [c["pgid"] for c in record["children"] if _group_running(c)]:
                raise SliceLeaseError(f"Kept locked: process group {running[0]} is still running")
            leases.pop(self.lease_id, None)
