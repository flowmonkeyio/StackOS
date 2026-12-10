"""Atomic private-file writers enforcing mode 0600 via exclusive temp file.

Uses an exclusive temporary file, fsync, and os.replace for atomic publication.
"""

from __future__ import annotations

import contextlib
import os
import secrets
import tempfile
from pathlib import Path

_PRIVATE_DIR_MODE = 0o700
_PRIVATE_FILE_MODE = 0o600


def _ensure_private_parent_dir(parent: Path) -> None:
    """Create ``parent`` if missing and restrict it to 0700 (skipping shared /tmp)."""
    parent.mkdir(parents=True, exist_ok=True, mode=_PRIVATE_DIR_MODE)
    resolved_parent = parent.resolve()
    shared_tmp = Path(tempfile.gettempdir()).resolve()
    if resolved_parent == shared_tmp:
        return
    try:
        info = os.stat(parent)
    except OSError:
        return
    if info.st_uid == os.getuid():
        os.chmod(parent, _PRIVATE_DIR_MODE)


def write_private_bytes(path: Path, data: bytes) -> None:
    """Atomically write ``data`` to ``path`` with mode 0600 via temp file + fsync + replace."""
    target = Path(path)
    parent = target.parent
    _ensure_private_parent_dir(parent)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    tmp_path: Path | None = None
    for _ in range(16):
        candidate = parent / f".{target.name}.{secrets.token_hex(8)}.tmp"
        try:
            fd = os.open(candidate, flags, _PRIVATE_FILE_MODE)
        except FileExistsError:
            continue
        tmp_path = candidate
        break
    else:
        raise FileExistsError(f"unable to allocate private temporary file in {parent}")

    try:
        os.fchmod(fd, _PRIVATE_FILE_MODE)
        with os.fdopen(fd, "wb") as stream:
            fd = -1
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_path, target)
        tmp_path = None
    finally:
        if fd >= 0:
            os.close(fd)
        if tmp_path is not None:
            with contextlib.suppress(FileNotFoundError):
                tmp_path.unlink()


def write_private_text(path: Path, text: str, *, encoding: str = "utf-8") -> None:
    """Atomically write UTF-8 text to ``path`` with mode 0600."""
    write_private_bytes(path, text.encode(encoding))


__all__ = ["write_private_bytes", "write_private_text"]
