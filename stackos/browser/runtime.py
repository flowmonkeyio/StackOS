"""Project-scoped lifecycle of detached, persistent Playwright Chromium sessions."""

from __future__ import annotations

import asyncio
import fcntl
import json
import os
import re
import stat
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, BinaryIO, Literal

from stackos.browser import distribution, ipc
from stackos.db.model_browser import BROWSER_PROVIDER
from stackos.repositories.base import ConflictError, ValidationError

_SAFE_KEY_RE = re.compile(r"[^a-zA-Z0-9_.-]+")
_PROFILE_LOCKS: dict[str, asyncio.Lock] = {}
_STOP_TIMEOUT_SECONDS = 12.0
BROWSER_PROFILE_DIRNAME = "playwright-chromium"
_LEGACY_REPAIR = (
    "The previous browser is still using this profile. Close the old browser normally "
    "and let its session finish before retrying. Do not delete profile or lock files."
)
_PROFILE_OWNER_REPAIR = (
    "Reuse the authorized owner with --tab-id, or use a different profile. "
    "Stop the owner only after an agreed handoff."
)
_BUSY_REPAIR = "The profile is busy. Wait for its current session to become available or close."


def safe_browser_key(value: str) -> str:
    """Normalize a profile/session key for refs and daemon-owned paths."""
    clean = _SAFE_KEY_RE.sub("-", value.strip()).strip(".-").lower()
    if not clean:
        raise ValidationError("browser key must contain at least one safe character")
    return clean[:160].rstrip(".-")


def browser_profile_dir(root: Path, *, project_id: int, profile_key: str) -> Path:
    """Return the stable daemon-private profile directory for one profile."""
    return (
        Path(root)
        / "browser-profiles"
        / BROWSER_PROFILE_DIRNAME
        / f"project-{project_id}"
        / safe_browser_key(profile_key)
    )


def packaged_stackos_root() -> Path | None:
    """Return the embedded StackOS payload root when running from the macOS app."""
    executable = Path(sys.executable).resolve()
    if executable.parent.name != "bin" or executable.parent.parent.name != ".venv":
        return None
    root = executable.parent.parent.parent
    if (
        root.name != "stackos"
        or root.parent.name != "Resources"
        or root.parent.parent.name != "Contents"
        or root.parent.parent.parent.suffix != ".app"
    ):
        return None
    return root


def _data_dir(data_dir: Path | None) -> Path:
    if data_dir is not None:
        return Path(data_dir)
    from stackos.config import get_settings

    return Path(get_settings().data_dir)


def owner_file(data_dir: Path, *, project_id: int, profile_key: str) -> Path:
    return (
        Path(data_dir)
        / "browser-state"
        / BROWSER_PROVIDER
        / f"project-{project_id}"
        / safe_browser_key(profile_key)
        / "owner.json"
    )


@dataclass(frozen=True)
class NativeSessionState:
    session_ref: str
    profile_ref: str
    status: Literal["running", "stale", "stopped", "failed"]
    owned: bool
    healthy: bool
    pid: int | None
    repair: str | None = None
    instance_id: str | None = None


@dataclass(frozen=True)
class RuntimeStatus:
    provider: str
    package_installed: bool
    package_version: str | None
    browser_downloaded: bool
    live_session_refs: list[str]
    repair: str | None = None

    def to_dict(self, *, project_id: int | None = None) -> dict[str, Any]:
        marker = f":project-{project_id}:" if project_id is not None else None
        live = (
            self.live_session_refs
            if marker is None
            else [ref for ref in self.live_session_refs if marker in ref]
        )
        return {
            "provider": self.provider,
            "package_installed": self.package_installed,
            "package_version": self.package_version,
            "browser_downloaded": self.browser_downloaded,
            "browser_path_present": self.browser_downloaded,
            "live_session_refs": sorted(live),
            "repair": self.repair,
        }


def _profile_lock(profile_dir: Path) -> asyncio.Lock:
    return _PROFILE_LOCKS.setdefault(str(profile_dir.resolve()), asyncio.Lock())


def _lease(state_file: Path) -> BinaryIO:
    """The daemon passes this locked descriptor through exec to the detached worker."""
    path = state_file.with_name("profile.lock")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("invalid browser lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return os.fdopen(fd, "r+b")
    except BaseException:
        os.close(fd)
        raise


def _locked(state_file: Path) -> bool:
    if not state_file.with_name("profile.lock").exists():
        return False
    try:
        with _lease(state_file):
            return False
    except OSError:
        return True


def _alive(pid: object) -> bool:
    if type(pid) is not int or not 0 < pid <= 2**31 - 1:
        return False
    try:
        # Probe only. Never signal a process on the basis of a saved PID.
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _legacy_pid_reused(pid: int, started_at: object) -> bool:
    """Only a process born after the old server's timestamp proves PID reuse."""
    if not isinstance(started_at, str):
        return False
    try:
        recorded = datetime.fromisoformat(started_at)
        if recorded.tzinfo is None:
            return False
        result = subprocess.run(
            ["/bin/ps", "-p", str(pid), "-o", "lstart="],
            env={"LC_ALL": "C", "TZ": "UTC"},
            capture_output=True,
            text=True,
            timeout=2,
            check=True,
        )
        start = datetime.strptime(result.stdout.strip(), "%a %b %d %H:%M:%S %Y").replace(tzinfo=UTC)
        # Preserve the legacy clock tolerance. App moves make server paths unreliable.
        return start - recorded > timedelta(seconds=5)
    except (OSError, ValueError, subprocess.SubprocessError):
        return False


def _legacy_owner(root: Path, project: str, key: str) -> str | None:
    """Old sessions can outlive an upgrade, including a move of the old app."""
    folder = root / "browser-state" / "gstack" / project / key
    for marker in folder.glob("*/.gstack/browse.json"):
        try:
            data = json.loads(marker.read_bytes())
        except (ValueError, OSError):
            continue
        if (
            isinstance(data, dict)
            and _alive(data.get("pid"))
            and not _legacy_pid_reused(data["pid"], data.get("startedAt"))
        ):
            return f"browser-session:{project}:{key}:{marker.parents[1].name}"
    return None


def _chromium_busy(profile_dir: Path) -> bool:
    # Chromium itself may outlive a crashed worker, including a legacy owner.
    lock = profile_dir / "SingletonLock"
    try:
        return _alive(int(os.readlink(lock).rsplit("-", 1)[-1]))
    except (OSError, ValueError):
        return os.path.lexists(lock)


def _launch(data_dir: Path, session_ref: str, lease: BinaryIO) -> subprocess.Popen[bytes]:
    # Keep native browser controls, daemon credentials and inherited Node overrides out.
    env = {
        k: v
        for k, v in os.environ.items()
        if k in {"HOME", "TMPDIR", "PATH", "LANG", "USER", "LOGNAME", "DISPLAY", "XDG_RUNTIME_DIR"}
        or k.startswith("LC_")
    }
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "stackos.browser.worker",
            str(data_dir.resolve()),
            session_ref,
            str(lease.fileno()),
        ],
        pass_fds=(lease.fileno(),),
        start_new_session=True,
        cwd=Path(__file__).resolve().parents[2],
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    # A daemon restart must never terminate the worker. Reap it while still its parent.
    threading.Thread(target=process.wait, daemon=True).start()
    return process


class BrowserRuntime:
    def __init__(self, *, data_dir: Path | None = None) -> None:
        self._data_dir = data_dir

    def status(self, *, data_dir: Path | None = None) -> RuntimeStatus:
        installed = distribution.driver_ready()
        ready, reason = distribution.verify_browser_runtime(
            data_dir=_data_dir(data_dir or self._data_dir)
        )
        return RuntimeStatus(
            provider=BROWSER_PROVIDER,
            package_installed=installed,
            package_version=distribution.PLAYWRIGHT_VERSION if installed else None,
            browser_downloaded=ready,
            live_session_refs=[],
            repair=None if ready else f"{reason} {distribution.BROWSER_RUNTIME_REPAIR}",
        )

    async def inspect_session(
        self,
        *,
        session_ref: str,
        profile_ref: str,
        profile_dir: Path,
        state_file: Path,
        data_dir: Path,
    ) -> NativeSessionState:
        owner = ipc.read_owner(state_file)
        if _locked(state_file):
            if owner and owner.session_ref == session_ref and _alive(owner.pid):
                try:
                    await ipc.request(owner, "health", timeout=1.5)
                except ValueError:
                    return NativeSessionState(
                        session_ref, profile_ref, "failed", True, False, owner.pid, _BUSY_REPAIR
                    )
                return NativeSessionState(
                    session_ref,
                    profile_ref,
                    "running",
                    True,
                    True,
                    owner.pid,
                    instance_id=owner.instance_id,
                )
            repair = _PROFILE_OWNER_REPAIR
        elif _legacy_owner(data_dir, profile_dir.parent.name, profile_dir.name) or _chromium_busy(
            profile_dir
        ):
            repair = _LEGACY_REPAIR
        else:
            repair = "Use browser.session.start to reopen this saved profile."
        return NativeSessionState(session_ref, profile_ref, "stale", False, False, None, repair)

    async def start_session(
        self,
        *,
        session_ref: str,
        profile_ref: str,
        profile_dir: Path,
        state_file: Path,
        data_dir: Path,
        admit: Callable[[], None] | None = None,
    ) -> NativeSessionState:
        async with _profile_lock(profile_dir):
            if _locked(state_file):
                owner = ipc.read_owner(state_file)
                if owner and owner.session_ref.rpartition(":")[0] == session_ref.rpartition(":")[0]:
                    observed = await self.inspect_session(
                        session_ref=owner.session_ref,
                        profile_ref=profile_ref,
                        profile_dir=profile_dir,
                        state_file=state_file,
                        data_dir=data_dir,
                    )
                    if owner.session_ref == session_ref and observed.healthy:
                        return observed
                    raise ConflictError(
                        "A browser session already owns this profile",
                        data={
                            "owner_session_ref": owner.session_ref,
                            "owner_healthy": observed.healthy,
                            "repair": _PROFILE_OWNER_REPAIR if observed.healthy else _BUSY_REPAIR,
                        },
                    )
                raise ConflictError(_BUSY_REPAIR)
            legacy = _legacy_owner(data_dir, profile_dir.parent.name, profile_dir.name)
            if legacy or _chromium_busy(profile_dir):
                raise ConflictError(
                    _LEGACY_REPAIR, data={"owner_session_ref": legacy, "repair": _LEGACY_REPAIR}
                )
            ready = self.status(data_dir=data_dir)
            if not ready.browser_downloaded:
                raise ValidationError(
                    "Chromium is unavailable",
                    data={"provider": BROWSER_PROVIDER, "repair": ready.repair},
                )
            try:
                for path in (profile_dir, state_file.parent):
                    if path.resolve() != data_dir.resolve() / path.relative_to(data_dir):
                        raise ValidationError("Browser profile paths must stay in managed storage")
                    path.mkdir(mode=0o700, parents=True, exist_ok=True)
                    path.chmod(0o700)
                with _lease(state_file) as lease:
                    previous = ipc.read_owner(state_file)
                    if admit:
                        admit()
                    process = _launch(data_dir, session_ref, lease)
            except BlockingIOError as exc:
                raise ConflictError(_BUSY_REPAIR) from exc
            except OSError as exc:
                raise ValidationError("Cannot launch the local Playwright worker") from exc
            deadline = asyncio.get_running_loop().time() + 24
            while process.poll() is None and asyncio.get_running_loop().time() < deadline:
                owner = ipc.read_owner(state_file)
                if (
                    owner
                    and owner != previous
                    and owner.pid == process.pid
                    and owner.session_ref == session_ref
                ):
                    observed = await self.inspect_session(
                        session_ref=session_ref,
                        profile_ref=profile_ref,
                        profile_dir=profile_dir,
                        state_file=state_file,
                        data_dir=data_dir,
                    )
                    if observed.healthy:
                        return observed
                    break
                await asyncio.sleep(0.05)
            raise ValidationError(
                "Playwright did not open a healthy visible Chromium session",
                data={
                    "repair": "Check browser.session.status and browser.runtime.status. "
                    "Close any prior browser using this profile normally."
                },
            )

    async def stop_session(
        self,
        *,
        session_ref: str,
        profile_ref: str,
        profile_dir: Path,
        state_file: Path,
        data_dir: Path,
    ) -> NativeSessionState:
        async with _profile_lock(profile_dir):
            owner = ipc.read_owner(state_file)
            if not _locked(state_file) or not owner or owner.session_ref != session_ref:
                if _legacy_owner(data_dir, profile_dir.parent.name, profile_dir.name):
                    raise ConflictError(_LEGACY_REPAIR)
                return NativeSessionState(session_ref, profile_ref, "stale", False, False, None)
            try:
                await ipc.request(owner, "stop", timeout=8)
            except ValueError as exc:
                raise ConflictError(_BUSY_REPAIR) from exc
            deadline = asyncio.get_running_loop().time() + _STOP_TIMEOUT_SECONDS
            while asyncio.get_running_loop().time() < deadline:
                if not _alive(owner.pid) and ipc.read_owner(state_file) != owner:
                    return NativeSessionState(
                        session_ref, profile_ref, "stopped", False, False, None
                    )
                await asyncio.sleep(0.05)
            raise ConflictError("Browser shutdown incomplete. Wait for the owner to retire.")

    def project_busy(self, *, project_id: int, data_dir: Path) -> bool:
        project = f"project-{project_id}"
        profiles = data_dir / "browser-profiles" / BROWSER_PROFILE_DIRNAME / project
        if any(
            lock.locked() and Path(key).parent == profiles.resolve()
            for key, lock in _PROFILE_LOCKS.items()
        ):
            return True
        current = data_dir / "browser-state" / BROWSER_PROVIDER / project
        legacy = data_dir / "browser-state" / "gstack" / project
        return (
            any(_locked(path / "owner.json") for path in current.glob("*"))
            or any(_legacy_owner(data_dir, project, path.name) for path in legacy.glob("*"))
            or any(_chromium_busy(path) for path in profiles.glob("*"))
        )

    async def discover_sessions(
        self, *, project_id: int, data_dir: Path | None = None
    ) -> dict[str, NativeSessionState]:
        root = _data_dir(data_dir or self._data_dir)
        project = f"project-{project_id}"
        found: dict[str, NativeSessionState] = {}
        for path in (root / "browser-state" / BROWSER_PROVIDER / project).glob("*/owner.json"):
            owner = ipc.read_owner(path)
            key = path.parent.name
            if owner and owner.session_ref.startswith(f"browser-session:{project}:{key}:"):
                found[owner.session_ref] = await self.inspect_session(
                    session_ref=owner.session_ref,
                    profile_ref=f"browser-profile:{project}:{key}",
                    state_file=path,
                    data_dir=root,
                    profile_dir=browser_profile_dir(root, project_id=project_id, profile_key=key),
                )
        return found


_RUNTIME = BrowserRuntime()


def get_browser_runtime() -> BrowserRuntime:
    return _RUNTIME
