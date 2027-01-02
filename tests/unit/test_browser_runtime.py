"""Profile exclusion, durable owner discovery, and private worker transport."""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import subprocess
import sys
import tempfile
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from playwright.async_api import Error

from stackos.browser import distribution, ipc, runtime
from stackos.browser.commands import BrowserCommands
from stackos.browser.runtime import BrowserRuntime, browser_profile_dir, owner_file
from stackos.browser.worker import Worker
from stackos.repositories.base import ConflictError, ValidationError


def _selection(root: Path, key: str = "main"):
    return {
        "data_dir": root,
        "profile_dir": browser_profile_dir(root, project_id=4, profile_key="saved"),
        "state_file": owner_file(root, project_id=4, profile_key="saved"),
        "profile_ref": "browser-profile:project-4:saved",
        "session_ref": f"browser-session:project-4:saved:{key}",
    }


def _owner(directory: str = "stackos-browser-test") -> ipc.WorkerState:
    return ipc.WorkerState(
        "browser-session:project-4:saved:main", os.getpid(), directory, secrets.token_hex(32)
    )


@pytest.fixture
def prepared(monkeypatch):
    monkeypatch.setattr(distribution, "driver_ready", lambda: True)
    monkeypatch.setattr(distribution, "verify_browser_runtime", lambda **kw: (True, "ok"))


def test_worker_bootstrap_never_imports_the_daemon_database():
    # A fresh interpreter exercises the detached process's actual imports. An
    # invalid lease stops it before it can launch a browser or touch a profile.
    probe = """
import asyncio, errno, sys
from pathlib import Path
from stackos.browser.worker import run
try:
    asyncio.run(run(Path.cwd(), "browser-session:project-4:saved:main", -1))
except OSError as exc:
    assert exc.errno == errno.EBADF, exc
else:
    raise AssertionError("invalid lease accepted")
for module in ("sqlmodel", "sqlalchemy", "stackos.db", "stackos.repositories", "stackos.cli"):
    assert module not in sys.modules, module
"""
    subprocess.run([sys.executable, "-B", "-c", probe], check=True, timeout=30)


async def test_runtime_status_and_start_reject_incomplete_browser_payload(tmp_path, monkeypatch):
    monkeypatch.setattr(distribution, "driver_ready", lambda: True)
    monkeypatch.setattr(distribution, "verify_browser_runtime", lambda **kw: (False, "Incomplete"))
    target = _selection(tmp_path)
    check = BrowserRuntime().status(data_dir=tmp_path)
    assert check.package_installed and not check.browser_downloaded
    assert check.provider == "playwright"
    assert check.package_version == distribution.PLAYWRIGHT_VERSION
    assert "Incomplete" in check.repair and "install-browser" in check.repair
    with pytest.raises(ValidationError) as exc:
        await BrowserRuntime().start_session(**target)
    assert exc.value.data["repair"] == check.repair
    assert not target["profile_dir"].exists()


async def test_busy_owner_survives_health_failure_and_fences_takeover(tmp_path, monkeypatch):
    args = _selection(tmp_path)
    path = args["state_file"]
    path.parent.mkdir(parents=True)
    owner = _owner()
    owner.publish(path)
    assert path.stat().st_mode & 0o777 == 0o600
    assert owner.token not in repr(owner)
    probe = AsyncMock(side_effect=ValueError("busy"))
    monkeypatch.setattr(ipc, "request", probe)
    with runtime._lease(path):
        fresh = BrowserRuntime()
        state = (await fresh.discover_sessions(project_id=4, data_dir=tmp_path))[owner.session_ref]
        assert state.owned and not state.healthy and state.status == "failed"
        for key in ("main", "other"):
            with pytest.raises(ConflictError) as exc:
                await fresh.start_session(**_selection(tmp_path, key))
            assert exc.value.data["owner_session_ref"] == owner.session_ref
            assert not exc.value.data["owner_healthy"]
        with pytest.raises(ConflictError):
            await fresh.stop_session(**args)
        assert fresh.project_busy(project_id=4, data_dir=tmp_path)
        assert not fresh.project_busy(project_id=5, data_dir=tmp_path)
        assert ipc.read_owner(path) == owner
    probe.reset_mock()
    # An abandoned record and a reused PID without the profile lock never confer ownership.
    assert not (await fresh.inspect_session(**args)).owned
    assert (await fresh.stop_session(**args)).status == "stale"
    probe.assert_not_called()


async def test_shutdown_acknowledgement_is_not_retirement(tmp_path, monkeypatch):
    args = _selection(tmp_path)
    path = args["state_file"]
    path.parent.mkdir(parents=True)
    owner = _owner()
    owner.publish(path)
    reply = AsyncMock(return_value="closing")
    monkeypatch.setattr(ipc, "request", reply)
    monkeypatch.setattr(runtime, "_STOP_TIMEOUT_SECONDS", 0)
    with runtime._lease(path):
        with pytest.raises(ConflictError, match="shutdown incomplete"):
            await BrowserRuntime().stop_session(**args)
        assert ipc.read_owner(path) == owner
        assert BrowserRuntime().project_busy(project_id=4, data_dir=tmp_path)
        reply.assert_awaited_once_with(owner, "stop", timeout=8)


def _legacy_marker(root: Path, started_at: str) -> Path:
    marker = root / "browser-state/gstack/project-4/saved/prior/.gstack/browse.json"
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(
        json.dumps(
            {
                "pid": os.getpid(),
                "port": 32123,
                "startedAt": started_at,
                "serverPath": str(root / "moved StackOS.app/Contents/Resources/browse"),
                "token": "fixture-only",
            }
        )
    )
    return marker


async def test_legacy_browser_blocks_launch_stop_and_cleanup_without_mutation(tmp_path):
    args = _selection(tmp_path)
    directory = args["profile_dir"]
    assert directory == tmp_path / "browser-profiles/playwright-chromium/project-4/saved"
    directory.mkdir(parents=True)
    sentinel = directory / "sentinel"
    sentinel.write_text("retain")
    old = _legacy_marker(tmp_path, datetime.now(UTC).isoformat())
    original = old.read_bytes()
    current = BrowserRuntime()
    assert current.project_busy(project_id=4, data_dir=tmp_path)
    for action in (current.start_session, current.stop_session):
        with pytest.raises(ConflictError, match="Close the old browser normally") as exc:
            await action(**args)
        assert "fixture-only" not in repr(exc.value.data)
    assert sentinel.read_text() == "retain" and old.read_bytes() == original
    # Even a proven stale browser server does not invalidate Chromium's own lock.
    _legacy_marker(tmp_path, "2000-01-01T00:00:00.000Z")
    (directory / "SingletonLock").symlink_to(f"fixture-{os.getpid()}")
    assert current.project_busy(project_id=4, data_dir=tmp_path)
    with pytest.raises(ConflictError):
        await current.start_session(**args)


async def test_legacy_reused_pid_is_not_an_owner_unless_identity_is_uncertain(
    tmp_path, monkeypatch
):
    args = _selection(tmp_path)
    old = _legacy_marker(tmp_path, "2000-01-01T00:00:00.000Z")
    original = old.read_bytes()
    current = BrowserRuntime()
    assert not current.project_busy(project_id=4, data_dir=tmp_path)
    assert "reopen" in (await current.inspect_session(**args)).repair
    assert (await current.stop_session(**args)).status == "stale"
    assert old.read_bytes() == original
    monkeypatch.setattr(runtime, "_legacy_start_stamp", Mock(side_effect=PermissionError))
    assert current.project_busy(project_id=4, data_dir=tmp_path)
    with pytest.raises(ConflictError, match="Close the old browser normally"):
        await current.start_session(**args)
    assert old.read_bytes() == original


async def test_untrusted_profile_path_cannot_redirect_storage(tmp_path, prepared):
    args = _selection(tmp_path)
    directory = args["profile_dir"]
    target = tmp_path / "unrelated"
    target.mkdir()
    directory.parent.mkdir(parents=True)
    directory.symlink_to(target)
    with pytest.raises(ValidationError, match="managed storage"):
        await BrowserRuntime().start_session(**args)
    assert not list(target.iterdir())


async def test_same_profile_start_race_launches_once_and_reuses_after_restart(
    tmp_path, monkeypatch, prepared
):
    args = _selection(tmp_path)
    owner = _owner()
    path = args["state_file"]
    # Both legacy and prior Playwright markers can contain the new worker's recycled PID.
    _legacy_marker(tmp_path, "2000-01-01T00:00:00Z")
    path.parent.mkdir(parents=True)
    _owner().publish(path)
    worker_fds = []

    def launch(root, ref, lease):
        assert root == tmp_path and ref == owner.session_ref
        worker_fds.append(os.dup(lease.fileno()))
        # Simulate publication on the next event loop turn, after the parent closes its fd.
        asyncio.get_running_loop().call_soon(owner.publish, path)
        return SimpleNamespace(pid=owner.pid, poll=lambda: None)

    monkeypatch.setattr(runtime, "_launch", launch)
    health = AsyncMock(return_value="ready")
    monkeypatch.setattr(ipc, "request", health)
    admit = Mock()
    try:
        first, second = await asyncio.gather(
            *(BrowserRuntime().start_session(**args, admit=admit) for _ in range(2))
        )
        assert first == second and first.healthy and first.instance_id == owner.instance_id
        assert len(worker_fds) == 1
        admit.assert_called_once_with()
        with pytest.raises(ConflictError) as exc:
            await BrowserRuntime().start_session(**_selection(tmp_path, "other"))
        assert exc.value.data["owner_healthy"]
        assert "--tab-id" in exc.value.data["repair"]
        assert exc.value.data["owner_session_ref"] == owner.session_ref
        health.reset_mock()
        wrong = await BrowserRuntime().stop_session(**_selection(tmp_path, "other"))
        assert not wrong.owned
        health.assert_not_called()
        assert ipc.read_owner(path) == owner
    finally:
        for fd in worker_fds:
            os.close(fd)


def test_worker_is_detached_and_does_not_inherit_browser_controls_or_secrets(tmp_path, monkeypatch):
    popen = Mock()
    monkeypatch.setattr(runtime.subprocess, "Popen", popen)
    for key in ("STACKOS_TOKEN", "BROWSE_STATE_FILE", "PLAYWRIGHT_NODEJS_PATH", "NODE_OPTIONS"):
        monkeypatch.setenv(key, "ambient-sentinel")
    with runtime._lease(tmp_path / "owner.json") as lease:
        runtime._launch(tmp_path, _owner().session_ref, lease)
        kwargs = popen.call_args.kwargs
        assert kwargs["start_new_session"]
        assert kwargs["pass_fds"] == (lease.fileno(),)
        assert "ambient-sentinel" not in str(popen.call_args)
        assert "stackos.browser.worker" in popen.call_args.args[0]


async def test_real_ipc_validates_identity_serializes_commands_and_redacts_errors(tmp_path):
    with tempfile.TemporaryDirectory(dir=ipc.SOCKET_ROOT, prefix=ipc.SOCKET_PREFIX) as temp:
        owner = _owner(Path(temp).name)
        entered = asyncio.Event()
        release = asyncio.Event()
        calls = []

        async def execute(argv, *, cwd):
            calls.append((argv, cwd))
            if argv == ["fail"]:
                raise Error("private-browser-fixture")
            entered.set()
            await release.wait()
            return "multiline\noutput"

        context = Mock()
        context.browser.is_connected.return_value = True
        worker = Worker(owner, context, SimpleNamespace(execute=execute))
        server = await asyncio.start_unix_server(worker.client, owner.endpoint)
        async with server:
            for wrong in (
                replace(owner, session_ref="browser-session:project-5:saved:main"),
                replace(owner, token=secrets.token_hex(32)),
                replace(owner, pid=owner.pid + 1),
            ):
                with pytest.raises(ValueError):
                    await ipc.request(wrong, "execute", argv=["wrong"], timeout=3, cwd=tmp_path)
            assert not calls
            selected = ["snapshot", "--tab-id", "2"]
            task = asyncio.create_task(
                ipc.request(owner, "execute", argv=selected, timeout=5, cwd=tmp_path)
            )
            try:
                await asyncio.wait_for(entered.wait(), timeout=3)
                assert await ipc.request(owner, "health", timeout=2) == "ready"
                for op in ("execute", "stop"):
                    with pytest.raises(ValueError, match="busy"):
                        await ipc.request(owner, op, argv=["second"], timeout=2, cwd=tmp_path)
            finally:
                release.set()
                assert await task == "multiline\noutput"
            with pytest.raises(ValueError, match="Playwright") as exc:
                await ipc.request(owner, "execute", argv=["fail"], timeout=3, cwd=tmp_path)
            assert "private-browser-fixture" not in str(exc.value)
            assert calls == [(selected, tmp_path), (["fail"], tmp_path)]
            assert await ipc.request(owner, "stop", timeout=2) == "closing"
            assert worker.stopping.is_set()


async def test_worker_deadline_cancels_batch_and_releases_session_without_retry(
    tmp_path, monkeypatch
):
    monkeypatch.setattr("stackos.browser.worker._COMMAND_TIMEOUT_SECONDS", 0.05)
    pending = asyncio.get_running_loop().create_future()
    page = Mock(url="about:blank")
    page.is_closed.return_value = False

    async def unresolved(_expression):
        return await pending

    page.evaluate = AsyncMock(side_effect=unresolved)
    context = Mock(pages=[page])
    context.browser.is_connected.return_value = True
    with tempfile.TemporaryDirectory(dir=ipc.SOCKET_ROOT, prefix=ipc.SOCKET_PREFIX) as temp:
        owner = _owner(Path(temp).name)
        worker = Worker(owner, context, BrowserCommands(context, instance_id=owner.instance_id))
        server = await asyncio.start_unix_server(worker.client, owner.endpoint)
        async with server:
            tabs = await ipc.request(owner, "execute", argv=["tabs"], cwd=tmp_path, timeout=2)
            pin = tabs.split("*")[0]
            assert pin.isdecimal() and tabs == f"{pin}* about:blank"
            batch = ["chain", '[["js","pending-fixture"],["click","button"]]', "--tab-id", pin]
            try:
                with pytest.raises(ValueError, match=r"timed out.*Verify page state") as exc:
                    await ipc.request(owner, "execute", argv=batch, cwd=tmp_path, timeout=2)
                assert "pending-fixture" not in str(exc.value)
                assert pending.cancelled()
            finally:
                pending.cancel()
            page.evaluate.assert_awaited_once_with("pending-fixture")
            page.locator.assert_not_called()
            assert not worker.stopping.is_set()
            assert await ipc.request(owner, "health", timeout=2) == "ready"
            assert (
                await ipc.request(owner, "execute", argv=["tabs"], cwd=tmp_path, timeout=2) == tabs
            )
            assert await ipc.request(owner, "stop", timeout=2) == "closing"
            assert worker.stopping.is_set()
