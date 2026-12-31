"""Resolve the pull request publisher for one repository."""

from __future__ import annotations

import shutil
import subprocess
from urllib.parse import urlsplit

from stackos.headless.config import RepoContract, _load_bounded_slice_module

_GITHUB_HOST = "github.com"


def remote_host(url: str) -> str | None:
    """Return the host of an https, ssh or scp-style Git remote, or None for anything else."""
    if not url.isprintable() or any(ch.isspace() or ch == "\\" for ch in url):
        return None
    if "://" in url:
        try:
            parts = urlsplit(url)
            return parts.hostname if parts.scheme.casefold() in {"https", "ssh"} else None
        except ValueError:
            return None
    # Git reads a remote as scp-style only when no slash precedes the first colon.
    authority, colon, _path = url.partition(":")
    if not colon or "/" in authority:
        return None
    return authority.rpartition("@")[2].casefold() or None


def require_github_publisher(contract: RepoContract) -> str:
    """Return the `gh` path when every push target of `origin` is on GitHub."""
    proc = subprocess.run(
        ["git", "remote", "get-url", "--push", "--all", "origin"],
        cwd=contract.repo_path,
        env=_load_bounded_slice_module().command_env(),
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    remotes = proc.stdout.splitlines() if proc.returncode == 0 else []
    if not remotes:
        remotes = [""]
    if contract.git_remote_url:
        remotes.append(contract.git_remote_url)
    unsupported = [remote_host(url) for url in remotes if remote_host(url) != _GITHUB_HOST]
    if unsupported:
        raise RuntimeError(
            f"UNSUPPORTED_VCS_PROVIDER: {contract.name} has a push or workspace remote on "
            f"{unsupported[0] or 'no recognized host'}. Headless delivery publishes only to "
            f"{_GITHUB_HOST}, and StackOS has no local-only delivery setting."
        )
    gh_bin = shutil.which("gh")
    if gh_bin is None:
        raise RuntimeError("The GitHub CLI `gh` is not on PATH. Install it, then `gh auth login`.")
    return gh_bin


def github_auth_error(gh_bin: str) -> str | None:
    """Return why `gh` cannot publish, or None when it is signed in."""
    try:
        proc = subprocess.run(
            [gh_bin, "auth", "status", "--hostname", _GITHUB_HOST],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"`gh auth status` failed: {type(exc).__name__}"
    return None if proc.returncode == 0 else "`gh` is not signed in to GitHub. Run `gh auth login`."
