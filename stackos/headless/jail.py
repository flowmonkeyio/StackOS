"""Write-scope diff jail, protected-control snapshot, and deterministic proof gate."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from contextlib import suppress
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from typing import Any

from stackos.headless.config import _load_bounded_slice_module
from stackos.headless.lease import HeadlessExecutionFence
from stackos.host_mcp.agent_execution import ManagedProcessControl

# Unconditionally protected control surfaces: can NEVER be unlocked by globs or flags (F07).
UNCONDITIONAL_PROTECTED_PATH_PREFIXES = (
    ".codex/agents/",
    ".git/",
    ".stackos/",
)
UNCONDITIONAL_PROTECTED_EXACT_NAMES = frozenset(
    {
        "repos.yaml",
        ".codex/agents",
        ".git",
        ".stackos",
    }
)

DEFAULT_PROTECTED_PATH_PREFIXES = (
    ".codex/agents/",
    ".codex/config.toml",
    ".git/",
    ".github/workflows/",
    ".stackos/",
    ".gemini/",
)
DEFAULT_PROTECTED_EXACT_NAMES = frozenset(
    {
        "repos.yaml",
        ".codex/config.toml",
        "AGENTS.md",
        "CLAUDE.md",
    }
)

# Benign local execution/runtime caches ignored when enumerating untracked ignored files.
_BENIGN_IGNORED_CACHE_PREFIXES = (
    "node_modules/",
    ".venv/",
    ".pytest_cache/",
    ".mypy_cache/",
    ".ruff_cache/",
)


@dataclass(frozen=True)
class WriteScopeCheckResult:
    ok: bool
    touched_files: tuple[str, ...]
    unauthorized_files: tuple[str, ...] = ()
    protected_violations: tuple[str, ...] = ()
    exceeded_max_files: bool = False
    max_files: int | None = None
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _clean_rel(value: str) -> str:
    cleaned = value.strip()
    while cleaned.startswith("./"):
        cleaned = cleaned.removeprefix("./")
    return cleaned.lstrip("/")


def _glob_to_regex(pattern: str) -> re.Pattern[str]:
    """Translate a POSIX repo-relative glob (`*`, `?`, `**`) into an exact path regex."""
    norm = _clean_rel(pattern)
    parts: list[str] = ["^"]
    i = 0
    n = len(norm)
    while i < n:
        ch = norm[i]
        if ch == "*":
            if i + 1 < n and norm[i + 1] == "*":
                if i + 2 < n and norm[i + 2] == "/":
                    parts.append("(?:.+/)?")
                    i += 3
                    continue
                parts.append(".*")
                i += 2
                continue
            parts.append("[^/]*")
            i += 1
        elif ch == "?":
            parts.append("[^/]")
            i += 1
        else:
            parts.append(re.escape(ch))
            i += 1
    parts.append("$")
    return re.compile("".join(parts))


def path_matches_any_glob(rel_posix_path: str, globs: tuple[str, ...] | list[str]) -> bool:
    """Match a POSIX repo-relative path strictly (`*` and `?` never cross `/`)."""
    clean = _clean_rel(rel_posix_path)
    for pattern in globs:
        pat = _clean_rel(pattern)
        if not pat:
            continue
        if _glob_to_regex(pat).match(clean):
            return True
    return False


def resolve_declared_paths(
    worktree: Path, declared: tuple[str, ...], *, repo_root: Path
) -> tuple[str, ...]:
    """Map declared role files to worktree-relative paths that the jail must also protect.

    A declaration that is a symlink, or passes through one, protects both the link and
    its target. A path outside the repository adds nothing because the jail covers only
    the worktree. The result can only extend the static protected paths.
    """
    real_worktree = worktree.resolve(strict=True)
    roots = (worktree, real_worktree, repo_root, repo_root.resolve(strict=True))
    protected: set[str] = set()
    for raw in declared:
        path = Path(raw)
        if path.is_absolute():
            parts = Path(os.path.normpath(path)).parts
            root = next(
                (
                    r.parts
                    for r in roots
                    if [x.casefold() for x in parts[: len(r.parts)]]
                    == [x.casefold() for x in r.parts]
                ),
                None,
            )
            if root is None:
                continue
            path = Path(*parts[len(root) :])
        lexical = os.path.normpath(path)
        if lexical != ".." and not lexical.startswith("../"):
            protected.add(PurePosixPath(lexical).as_posix())
        with suppress(OSError, RuntimeError):
            target = (real_worktree / path).resolve()
            if target.is_relative_to(real_worktree):
                protected.add(target.relative_to(real_worktree).as_posix())
    return tuple(sorted(protected - {"."}))


def matches_declared_path(rel_posix_path: str, declared: tuple[str, ...]) -> bool:
    folded = _clean_rel(rel_posix_path).casefold()
    return any(folded == p.casefold() or folded.startswith(f"{p.casefold()}/") for p in declared)


def _is_unconditionally_protected_path(
    rel_posix_path: str, declared_paths: tuple[str, ...] = ()
) -> bool:
    """Return True for control files that cannot be unlocked by any glob or flag."""
    if matches_declared_path(rel_posix_path, declared_paths):
        return True
    clean = _clean_rel(rel_posix_path)
    folded = clean.casefold()
    folded_exact = {name.casefold() for name in UNCONDITIONAL_PROTECTED_EXACT_NAMES}
    if folded in folded_exact or PurePosixPath(folded).name == "repos.yaml":
        return True
    return any(
        folded == prefix.rstrip("/").casefold() or folded.startswith(prefix.casefold())
        for prefix in UNCONDITIONAL_PROTECTED_PATH_PREFIXES
    )


def _is_protected_path(rel_posix_path: str) -> bool:
    if _is_unconditionally_protected_path(rel_posix_path):
        return True
    clean = _clean_rel(rel_posix_path)
    folded = clean.casefold()
    folded_exact = {name.casefold() for name in DEFAULT_PROTECTED_EXACT_NAMES}
    if folded in folded_exact or PurePosixPath(folded).name == "repos.yaml":
        return True
    return any(
        folded == prefix.rstrip("/").casefold() or folded.startswith(prefix.casefold())
        for prefix in DEFAULT_PROTECTED_PATH_PREFIXES
    )


def _explicitly_authorizes_protected_path(
    rel_posix_path: str, allowed_globs: tuple[str, ...] | list[str] | None
) -> bool:
    """Require an explicit narrow prefix/name rather than `*` or `**` for protected files."""
    if _is_unconditionally_protected_path(rel_posix_path):
        return False
    if not allowed_globs:
        return False
    clean = _clean_rel(rel_posix_path)
    folded = clean.casefold()
    for raw in allowed_globs:
        pat = _clean_rel(raw)
        pat_folded = pat.casefold()
        if pat in {"*", "**", "**/*"}:
            continue
        if folded in {".codex/config.toml", "agents.md", "claude.md"} and pat_folded == folded:
            return True
        if (
            folded.startswith(".github/workflows/")
            and pat_folded.startswith(".github/workflows/")
            and path_matches_any_glob(folded, (pat_folded,))
        ):
            return True
        if (
            folded.startswith(".gemini/")
            and pat_folded.startswith(".gemini/")
            and path_matches_any_glob(folded, (pat_folded,))
        ):
            return True
    return False


def _has_escaping_symlink_component(wt_root: Path, rel_posix_path: str) -> bool:
    """Detect leaf or intermediate directory symlinks whose target escapes `wt_root`."""
    cur = wt_root
    for part in PurePosixPath(_clean_rel(rel_posix_path)).parts:
        if part in {"", "."}:
            continue
        if part == "..":
            return True
        cur = cur / part
        if cur.is_symlink():
            try:
                target = (cur.parent / os.readlink(cur)).resolve()
            except (OSError, RuntimeError):
                return True
            if not target.is_relative_to(wt_root):
                return True
    return False


def _is_benign_ignored_cache_path(rel_posix_path: str) -> bool:
    clean = _clean_rel(rel_posix_path)
    folded = clean.casefold()
    if _is_protected_path(clean):
        return False
    parts = PurePosixPath(folded).parts
    if not parts:
        return False
    if parts[-1] == ".ds_store" or "__pycache__" in parts:
        return True
    return any(folded.startswith(prefix) for prefix in _BENIGN_IGNORED_CACHE_PREFIXES)


def _hash_filesystem_entry(path: Path) -> str:
    try:
        st = os.lstat(path)
    except OSError as exc:
        return f"error:{exc.errno}"
    if stat.S_ISLNK(st.st_mode):
        try:
            return f"symlink:{os.readlink(path)}"
        except OSError as exc:
            return f"symlink_error:{exc.errno}"
    if stat.S_ISREG(st.st_mode):
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError as exc:
            return f"read_error:{exc.errno}"
        return f"file:{st.st_mode & 0o777:04o}:{digest}"
    return f"mode:{st.st_mode:o}"


def snapshot_protected_control_state(
    worktree_path: Path, declared_paths: tuple[str, ...] = ()
) -> dict[str, str]:
    """Capture SHA-256/lstat snapshot of protected control paths and Git hooks/config."""
    bs = _load_bounded_slice_module()
    env = bs.command_env()
    wt_root = worktree_path.resolve(strict=True)
    snapshot: dict[str, str] = {}

    def _walk_rel_tree(base: Path, prefix_label: str, sub: Path) -> None:
        if not sub.exists() and not sub.is_symlink():
            return
        if sub.is_symlink() or not sub.is_dir():
            rel_key = f"{prefix_label}{sub.relative_to(base).as_posix()}"
            snapshot[rel_key] = _hash_filesystem_entry(sub)
            return
        for dirpath, dirnames, filenames in os.walk(sub, followlinks=False):
            cur = Path(dirpath)
            dirnames.sort()
            for dname in list(dirnames):
                dpath = cur / dname
                if dpath.is_symlink():
                    rel_key = f"{prefix_label}{dpath.relative_to(base).as_posix()}"
                    snapshot[rel_key] = _hash_filesystem_entry(dpath)
            for fname in sorted(filenames):
                fpath = cur / fname
                rel_key = f"{prefix_label}{fpath.relative_to(base).as_posix()}"
                snapshot[rel_key] = _hash_filesystem_entry(fpath)

    # 1. Case-insensitive scan of top-level and nested protected paths inside worktree.
    try:
        top_entries = sorted(os.listdir(wt_root))
    except OSError:
        top_entries = []
    for entry in top_entries:
        folded = entry.casefold()
        candidate = wt_root / entry
        if folded in {".codex", ".stackos", ".gemini"}:
            _walk_rel_tree(wt_root, "", candidate)
        elif folded == ".github" and candidate.is_dir() and not candidate.is_symlink():
            for sub_entry in sorted(os.listdir(candidate)):
                if sub_entry.casefold() == "workflows":
                    _walk_rel_tree(wt_root, "", candidate / sub_entry)
        elif folded in {"agents.md", "claude.md", "repos.yaml"}:
            snapshot[entry] = _hash_filesystem_entry(candidate)

    # Scan nested directories (excluding benign large caches and .git) for any `repos.yaml`.
    for dirpath, dirnames, filenames in os.walk(wt_root, followlinks=False):
        cur = Path(dirpath)
        dirnames[:] = sorted(
            d
            for d in dirnames
            if d.casefold()
            not in {".git", "node_modules", ".venv", "__pycache__", ".pytest_cache", ".mypy_cache"}
            and not (cur / d).is_symlink()
        )
        for fname in sorted(filenames):
            if fname.casefold() == "repos.yaml":
                fpath = cur / fname
                snapshot[fpath.relative_to(wt_root).as_posix()] = _hash_filesystem_entry(fpath)

    for declared in declared_paths:
        _walk_rel_tree(wt_root, "", wt_root / declared)

    # 2. Independent snapshot of worktree-specific and common Git hooks/config/exclude.
    for flag, label in (("--git-dir", ".git-admin/"), ("--git-common-dir", ".git-common/")):
        proc = subprocess.run(
            ["git", "rev-parse", flag],
            cwd=wt_root,
            env=env,
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            continue
        admin_dir = (wt_root / proc.stdout.strip()).resolve()
        for target_rel in ("config", "hooks", "info/exclude"):
            target_path = admin_dir / target_rel
            if target_path.exists() or target_path.is_symlink():
                _walk_rel_tree(admin_dir, label, target_path)

    return snapshot


def diff_protected_control_snapshots(
    before: dict[str, str], after: dict[str, str]
) -> tuple[str, ...]:
    """Return sorted relative keys that were added, deleted, or mutated between snapshots."""
    changed: list[str] = []
    for key in sorted(set(before) | set(after)):
        if before.get(key) != after.get(key):
            changed.append(key)
    return tuple(changed)


def _list_gitignored_worktree_files(worktree_path: Path) -> tuple[str, ...]:
    """List untracked gitignored files (excluding benign runtime/package caches)."""
    bs = _load_bounded_slice_module()
    proc = subprocess.run(
        ["git", "ls-files", "--others", "-i", "--exclude-standard", "-z"],
        cwd=worktree_path,
        env=bs.command_env(),
        capture_output=True,
        timeout=30,
        check=True,
    )
    ignored: set[str] = set()
    for entry in proc.stdout.decode("utf-8", errors="replace").split("\0"):
        if not entry:
            continue
        norm = PurePosixPath(entry).as_posix()
        if _is_benign_ignored_cache_path(norm):
            continue
        ignored.add(norm)
    return tuple(sorted(ignored))


def list_touched_worktree_files(
    worktree_path: Path, base_ref: str, *, include_ignored: bool = False
) -> tuple[str, ...]:
    """List modified, staged, deleted, and non-ignored untracked candidate files vs `base_ref`."""
    bs = _load_bounded_slice_module()
    env = bs.command_env()
    touched: set[str] = set()
    for args in (
        ["git", "diff", "--name-only", "--no-renames", "-z", base_ref],
        ["git", "diff", "--cached", "--name-only", "--no-renames", "-z", base_ref],
        ["git", "ls-files", "--others", "--exclude-standard", "-z"],
    ):
        proc = subprocess.run(
            args,
            cwd=worktree_path,
            env=env,
            capture_output=True,
            timeout=30,
            check=True,
        )
        for entry in proc.stdout.decode("utf-8", errors="replace").split("\0"):
            if not entry:
                continue
            touched.add(PurePosixPath(entry).as_posix())
    if include_ignored:
        touched.update(_list_gitignored_worktree_files(worktree_path))
    return tuple(sorted(touched))


def check_write_scope(
    worktree_path: Path,
    base_ref: str,
    *,
    allowed_write_globs: tuple[str, ...] | list[str] | None = None,
    max_files: int | None = 5,
    allow_protected_writes: bool = False,
    require_non_empty: bool = False,
    baseline_control_snapshot: dict[str, str] | None = None,
    declared_paths: tuple[str, ...] = (),
) -> WriteScopeCheckResult:
    """Enforce write-scope globs, unconditional control-file jail, and candidate file budget."""
    wt_root = worktree_path.resolve(strict=True)
    candidate_files = list_touched_worktree_files(wt_root, base_ref)
    ignored_files = _list_gitignored_worktree_files(wt_root)

    snapshot_drift: tuple[str, ...] = ()
    non_git_drift: list[str] = []
    if baseline_control_snapshot is not None:
        current_snapshot = snapshot_protected_control_state(wt_root, declared_paths)
        snapshot_drift = diff_protected_control_snapshots(
            baseline_control_snapshot, current_snapshot
        )
        for drift_key in snapshot_drift:
            if not drift_key.startswith((".git-admin/", ".git-common/")):
                non_git_drift.append(drift_key)

    touched = tuple(sorted(set(candidate_files)))
    inspected = tuple(sorted(set(candidate_files) | set(ignored_files) | set(non_git_drift)))

    protected_violations: list[str] = []
    unauthorized: list[str] = []

    for drift_key in snapshot_drift:
        if drift_key.startswith((".git-admin/", ".git-common/")):
            protected_violations.append(drift_key)

    for rel in inspected:
        if _has_escaping_symlink_component(wt_root, rel):
            unauthorized.append(rel)
            continue

        if _is_unconditionally_protected_path(rel, declared_paths):
            protected_violations.append(rel)
            continue

        if _is_protected_path(rel) and not (
            allow_protected_writes
            or _explicitly_authorizes_protected_path(rel, allowed_write_globs)
        ):
            protected_violations.append(rel)
            continue

        if allowed_write_globs is not None and not path_matches_any_glob(rel, allowed_write_globs):
            unauthorized.append(rel)

    dedup_protected = tuple(dict.fromkeys(protected_violations))
    dedup_unauthorized = tuple(dict.fromkeys(unauthorized))

    if require_non_empty and not touched and not dedup_protected and not dedup_unauthorized:
        return WriteScopeCheckResult(
            ok=False,
            touched_files=touched,
            max_files=max_files,
            reason="No candidate changes found in worktree.",
        )

    exceeded_budget = max_files is not None and len(touched) > max_files
    reasons: list[str] = []
    if dedup_protected:
        joined = ", ".join(dedup_protected)
        reasons.append(f"Protected control files modified without authorization: {joined}")
    if dedup_unauthorized:
        reasons.append(f"Files outside allowedWriteGlobs: {', '.join(dedup_unauthorized)}")
    if exceeded_budget:
        reasons.append(f"Touched {len(touched)} files, exceeding max_files={max_files}")

    return WriteScopeCheckResult(
        ok=not (dedup_protected or dedup_unauthorized or exceeded_budget),
        touched_files=touched,
        unauthorized_files=dedup_unauthorized,
        protected_violations=dedup_protected,
        exceeded_max_files=exceeded_budget,
        max_files=max_files,
        reason="; ".join(reasons) if reasons else None,
    )


def compute_worktree_tree_sha(worktree_path: Path) -> str:
    """Compute candidate git tree SHA using a temporary index without mutating HEAD."""
    bs = _load_bounded_slice_module()
    base_env = bs.command_env()
    wt_root = worktree_path.resolve(strict=True)
    with NamedTemporaryFile(prefix="stackos-idx-", delete=False) as tmp_idx:
        temp_index = Path(tmp_idx.name)
    temp_index.unlink(missing_ok=True)
    try:
        git_dir_proc = subprocess.run(
            ["git", "rev-parse", "--git-dir"],
            cwd=wt_root,
            env=base_env,
            capture_output=True,
            text=True,
            timeout=10,
            check=True,
        )
        real_index = (wt_root / git_dir_proc.stdout.strip() / "index").resolve()
        if real_index.is_file():
            shutil.copy2(real_index, temp_index)
        idx_env = {**base_env, "GIT_INDEX_FILE": str(temp_index)}
        subprocess.run(
            ["git", "add", "-A"],
            cwd=wt_root,
            env=idx_env,
            capture_output=True,
            timeout=30,
            check=True,
        )
        tree_proc = subprocess.run(
            ["git", "write-tree"],
            cwd=wt_root,
            env=idx_env,
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
        return tree_proc.stdout.strip()
    finally:
        temp_index.unlink(missing_ok=True)


@dataclass(frozen=True)
class DeterministicGateResult:
    ok: bool
    tree_sha: str | None
    write_scope: WriteScopeCheckResult
    exit_code: int | None = None
    log_path: str | None = None
    receipt_path: str | None = None
    reason: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "tree_sha": self.tree_sha,
            "write_scope": self.write_scope.to_dict(),
            "exit_code": self.exit_code,
            "log_path": self.log_path,
            "receipt_path": self.receipt_path,
            "reason": self.reason,
        }


def run_deterministic_gate(
    worktree_path: Path,
    logs_dir: Path,
    gate_command: tuple[str, ...] | list[str],
    *,
    base_sha: str,
    allowed_write_globs: tuple[str, ...] | list[str] | None = None,
    max_files: int | None = 5,
    allow_protected_writes: bool = False,
    baseline_control_snapshot: dict[str, str] | None = None,
    declared_paths: tuple[str, ...] = (),
    execution_fence: HeadlessExecutionFence | None = None,
    timeout_seconds: int = 1800,
) -> DeterministicGateResult:
    """Enforce write-scope jail and run deterministic proof in a managed process group."""
    bs = _load_bounded_slice_module()
    logs_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    effective_baseline = (
        baseline_control_snapshot
        if baseline_control_snapshot is not None
        else snapshot_protected_control_state(worktree_path, declared_paths)
    )
    pre_scope = check_write_scope(
        worktree_path,
        base_sha,
        allowed_write_globs=allowed_write_globs,
        max_files=max_files,
        allow_protected_writes=allow_protected_writes,
        require_non_empty=True,
        baseline_control_snapshot=effective_baseline,
        declared_paths=declared_paths,
    )
    if not pre_scope.ok:
        return DeterministicGateResult(
            ok=False,
            tree_sha=None,
            write_scope=pre_scope,
            reason=pre_scope.reason,
        )

    pre_tree = compute_worktree_tree_sha(worktree_path)
    log_file = logs_dir / "headless-proof.log"
    token_holder: list[str] = []
    control = ManagedProcessControl(
        launch_allowed=execution_fence.is_lease_held if execution_fence is not None else None,
        on_spawn=(
            (
                lambda: token_holder.append(
                    execution_fence.register_spawned_control("deterministic_gate", control)
                )
            )
            if execution_fence is not None
            else None
        ),
    )
    returncode: int | None = None
    timed_out = False
    with log_file.open("wb") as out_stream:
        child = control.spawn(
            list(gate_command),
            cwd=worktree_path,
            env=bs.command_env(),
            stdin=subprocess.DEVNULL,
            stdout=out_stream,
            stderr=subprocess.STDOUT,
        )
        try:
            returncode = child.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            timed_out = True
            control.stop(cancel=True)
            returncode = child.poll()
        except BaseException:
            control.stop(cancel=True)
            if execution_fence is not None and token_holder:
                execution_fence.retire_control(token_holder[0], control, cancel=True)
            raise
        finally:
            if execution_fence is not None and token_holder:
                execution_fence.retire_control(
                    token_holder[0], control, cancel=timed_out or (returncode != 0)
                )
            elif control.retirement_status() != "stopped":
                control.stop(cancel=timed_out or (returncode != 0))

    if timed_out:
        return DeterministicGateResult(
            ok=False,
            tree_sha=pre_tree,
            write_scope=pre_scope,
            exit_code=returncode,
            log_path=str(log_file),
            reason=f"Deterministic gate command timed out after {timeout_seconds}s",
        )

    if returncode != 0:
        return DeterministicGateResult(
            ok=False,
            tree_sha=pre_tree,
            write_scope=pre_scope,
            exit_code=returncode,
            log_path=str(log_file),
            reason=f"Deterministic gate command failed with exit code {returncode}",
        )

    post_scope = check_write_scope(
        worktree_path,
        base_sha,
        allowed_write_globs=allowed_write_globs,
        max_files=max_files,
        allow_protected_writes=allow_protected_writes,
        require_non_empty=True,
        baseline_control_snapshot=effective_baseline,
        declared_paths=declared_paths,
    )
    post_tree = compute_worktree_tree_sha(worktree_path)
    if not post_scope.ok or post_tree != pre_tree:
        return DeterministicGateResult(
            ok=False,
            tree_sha=post_tree,
            write_scope=post_scope,
            exit_code=returncode,
            log_path=str(log_file),
            reason=post_scope.reason or "Deterministic gate command mutated the worktree",
        )

    receipt_path = logs_dir / "headless-proof.json"
    receipt_path.write_text(
        json.dumps(
            {
                "tree": post_tree,
                "base": base_sha,
                "command": list(gate_command),
                "touched_files": list(post_scope.touched_files),
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    return DeterministicGateResult(
        ok=True,
        tree_sha=post_tree,
        write_scope=post_scope,
        exit_code=0,
        log_path=str(log_file),
        receipt_path=str(receipt_path),
    )
