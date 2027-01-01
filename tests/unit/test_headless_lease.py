"""Ownership of a repository, proved against real processes and files."""

from __future__ import annotations

import errno
import json
import os
import signal
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from stackos.headless import lease as leases
from stackos.headless.lease import (
    SliceLeaseConflictError,
    SliceLeaseCorruptError,
    SliceLeaseError,
    SliceLeases,
)
from stackos.host_mcp import agent_execution
from stackos.host_mcp.agent_execution import ManagedProcessControl

# A leader that leaves a descendant in its process group and then exits.
ORPHAN = (
    "import subprocess, sys; subprocess.Popen([sys.executable, '-c', "
    "'import time; time.sleep(30)'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)"
)


@pytest.fixture
def store(tmp_path: Path) -> SliceLeases:
    return SliceLeases(tmp_path)


def _rows(store: SliceLeases) -> dict[str, Any]:
    path = store.store.path
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _wait_gone(pgid: int) -> None:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return
        except PermissionError:
            pass
        time.sleep(0.02)
    raise AssertionError(f"process group {pgid} is still there")


def test_a_repository_has_one_owner_until_it_is_released(
    store: SliceLeases, tmp_path: Path
) -> None:
    with store.acquire(tmp_path, "ZED-1", 1) as lease:
        (row,) = _rows(store).values()
        assert row["hostId"] == leases.host_id() and row["pid"] == os.getpid()
        assert stat.S_IMODE(store.store.path.stat().st_mode) == 0o600
        alias = tmp_path / "alias"
        alias.symlink_to(tmp_path)
        for scope in (tmp_path, alias):
            with pytest.raises(SliceLeaseConflictError, match="ZED-1"):
                store.acquire(scope, "ZED-2", 1)
        other = tmp_path / "other"
        other.mkdir()
        store.acquire(other, "ZED-3", 2).release()
        lease.check()
    assert _rows(store) == {}


def test_a_dead_owner_blocks_until_its_whole_process_group_is_gone(
    store: SliceLeases, tmp_path: Path
) -> None:
    script = f"""
import os, sys, time
from pathlib import Path
from stackos.headless.lease import SliceLeases
from stackos.host_mcp.agent_execution import ManagedProcessControl
lease = SliceLeases(Path({str(tmp_path)!r})).acquire(Path({str(tmp_path)!r}), "ZED-1", 1)
guard = lease.children(60).__enter__()
control = ManagedProcessControl(None, lambda: lease.track(guard, control))
print(control.spawn([sys.executable, "-c", {ORPHAN!r}]).wait(), flush=True)
os._exit(9)
"""
    owner = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert owner.returncode == 9, owner.stderr
    (row,) = _rows(store).values()
    (child,) = row["children"]
    assert child["pid"] == child["pgid"]
    try:
        for attempt in (
            lambda: store.reap_if_stale(tmp_path),
            lambda: store.acquire(tmp_path, "ZED-2", 1),
        ):
            with pytest.raises(SliceLeaseConflictError, match=str(child["pgid"])):
                attempt()
    finally:
        os.killpg(child["pgid"], signal.SIGKILL)
    _wait_gone(child["pgid"])
    assert store.reap_if_stale(tmp_path)
    assert _rows(store) == {}


def test_a_stage_stops_every_descendant_at_its_limit(store: SliceLeases, tmp_path: Path) -> None:
    with store.acquire(tmp_path, "ZED-1", 1) as lease:
        with lease.children(0.5) as guard:
            control = ManagedProcessControl(None, lambda: lease.track(guard, control))
            process = control.spawn(
                [sys.executable, "-c", f"{ORPHAN}\nimport time; time.sleep(30)"]
            )
            process.wait(timeout=15)
        assert guard.timed_out
        _wait_gone(process.pid)
        (row,) = _rows(store).values()
        assert row["children"] == []


def test_release_refuses_while_a_group_survives(store: SliceLeases, tmp_path: Path) -> None:
    lease = store.acquire(tmp_path, "ZED-1", 1)
    sleeper = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True
    )
    try:
        started = leases.process_started(sleeper.pid)
        with store.store.edit() as rows:
            child = {"pid": sleeper.pid, "pgid": sleeper.pid, "started": started}
            rows[lease.lease_id]["children"].append(child)
        with pytest.raises(leases.SliceLeaseError, match="still running"):
            lease.release()
        assert lease.lease_id in _rows(store)
    finally:
        sleeper.kill()
        sleeper.wait()
    lease.release()
    assert _rows(store) == {}


def test_a_reused_process_number_is_not_the_earlier_owner(
    store: SliceLeases, tmp_path: Path
) -> None:
    lease = store.acquire(tmp_path, "ZED-1", 1)
    sleeper = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(30)"], start_new_session=True
    )
    earlier = "Mon Jan 1 00:00:00 2029"
    try:
        with store.store.edit() as rows:
            child = {"pid": sleeper.pid, "pgid": sleeper.pid, "started": earlier}
            rows[lease.lease_id].update(started=earlier, children=[child])
        assert store.reap_if_stale(tmp_path)
    finally:
        sleeper.kill()
        sleeper.wait()


def test_a_process_that_cannot_be_inspected_still_blocks(
    store: SliceLeases, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.acquire(tmp_path, "ZED-1", 1)
    leases.host_id()
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(agent_execution, "_darwin_identity", lambda pid: None)

    def denied(*args, **kwargs):
        raise PermissionError("ps")

    monkeypatch.setattr(leases.subprocess, "run", denied)
    with pytest.raises(SliceLeaseConflictError, match="Cannot inspect"):
        store.reap_if_stale(tmp_path)


def test_leaving_the_lease_stops_an_unfinished_stage(store: SliceLeases, tmp_path: Path) -> None:
    with pytest.raises(KeyboardInterrupt), store.acquire(tmp_path, "ZED-1", 1) as lease:
        stage = lease.children(60)
        guard = stage.__enter__()
        control = ManagedProcessControl(None, lambda: lease.track(guard, control))
        process = control.spawn([sys.executable, "-c", "import time; time.sleep(30)"])
        raise KeyboardInterrupt
    assert process.wait(timeout=10) != 0
    assert _rows(store) == {}


@pytest.mark.skipif(sys.platform != "darwin", reason="reads the macOS boot identity")
def test_the_host_is_identified_by_its_boot() -> None:
    # The first names the boot volume, so only the second changes when the machine restarts.
    names = ("kern.bootuuid", "kern.bootsessionuuid")
    try:
        found = [
            subprocess.run(["/usr/sbin/sysctl", "-n", n], capture_output=True, text=True)
            for n in names
        ]
    except PermissionError:
        assert leases.host_id() == leases._UNKNOWN_BOOT
        return
    if any(boot.returncode or not boot.stdout.strip() for boot in found):
        assert leases.host_id() == leases._UNKNOWN_BOOT
    else:
        assert leases.host_id().split() == [boot.stdout.strip() for boot in found]


@pytest.mark.parametrize("blocked", [False, True])
def test_a_partial_or_denied_boot_probe_cannot_prove_a_reboot(monkeypatch, blocked):
    def probe(*args, **kwargs):
        if blocked:
            raise PermissionError("sysctl")
        return subprocess.CompletedProcess([], 1, "volume-only")

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(subprocess, "run", probe)
    assert leases.host_id.__wrapped__() == leases._UNKNOWN_BOOT


@pytest.mark.parametrize("writer_sandboxed", [False, True])
def test_lost_boot_visibility_keeps_a_live_owner_despite_a_stale_heartbeat(
    store, tmp_path, monkeypatch, writer_sandboxed
):
    writer, reader = "known", leases._UNKNOWN_BOOT
    if writer_sandboxed:
        writer, reader = reader, writer
    monkeypatch.setattr(leases, "host_id", lambda: writer)
    lease = store.acquire(tmp_path, "ZED-1", 1)
    with store.store.edit() as rows:
        rows[lease.lease_id]["heartbeatAt"] = time.time() - leases.STALE_SECONDS - 1
    monkeypatch.setattr(leases, "host_id", lambda: reader)
    with pytest.raises(SliceLeaseConflictError, match="is running"):
        store.reap_if_stale(tmp_path)
    lease.release()


@pytest.mark.parametrize(
    "content", [b"{broken", b"[]", b'{"a": {"scope": "x"}}', b"\xff\xfe", b"null"]
)
def test_unreadable_ownership_is_archived_and_keeps_failing(
    store: SliceLeases, tmp_path: Path, content: bytes
) -> None:
    path = store.store.path
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    for _ in range(2):
        with pytest.raises(SliceLeaseCorruptError):
            store.acquire(tmp_path, "ZED-1", 1)
    (archive,) = path.parent.glob("slice_leases.corrupt.*.json")
    assert archive.read_bytes() == content == path.read_bytes()
    assert stat.S_IMODE(archive.stat().st_mode) == 0o600


@pytest.mark.parametrize("name", ["slice_leases.json", "slice_leases.lock"])
def test_a_redirected_store_is_rejected(store: SliceLeases, tmp_path: Path, name: str) -> None:
    outside = tmp_path / "outside"
    outside.write_text("{}", encoding="utf-8")
    store.store.path.parent.mkdir(parents=True)
    (store.store.path.parent / name).symlink_to(outside)
    with pytest.raises(SliceLeaseCorruptError):
        store.acquire(tmp_path, "ZED-1", 1)
    assert outside.read_text(encoding="utf-8") == "{}"


def test_another_boot_is_gone_once_its_heartbeat_is_old(
    store: SliceLeases, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(leases, "host_id", lambda: "current-boot")
    lease = store.acquire(tmp_path, "ZED-1", 1)
    with store.store.edit() as rows:
        rows[lease.lease_id]["hostId"] = "an-earlier-boot"
    with pytest.raises(SliceLeaseConflictError, match="another boot"):
        store.acquire(tmp_path, "ZED-2", 1)
    with store.store.edit() as rows:
        rows[lease.lease_id]["heartbeatAt"] = time.time() - leases.STALE_SECONDS - 1
    store.acquire(tmp_path, "ZED-2", 1).release()


def test_sleep_is_measured_and_does_not_lose_the_lease(
    store: SliceLeases, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lease = store.acquire(tmp_path, "ZED-1", 1)
    wall = time.time
    monkeypatch.setattr(leases.time, "time", lambda: wall() + 3600)
    lease.check()
    assert 3590 < lease.slept_seconds < 3610


def test_a_lost_lease_stops_children_and_refuses_new_ones(
    store: SliceLeases, tmp_path: Path
) -> None:
    lease = store.acquire(tmp_path, "ZED-1", 1)
    with lease.children(60) as guard:
        control = ManagedProcessControl(None, lambda: lease.track(guard, control))
        process = control.spawn([sys.executable, "-c", "import time; time.sleep(30)"])
        with store.store.edit() as rows:
            rows.clear()
        with pytest.raises(SliceLeaseError):
            lease.check()
        assert process.wait(timeout=10) != 0
        late = ManagedProcessControl(None, lambda: lease.track(guard, late))
        with pytest.raises(SliceLeaseError):
            late.spawn([sys.executable, "-c", "import time; time.sleep(30)"])


def test_a_stage_that_cannot_be_stopped_is_not_finished(
    store: SliceLeases, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lease = store.acquire(tmp_path, "ZED-1", 1)
    with pytest.raises(SliceLeaseError, match="could not be stopped"), lease.children(60) as guard:
        monkeypatch.setattr(guard, "stop", lambda: False)


def test_a_long_watch_is_not_locked_out_by_its_own_finished_run(
    store: SliceLeases, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        lease = store.acquire(tmp_path, "ZED-1", 1)
        patch.setattr(lease, "release", lambda: (_ for _ in ()).throw(SliceLeaseError("Refused")))
        with pytest.raises(SliceLeaseError, match="Refused"), lease:
            pass
    store.acquire(tmp_path, "ZED-2", 1).release()


def test_a_busy_machine_does_not_lose_the_lease(
    store: SliceLeases, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    lease = store.acquire(tmp_path, "ZED-1", 1)

    def full(*_args: object) -> int:
        raise OSError(errno.EMFILE, "Too many open files")

    with monkeypatch.context() as patch:
        patch.setattr(leases.os, "open", full)
        lease.beat()
    assert lease.held
    lease.check()


@pytest.mark.parametrize("system", ["linux", "darwin"])
def test_a_live_owner_is_recognized_when_ps_comes_or_goes(
    store: SliceLeases, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, system: str
) -> None:
    """`ps` and `/proc` word a start time differently, so a platform may use only one of them."""
    leases.host_id()
    read, run, ps = Path.read_text, subprocess.run, {"works": True}
    stat_line = f"{os.getpid()} (py) thon) S " + " ".join(str(n) for n in range(4, 53))

    def read_text(self: Path, *args: Any, **options: Any) -> str:
        return stat_line if str(self).startswith("/proc/") else read(self, *args, **options)

    def ps_run(command: list[str], **options: Any) -> Any:
        if "ps" not in Path(command[0]).name:
            return run(command, **options)
        if not ps["works"]:
            raise FileNotFoundError(command[0])
        return subprocess.CompletedProcess(command, 0, "Thu Dec 31 21:00:00 2026\n", "")

    monkeypatch.setattr(sys, "platform", system)
    monkeypatch.setattr(Path, "read_text", read_text)
    monkeypatch.setattr(subprocess, "run", ps_run)
    for first in (True, False):
        ps["works"] = first
        try:
            store.acquire(tmp_path, "ZED-1", 1)
        except (SliceLeaseError, OSError):
            assert system == "darwin" and not first, "without a source nobody gets a lease"
            continue
        ps["works"] = not first
        with pytest.raises(SliceLeaseConflictError):
            store.reap_if_stale(tmp_path)
        store.store.path.unlink()


def test_a_start_time_does_not_change_with_the_time_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = []
    for zone in ("Asia/Tokyo", "America/New_York"):
        monkeypatch.setenv("TZ", zone)
        seen.append(leases.process_started(os.getpid()))
    assert seen[0] is not None and seen[0] == seen[1]


def test_a_launch_is_recorded_without_ps_or_stopped_when_it_cannot_be(
    store: SliceLeases, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An app adapter hides an OSError, so an unrecorded process must raise a lease error."""
    monkeypatch.setattr(ManagedProcessControl, "_identity", staticmethod(lambda _pid: None))
    sleep = [sys.executable, "-c", "import time; time.sleep(30)"]
    with store.acquire(tmp_path, "ZED-1", 1) as lease, lease.children(60) as guard:
        process = lease.control(guard).spawn(sleep)
        assert [row["pid"] for row in _rows(store)[lease.lease_id]["children"]] == [process.pid]

        def unreadable(pid: int) -> str:
            raise OSError(f"Cannot inspect process {pid}")

        monkeypatch.setattr(leases, "process_started", unreadable)
        with pytest.raises(SliceLeaseError, match="could not be identified"):
            lease.control(guard).spawn(sleep)
        assert guard.controls[-1].retirement_status() == "stopped"
        monkeypatch.undo()
    assert _rows(store) == {}
