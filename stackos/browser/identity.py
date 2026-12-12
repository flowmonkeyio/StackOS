"""Browser references and paths shared by the daemon, worker and standalone CLI."""

from __future__ import annotations

import re
from pathlib import Path

BROWSER_PROVIDER = "playwright"
BROWSER_PROFILE_DIRNAME = "playwright-chromium"
_SAFE_KEY_RE = re.compile(r"[^a-zA-Z0-9_.-]+")
_CANONICAL_BROWSER_KEY = r"[a-z0-9_](?:[a-z0-9_.-]{0,158}[a-z0-9_])?"
_SESSION_REF_RE = re.compile(
    rf"^browser-session:project-([1-9][0-9]*):({_CANONICAL_BROWSER_KEY}):({_CANONICAL_BROWSER_KEY})$"
)


def project_id_from_session_ref(session_ref: str) -> int:
    """Read project scope from one exact, canonical session reference."""
    match = _SESSION_REF_RE.fullmatch(session_ref)
    if match is None:
        raise ValueError("browser session_ref must be a canonical full session reference")
    return int(match.group(1))


def safe_browser_key(value: str) -> str:
    """Normalize a profile/session key for refs and daemon-owned paths."""
    clean = _SAFE_KEY_RE.sub("-", value.strip()).strip(".-").lower()
    if not clean:
        raise ValueError("browser key must contain at least one safe character")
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


def owner_file(data_dir: Path, *, project_id: int, profile_key: str) -> Path:
    return (
        Path(data_dir)
        / "browser-state"
        / BROWSER_PROVIDER
        / f"project-{project_id}"
        / safe_browser_key(profile_key)
        / "owner.json"
    )
