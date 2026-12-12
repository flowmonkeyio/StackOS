"""Tab-local Playwright actions, observations and snapshot references."""

from __future__ import annotations

import argparse
import asyncio
import difflib
import json
import os
import re
import tempfile
from collections import deque
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, Never
from urllib.parse import urlsplit

if TYPE_CHECKING:
    from playwright.async_api import ConsoleMessage, Frame, Locator, Page, Response

_REFERENCE = re.compile(r"\[ref=((?:f\d+)*e\d+)\]")
_CONTROL = re.compile(
    r"^\s*- (?:button|checkbox|combobox|link|listbox|menuitem\w*|option|radio|searchbox|"
    r"slider|spinbutton|switch|tab|textbox|treeitem)\b"
)
# SequenceMatcher takes quadratic time on alternating changed and stable controls.
_MAX_MATCH_LINES = 256


def _large_snapshot_diff(before: list[str], after: list[str]) -> str:
    """Emit linear-time replacement hunks with up to three context lines per edge."""
    shared = min(len(before), len(after))
    first = 0
    while first < shared and before[first] == after[first]:
        first += 1
    tail = 0
    while tail < shared - first and before[-tail - 1] == after[-tail - 1]:
        tail += 1
    patch = ["--- previous", "+++ current"]

    def replace(left: int, old_end: int, new_end: int) -> None:
        start = max(0, left - 3)
        context_end = min(len(before), old_end + 3)
        old_count = context_end - start
        new_count = old_count + new_end - old_end
        patch.append(
            f"@@ -{start + bool(old_count)},{old_count} +{start + bool(new_count)},{new_count} @@"
        )
        patch.extend(" " + line for line in before[start:left])
        patch.extend("-" + line for line in before[left:old_end])
        patch.extend("+" + line for line in after[left:new_end])
        patch.extend(" " + line for line in before[old_end:context_end])

    # When rows still align, leave out stable runs longer than the two context margins.
    if len(before) == len(after):
        end = first + 1
        for i in range(end, len(before) - tail):
            if before[i] != after[i]:
                if i - end > 6:
                    replace(first, end, end)
                    first = i
                end = i + 1
    replace(first, len(before) - tail, len(after) - tail)
    return "\n".join(patch)


class _Options(argparse.ArgumentParser):
    def __init__(self, command: str):
        super().__init__(prog=command, add_help=False, allow_abbrev=False)

    def error(self, message: str) -> Never:
        raise ValueError(f"Invalid {self.prog} arguments. Check --help.")


def _local(cwd: Path, name: str) -> Path:
    path = (cwd / name).resolve()
    roots = (cwd.resolve(), Path(tempfile.gettempdir()).resolve(), Path("/tmp").resolve())
    if not any(path.is_relative_to(root) for root in roots):
        raise ValueError("Use a file in the caller's directory or temporary directory")
    return path


def _save(path: Path, data: bytes) -> str:
    # Evidence is private by default. A page response must never overwrite user files.
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:
        file.write(data)
    return str(path)


def _display(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


class BrowserTab:
    def __init__(self, page: Page, number: int, references: Iterator[int]):
        self.page = page
        self.number = number
        self._references = references
        self._frame: str | None = None
        self._refs: dict[str, str] = {}
        self._baseline = ""
        self._console: deque[tuple[str, str]] = deque(maxlen=200)
        self._network: deque[str] = deque(maxlen=200)
        page.on("framenavigated", self._navigate)
        page.on("console", self._log)
        page.on("response", self._response)

    def _navigate(self, frame: Frame) -> None:
        self._refs.clear()
        if frame == self.page.main_frame:
            self._frame = None

    def _log(self, message: ConsoleMessage) -> None:
        self._console.append((message.type, message.text[:2000]))

    def _response(self, response: Response) -> None:
        url = urlsplit(response.url)
        if url.scheme in {"http", "https"}:
            # Do not retain request bodies, headers, credentials or query parameters.
            self._network.append(
                f"{response.status} {response.request.method} {url.hostname}{url.path[:500]}"
            )

    def _target(self, selector: str) -> Locator:
        if selector.startswith("@"):
            ref = self._refs.get(selector)
            if ref is None:
                raise ValueError("Stale or unknown reference. Snapshot the selected tab again.")
            return self.page.locator(f"aria-ref={ref}")
        if "aria-ref=" in selector:
            raise ValueError("Use the @e reference printed by snapshot")
        if self._frame:
            return self.page.frame_locator(self._frame).locator(selector)
        return self.page.locator(selector)

    async def _snapshot(self, args: list[str]) -> str:
        parser = _Options("snapshot")
        parser.add_argument("-i", "--interactive", action="store_true")
        parser.add_argument("-c", "--compact", action="store_true")
        parser.add_argument("-D", "--diff", action="store_true")
        parser.add_argument("-s", "--scope", default="body")
        parser.add_argument("-d", "--depth", type=int, choices=range(1, 101))
        opts = parser.parse_args(args)
        root = self._target(opts.scope)
        tree = await root.aria_snapshot(mode="ai", depth=opts.depth)
        # Playwright starts numbering independently on each page. Keep the printed
        # labels distinct across tabs while preserving stable refs in snapshot diffs.
        previous_labels = {ref: label for label, ref in self._refs.items()}
        self._refs.clear()

        def remember(match: re.Match[str]) -> str:
            ref = match.group(1)
            label = previous_labels.get(ref) or f"@e{next(self._references)}"
            self._refs[label] = ref
            return label

        lines = []
        for line in tree.splitlines():
            if opts.interactive and not _CONTROL.match(line):
                continue
            if opts.compact and line.lstrip().startswith("- generic "):
                continue
            lines.append(_REFERENCE.sub(remember, line))
        result = "\n".join(lines)
        output = result
        if opts.diff and self._baseline:
            if self._baseline == result:
                return ""
            before = self._baseline.splitlines()
            if max(len(before), len(lines)) > _MAX_MATCH_LINES:
                # Keep health probes responsive. The thread never touches tab state or refs.
                output = await asyncio.to_thread(_large_snapshot_diff, before, lines)
            else:
                output = "\n".join(
                    difflib.unified_diff(before, lines, "previous", "current", lineterm="")
                )
        self._baseline = result
        return output

    async def _screenshot(self, args: list[str], cwd: Path) -> str:
        parser = _Options("screenshot")
        options = parser.add_mutually_exclusive_group()
        options.add_argument("--viewport", action="store_true")
        options.add_argument("--selector")
        parser.add_argument("file")
        opts = parser.parse_args(args)
        path = _local(cwd, opts.file)
        if opts.selector:
            data = await self._target(opts.selector).screenshot()
        else:
            data = await self.page.screenshot(full_page=not opts.viewport)
        return _save(path, data)

    async def _responsive(self, prefix: Path) -> str:
        size = self.page.viewport_size
        if size is None:
            raise ValueError("Set a viewport size before responsive capture")
        paths = []
        try:
            for label, w, h in (
                ("mobile", 375, 812),
                ("tablet", 768, 1024),
                ("desktop", 1280, 720),
            ):
                await self.page.set_viewport_size({"width": w, "height": h})
                paths.append(_save(Path(f"{prefix}-{label}.png"), await self.page.screenshot()))
        finally:
            await self.page.set_viewport_size(size)
        return "\n".join(paths)

    async def run(self, args: list[str], cwd: Path) -> str:
        page = self.page
        match args:
            case ["snapshot", *flags]:
                return await self._snapshot(flags)
            case ["url"]:
                return page.url
            case ["title"]:
                return await page.title()
            case ["back" | "forward" | "reload" as action]:
                navigate = {"back": page.go_back, "forward": page.go_forward, "reload": page.reload}
                await navigate[action](wait_until="domcontentloaded")
                return page.url
            case ["wait", selector]:
                await self._target(selector).wait_for(state="visible")
            case ["frame", selector]:
                if selector != "main":
                    await page.frame_locator(selector).locator("body").wait_for()
                self._frame = None if selector == "main" else selector
                self._refs.clear()
            case ["text" | "html" as command, *targets] if len(targets) <= 1:
                target = self._target(targets[0] if targets else "body")
                return await target.inner_text() if command == "text" else await target.inner_html()
            case ["links"]:
                return _display(
                    await self._target("a[href]").evaluate_all(
                        "els => els.map(a => ({ text:a.innerText, url:a.href }))"
                    )
                )
            case ["forms"]:
                return _display(
                    await self._target("form").evaluate_all(
                        "forms => forms.map(f => ({ method:f.method, fields:[...f.elements]"
                        ".map(e => ({name:e.name, type:e.type})) }))"
                    )
                )
            case ["data", "--jsonld"]:
                return "\n".join(
                    await self._target('script[type="application/ld+json"]').all_text_contents()
                )
            case ["is", "enabled" | "checked" | "visible" as check, selector]:
                target = self._target(selector)
                methods = {
                    "enabled": target.is_enabled,
                    "checked": target.is_checked,
                    "visible": target.is_visible,
                }
                return _display(await methods[check]())
            case ["attrs", selector]:
                return _display(
                    await self._target(selector).evaluate(
                        "e => Object.fromEntries([...e.attributes].filter(a => a.name !== 'value')"
                        ".map(a => [a.name,a.value]))"
                    )
                )
            case ["click" | "dblclick" | "hover" | "check" | "uncheck" as action, selector]:
                await getattr(self._target(selector), action)()
            case ["fill", selector, value]:
                await self._target(selector).fill(value)
            case ["select", selector, value]:
                await self._target(selector).select_option(value)
            case ["press", key]:
                await page.keyboard.press(key)
            case ["type", value]:
                await page.keyboard.type(value)
            case ["scroll", "up" | "down" as direction, *delta] if len(delta) <= 1:
                pixels = int(delta[0]) if delta else 600
                await page.mouse.wheel(0, pixels if direction == "down" else -pixels)
            case ["screenshot", *flags]:
                return await self._screenshot(flags, cwd)
            case ["pdf", name]:
                return _save(_local(cwd, name), await page.pdf())
            case ["responsive", prefix]:
                return await self._responsive(_local(cwd, prefix))
            case ["viewport", size] if re.fullmatch(r"[1-9]\d{1,3}x[1-9]\d{1,3}", size):
                width, height = map(int, size.split("x"))
                await page.set_viewport_size({"width": width, "height": height})
            case ["console", *flags] if set(flags) <= {"--clear", "--errors"}:
                result = "\n".join(
                    f"{kind} {text}"
                    for kind, text in self._console
                    if "--errors" not in flags or kind in {"error", "warning"}
                )
                if "--clear" in flags:
                    self._console.clear()
                return result
            case ["network"] | ["network", "--clear"]:
                result = "\n".join(self._network)
                if len(args) == 2:
                    self._network.clear()
                return result
            case ["js", expression]:
                return _display(await page.evaluate(expression))
            case ["eval", name]:
                script = _local(cwd, name)
                if not script.is_file() or script.suffix not in {".js", ".mjs"}:
                    raise ValueError("Expected a local JavaScript file")
                return _display(await page.evaluate(script.read_text(encoding="utf-8")))
            case ["perf"]:
                return _display(await page.evaluate("performance.getEntriesByType('navigation')"))
            case ["inspect", selector]:
                return _display(await self._target(selector).bounding_box())
            case ["css", selector, prop]:
                return await self._target(selector).evaluate(
                    "(e,prop) => getComputedStyle(e).getPropertyValue(prop)", prop
                )
            case _:
                raise ValueError("Unknown command or invalid arguments. Check --help.")
        return "OK"
