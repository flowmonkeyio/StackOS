"""Command contract without launching a browser or touching a saved user profile."""

from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest

from stackos.browser.commands import BrowserCommands


def _page():
    page = Mock(url="about:blank")
    page.is_closed.return_value = False
    page.set_viewport_size = AsyncMock()
    page.viewport_size = {"width": 800, "height": 600}
    page.screenshot = AsyncMock(return_value=b"png")
    page.locator.return_value.aria_snapshot = AsyncMock(
        return_value='- heading "Start" [ref=e1]\n- button "Go" [ref=e2]'
    )
    page.locator.return_value.click = AsyncMock()
    return page


@pytest.fixture
def browser():
    return BrowserCommands(Mock(pages=[_page(), _page()]), instance_id="0" * 64)


async def test_pinned_command_never_redirects_to_another_tab(browser):
    first, second = browser.context.pages
    assert await browser.execute(["tabs"]) == "1* about:blank\n2 about:blank"
    browser.context.on.call_args.args[1](second)
    first.on.call_args_list[-1].args[1](first)
    third = _page()
    browser.context.on.call_args.args[1](third)
    assert await browser.execute(["tabs"]) == "2* about:blank\n3 about:blank"
    with pytest.raises(ValueError, match="closed tab"):
        await browser.execute(["click", "button", "--tab-id", "1"])
    second.locator.assert_not_called()
    third.locator.assert_not_called()


async def test_previous_worker_handles_cannot_act_on_reopened_profile(browser):
    tab = (await browser.execute(["tabs"])).split("*")[0]
    ref = (await browser.execute(["snapshot", "-i"])).split()[-1]
    page = _page()
    reopened = BrowserCommands(Mock(pages=[page]), instance_id="f" * 64)
    new_tab = (await reopened.execute(["tabs"])).split("*")[0]
    new_ref = (await reopened.execute(["snapshot", "-i"])).split()[-1]
    with pytest.raises(ValueError, match="closed tab"):
        await reopened.execute(["click", "button", "--tab-id", tab])
    with pytest.raises(ValueError, match="Stale"):
        await reopened.execute(["click", ref, "--tab-id", new_tab])
    page.locator.return_value.click.assert_not_awaited()
    await reopened.execute(["click", new_ref, "--tab-id", new_tab])
    page.locator.return_value.click.assert_awaited_once()


async def test_reference_is_scoped_to_tab_and_current_document(browser):
    first, second = browser.context.pages
    assert await browser.execute(["snapshot", "-i"]) == '- button "Go" @e1'
    assert await browser.execute(["snapshot", "-i", "--tab-id", "2"]) == '- button "Go" @e2'
    with pytest.raises(ValueError, match="Stale"):
        await browser.execute(["click", "@e1", "--tab-id", "2"])
    second.locator.return_value.click.assert_not_awaited()
    await browser.execute(["click", "@e1"])
    first.locator.assert_called_with("aria-ref=e2")
    assert await browser.execute(["snapshot", "-i", "-D"]) == ""
    first.on.call_args_list[0].args[1](first.main_frame)
    with pytest.raises(ValueError, match="Stale"):
        await browser.execute(["click", "@e1"])
    assert "@e1" not in await browser.execute(["snapshot"])


@pytest.mark.parametrize(
    "args",
    [
        ["click", "a", "--tab-id", "2", "--tab-id", "1"],
        ["goto", "file:///private/file"],
        ["goto", "https://abc@invalid.test"],
        ["snapshot", "--help"],
        ["snapshot", "-d", "0"],
        ["chain", '[["click","a"],["click","button","--tab-id","2"]]'],
        ["chain", '[["chain","[]"]]'],
        ["chain", "not json"],
        ["closetab", "1", "--tab-id", "2"],
        ["unknown"],
    ],
)
async def test_unsupported_input_fails_before_page_actions(browser, args):
    with pytest.raises(ValueError):
        await browser.execute(args)
    for page in browser.context.pages:
        page.locator.assert_not_called()
        page.goto.assert_not_called()


async def test_partial_batch_never_replays_prior_mutations(browser):
    first = browser.context.pages[0]
    with pytest.raises(ValueError, match="step 2"):
        await browser.execute(["chain", '[["click","button"],["bad"],["click","button"]]'])
    first.locator.return_value.click.assert_awaited_once()


async def test_capture_root_privacy_and_existing_evidence(browser, tmp_path: Path):
    dest = tmp_path / "screen.png"
    assert await browser.execute(["screenshot", "screen.png"], cwd=tmp_path) == str(dest)
    assert dest.read_bytes() == b"png"
    assert dest.stat().st_mode & 0o077 == 0
    with pytest.raises(FileExistsError):
        await browser.execute(["screenshot", "screen.png"], cwd=tmp_path)
    with pytest.raises(ValueError, match="directory"):
        await browser.execute(["screenshot", "/etc/stackos-test.png"], cwd=tmp_path)


async def test_capture_interruption_restores_viewport(browser, tmp_path: Path):
    first = browser.context.pages[0]
    first.screenshot.side_effect = RuntimeError("interrupted")
    with pytest.raises(RuntimeError):
        await browser.execute(["responsive", "layout"], cwd=tmp_path)
    first.set_viewport_size.assert_awaited_with(first.viewport_size)
