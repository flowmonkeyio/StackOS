"""Agent commands for one visible Playwright context, serialized by the session worker."""

from __future__ import annotations

import json
from itertools import count
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import urlsplit

from .tab import BrowserTab

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext, Page

HELP = """Usage: stackos.browser --session <full-session-ref> COMMAND [args] [--tab-id N]
Session: status | start | stop | restart
Tabs: tabs | newtab [URL] [--json] | tab ID | closetab [ID]
Navigate: goto URL | back | forward | reload | url | title | wait SELECTOR
Read: snapshot [-i] [-c] [-s SELECTOR] [-d DEPTH] [-D] | text [SELECTOR] | html [SELECTOR]
      links | forms | data --jsonld | attrs SELECTOR | is visible|enabled|checked SELECTOR
Act: click|dblclick|hover|check|uncheck SELECTOR | fill|select SELECTOR VALUE | press KEY
     type TEXT | scroll up|down [PIXELS] | frame SELECTOR|main
Inspect: console [--errors] [--clear] | network [--clear] | js EXPRESSION | eval FILE
         perf | inspect SELECTOR | css SELECTOR PROPERTY
Capture: screenshot [--viewport | --selector SELECTOR] FILE.png | pdf FILE.pdf
         viewport WIDTHxHEIGHT | responsive PREFIX
Batch: chain '[["url"],["snapshot","-i"]]' (one tab, stops at the first error)
Use a CSS selector or @e reference from the latest snapshot of this tab.
Use --tab-id to pin a page. An unknown or closed ID fails without selecting another tab.
Files must be inside the caller's directory or a temporary directory."""


def _tab_id(value: str) -> int:
    if not value.isascii() or not value.isdecimal() or not 0 < len(value) <= 16:
        raise ValueError("Expected a numeric tab ID from tabs")
    return int(value)


def _url(value: str) -> str:
    url = urlsplit(value)
    if url.scheme not in {"https", "http"} or not url.hostname or url.username is not None:
        raise ValueError("Provide an absolute HTTP(S) URL without embedded credentials")
    return value


def _batch(raw: str) -> list[list[str]]:
    try:
        steps = json.loads(raw)
    except ValueError as exc:
        raise ValueError("Expected a JSON array of argument arrays") from exc
    if not isinstance(steps, list) or not 1 <= len(steps) <= 50:
        raise ValueError("Expected 1 to 50 commands")
    for step in steps:
        if (
            not isinstance(step, list)
            or not step
            or not all(isinstance(arg, str) for arg in step)
            or "--tab-id" in step
            or step[0] in {"chain", "newtab", "tab", "tabs", "closetab", "stop", "restart", "start"}
        ):
            raise ValueError("Expected page commands on one tab, without nested batches or tab IDs")
    return steps


class BrowserCommands:
    """Tab numbers are allocated once, including for popups. Never renumber on close."""

    def __init__(self, context: BrowserContext, *, instance_id: str):
        self.context = context
        self.tabs: dict[int, BrowserTab] = {}
        # A saved session can reopen under the same ref. Start both counters at a
        # worker-specific offset so old pins and snapshot labels stay stale. Use
        # 52 bits to leave room for increments within JavaScript's safe integers.
        self._next = int(instance_id[:13], 16) + 1
        self._references = count(self._next)
        self._active: int | None = None
        self.context.on("page", self._on_page)
        for page in context.pages:
            self._register(page)

    def _on_page(self, page: Page) -> None:
        self._register(page)

    def _register(self, page: Page) -> int:
        for tab_id, tab in self.tabs.items():
            if tab.page is page:
                return tab_id
        tab_id = self._next
        self._next += 1
        self.tabs[tab_id] = BrowserTab(page, tab_id, self._references)
        page.on("close", lambda _page: self._forget(tab_id))
        if self._active is None:
            self._active = tab_id
        return tab_id

    def _forget(self, tab_id: int) -> None:
        self.tabs.pop(tab_id, None)
        if self._active == tab_id:
            self._active = next(iter(self.tabs), None)

    def _select(self, tab_id: int | None) -> BrowserTab:
        tab_id = self._active if tab_id is None else tab_id
        if tab_id is None or tab_id not in self.tabs or self.tabs[tab_id].page.is_closed():
            raise ValueError("Unknown or closed tab. Check tabs before continuing.")
        return self.tabs[tab_id]

    async def execute(self, argv: list[str], *, cwd: Path | None = None) -> str:
        args = list(argv)
        if not args or args == ["--help"]:
            return HELP
        pin = None
        if "--tab-id" in args:
            index = args.index("--tab-id")
            if args.count("--tab-id") != 1 or index + 2 != len(args):
                raise ValueError("Use one --tab-id N at the end of a command")
            pin = _tab_id(args[index + 1])
            args = args[:index]
            self._select(pin)
        if not args:
            raise ValueError("Expected a command")
        if args[0] in {"tabs", "tab", "newtab"} and pin is not None:
            raise ValueError("Use --tab-id with a page command")
        if args == ["tabs"]:
            return "\n".join(
                f"{key}{'*' if key == self._active else ''} {tab.page.url}"
                for key, tab in self.tabs.items()
            )
        if args[0] == "newtab":
            as_json = args[-1] == "--json"
            if as_json:
                args.pop()
            if len(args) > 2:
                raise ValueError("Use newtab [URL] [--json]")
            url = _url(args[1]) if len(args) == 2 else None
            page = await self.context.new_page()
            key = self._register(page)
            self._active = key
            if url:
                await page.goto(url, wait_until="domcontentloaded")
            return json.dumps({"tabId": key, "url": page.url}) if as_json else f"{key} {page.url}"
        if args[0] == "tab" and len(args) == 2:
            tab = self._select(_tab_id(args[1]))
            await tab.page.bring_to_front()
            self._active = tab.number
            return tab.page.url
        if args[0] == "closetab":
            if len(args) > 2 or (pin is not None and len(args) > 1):
                raise ValueError("Specify only one tab to close")
            tab = self._select(_tab_id(args[1]) if len(args) == 2 else pin)
            await tab.page.close()
            return f"Closed tab {tab.number}"
        tab = self._select(pin)
        steps = _batch(args[1]) if args[0] == "chain" and len(args) == 2 else [args]
        output = []
        for index, step in enumerate(steps, 1):
            if self._select(tab.number) is not tab:
                raise ValueError("Selected page changed")
            try:
                if step[0] == "goto" and len(step) == 2:
                    await tab.page.goto(_url(step[1]), wait_until="domcontentloaded")
                    value = tab.page.url
                else:
                    value = await tab.run(step, cwd or Path.cwd())
            except Exception as exc:
                if args[0] != "chain":
                    raise
                raise ValueError(
                    f"Batch failed at step {index}. Check page state before retrying."
                ) from exc
            output.append(value)
        return json.dumps(output, ensure_ascii=False) if args[0] == "chain" else output[0]
