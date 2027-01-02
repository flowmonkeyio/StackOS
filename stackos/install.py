"""Install pipeline shared by clone-mode (bash scripts) and pipx-mode (`stackos install`).

Clone installs reach into ``${REPO_ROOT}/plugins`` and the canonical
``${REPO_ROOT}/plugins/stackos/skills/stackos`` skill asset directory. Pipx
installs cannot use repo-relative paths, so those assets are bundled at
``stackos/_assets/skills`` and ``stackos/_assets/plugins`` and resolved
through ``importlib.resources``.

The two install paths copy from different *sources* but write to the same
*targets* and share the same idempotency contract: re-running yields the same
end state.

Public surface:

- :func:`detect_mode` — returns ``"clone"`` if the package import points at
  a checked-out repo with a ``plugins/`` sibling, else ``"pipx"``.
- :func:`copy_skills` / :func:`copy_plugins` mirror assets into
  ``~/.codex/...`` or ``~/.claude/...`` with mtime-aware copy and
  ``--delete``-style cleanup of stale files.
- :func:`register_mcp_codex` / :func:`register_mcp_claude` — local agent
  MCP registration helpers. Claude Code registration is owned by
  ``stackos.claude_mcp`` so install, doctor, uninstall, and shell wrappers use
  one contract.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import platform
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterable
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Literal

from stackos.browser.distribution import (
    PLAYWRIGHT_VERSION,
    browser_runtime_root,
    driver_ready,
    verify_runtime_at,
)
from stackos.browser.runtime import packaged_stackos_root
from stackos.config import Settings

InstallMode = Literal["clone", "pipx"]
"""How the daemon was installed: from a checked-out git repo or via pipx."""

MCP_SERVER_NAME = "stackos"
BROWSER_LAUNCHER_NAME = "stackos.browser"
BROWSER_LAUNCHER_MANAGED_HEADER = "# StackOS managed browser launcher v1\n"


# ---------------------------------------------------------------------------
# Mode detection + asset resolution
# ---------------------------------------------------------------------------


def _package_root() -> Path:
    """Return the on-disk path to the imported `stackos` package."""
    import stackos

    pkg_path = Path(stackos.__file__).resolve().parent
    return pkg_path


def _repo_root_if_clone() -> Path | None:
    """Return the repo root iff the package import points at a clone.

    Heuristic: the parent of the package directory contains the StackOS plugin
    manifest and a ``pyproject.toml`` whose ``name`` is ``stackos``. We do
    NOT rely on the presence of
    ``.git`` because users may install via ``uv pip install -e`` from a
    tarball checkout without ``.git``.
    """
    parent = _package_root().parent
    pyproj = parent / "pyproject.toml"
    plugins = parent / "plugins"
    plugin_manifest = plugins / "stackos" / ".codex-plugin" / "plugin.json"
    if not (pyproj.exists() and plugin_manifest.is_file()):
        return None
    try:
        text = pyproj.read_text(encoding="utf-8")
    except OSError:
        return None
    if 'name = "stackos"' not in text:
        return None
    return parent


def detect_mode() -> InstallMode:
    """Return the install mode based on the on-disk layout."""
    return "clone" if _repo_root_if_clone() is not None else "pipx"


# ---------------------------------------------------------------------------
# Native browser launcher lifecycle
# ---------------------------------------------------------------------------


def browser_launcher_path(*, home: Path | None = None) -> Path:
    """Return the user-level blind browser launcher path."""
    return (home if home is not None else Path.home()) / ".local" / "bin" / BROWSER_LAUNCHER_NAME


def _browser_launcher_command() -> list[str] | None:
    """Return the current installation's launcher command without consulting PATH."""
    packaged_cli = os.environ.get("STACKOS_PACKAGED_CLI")
    if packaged_cli:
        packaged_launcher = Path(packaged_cli).with_name(BROWSER_LAUNCHER_NAME)
        if packaged_launcher.is_file() and os.access(packaged_launcher, os.X_OK):
            return [str(packaged_launcher)]
        return None
    return [sys.executable, "-I", "-m", "stackos.browser_cli"]


def _managed_browser_launcher_text(path: Path) -> str | None:
    """Return managed launcher content only for a small regular file with our exact marker."""
    try:
        file_status = path.lstat()
    except FileNotFoundError:
        return None
    except OSError:
        return None
    if not stat.S_ISREG(file_status.st_mode) or file_status.st_size > 16 * 1024:
        return None
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    return content if content.startswith(f"#!/bin/sh\n{BROWSER_LAUNCHER_MANAGED_HEADER}") else None


def _browser_launcher_content(*, command: list[str], settings: Settings) -> str:
    """Render the shell shim that fixes local daemon context and preserves every argv token."""
    values = (
        ("STACKOS_HOST", str(settings.host)),
        ("STACKOS_PORT", str(settings.port)),
        ("STACKOS_DATA_DIR", str(settings.data_dir)),
        ("STACKOS_STATE_DIR", str(settings.state_dir)),
    )
    exports = "".join(f"export {name}={shlex.quote(value)}\n" for name, value in values)
    return (
        "#!/bin/sh\n"
        f"{BROWSER_LAUNCHER_MANAGED_HEADER}"
        "set -eu\n"
        f"{exports}"
        f'exec {shlex.join(command)} "$@"\n'
    )


def inspect_browser_launcher(
    *, settings: Settings, home: Path | None = None
) -> tuple[Literal["current", "missing", "stale", "unmanaged"], str]:
    """Classify the user-level launcher without exposing its command or local paths."""
    target = browser_launcher_path(home=home)
    content = _managed_browser_launcher_text(target)
    if content is None:
        try:
            target.lstat()
        except FileNotFoundError:
            return "missing", "browser launcher is not installed"
        except OSError:
            return "unmanaged", "browser launcher cannot be inspected safely"
        return "unmanaged", "browser launcher is unmanaged and was preserved"
    command = _browser_launcher_command()
    if command is None:
        return "stale", "browser launcher package entry is unavailable; repair the current install"
    expected = _browser_launcher_content(command=command, settings=settings)
    if content == expected:
        try:
            executable = bool(target.stat().st_mode & 0o111)
        except OSError:
            executable = False
        if executable:
            return "current", "browser launcher is installed"
    return "stale", "browser launcher is stale; run `stackos install --browser-launcher-only`"


def ensure_browser_launcher(*, settings: Settings, home: Path | None = None) -> tuple[bool, str]:
    """Install or refresh only a StackOS-owned user-level browser shim."""
    target = browser_launcher_path(home=home)
    status, message = inspect_browser_launcher(settings=settings, home=home)
    if status == "current":
        return True, message
    if status == "unmanaged":
        return (
            False,
            "browser launcher path is unmanaged and was preserved; rename or remove it before "
            "running `stackos install --browser-launcher-only`.",
        )
    command = _browser_launcher_command()
    if command is None:
        return False, "browser launcher package entry is unavailable; repair the current install"
    content = _browser_launcher_content(command=command, settings=settings)
    staged_path: Path | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if (target.exists() or target.is_symlink()) and _managed_browser_launcher_text(
            target
        ) is None:
            return (
                False,
                "browser launcher path is unmanaged and was preserved; rename or remove it before "
                "running `stackos install --browser-launcher-only`.",
            )
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=target.parent, prefix=".stackos-browser-", delete=False
        ) as staged:
            staged.write(content)
            staged_path = Path(staged.name)
        os.chmod(staged_path, 0o755)
        os.replace(staged_path, target)
    except OSError:
        if staged_path is not None:
            with contextlib.suppress(OSError):
                staged_path.unlink()
        return (
            False,
            "browser launcher could not be installed; check your local bin directory permissions",
        )
    return True, "browser launcher installed"


def remove_browser_launcher(*, home: Path | None = None) -> tuple[bool, str]:
    """Remove the owned browser shim while preserving foreign same-name entries."""
    target = browser_launcher_path(home=home)
    content = _managed_browser_launcher_text(target)
    if content is None:
        try:
            target.lstat()
        except FileNotFoundError:
            return True, "browser launcher was not installed"
        except OSError:
            return True, "browser launcher could not be inspected and was preserved"
        return True, "unmanaged browser launcher was preserved"
    try:
        target.unlink()
    except OSError:
        return False, "managed browser launcher could not be removed"
    return True, "managed browser launcher removed"


def _remove_path(path: Path) -> None:
    if path.is_symlink():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)
    elif path.exists():
        path.unlink()


def platform_supports_managed_browser() -> bool:
    """Managed Chromium provisioning is supported only on macOS arm64."""
    return platform.system() == "Darwin" and platform.machine() == "arm64"


def desktop_provisions_browser() -> bool:
    """The packaged launcher schedules the download after daemon readiness."""
    return bool(os.environ.get("STACKOS_PACKAGED_CLI")) or packaged_stackos_root() is not None


def _download_chromium(candidate: Path, *, timeout_seconds: int) -> None:
    """Use the installed Playwright driver and its own pinned Chromium metadata."""
    allowed = {
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "NO_PROXY",
        "SSL_CERT_FILE",
        "SSL_CERT_DIR",
        "NODE_EXTRA_CA_CERTS",
        "TMPDIR",
        "LANG",
        "PYTHONHOME",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in allowed}
    env.update(
        HOME=str(candidate.parent),
        PATH="/usr/bin:/bin:/usr/sbin:/sbin",
        PYTHONNOUSERSITE="1",
        PLAYWRIGHT_BROWSERS_PATH=str(candidate),
    )
    subprocess.run(
        [sys.executable, "-P", "-B", "-m", "playwright", "install", "--no-shell", "chromium"],
        cwd=candidate.parent,
        env=env,
        capture_output=True,
        timeout=timeout_seconds,
        check=True,
    )
    # Playwright's cache registration points at this build and is not relocatable.
    _remove_path(candidate / ".links")
    (candidate / ".stackos-version").write_text(PLAYWRIGHT_VERSION, encoding="utf-8")


def _install_browser_runtime_atomically(candidate: Path, target: Path) -> None:
    """Called under the data-dir lock. Never discard a failed rollback."""
    backup = target.with_name(f".{target.name}.previous")
    if target.exists() or target.is_symlink():
        target.replace(backup)
    try:
        candidate.replace(target)
    except Exception:
        if backup.exists() or backup.is_symlink():
            backup.replace(target)
        raise
    _remove_path(backup)


def _prepare_browser_runtime(target: Path, *, timeout_seconds: int) -> tuple[bool, str]:
    # A killed process can leave the old runtime between the two renames.
    backup = target.with_name(f".{target.name}.previous")
    stage = target.with_name(f".{target.name}.staging")
    _remove_path(stage)
    if not target.exists() and backup.exists():
        backup.replace(target)
    if verify_runtime_at(target, deep=True)[0]:
        _remove_path(backup)
        return True, "Managed Chromium present."
    stage.mkdir(mode=0o700)
    try:
        # Use a unique child so an interrupted build cannot resume in a later attempt.
        candidate = Path(tempfile.mkdtemp(dir=stage)) / target.name
        _download_chromium(candidate, timeout_seconds=timeout_seconds)
        candidate_ok, reason = verify_runtime_at(candidate, deep=True)
        if not candidate_ok:
            return False, reason
        _install_browser_runtime_atomically(candidate, target)
    finally:
        _remove_path(stage)
    return True, "Managed Chromium installed."


def ensure_browser_runtime(
    *,
    data_dir: Path | None = None,
    timeout_seconds: int = 900,
) -> tuple[bool, str]:
    """Install or repair the pinned, self-contained Playwright browser distribution."""
    if not platform_supports_managed_browser():
        return False, "Chromium provisioning is available only for macOS arm64."
    if not driver_ready():
        return False, "The matching Playwright driver is missing. Repair the StackOS installation."
    target = browser_runtime_root(data_dir)
    try:
        package = packaged_stackos_root()
        if package and target.resolve().is_relative_to(package.parents[2]):
            return False, "Choose a StackOS data directory outside the app package."
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Lock outside the swappable tree and recheck after a concurrent installer exits.
        lock = target.with_name(f".{target.name}.lock")
        fd = os.open(lock, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "r+b", buffering=0) as stream:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                return False, "The browser installation lock is unsafe."
            fcntl.flock(stream, fcntl.LOCK_EX)
            stream.truncate(0)
            stream.write(b"preparing")
            ok = False
            try:
                ok, message = _prepare_browser_runtime(target, timeout_seconds=timeout_seconds)
                return ok, message
            finally:
                stream.seek(0)
                stream.truncate()
                if not ok:
                    stream.write(b"failed")
    except (subprocess.SubprocessError, ImportError):
        return (
            False,
            "Chromium download failed. Check network access and retry `stackos install-browser`.",
        )
    except OSError:
        return (
            False,
            "Chromium installation failed during staging or activation. "
            "Run `stackos install-browser` again.",
        )


def _bundled_assets_root() -> Traversable:
    """Return a `Traversable` rooted at the wheel-bundled `_assets/` tree.

    Raises ``FileNotFoundError`` when the assets are not present, which
    happens during clone-mode development before the first wheel build.
    """
    root = resources.files("stackos").joinpath("_assets")
    if not root.is_dir():
        raise FileNotFoundError(
            "stackos/_assets/ not found in the installed package. "
            "In clone-mode, run `make build-ui` then re-run."
        )
    return root


def _resolve_source(kind: Literal["skills", "plugins"]) -> Path | Traversable:
    """Return the source root for ``kind`` based on detected mode.

    Returns a :class:`Path` in clone mode (so callers can use ``rsync`` /
    ``shutil.copytree`` directly) or a :class:`Traversable` in pipx mode
    (so callers walk the bundled wheel resources).
    """
    repo = _repo_root_if_clone()
    if repo is not None:
        if kind == "skills":
            plugin_skill = repo / "plugins" / "stackos" / "skills" / "stackos"
            if plugin_skill.is_dir():
                return plugin_skill
        return repo / kind
    source = _bundled_assets_root().joinpath(kind)
    if kind == "skills":
        source = source.joinpath("stackos")
    return source


def bundled_patterns_source() -> Path | Traversable:
    """Trusted package asset only; no mutable data-dir or caller selector."""
    repo = _repo_root_if_clone()
    if repo is not None:
        return repo / "stackos" / "db" / "bundled_patterns.json"
    return _bundled_assets_root().joinpath("patterns", "bundle.json")


# ---------------------------------------------------------------------------
# Copy primitives
# ---------------------------------------------------------------------------


def _iter_traversable(
    root: Traversable, exclude_dirs: Iterable[str]
) -> Iterable[tuple[str, Traversable]]:
    """Yield ``(rel_posix_path, traversable)`` for every file under ``root``.

    Directories whose name appears in ``exclude_dirs`` are skipped wholesale.
    """
    excluded = frozenset(exclude_dirs)

    def walk(node: Traversable, rel: str) -> Iterable[tuple[str, Traversable]]:
        for child in node.iterdir():
            name = child.name
            if name in {".DS_Store", "__pycache__"}:
                continue
            child_rel = f"{rel}/{name}" if rel else name
            if child.is_dir():
                if name in excluded:
                    continue
                yield from walk(child, child_rel)
            else:
                yield child_rel, child

    yield from walk(root, "")


def _mirror_traversable(
    source: Traversable,
    dest: Path,
    exclude_dirs: Iterable[str],
    *,
    preserve_extra: bool = False,
) -> None:
    """Copy every file under ``source`` (``Traversable``) into ``dest``.

    Pre-existing files NOT present in ``source`` are removed so the result
    matches ``rsync --delete``.
    """
    dest.mkdir(parents=True, exist_ok=True)

    seen: set[Path] = set()
    for rel, node in _iter_traversable(source, exclude_dirs):
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        # `Traversable.read_bytes()` covers both filesystem and
        # zipfile-backed resources.
        target.write_bytes(node.read_bytes())
        seen.add(target.resolve())

    if preserve_extra:
        return
    # Sweep stale files / dirs.
    for existing in list(dest.rglob("*")):
        if existing.is_file() and existing.resolve() not in seen:
            existing.unlink()
    # Prune empty dirs left after file sweep — `rmdir` raises if a dir
    # is non-empty, which we accept silently.
    for d in sorted(
        (p for p in dest.rglob("*") if p.is_dir()),
        key=lambda p: len(p.parts),
        reverse=True,
    ):
        with contextlib.suppress(OSError):
            d.rmdir()


def _mirror_path(
    source: Path, dest: Path, exclude_dirs: Iterable[str], *, preserve_extra: bool = False
) -> None:
    """Copy a filesystem ``source`` tree into ``dest`` with ``--delete`` semantics."""
    dest.mkdir(parents=True, exist_ok=True)
    excluded = frozenset(exclude_dirs)
    seen: set[Path] = set()
    for src in source.rglob("*"):
        if src.is_dir():
            if src.name in excluded:
                # Skip the entire subtree.
                continue
            continue
        # Skip files inside an excluded directory.
        rel = src.relative_to(source)
        if any(part in excluded for part in rel.parts):
            continue
        if src.name in {".DS_Store"} or src.name.endswith(".pyc"):
            continue
        target = dest / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, target)
        seen.add(target.resolve())

    if preserve_extra:
        return
    for existing in list(dest.rglob("*")):
        if existing.is_file() and existing.resolve() not in seen:
            existing.unlink()
    for d in sorted(
        (p for p in dest.rglob("*") if p.is_dir()),
        key=lambda p: len(p.parts),
        reverse=True,
    ):
        with contextlib.suppress(OSError):
            d.rmdir()


# ---------------------------------------------------------------------------
# Public copy helpers
# ---------------------------------------------------------------------------


def _runtime_target(home: Path, runtime: Literal["codex", "claude"], kind: str) -> Path:
    """Return the runtime-specific install target under ``home``."""
    return home / f".{runtime}" / kind / "stackos"


def copy_skills(
    runtime: Literal["codex", "claude"],
    home: Path | None = None,
) -> tuple[Path, int]:
    """Mirror skills into the runtime-specific path.

    Returns ``(target_dir, skill_count)`` so callers can echo the same
    summary as the bash scripts.
    """
    home_dir = home if home is not None else Path.home()
    target = _runtime_target(home_dir, runtime, "skills")
    return copy_skills_to(target)


def copy_skills_to(target: Path) -> tuple[Path, int]:
    """Mirror the canonical StackOS skill set into one exact skills directory."""

    source = _resolve_source("skills")
    if isinstance(source, Path):
        _mirror_path(source, target, exclude_dirs=())
    else:
        _mirror_traversable(source, target, exclude_dirs=())
    count = sum(1 for _ in target.rglob("SKILL.md"))
    return target, count


def copy_stackos_skill_to(skills_root: Path, *, preserve_extra: bool = False) -> Path:
    """Mirror only the canonical StackOS skill without touching sibling skills."""

    source_root = _resolve_source("skills")
    target = skills_root / "stackos"
    if isinstance(source_root, Path):
        _mirror_path(source_root, target, exclude_dirs=(), preserve_extra=preserve_extra)
    else:
        _mirror_traversable(source_root, target, exclude_dirs=(), preserve_extra=preserve_extra)
    return target


def stackos_skill_is_current(skills_root: Path, *, allow_extra: bool = False) -> bool:
    """Read-only check of the canonical skill mirror, including its references."""

    target = skills_root / "stackos"
    if skills_root.is_symlink() or target.is_symlink() or not target.is_dir():
        return False
    try:
        expected = dict(_iter_traversable(_resolve_source("skills"), exclude_dirs=()))
        if allow_extra:
            return bool(expected) and all(
                _managed_skill_file_is_safe(target, name)
                and (target / name).is_file()
                and (target / name).read_bytes() == source.read_bytes()
                for name, source in expected.items()
            )
        if any(
            path.is_symlink() or (not path.is_dir() and not path.is_file())
            for path in target.rglob("*")
        ):
            return False
        actual = dict(_iter_traversable(target, exclude_dirs=()))
        return (
            bool(expected)
            and expected.keys() == actual.keys()
            and all(
                actual[name].read_bytes() == source.read_bytes()
                for name, source in expected.items()
            )
        )
    except OSError:
        return False


_STACKOS_SKILL_RECEIPT = ".stackos-ownership.json"


def _managed_skill_file_is_safe(target: Path, relative: str) -> bool:
    path = Path(relative)
    if not path.parts or path.is_absolute() or any(part in {".", ".."} for part in path.parts):
        return False
    if path.as_posix() != relative or "\\" in relative:
        return False
    return not any((target / part).is_symlink() for part in (path, *path.parents))


def _skill_receipt_data(skills_root: Path) -> dict | None:
    """Validate the record itself. Its contents alone never establish ownership."""

    target = skills_root / "stackos"
    receipt = skills_root / _STACKOS_SKILL_RECEIPT
    if skills_root.is_symlink() or target.is_symlink() or receipt.is_symlink():
        return None
    try:
        if not receipt.is_file() or receipt.stat().st_nlink != 1:
            return None
        data = json.loads(receipt.read_text(encoding="utf-8"))
        if (
            not isinstance(data, dict)
            or type(data.get("version")) is not int
            or data.get("version") != 1
            or data.get("owner") != "stackos"
            or data.get("skills_root") != str(skills_root.resolve())
            or type(data.get("device")) is not int
            or type(data.get("inode")) is not int
            or not isinstance(data.get("paths"), list)
            or not data["paths"]
            or not all(
                isinstance(name, str) and _managed_skill_file_is_safe(target, name)
                for name in data["paths"]
            )
        ):
            return None
        return data
    except (OSError, ValueError):
        return None


def _stackos_skill_receipt(skills_root: Path) -> dict | None:
    """Only an identity match or a missing, retryable tree is owned."""

    target = skills_root / "stackos"
    data = _skill_receipt_data(skills_root)
    try:
        if data is not None and target.exists():
            info = target.stat()
            if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) != (
                data["device"],
                data["inode"],
            ):
                return None
        return data
    except OSError:
        return None


def stackos_skill_is_owned(skills_root: Path) -> bool:
    """Recognize a persisted mirror even when its files drift or disappear."""

    return _stackos_skill_receipt(skills_root) is not None


def _inspect_restored_skill(skills_root: Path) -> tuple[dict | None, bool]:
    """Return a candidate receipt and whether a safe restored tree is an exact copy."""

    target = skills_root / "stackos"
    data = _skill_receipt_data(skills_root)
    if data is None or not target.is_dir():
        return None, False
    info = target.lstat()
    if not stat.S_ISDIR(info.st_mode) or (info.st_dev, info.st_ino) == (
        data["device"],
        data["inode"],
    ):
        return None, False
    # A stale receipt never authorizes writes through a link, or claims on a
    # different set of files. Only current package paths can be recovered.
    expected = dict(_iter_traversable(_resolve_source("skills"), ()))
    if data["paths"] != sorted(expected):
        return None, False
    files = set()
    for path in target.rglob("*"):
        entry = path.lstat()
        if stat.S_ISDIR(entry.st_mode):
            continue
        if not stat.S_ISREG(entry.st_mode) or entry.st_nlink != 1:
            return None, False
        files.add(path.relative_to(target).as_posix())
    matches = files == expected.keys() and all(
        (target / name).read_bytes() == source.read_bytes() for name, source in expected.items()
    )
    return {**data, "device": info.st_dev, "inode": info.st_ino}, matches


def restored_skill_needs_review(skills_root: Path) -> bool:
    """A regular but noncanonical copy belongs to the user until reviewed."""
    try:
        candidate, matches = _inspect_restored_skill(skills_root)
        return candidate is not None and not matches
    except OSError:
        return False


def _claim_stackos_skill(skills_root: Path, *, adopt_existing: bool) -> dict:
    target = skills_root / "stackos"
    receipt = skills_root / _STACKOS_SKILL_RECEIPT
    current = _stackos_skill_receipt(skills_root)
    if skills_root.is_symlink() or target.is_symlink() or receipt.is_symlink():
        raise OSError("StackOS skill ownership path is unsafe")
    if current is None and receipt.exists():
        raise OSError("StackOS skill ownership receipt does not match its directory")
    if target.exists() and (
        not target.is_dir()
        or not (current or adopt_existing or stackos_skill_is_current(skills_root))
    ):
        raise OSError("StackOS skill directory is not owned")
    paths = {name for name, _ in _iter_traversable(_resolve_source("skills"), exclude_dirs=())}
    if current:
        paths.update(current["paths"])
    if not paths or not all(_managed_skill_file_is_safe(target, name) for name in paths):
        raise OSError("StackOS skill contains unsafe managed paths")
    target.mkdir(parents=True, exist_ok=True)
    info = target.stat()
    data = dict(
        version=1,
        owner="stackos",
        skills_root=str(skills_root.resolve()),
        device=info.st_dev,
        inode=info.st_ino,
        paths=sorted(paths),
    )
    # Persist before copying: an interrupted install still owns its partial files.
    _write_skill_receipt(skills_root, data)
    return data


def _write_skill_receipt(skills_root: Path, data: dict) -> None:
    receipt = skills_root / _STACKOS_SKILL_RECEIPT
    with tempfile.NamedTemporaryFile(mode="w", dir=skills_root, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            json.dump(data, handle)
            handle.flush()
            os.fsync(handle.fileno())
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        info = (skills_root / "stackos").lstat()
        if (info.st_dev, info.st_ino) != (data["device"], data["inode"]):
            raise OSError("StackOS skill directory changed during registration")
        temporary.replace(receipt)
    finally:
        temporary.unlink(missing_ok=True)


def copy_managed_stackos_skill_to(skills_root: Path, *, adopt_existing: bool = False) -> Path:
    """Claim and refresh the canonical mirror without deleting user additions."""

    # Migration Assistant can copy the receipt but assign new filesystem IDs.
    # Only registration may rebind an exact copy. Cleanup stays identity-bound.
    restored, matches = _inspect_restored_skill(skills_root)
    if restored is not None:
        if not matches:
            raise OSError("Restored StackOS skill differs from the installed package")
        _write_skill_receipt(skills_root, restored)
        return skills_root / "stackos"

    data = _claim_stackos_skill(skills_root, adopt_existing=adopt_existing)
    expected = {name for name, _ in _iter_traversable(_resolve_source("skills"), exclude_dirs=())}
    target = copy_stackos_skill_to(skills_root, preserve_extra=True)
    for name in set(data["paths"]) - expected:
        (target / name).unlink(missing_ok=True)
    return target


def remove_managed_stackos_skill_from(skills_root: Path, *, adopt_existing: bool = False) -> bool:
    """Remove only receipted files; retain ownership evidence on partial failure."""

    target = skills_root / "stackos"
    receipt = skills_root / _STACKOS_SKILL_RECEIPT
    if not target.exists() and not receipt.exists() and not target.is_symlink():
        return not skills_root.is_symlink() and not receipt.is_symlink()
    try:
        data = _stackos_skill_receipt(skills_root)
        if data is None:
            data = _claim_stackos_skill(skills_root, adopt_existing=adopt_existing)
        for name in data["paths"]:
            path = target / name
            if path.is_dir():
                path.rmdir()
            else:
                path.unlink(missing_ok=True)
        directories = {target / parent for name in data["paths"] for parent in Path(name).parents}
        for directory in sorted(directories, key=lambda item: len(item.parts), reverse=True):
            if directory.exists() and not any(directory.iterdir()):
                directory.rmdir()
        receipt.unlink()
        return True
    except (OSError, ValueError):
        return False


def remove_skills(
    runtime: Literal["codex", "claude"],
    home: Path | None = None,
) -> Path:
    """Remove the StackOS skill mirror for one runtime."""
    home_dir = home if home is not None else Path.home()
    target = _runtime_target(home_dir, runtime, "skills")
    shutil.rmtree(target, ignore_errors=True)
    return target


def _plugin_mcp_payload() -> dict[str, object]:
    """Return a plugin-local MCP config that does not depend on shell PATH."""

    from stackos.host_mcp.bridge import resolve_bridge_command

    command = resolve_bridge_command(runtime="codex")
    return {
        "mcpServers": {
            MCP_SERVER_NAME: {
                "command": command[0],
                "args": command[1:],
            }
        }
    }


def _write_plugin_mcp_config(target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".mcp.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(_plugin_mcp_payload(), f, indent=2, sort_keys=True)
            f.write("\n")
        os.replace(tmp, target)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def _refresh_existing_plugin_cache(home_dir: Path, source_plugin: Path) -> None:
    """Refresh Codex's installed plugin cache when it already exists.

    Codex loads enabled plugins from ``~/.codex/plugins/cache``. Updating the
    marketplace source is enough for a future reinstall, but refreshing our own
    existing cache copy keeps clone-mode installs usable immediately after
    ``stackos install``. The cache is a runtime copy of the plugin, so mirror
    the full plugin tree instead of only refreshing generated MCP config.
    """
    cache_root = home_dir / ".codex" / "plugins" / "cache" / "local-stackos" / "stackos"
    if not cache_root.is_dir():
        return
    for version_dir in cache_root.iterdir():
        if (version_dir / ".codex-plugin" / "plugin.json").is_file():
            _mirror_path(source_plugin, version_dir, exclude_dirs=())
            _write_plugin_mcp_config(version_dir / ".mcp.json")


def copy_plugins(home: Path | None = None) -> tuple[Path, int]:
    """Mirror and hydrate plugin packages into the home-local plugin directory."""
    home_dir = home if home is not None else Path.home()
    target = home_dir / ".codex" / "plugins" / "stackos"
    source_root = _resolve_source("plugins")
    if isinstance(source_root, Path):
        _mirror_path(source_root / "stackos", target, exclude_dirs=())
    else:
        _mirror_traversable(source_root.joinpath("stackos"), target, exclude_dirs=())

    _write_plugin_mcp_config(target / ".mcp.json")
    _refresh_existing_plugin_cache(home_dir, target)

    count = sum(1 for p in target.rglob("plugin.json") if p.parent.name == ".codex-plugin")
    return target, count


def remove_plugins(home: Path | None = None) -> tuple[Path, Path]:
    """Remove StackOS plugin source and Codex's cached installed copy."""
    home_dir = home if home is not None else Path.home()
    target = home_dir / ".codex" / "plugins" / "stackos"
    cache_root = home_dir / ".codex" / "plugins" / "cache" / "local-stackos" / "stackos"
    shutil.rmtree(target, ignore_errors=True)
    shutil.rmtree(cache_root, ignore_errors=True)
    return target, cache_root


def register_plugin_marketplace(
    *,
    home: Path | None = None,
    remove: bool = False,
) -> str:
    """Upsert the home-local plugin marketplace entry for StackOS."""
    home_dir = home if home is not None else Path.home()
    target = home_dir / ".agents" / "plugins" / "marketplace.json"
    target.parent.mkdir(parents=True, exist_ok=True)

    existing: dict[str, object] = {
        "name": "local-stackos",
        "interface": {"displayName": "Local StackOS Plugins"},
        "plugins": [],
    }
    if target.exists():
        text = target.read_text(encoding="utf-8").strip()
        if text:
            loaded = json.loads(text)
            if not isinstance(loaded, dict):
                raise ValueError(f"existing {target} is not a JSON object")
            existing = loaded

    plugins = existing.setdefault("plugins", [])
    if not isinstance(plugins, list):
        raise ValueError(f"`plugins` in {target} must be a list")

    plugins[:] = [p for p in plugins if not (isinstance(p, dict) and p.get("name") == "stackos")]
    if remove:
        msg = f"Unregistered plugin 'stackos' from {target}"
    else:
        plugins.append(
            {
                "name": "stackos",
                "source": {"source": "local", "path": "./.codex/plugins/stackos"},
                "policy": {
                    "installation": "INSTALLED_BY_DEFAULT",
                    "authentication": "ON_USE",
                },
                "category": "Productivity",
            }
        )
        msg = f"Registered plugin 'stackos' in {target}"

    fd, tmp = tempfile.mkstemp(prefix=".marketplace.", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(existing, f, indent=2, sort_keys=True)
            f.write("\n")
        os.replace(tmp, target)
    except Exception:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise
    return msg


# ---------------------------------------------------------------------------
# MCP registration
# ---------------------------------------------------------------------------


def _read_token(home: Path) -> str:
    """Read the auth token from the canonical state path under ``home``."""
    token_path = home / ".local" / "state" / "stackos" / "auth.token"
    if not token_path.is_file():
        raise FileNotFoundError(
            f"auth token missing at {token_path} — run `stackos init` or `make install` first."
        )
    return token_path.read_text(encoding="utf-8").strip()


def register_mcp_codex(
    *,
    home: Path | None = None,
    port: int = 5180,
    remove: bool = False,
    force: bool = False,
) -> str:
    """Register (or remove) the StackOS MCP server in Codex."""
    from stackos.host_mcp import register_host, remove_host

    home_dir = home if home is not None else Path.home()
    result = (
        remove_host("codex", home=home_dir)
        if remove
        else register_host("codex", home=home_dir, force=force)
    )
    return _host_mcp_message(result)


def _codex_mcp_line_is_bridge(line: str) -> bool:
    """Return true when a Codex MCP list row is the local stdio bridge."""
    from stackos.host_mcp.bridge import (
        command_line_mentions,
        output_row_matches_server,
        resolve_bridge_command,
    )

    normalized = line.strip()
    if not output_row_matches_server(normalized, MCP_SERVER_NAME):
        return False
    lowered = normalized.lower()
    forbidden = (
        "/mcp",
        "--url",
        "--bearer-token-env-var",
        "authorization",
        "bearer",
    )
    if any(token in lowered for token in forbidden):
        return False
    return command_line_mentions(resolve_bridge_command(runtime="codex"), normalized)


def register_mcp_claude(
    *,
    home: Path | None = None,
    port: int = 5180,
    target: Path | None = None,
    remove: bool = False,
) -> str:
    """Register or remove StackOS through Claude Code's MCP CLI."""
    from stackos.host_mcp import register_host, remove_host

    home_dir = home if home is not None else Path.home()
    if target is not None:
        # Retained for call-signature compatibility only. Claude Code no longer
        # uses this legacy target as the product registration source of truth.
        del target
    result = (
        remove_host("claude-code", home=home_dir)
        if remove
        else register_host("claude-code", home=home_dir)
    )
    return _host_mcp_message(result)


def repair_mcp_hosts(*, home: Path | None = None) -> tuple[bool, list[str]]:
    """Repair every known host MCP registration and return status lines."""
    from stackos.host_mcp import repair_all

    aggregate = repair_all(home=home if home is not None else Path.home())
    return aggregate.installation_ok, aggregate.summary_lines()


def remove_mcp_hosts(*, home: Path | None = None) -> tuple[bool, list[str]]:
    """Remove StackOS MCP entries from every known host registration surface."""
    from stackos.host_mcp import remove_all

    aggregate = remove_all(home=home if home is not None else Path.home())
    return aggregate.ok, aggregate.summary_lines()


def _host_mcp_message(result: object) -> str:
    message = getattr(result, "message", "")
    repair = getattr(result, "repair", None)
    ok = getattr(result, "ok", True)
    return f"{message} {repair or ''}".strip() if not ok else str(message)


__all__ = [
    "InstallMode",
    "copy_managed_stackos_skill_to",
    "copy_plugins",
    "copy_skills",
    "copy_skills_to",
    "copy_stackos_skill_to",
    "detect_mode",
    "ensure_browser_runtime",
    "platform_supports_managed_browser",
    "register_mcp_claude",
    "register_mcp_codex",
    "register_plugin_marketplace",
    "remove_managed_stackos_skill_from",
    "remove_mcp_hosts",
    "remove_plugins",
    "remove_skills",
    "repair_mcp_hosts",
    "restored_skill_needs_review",
    "stackos_skill_is_current",
    "stackos_skill_is_owned",
]
