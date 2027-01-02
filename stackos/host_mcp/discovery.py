"""Shared executable discovery for MCP host CLIs."""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import time
from collections.abc import Iterable, Iterator, Mapping
from pathlib import Path
from threading import Lock

SHELL_DISCOVERY_TIMEOUT_SECONDS = 3
SUPPORTED_LOGIN_SHELLS = {"bash", "sh", "zsh"}
_LOGIN_SHELL_PATH_TTL_SECONDS = 30.0
_login_shell_path_lock = Lock()
_login_shell_path_cache: dict[tuple[str, str, str], tuple[float, str | None]] = {}


def resolve_cli_bin(
    command_name: str,
    *,
    env_var: str | None = None,
    explicit: str | None = None,
    common_candidates: Iterable[str] = (),
    app_bundle_candidates: Iterable[str] = (),
) -> str | None:
    """Find a host CLI from the current PATH, known installs, or a login shell."""

    return next(
        iter_cli_bins(
            command_name,
            env_var=env_var,
            explicit=explicit,
            common_candidates=common_candidates,
            app_bundle_candidates=app_bundle_candidates,
        ),
        None,
    )


def iter_cli_bins(
    command_name: str,
    *,
    env_var: str | None = None,
    explicit: str | None = None,
    preferred_candidates: Iterable[str] = (),
    common_candidates: Iterable[str] = (),
    app_bundle_candidates: Iterable[str] = (),
) -> Iterator[str]:
    """Yield ordered, deduplicated executable candidates lazily.

    Login-shell discovery only runs if the caller exhausts earlier PATH,
    known-install, and app-bundle candidates.
    """

    if explicit is not None:
        resolved = executable_path_or_none(explicit)
        if resolved:
            yield resolved
        return

    if env_var:
        override = os.environ.get(env_var)
        if override is not None:
            resolved = executable_path_or_none(override)
            if resolved:
                yield resolved
            return

    seen: set[str] = set()

    def maybe(candidate: str | None) -> str | None:
        if candidate and candidate not in seen:
            seen.add(candidate)
            return candidate
        return None

    for candidate in expand_candidate_paths(preferred_candidates):
        found = maybe(executable_path_or_none(candidate))
        if found:
            yield found
    found = maybe(shutil.which(command_name))
    if found:
        yield found

    for candidate in expand_candidate_paths(common_candidates):
        found = maybe(executable_path_or_none(candidate))
        if found:
            yield found

    for candidate in expand_candidate_paths(app_bundle_candidates):
        found = maybe(executable_path_or_none(candidate))
        if found:
            yield found

    found = maybe(discover_with_login_shell(command_name))
    if found:
        yield found


def resolve_cli_bins(
    command_name: str,
    *,
    env_var: str | None = None,
    explicit: str | None = None,
    preferred_candidates: Iterable[str] = (),
    common_candidates: Iterable[str] = (),
    app_bundle_candidates: Iterable[str] = (),
) -> list[str]:
    """Return ordered, deduplicated executable candidates for a host CLI."""

    return list(
        iter_cli_bins(
            command_name,
            env_var=env_var,
            explicit=explicit,
            preferred_candidates=preferred_candidates,
            common_candidates=common_candidates,
            app_bundle_candidates=app_bundle_candidates,
        )
    )


# Tracker, forge and daemon credentials belong to the controller. Native CLIs use
# their own sign-in; model-provider keys therefore stay available to them.
CONTROLLER_SECRET_ENV_KEYS = frozenset(
    {
        "GH_ENTERPRISE_TOKEN",
        "GH_TOKEN",
        "GITHUB_ENTERPRISE_TOKEN",
        "GITHUB_TOKEN",
        "GITLAB_TOKEN",
        "LINEAR_API_KEY",
        "STACKOS_API_TOKEN",
        "STACKOS_AUTH_TOKEN",
        "STACKOS_TOKEN",
    }
)

_GIT_OPTIONS = "GIT_CONFIG_PARAMETERS"
_NETWORK_REMOTES = ("https://", "http://", "ssh://", "git://", "git+ssh://", "ssh+git://", "git@")
# Other names a Git host CLI takes a sign-in from, or a host that it then looks one up for.
_GIT_HOST_NAMES = frozenset({"GH_HOST", "GITLAB_ACCESS_TOKEN", "GITLAB_HOST", "OAUTH_TOKEN"})


def unattended_env(env: Mapping[str, str], project_dir: Path) -> dict[str, str]:
    """Keep the operator's Git host access away from a process nobody is watching.

    A Git host CLI finds no saved sign-in. A push to a network address or to a remote of this
    repository goes to an address that does not exist. Fetching still works, unless Git signs
    in through that CLI. This stops mistakes, not a process that sets out to undo it.
    """
    hidden = CONTROLLER_SECRET_ENV_KEYS | _GIT_HOST_NAMES
    kept = {k: v for k, v in env.items() if k.upper() not in hidden}
    kept.update(GH_CONFIG_DIR="/dev/null", GLAB_CONFIG_DIR="/dev/null")
    listing = ["git", "config", "-z", "--get-regexp", r"^remote\..*\.(push)?url$"]
    found = subprocess.run(listing, cwd=project_dir, env=kept, capture_output=True, check=False)
    rules = [("pushInsteadOf", prefix) for prefix in _NETWORK_REMOTES]
    # Git leaves a pushurl alone and prefers the longest match, so each full address gets a
    # rule as well. It beats a shorter one that the operator set for the same host.
    for row in os.fsdecode(found.stdout).split("\0")[:-1]:
        name, _, url = row.partition("\n")
        if url:  # An empty one would match every address.
            rules.append(("insteadOf" if name.endswith(".pushurl") else "pushInsteadOf", url))
    quoted = ((kind, url.replace("'", "'\\''")) for kind, url in rules)
    refuse = [f"'url.unattended-push-refused://.{kind}'='{url}'" for kind, url in quoted]
    # This variable reaches every Git process below, as it does for `git -c`. Git rejects the
    # whole value when it starts with a space.
    kept[_GIT_OPTIONS] = " ".join(filter(None, [env.get(_GIT_OPTIONS), *refuse]))
    return kept


def subprocess_env_for_cli(cli_bin: str) -> dict[str, str]:
    env = {
        key: value
        for key, value in os.environ.items()
        if key.upper() not in CONTROLLER_SECRET_ENV_KEYS
    }
    parent = str(Path(cli_bin).expanduser().parent)
    path = env.get("PATH", "")
    parts = [parent, *[part for part in path.split(os.pathsep) if part]]
    env["PATH"] = os.pathsep.join(dict.fromkeys(parts))
    return env


def executable_identity(cli_bin: str) -> tuple[int, ...] | None:
    """File identity for one observation, without executing another native read."""
    try:
        info = Path(cli_bin).stat()
    except OSError:
        return None
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def run_cli_version(
    cli_bin: str, *, before: tuple[int, ...] | None
) -> subprocess.CompletedProcess[str]:
    """Allow one slower cold start only for the same executable."""

    def run(timeout: int) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [cli_bin, "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            errors="replace",
            check=False,
            timeout=timeout,
            env=subprocess_env_for_cli(cli_bin),
        )

    try:
        return run(3)
    except subprocess.TimeoutExpired:
        if before is None or before != executable_identity(cli_bin):
            raise
        return run(5)


def probe_cli_version(cli_bin: str) -> tuple[str, str | None]:
    """Bounded, noninteractive runnable evidence; unknown version is not absence."""
    try:
        result = run_cli_version(cli_bin, before=executable_identity(cli_bin))
    except subprocess.TimeoutExpired:
        return "unknown", None
    except OSError:
        return "unavailable", None
    if result.returncode != 0:
        return "unavailable", None
    # Never publish arbitrary stdout, paths, account identity or diagnostics.
    version = re.search(
        r"(?<![\w.])\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?(?![\w.])", result.stdout[:4096]
    )
    return "available", version[0] if version else None


def _login_shell_path(shell: str) -> str | None:
    key = (shell, os.environ.get("PATH", ""), os.environ.get("HOME", ""))
    now = time.monotonic()
    with _login_shell_path_lock:
        cached = _login_shell_path_cache.get(key)
        if cached is not None and now - cached[0] < _LOGIN_SHELL_PATH_TTL_SECONDS:
            return cached[1]
    try:
        result = subprocess.run(
            [shell, "-lc", 'printf "%s" "$PATH"'],
            capture_output=True,
            text=True,
            check=False,
            timeout=SHELL_DISCOVERY_TIMEOUT_SECONDS,
        )
    except Exception:
        return None
    resolved = result.stdout.strip() if result.returncode == 0 else ""
    value = resolved or None
    with _login_shell_path_lock:
        _login_shell_path_cache[key] = (time.monotonic(), value)
    return value


def discover_with_login_shell(command_name: str) -> str | None:
    shell = os.environ.get("SHELL")
    if not shell:
        return None
    shell_name = Path(shell).name
    if shell_name not in SUPPORTED_LOGIN_SHELLS:
        return None
    login_path = _login_shell_path(shell)
    if login_path:
        found = shutil.which(command_name, path=login_path)
        if found:
            return executable_path_or_none(found)
    return None


def expand_candidate_paths(candidates: Iterable[str]) -> list[Path]:
    paths: list[Path] = []
    for candidate in candidates:
        expanded = str(Path(candidate).expanduser())
        matches = glob.glob(expanded) if glob.has_magic(expanded) else [expanded]
        paths.extend(Path(match) for match in sorted(matches, key=_natural_path_key, reverse=True))
    return paths


def _natural_path_key(value: str) -> str:
    return re.sub(r"\d+", lambda match: f"{int(match.group()):020d}", value.lower())


def executable_path_or_none(candidate: str | Path) -> str | None:
    raw = str(candidate).strip()
    if not raw:
        return None
    if os.path.sep not in raw:
        return shutil.which(raw)
    path = Path(raw).expanduser()
    try:
        if path.is_file() and os.access(path, os.X_OK):
            return str(path)
    except OSError:
        return None
    return None
