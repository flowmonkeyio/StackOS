"""Read-only Playwright browser distribution checks shared by install and launch."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import stat
from importlib import metadata
from pathlib import Path

PLAYWRIGHT_VERSION = "1.66.0"
BROWSER_RUNTIME_REPAIR = (
    "Connect to the internet and run `stackos install-browser` "
    "or choose Service > Install or Repair in StackOS."
)
# Playwright's mac-arm64 chromium --no-shell install includes FFmpeg.
# Pin the actual extracted payloads, including symlinks and browser frameworks.
_CHROMIUM = "chromium-1259"
_FFMPEG = "ffmpeg-1013"
_TREE_DIGESTS = {
    _CHROMIUM: "3ac7525117888824ea7e0166bcf5e6bc71a6a9b8e72fc6ff8f267c9436b68512",
    _FFMPEG: "05a27d3c7ce42b6ca4410255cff4994ce9db51966978876347dc77998b0f68c0",
}
_CONTENTS = Path(_CHROMIUM) / "chrome-mac-arm64" / "Google Chrome for Testing.app" / "Contents"
_EXECUTABLE = _CONTENTS / "MacOS" / "Google Chrome for Testing"
_FRAMEWORK = (
    _CONTENTS
    / "Frameworks"
    / "Google Chrome for Testing Framework.framework"
    / "Google Chrome for Testing Framework"
)


def browser_runtime_root(data_dir: Path | None = None) -> Path:
    """Use a separate tree from any running legacy browser or saved profile."""
    if data_dir is None:
        from stackos.config import get_settings

        data_dir = get_settings().data_dir
    return Path(data_dir) / "playwright-browsers"


def driver_ready() -> bool:
    """Read the wheel metadata without loading Playwright or starting Node."""
    try:
        package = metadata.distribution("playwright")
        driver = Path(str(package.locate_file("playwright/driver")))
        node = driver / "node"
        if (
            package.version != PLAYWRIGHT_VERSION
            or not node.is_file()
            or not os.access(node, os.X_OK)
        ):
            return False
        manifest = driver / "package" / "browsers.json"
        browsers = json.loads(manifest.read_text(encoding="utf-8"))["browsers"]
        revisions = {f"{item['name']}-{item['revision']}" for item in browsers}
        return _TREE_DIGESTS.keys() <= revisions and (driver / "package" / "cli.js").is_file()
    except (metadata.PackageNotFoundError, OSError, KeyError, ValueError, TypeError):
        return False


def browser_tree_digest(root: Path) -> str:
    """Hash extracted paths, files and link targets, independent of staging location."""
    digest = hashlib.sha256()
    for entry in sorted(root.rglob("*")):
        if entry.is_symlink():
            content = b"link:" + os.fsencode(entry.readlink())
        elif entry.is_file():
            with entry.open("rb") as handle:
                content = hashlib.file_digest(handle, "sha256").digest()
        else:
            continue
        digest.update(os.fsencode(entry.relative_to(root)) + b"\0" + content + b"\0")
    return digest.hexdigest()


def verify_runtime_at(root: Path, *, deep: bool = False) -> tuple[bool, str]:
    """Check the selected layout, hashing the entire tree at install and repair."""
    if not driver_ready():
        return False, "The matching Playwright driver is missing. Repair the StackOS installation."
    try:
        if root.is_symlink() or not root.is_dir():
            return False, "Chromium is not installed."
        for name, expected in _TREE_DIGESTS.items():
            directory = root / name
            if directory.is_symlink() or not (directory / "INSTALLATION_COMPLETE").is_file():
                return False, "The Playwright browser download is incomplete."
            if deep and browser_tree_digest(directory) != expected:
                return False, "Playwright browser files failed checksum verification."
        for entry in (_EXECUTABLE, _FRAMEWORK, Path(_FFMPEG) / "ffmpeg-mac"):
            path = root / entry
            if (
                not path.is_file()
                or not os.access(path, os.X_OK)
                or not path.resolve().is_relative_to(root.resolve())
            ):
                return False, "A required browser executable is missing or invalid."
        if (root / ".stackos-version").read_text(encoding="utf-8") != PLAYWRIGHT_VERSION:
            return False, "The browser does not match this StackOS version."
    except (OSError, ValueError, RuntimeError):
        return False, "The managed Chromium installation is incomplete."
    return True, "Managed Chromium verified."


def chromium_executable_path(data_dir: Path | None = None) -> Path | None:
    root = browser_runtime_root(data_dir)
    return root / _EXECUTABLE if verify_browser_runtime(data_dir=data_dir)[0] else None


def verify_browser_runtime(*, data_dir: Path | None = None) -> tuple[bool, str]:
    """Observe browser preparation without starting or waiting for a download."""
    root = browser_runtime_root(data_dir)
    lock = root.with_name(f".{root.name}.lock")
    try:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(lock, flags), "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                return False, "The browser installation lock is unsafe."
            fcntl.flock(stream, fcntl.LOCK_SH | fcntl.LOCK_NB)
            marker = stream.read(16)
            if not marker:
                return verify_runtime_at(root)
    except FileNotFoundError:
        return verify_runtime_at(root)
    except BlockingIOError:
        return False, "Browser preparation is in progress. Wait for it to finish before retrying."
    except OSError:
        return False, "Browser preparation status is unavailable."
    if marker == b"preparing":
        return False, "Browser preparation was interrupted."
    # A failed checksum followed by an offline retry can leave an apparently
    # complete, but known corrupt, cache. Never return that executable.
    return False, "Browser preparation failed."
