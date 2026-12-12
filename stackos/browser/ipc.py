"""Private, single-request transport between a local client and a browser worker."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import socket
import stat
import struct
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

# sockaddr_un paths on macOS are shorter than many user data directories.
SOCKET_ROOT = Path("/tmp")
SOCKET_PREFIX = "stackos-browser-"
MAX_REPLY = 32 * 1024 * 1024
UNAVAILABLE = "Browser worker unavailable. Check browser.session.status before continuing."


@dataclass(frozen=True)
class WorkerState:
    session_ref: str
    pid: int
    directory: str
    token: str = field(repr=False)

    @property
    def instance_id(self) -> str:
        """A public generation identifier prevents rebinding a command across restarts."""
        return hashlib.sha256(self.token.encode()).hexdigest()

    @property
    def endpoint(self) -> Path:
        return SOCKET_ROOT / self.directory / "control.sock"

    def publish(self, path: Path) -> None:
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as stream:
            json.dump(asdict(self), stream)
        temporary = Path(stream.name)
        try:
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def read_owner(path: Path) -> WorkerState | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd) as stream:
            info = os.fstat(fd)
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_uid != os.getuid()
                or info.st_mode & 0o077
                or info.st_size > 4096
            ):
                return None
            owner = WorkerState(**json.load(stream))
        if (
            type(owner.pid) is int
            and 0 < owner.pid <= 2**31 - 1
            and isinstance(owner.session_ref, str)
            and re.fullmatch(r"stackos-browser-[\w-]+", owner.directory)
            and re.fullmatch("[0-9a-f]{64}", owner.token)
        ):
            return owner
    except (OSError, TypeError, ValueError):
        pass
    return None


def _peer_pid(sock: socket.socket) -> int:
    if sys.platform == "darwin":
        # Darwin SOL_LOCAL / LOCAL_PEERPID are not exposed by Python's socket module.
        return sock.getsockopt(0, 2)
    credentials = sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
    return struct.unpack("3i", credentials)[0]


def encode(message: dict[str, Any]) -> bytes:
    return json.dumps(message, separators=(",", ":")).encode() + b"\n"


async def request(
    owner: WorkerState,
    operation: str,
    *,
    timeout: float,
    argv: list[str] | None = None,
    cwd: Path | None = None,
) -> str:
    """Make one call. An interrupted command may have run and must never be replayed."""
    try:
        directory = owner.endpoint.parent.lstat()
        if (
            not stat.S_ISDIR(directory.st_mode)
            or directory.st_uid != os.getuid()
            or directory.st_mode & 0o077
            or not stat.S_ISSOCK(owner.endpoint.lstat().st_mode)
        ):
            raise ValueError(UNAVAILABLE)
        async with asyncio.timeout(timeout):
            reader, writer = await asyncio.open_unix_connection(owner.endpoint, limit=MAX_REPLY)
            try:
                if _peer_pid(writer.get_extra_info("socket")) != owner.pid:
                    raise ValueError(UNAVAILABLE)
                writer.write(
                    encode(
                        {
                            "session_ref": owner.session_ref,
                            "token": owner.token,
                            "operation": operation,
                            "argv": argv,
                            "cwd": str(cwd) if cwd is not None else None,
                        }
                    )
                )
                await writer.drain()
                reply = json.loads(await reader.readline())
            finally:
                writer.close()
                await writer.wait_closed()
    except (OSError, ValueError, TypeError) as exc:
        raise ValueError(UNAVAILABLE) from exc
    if not isinstance(reply, dict) or not isinstance(reply.get("output"), str):
        raise ValueError(UNAVAILABLE)
    if reply.get("ok") is not True:
        raise ValueError(reply["output"])
    return reply["output"]
