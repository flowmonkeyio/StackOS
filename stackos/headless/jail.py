"""Write-scope diff jail and deterministic proof gate for headless delivery."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile
from typing import Any

from stackos.headless.config import _load_bounded_slice_module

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


def _is_protected_path(rel_posix_path: str) -> bool:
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
    """Require an explicit narrow prefix/name rather than `*` or `**` to unlock protected paths."""
    if not allowed_globs:
        return False
    clean = _clean_rel(rel_posix_path)
    folded = clean.casefold()
    if folded == "repos.yaml" or PurePosixPath(folded).name == "repos.yaml":
        return False
    if folded == ".git" or folded.startswith(".git/") or folded.startswith(".stackos/"):
        return False
    for raw in allowed_globs:
        pat = _clean_rel(raw)
        pat_folded = pat.casefold()
        if pat in {"*", "**", "**/*"}:
            continue
        if (
            folded.startswith(".codex/agents/")
            and pat_folded.startswith(".codex/agents/")
            and path_matches_any_glob(folded, (pat_folded,))
        ):
            return True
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


def list_touched_worktree_files(worktree_path: Path, base_ref: str) -> tuple[str, ...]:
    """List modified, staged, deleted, and untracked non-ignored files relative to `base_ref`."""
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
            if entry:
                touched.add(PurePosixPath(entry).as_posix())
    return tuple(sorted(touched))


def check_write_scope(
    worktree_path: Path,
    base_ref: str,
    *,
    allowed_write_globs: tuple[str, ...] | list[str] | None = None,
    max_files: int | None = 5,
    allow_protected_writes: bool = False,
    require_non_empty: bool = False,
) -> WriteScopeCheckResult:
    """Enforce write-scope globs, protected control-file jail, and file budget."""
    wt_root = worktree_path.resolve(strict=True)
    touched = list_touched_worktree_files(wt_root, base_ref)

    if require_non_empty and not touched:
        return WriteScopeCheckResult(
            ok=False,
            touched_files=touched,
            max_files=max_files,
            reason="No candidate changes found in worktree.",
        )

    protected_violations: list[str] = []
    unauthorized: list[str] = []

    for rel in touched:
        if _has_escaping_symlink_component(wt_root, rel):
            unauthorized.append(rel)
            continue

        if _is_protected_path(rel) and not (
            allow_protected_writes
            or _explicitly_authorizes_protected_path(rel, allowed_write_globs)
        ):
            protected_violations.append(rel)
            continue

        if allowed_write_globs is not None and not path_matches_any_glob(rel, allowed_write_globs):
            unauthorized.append(rel)

    exceeded_budget = max_files is not None and len(touched) > max_files
    reasons: list[str] = []
    if protected_violations:
        joined = ", ".join(protected_violations)
        reasons.append(f"Protected control files modified without authorization: {joined}")
    if unauthorized:
        reasons.append(f"Files outside allowedWriteGlobs: {', '.join(unauthorized)}")
    if exceeded_budget:
        reasons.append(f"Touched {len(touched)} files, exceeding max_files={max_files}")

    return WriteScopeCheckResult(
        ok=not (protected_violations or unauthorized or exceeded_budget),
        touched_files=touched,
        unauthorized_files=tuple(unauthorized),
        protected_violations=tuple(protected_violations),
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
    timeout_seconds: int = 1800,
) -> DeterministicGateResult:
    """Enforce write-scope jail and execute deterministic proof command with CI=true."""
    bs = _load_bounded_slice_module()
    logs_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    pre_scope = check_write_scope(
        worktree_path,
        base_sha,
        allowed_write_globs=allowed_write_globs,
        max_files=max_files,
        allow_protected_writes=allow_protected_writes,
        require_non_empty=True,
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
    with log_file.open("wb") as out_stream:
        proc = subprocess.run(
            list(gate_command),
            cwd=worktree_path,
            env=bs.command_env(),
            stdout=out_stream,
            stderr=subprocess.STDOUT,
            timeout=timeout_seconds,
            check=False,
        )

    if proc.returncode != 0:
        return DeterministicGateResult(
            ok=False,
            tree_sha=pre_tree,
            write_scope=pre_scope,
            exit_code=proc.returncode,
            log_path=str(log_file),
            reason=f"Deterministic gate command failed with exit code {proc.returncode}",
        )

    post_scope = check_write_scope(
        worktree_path,
        base_sha,
        allowed_write_globs=allowed_write_globs,
        max_files=max_files,
        allow_protected_writes=allow_protected_writes,
        require_non_empty=True,
    )
    post_tree = compute_worktree_tree_sha(worktree_path)
    if not post_scope.ok or post_tree != pre_tree:
        return DeterministicGateResult(
            ok=False,
            tree_sha=post_tree,
            write_scope=post_scope,
            exit_code=proc.returncode,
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
