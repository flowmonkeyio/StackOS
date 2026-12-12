"""Large snapshot comparisons should not monopolize the Playwright worker."""

import asyncio
import difflib
import re
import threading
from unittest.mock import AsyncMock, Mock

import pytest

from stackos.browser import tab
from stackos.browser.commands import BrowserCommands
from stackos.browser.ipc import WorkerState
from stackos.browser.worker import Worker


def _worker():
    page = Mock()
    page.is_closed.return_value = False
    snapshot = page.locator.return_value.aria_snapshot = AsyncMock()
    context = Mock(pages=[page])
    context.browser.is_connected.return_value = True
    commands = BrowserCommands(context, instance_id="0" * 64)
    owner = WorkerState("browser-session:project-1:test:main", 1, "unused", "test")
    return Worker(owner, context, commands), snapshot


def _apply(before: list[str], patch: str) -> list[str]:
    headers = patch.splitlines()
    assert headers[:2] == ["--- previous", "+++ current"]
    after = []
    pos = 0
    for line in headers[2:]:
        if line.startswith("@@"):
            match = re.fullmatch(r"@@ -(\d+),(\d+) \+(\d+),(\d+) @@", line)
            assert match
            old, removed, new, added = map(int, match.groups())
            start = old - bool(removed)
            after.extend(before[pos:start])
            pos = start
            assert new - bool(added) == len(after)
            old_end, new_end = pos + removed, len(after) + added
        else:
            assert line[0] in " +-"
            if line[0] != "+":
                assert before[pos] == line[1:]
                pos += 1
            if line[0] != "-":
                after.append(line[1:])
    assert (pos, len(after)) == (old_end, new_end)
    return after + before[pos:]


async def test_large_snapshot_diff_skips_quadratic_matching_and_preserves_refs(monkeypatch):
    worker, snapshot = _worker()

    def no_large_match(*args, **kwargs):
        pytest.fail("SequenceMatcher can block worker health on alternating changes")

    monkeypatch.setattr(difflib, "SequenceMatcher", no_large_match)
    rows = [f'- button "item {i}" [ref=e{i}]' for i in range(1, 6001)]
    snapshot.return_value = "\n".join(rows)
    command = ["snapshot", "-i", "-D"]
    previous = (await worker.commands.execute(command)).splitlines()
    assert len(previous) == 6000
    rows[::2] = [row.replace("item", "new") for row in rows[::2]]
    snapshot.return_value = "\n".join(rows)
    current = _apply(previous, await worker.commands.execute(command))
    assert current == [
        line.replace("item", "new") if i % 2 == 0 else line for i, line in enumerate(previous)
    ]
    assert await worker.commands.execute(command) == ""
    rows[3] = rows[3].replace("item", "sparse")
    rows[-1] = rows[-1].replace("item", "sparse")
    snapshot.return_value = "\n".join(rows)
    sparse = await worker.commands.execute(command)
    assert len(sparse.splitlines()) <= 20
    expected = current.copy()
    for index in (3, -1):
        expected[index] = current[index].replace("item", "sparse")
    assert _apply(current, sparse) == expected
    current = expected
    snapshot.return_value = "\n".join(rows[:3000] + rows[3002:])
    patch = await worker.commands.execute(command)
    assert len(patch.splitlines()) <= 11
    assert _apply(current, patch) == current[:3000] + current[3002:]
    snapshot.return_value = ""
    assert _apply(current[:3000] + current[3002:], await worker.commands.execute(command)) == []


async def test_small_snapshot_keeps_standard_diff():
    worker, snapshot = _worker()
    snapshot.return_value = '- button "Save" [ref=e1]'
    assert await worker.commands.execute(["snapshot"]) == '- button "Save" @e1'
    snapshot.return_value = '- button "Saved" [ref=e1]'
    assert await worker.commands.execute(["snapshot", "-D"]) == (
        '--- previous\n+++ current\n@@ -1 +1 @@\n-- button "Save" @e1\n+- button "Saved" @e1'
    )


async def test_worker_serves_health_during_diff_and_cancellation_keeps_previous_baseline(
    monkeypatch, tmp_path
):
    worker, snapshot = _worker()
    auth = {"session_ref": worker.owner.session_ref, "token": worker.owner.token}
    command = {**auth, "operation": "execute", "argv": ["snapshot", "-D"], "cwd": str(tmp_path)}
    snapshot.return_value = "old"
    assert await worker.dispatch(command) == "old"
    snapshot.return_value = "\n".join(f"- button {i} [ref=e{i}]" for i in range(1, 6001))
    entered = asyncio.Event()
    release = threading.Event()
    loop = asyncio.get_running_loop()
    main = threading.get_ident()
    compare = tab._large_snapshot_diff

    def pause(before, after):
        assert threading.get_ident() != main
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(5)
        return compare(before, after)

    monkeypatch.setattr(tab, "_large_snapshot_diff", pause)
    task = asyncio.create_task(worker.dispatch(command))
    try:
        await asyncio.wait_for(entered.wait(), 3)
        assert await worker.dispatch({**auth, "operation": "health"}) == "ready"
        with pytest.raises(ValueError, match="busy"):
            await worker.dispatch(command)
        page = worker.context.pages[0]
        page.on.call_args_list[0].args[1](page.main_frame)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    finally:
        release.set()
    with pytest.raises(ValueError, match="Stale"):
        await worker.commands.execute(["click", "@e1"])
    monkeypatch.setattr(tab, "_large_snapshot_diff", compare)
    current = _apply(["old"], await worker.dispatch(command))
    assert current[0] == "- button 1 @e6001"
    assert current[-1] == "- button 6000 @e12000"
