"""One detached process owns one visible Chromium profile until graceful shutdown."""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import secrets
import signal
import sys
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

from stackos.browser import distribution, ipc
from stackos.browser.runtime import browser_profile_dir, owner_file

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext

    from stackos.browser.commands import BrowserCommands

# Expire the entire command, including a chain, before the CLI's 120s reply deadline.
_COMMAND_TIMEOUT_SECONDS = 100.0


class Worker:
    def __init__(
        self, owner: ipc.WorkerState, context: BrowserContext, commands: BrowserCommands
    ) -> None:
        self.owner = owner
        self.context = context
        self.commands = commands
        self.stopping = asyncio.Event()
        self.serial = asyncio.Lock()
        context.on("close", lambda *_: self.stopping.set())

    async def dispatch(self, message: dict[str, Any]) -> str:
        token = message.get("token")
        if (
            message.get("session_ref") != self.owner.session_ref
            or not isinstance(token, str)
            or not token.isascii()
            or not secrets.compare_digest(token, self.owner.token)
        ):
            raise ValueError("Browser session identity mismatch.")
        operation = message.get("operation")
        if operation == "health":
            # Page navigation and an unresponsive selected tab do not poison browser health.
            browser = self.context.browser
            if self.stopping.is_set() or browser is None or not browser.is_connected():
                raise ValueError(ipc.UNAVAILABLE)
            return "ready"
        if self.stopping.is_set() or self.serial.locked():
            raise ValueError("Browser busy. Inspect its status before continuing.")
        async with self.serial:
            if operation == "stop":
                self.stopping.set()
                return "closing"
            args, cwd = message.get("argv"), message.get("cwd")
            if (
                operation != "execute"
                or not isinstance(args, list)
                or not all(isinstance(item, str) for item in args)
                or not isinstance(cwd, str)
                or not Path(cwd).is_absolute()
                or not Path(cwd).is_dir()
            ):
                raise ValueError("Invalid browser command or working directory.")
            try:
                async with asyncio.timeout(_COMMAND_TIMEOUT_SECONDS):
                    return await self.commands.execute(args, cwd=Path(cwd))
            except TimeoutError as exc:
                # An action already dispatched to the page may still take effect.
                raise ValueError(
                    "Browser command timed out. Verify page state before retrying."
                ) from exc

    async def client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        from playwright.async_api import Error

        try:
            try:
                raw = await asyncio.wait_for(reader.readline(), timeout=5)
                message = json.loads(raw)
                if not isinstance(message, dict):
                    raise ValueError("Invalid browser request.")
                result = await self.dispatch(message)
                reply = ipc.encode({"ok": True, "output": result})
                if len(reply) >= ipc.MAX_REPLY:
                    raise ValueError("Browser result too large. Narrow the request.")
            except ValueError as exc:
                reply = ipc.encode({"ok": False, "output": str(exc)})
            except Error:
                reply = ipc.encode(
                    {
                        "ok": False,
                        "output": "Playwright command failed. Check the selected tab and page.",
                    }
                )
            except Exception:
                # Upstream exception details can include URLs, input values and local paths.
                reply = ipc.encode({"ok": False, "output": "Browser command failed."})
            writer.write(reply)
            await writer.drain()
        except OSError:
            # Losing the caller must never cause a second attempt.
            pass
        finally:
            writer.close()
            with suppress(OSError):
                await writer.wait_closed()

    async def serve(self, path: Path) -> None:
        server = await asyncio.start_unix_server(
            self.client, self.owner.endpoint, limit=2 * 1024 * 1024
        )
        async with server:
            self.owner.publish(path)
            try:
                await self.stopping.wait()
            finally:
                await self.context.close()
                if ipc.read_owner(path) == self.owner:
                    path.unlink(missing_ok=True)


async def run(data_dir: Path, session_ref: str, lease_fd: int) -> None:
    from playwright.async_api import async_playwright

    from stackos.browser.commands import BrowserCommands
    from stackos.repositories.browser import BrowserRepository

    project_id = BrowserRepository.project_id_from_session_ref(session_ref)
    key = session_ref.split(":")[2]
    path = owner_file(data_dir, project_id=project_id, profile_key=key)
    profile_dir = browser_profile_dir(data_dir, project_id=project_id, profile_key=key)
    # Keep the descriptor until interpreter exit. The driver must not inherit it.
    os.set_inheritable(lease_fd, False)
    if not os.path.samestat(os.fstat(lease_fd), path.with_name("profile.lock").stat()):
        raise ValueError("Invalid browser lease.")
    fcntl.flock(lease_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    executable = distribution.chromium_executable_path(data_dir)
    if executable is None:
        raise ValueError("Chromium is unavailable.")
    async with async_playwright() as playwright:
        context = await playwright.chromium.launch_persistent_context(
            profile_dir,
            executable_path=executable,
            headless=False,
            chromium_sandbox=True,
            no_viewport=True,
            timeout=18_000,
        )
        context.set_default_timeout(10_000)
        context.set_default_navigation_timeout(30_000)
        with tempfile.TemporaryDirectory(dir=ipc.SOCKET_ROOT, prefix=ipc.SOCKET_PREFIX) as tmp:
            owner = ipc.WorkerState(session_ref, os.getpid(), Path(tmp).name, secrets.token_hex(32))
            worker = Worker(owner, context, BrowserCommands(context, instance_id=owner.instance_id))
            for sig in (signal.SIGTERM, signal.SIGINT):
                asyncio.get_running_loop().add_signal_handler(sig, worker.stopping.set)
            await worker.serve(path)


if __name__ == "__main__":
    os.umask(0o077)
    asyncio.run(run(Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])))
