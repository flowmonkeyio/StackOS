"""The worktree a builder may change, and proof of exactly what it changed."""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import tempfile
import unicodedata
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

from stackos.host_mcp.discovery import CONTROLLER_SECRET_ENV_KEYS

# Git exports these to hooks and child processes; inheriting one would redirect a check.
_GIT_ENV = re.compile(r"GIT_(?:DIR|WORK_TREE|INDEX_FILE|OBJECT_DIRECTORY|COMMON_DIR|CONFIG.*)$")
_BYTES_PER_LINE = 200
# Git removes this ref with its worktree. It holds the base and proves that StackOS made the folder.
_MARK = "refs/worktree/stackos"
_SAFE = ("--no-replace-objects", "-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false")
_PIPES: dict[str, Any] = {"capture_output": True, "encoding": "utf-8", "errors": "surrogateescape"}


class JailViolation(RuntimeError):
    """A candidate or its surroundings changed outside the authorized scope."""

    def __init__(self, reason: str, paths: Iterable[str] = ()):
        names = sorted(set(paths))
        listed = ", ".join(names[:8]) + (" …" if len(names) > 8 else "")
        super().__init__(f"{reason}: {listed}" if listed else reason)


class GitError(RuntimeError):
    """Git refused an operation."""


@dataclass(frozen=True)
class WriteBudget:
    max_files: int
    max_diff_lines: int
    allowed_globs: tuple[str, ...] | None = None


def git(cwd: Path, *args: str, index: Path | None = None, stdin: str | None = None) -> str:
    """Run Git without repository hooks, monitors or inherited redirection."""
    # Reading a worktree can run configured filters, so only remote commands see tokens.
    hidden = () if args[0] in {"fetch", "ls-remote", "push"} else CONTROLLER_SECRET_ENV_KEYS
    env = {k: v for k, v in os.environ.items() if not _GIT_ENV.match(k) and k not in hidden}
    env.update(GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    try:
        command = ["git", *_SAFE, *args]
        result = subprocess.run(command, cwd=cwd, env=env, input=stdin, timeout=600, **_PIPES)
    except subprocess.TimeoutExpired:
        raise GitError(f"git {args[0]} did not finish") from None
    if result.returncode:
        detail = "; ".join(line for line in result.stderr.splitlines()[-6:] if line.strip())
        raise GitError(f"git {args[0]} failed: {detail or result.returncode}")
    return result.stdout


def show(repo: Path, revision: str, path: str) -> str | None:
    """Read one committed file at an exact revision, or None when it is not a file there."""
    try:
        entry = git(repo, "ls-tree", "-z", revision, "--", path)
        mode, _, sha = entry.split("\t", 1)[0].split() if entry else ("", "", "")
        return git(repo, "cat-file", "blob", sha) if mode.startswith("100") else None
    except GitError:
        return None


def keep_out_of_git(folder: Path) -> None:
    if not (folder / ".gitignore").exists():
        (folder / ".gitignore").write_text("*\n", encoding="utf-8")


def common_dir(repo: Path) -> Path:
    path = git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip()
    return Path(path).resolve(strict=True)


def path_key(value: str) -> str:
    """Compare paths as APFS does: without case, normal form or invisible characters."""
    text = unicodedata.normalize("NFC", value).casefold()
    return "".join(char for char in text if unicodedata.category(char) != "Cf")


def declared_role_paths(root: Path, sources: Iterable[str]) -> frozenset[str]:
    """Protect every configured role or preset file and whatever its links resolve to."""
    root = root.resolve(strict=True)
    protected: set[str] = set()
    for source in sources:
        named, target = PurePosixPath(source), (root / source).resolve()
        if named.is_absolute() or ".." in named.parts or not target.is_relative_to(root):
            raise JailViolation("A role source leads outside the repository", [source])
        # Preserve exact spelling when fingerprinting files on a case-sensitive volume.
        protected |= {named.as_posix(), target.relative_to(root).as_posix()}
    return frozenset(protected)


def is_protected(path: str, declared: frozenset[str]) -> bool:
    key = path_key(path)
    parts = key.split("/")
    if parts[-1] == "repos.yaml" or any(p.startswith(".git") or p == ".stackos" for p in parts):
        return True
    # Replacing a folder above a role file changes that file as well.
    return any(
        f"{key}/".startswith(f"{r}/") or r.startswith(f"{key}/") for r in map(path_key, declared)
    )


def _fingerprints(path: Path) -> Iterator[tuple[Path, str]]:
    """Describe a path without following links out of it."""
    content = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else ""
    if path.is_symlink():
        yield path, f"link:{os.readlink(path)}:{content}"
    elif path.is_dir():
        yield path, "directory"
        for child in path.iterdir():
            yield from _fingerprints(child)
    elif path.exists() and path.name != ".DS_Store":  # Finder writes these at any time.
        yield path, f"{path.stat().st_mode:o}:{content}"


@dataclass
class Jail:
    root: Path
    issue: str
    base_sha: str
    budget: WriteBudget
    declared: frozenset[str]

    def __post_init__(self) -> None:
        self.root = self.root.resolve(strict=True)
        self.branch = f"stackos/{self.issue}"
        self.ref = f"refs/heads/{self.branch}"
        self.worktree = self.root / ".worktrees" / self.issue
        self._common = common_dir(self.root)

    def create(self, resume: bool = False) -> str | None:
        """Continue an attempt on this base, or save it, start afresh and return its ref."""
        parent = self.worktree.parent
        parent.mkdir(exist_ok=True)
        if parent.resolve(strict=True) != parent or not parent.is_dir():
            raise JailViolation("The worktree folder is redirected: .worktrees")
        keep_out_of_git(parent)
        # Git drops this setting together with the branch, so it proves that StackOS made it.
        key, folder = f"branch.{self.branch}.stackos-base", str(self.worktree)
        try:
            tip = git(self.root, "for-each-ref", "--format=%(objectname)", self.ref).strip()
            base = git(self.root, "config", "--default", "", "--get", key).strip()
            listed = git(self.root, "worktree", "list", "--porcelain", "-z")
            entry = re.search(rf"(?:^|\0)worktree {re.escape(folder)}\0HEAD (\w+)\0", listed)
            if there := self.worktree.exists() or self.worktree.is_symlink():
                self.verify_location(attach=True)
                base = git(self.worktree, "rev-parse", _MARK).strip()  # It may have moved since.
            elif tip and not base:
                raise JailViolation(f"{self.branch} exists, but StackOS did not create it")
            resume = resume and there and base == self.base_sha
            staged = (True,) if resume else (True, False)  # A continued attempt keeps its files.
            trees = [self._tree(base, each) for each in staged] if there else []
            saved = self._save(base, tip, entry[1] if entry else "", trees) if base else None
            if resume:
                git(self.root, "update-ref", self.ref, tip or base)
            else:
                if saved and " 160000 " in git(self.root, "diff-tree", "-r", base, saved):
                    raise JailViolation("It holds another repository", [f".worktrees/{self.issue}"])
                if there and (ignored := self.ignored()):
                    self._refresh(trees[-1], ignored)
                    git(self.root, "config", key, self.base_sha)
                else:
                    if entry and base:
                        git(self.root, "worktree", "remove", "--force", folder)
                    git(self.root, "config", key, self.base_sha)  # Before the branch can exist.
                    git(self.root, "worktree", "add", "-B", self.branch, folder, self.base_sha)
                git(self.worktree, "update-ref", _MARK, self.base_sha)
        except GitError as exc:
            raise JailViolation(f"The worktree cannot be prepared: {exc}") from None
        self.verify_location()
        self.baseline = self.snapshot_protected_control_state()
        return None if resume else saved

    def _refresh(self, disk: str, ignored: list[str]) -> None:
        """Reset only the saved files. Git's hard reset would overwrite untracked blockers."""
        self.verify_location()
        self.baseline = self.snapshot_protected_control_state()
        # Include the disk tree as well: a path can have been removed from the real index
        # and ignored locally, yet still be tracked in the saved base.
        private = {path_key(name.rstrip("/")) for name in ignored}
        parents = {str(p) for name in private for p in PurePosixPath(name).parents}
        private -= parents  # Git may also list a parent containing only ignored children.
        for tree in (disk, self.base_sha):
            files = git(self.root, "ls-tree", "--name-only", "-r", "-z", tree).split("\0")[:-1]
            for name in files:
                key = path_key(name)
                if (
                    key in parents
                    or key in private
                    or any(str(parent) in private for parent in PurePosixPath(key).parents)
                ):
                    raise JailViolation("Reset would overwrite ignored worktree data", [name])
        rules = (
            "diff-tree",
            "-r",
            "--name-only",
            disk,
            self.base_sha,
            "--",
            ":(glob)**/.gitignore",
        )
        if git(self.root, *rules):
            leaves = [name for name in ignored if path_key(name.rstrip("/")) in private]
            self._check_ignore_rules(leaves)
        self.verify_location()
        self.verify_protected()
        # The disk snapshot includes non-ignored untracked files, so a reset from that
        # index removes the previous attempt without ever cleaning ignored directories.
        git(self.worktree, "read-tree", "--reset", disk)
        git(self.worktree, "reset", "--hard", "-q", self.base_sha)

    def _check_ignore_rules(self, names: list[str]) -> None:
        """A future git add -A must not silently absorb the retained local files."""
        with tempfile.TemporaryDirectory(prefix="stackos-ignore-") as folder:
            root = Path(folder).resolve()
            rules = ("ls-tree", "-r", "--name-only", "-z", self.base_sha)
            for name in git(self.root, *rules).split("\0")[:-1]:
                if PurePosixPath(name).name != ".gitignore":
                    continue
                if (content := show(self.root, self.base_sha, name)) is not None:
                    (root / name).parent.mkdir(parents=True, exist_ok=True)
                    (root / name).write_bytes(content.encode("utf-8", "surrogateescape"))
            command = (f"--git-dir={self._common}", f"--work-tree={root}", "check-ignore")
            paths = "\0".join(names) + "\0"
            try:
                kept = git(root, *command, "--no-index", "--stdin", "-z", stdin=paths)
            except GitError:
                # No matching ignore rule is itself a non-zero exit.
                kept = ""
            if exposed := set(names) - set(kept.split("\0")):
                raise JailViolation("New ignore rules could expose local worktree data", exposed)

    def _save(self, base: str, tip: str, head: str, trees: list[str]) -> str | None:
        """Keep the branch and HEAD under a ref of their own, with these trees as commits on it."""
        commit, note = tip or base, f"{self.issue}: earlier attempt"
        if head.strip("0") and head not in (commit, base):
            commit = self._commit(f"{head}^{{tree}}", note, commit, head)
        for tree in trees:
            if tree != git(self.root, "rev-parse", f"{commit}^{{tree}}").strip():
                commit = self._commit(tree, note, commit)
        saved = f"refs/stackos/{self.issue}/{commit[:12]}" if commit != base else None
        if saved:
            git(self.root, "update-ref", saved, commit)
        return saved

    def verify_location(self, attach: bool = False) -> None:
        """The folder must be this repository's worktree on this issue's branch."""
        if self.worktree.is_symlink() or self.worktree.resolve(strict=True) != self.worktree:
            raise JailViolation(f"The worktree is redirected: .worktrees/{self.issue}")
        try:
            listed = git(self.root, "worktree", "list", "--porcelain", "-z").split("\0\0")
            mine = [i for i in listed if i.startswith(f"worktree {self.worktree}\0")]
            free = not any(f"\0branch {self.ref}\0" in f"{i}\0" for i in listed if i not in mine)
            top = Path(git(self.worktree, "rev-parse", "--show-toplevel").strip()).resolve()
            owner = common_dir(self.worktree)
            git(self.worktree, "rev-parse", "--verify", "--quiet", _MARK)
            if attach and mine and free and (top, owner) == (self.worktree, self._common):
                git(self.worktree, "symbolic-ref", "HEAD", self.ref)  # An agent may have left it.
            head = git(self.worktree, "symbolic-ref", "HEAD").strip()
        except (GitError, OSError):
            mine = []
        if not (mine and free) or (top, owner, head) != (self.worktree, self._common, self.ref):
            raise JailViolation(f"The folder is not this issue's worktree: .worktrees/{self.issue}")

    def _tree(self, base: str, staged: bool = False) -> str:
        """Write the tree of the files on disk, or of the staged ones that are not in conflict."""
        entries = git(self.root, "ls-tree", "-r", "-z", base).split("\0")
        # Git runs the filters a submodule configures, and a slice may not change one anyway.
        nested = [entry.split("\t", 1)[1] for entry in entries if entry.startswith("160000")]
        with tempfile.TemporaryDirectory(prefix="stackos-index-") as folder:
            index = Path(folder) / "index"  # An agent may have changed or locked the real one.
            if staged:
                rows = git(self.worktree, "ls-files", "-s", "-z").split("\0")
                clean = "\0".join(row for row in rows if row.split("\t")[0].endswith(" 0"))
                git(self.worktree, "update-index", "-z", "--index-info", index=index, stdin=clean)
            else:
                skip = (f":(exclude,literal){name}" for name in nested)
                git(self.worktree, "read-tree", base, index=index)
                git(self.worktree, "add", "-A", "--", ".", *skip, index=index)
            return git(self.worktree, "write-tree", "--missing-ok", index=index).strip()

    def snapshot_protected_control_state(self) -> dict[str, str]:
        """Fingerprint control files an agent can reach but a candidate diff cannot show."""
        paths = {base / name for base in (self.worktree, self.root) for name in self.declared}
        paths |= {p for p in self.worktree.iterdir() if is_protected(p.name, frozenset())}
        for item in self.root.iterdir():
            if path_key(item.name) == ".stackos":
                # Other runs legitimately write their own folders here.
                paths |= {p / self.issue if p.name == "runs" else p for p in item.iterdir()}
            elif item.name != ".git" and is_protected(item.name, frozenset()):
                paths.add(item)
        own_git = Path(git(self.worktree, "rev-parse", "--absolute-git-dir").strip())
        # Git rewrites the rest of info by itself during maintenance.
        names = ("hooks", "info/attributes", "info/exclude", "info/grafts", "config.worktree")
        paths |= {own_git / "config.worktree", *(self._common / name for name in names)}
        found = {os.path.relpath(p, self.root): f for path in paths for p, f in _fingerprints(path)}
        # Replacements change what every later diff shows; a remote's HEAD names the base.
        refs = ("--format=%(refname) %(symref)", "refs/replace", "refs/remotes/*/HEAD")
        found |= {f"git {ref}": "" for ref in git(self.root, "for-each-ref", *refs).splitlines()}
        config = ("config", "--file", str(self._common / "config"), "--includes", "-z", "--list")
        # Pushing another branch records its upstream here; that is not our business.
        others = re.compile(rf"branch\.(?!{re.escape(self.branch)}\.[^.]+$).+", re.MULTILINE)
        entries = git(self.root, *config).split("\0")
        found["git config"] = "\0".join(entry for entry in entries if not others.match(entry))
        return found

    def accept(self, path: Path) -> None:
        """Expect a control file that StackOS itself has just written."""
        self.baseline |= {os.path.relpath(p, self.root): f for p, f in _fingerprints(path)}

    def verify_protected(self) -> None:
        after = self.snapshot_protected_control_state()
        # Anyone's fetch may record a remote's default branch that was not known before.
        new = {n for n in after.keys() - self.baseline.keys() if n.startswith("git refs/remotes/")}
        if changed := {name for name, _ in self.baseline.items() ^ after.items()} - new:
            raise JailViolation("Protected files changed during the run", changed)

    def ignored(self) -> list[str]:
        """Name files that exist here but would not be in the published commit."""
        listed = ("ls-files", "--others", "--ignored", "--exclude-standard", "--directory", "-z")
        return git(self.worktree, *listed).split("\0")[:-1]

    def check_write_scope(self) -> tuple[str, tuple[str, ...]]:
        """Measure the candidate and reject anything outside its authorized scope."""
        self.verify_location()
        tree = self._tree(self.base_sha)
        return tree, self._check_tree(tree, on_disk=True)

    def _check_tree(self, tree: str, *, on_disk: bool) -> tuple[str, ...]:
        """Apply the base-relative scope to a disk snapshot or an earlier published tree."""
        budget = self.budget
        difference = ("diff-tree", "-r", "--no-renames", "-z")
        raw = git(self.worktree, *difference, "--raw", self.base_sha, tree).split("\0")
        # Each entry is ":<old mode> <new mode> <old sha> <new sha> <status>", then its name.
        entries = zip(raw[::2], raw[1::2], strict=False)
        files = {name: meta.removeprefix(":").split() for meta, name in entries}

        def reject(reason: str, paths: Iterable[str]) -> None:
            if found := list(paths):
                raise JailViolation(reason, found)

        blocked = (name for name in files if is_protected(name, self.declared))
        reject("Protected files are not part of a slice", blocked)
        nested = (name for name, meta in files.items() if "160000" in meta[:2])
        reject("A slice cannot add or change a nested repository", nested)
        if not on_disk and (added := {n for n, meta in files.items() if meta[0] == "000000"}):
            # Reproduce the disk snapshot's exclusion of untracked, ignored files even
            # if a builder force-added a local asset and removed it in a later commit.
            with tempfile.TemporaryDirectory(prefix="stackos-index-") as folder:
                index = Path(folder) / "index"
                git(self.worktree, "read-tree", tree, index=index)
                listing = ("ls-files", "--cached", "--ignored", "--exclude-standard", "-z")
                ignored = git(self.worktree, *listing, index=index).split("\0")
                reject("Ignored files are not part of a slice", added.intersection(ignored))
        links = {n: meta[3] for n, meta in files.items() if meta[1] == "120000"}
        if links:
            if on_disk:
                escaped = [n for n, sha in links.items() if self._escapes(n, sha)]
            else:
                escaped = self._historical_escapes(tree, links)
            reject("A link leaves the worktree or reaches a protected file", escaped)
        if budget.allowed_globs is not None and files:
            names = (*difference, "--name-only", self.base_sha, tree, "--")
            specs = [f":(glob){pattern}" for pattern in budget.allowed_globs]
            inside = git(self.worktree, *names, *specs).split("\0")
            reject("Files are outside allowedWriteGlobs", files.keys() - set(inside))
        if len(files) > budget.max_files:
            reject(f"{len(files)} files changed; the limit is {budget.max_files}", files)
        lines = self._changed_lines(tree)
        if lines > budget.max_diff_lines:
            reject(f"{lines} lines changed; the limit is {budget.max_diff_lines}", files)
        return tuple(sorted(files))

    def _historical_escapes(self, tree: str, changed: Collection[str]) -> list[str]:
        """Resolve links in this revision, even when the next commit removed their targets."""
        rows = git(self.worktree, "ls-tree", "-r", "-z", tree).split("\0")
        links = {}
        for row in rows:
            if row.startswith("120000 "):
                meta, path = row.split("\t", 1)
                key = path_key(path)
                if key in links:
                    raise JailViolation("Ambiguous link paths in published history", [path])
                links[key] = meta.split()[2]

        def escapes(name: str) -> bool:
            pending = list(reversed(PurePosixPath(name).parts))
            resolved: list[str] = []
            hops = 0
            while pending:
                part = pending.pop()
                if part == "..":
                    if not resolved:
                        return True
                    resolved.pop()
                    continue
                resolved.append(part)
                if sha := links.get(path_key("/".join(resolved))):
                    hops += 1
                    target = PurePosixPath(git(self.worktree, "cat-file", "blob", sha))
                    if target.is_absolute() or hops > 40:
                        return True
                    resolved.pop()
                    pending.extend(reversed(target.parts))
            return is_protected("/".join(resolved), self.declared)

        return [name for name in changed if escapes(name)]

    def _escapes(self, name: str, sha: str) -> bool:
        target = git(self.worktree, "cat-file", "blob", sha)
        resolved = (self.worktree / name).parent.joinpath(target).resolve()
        if os.path.isabs(target) or not resolved.is_relative_to(self.worktree):
            return True
        return is_protected(resolved.relative_to(self.worktree).as_posix(), self.declared)

    def _changed_lines(self, tree: str) -> int:
        """Count changed lines. Binary content and enormous lines count by their size."""
        diff = ("diff-tree", "-r", "--no-renames", "--no-ext-diff", "--no-textconv", "--text")
        counts = git(self.worktree, *diff, "--numstat", self.base_sha, tree).splitlines()
        numbers = [number for row in counts for number in row.split("\t")[:2] if number != "-"]
        patch = git(self.worktree, *diff, "-p", "-U0", self.base_sha, tree)
        return max(sum(map(int, numbers)), len(patch) // _BYTES_PER_LINE)

    def _commit(self, tree: str, message: str, *parents: str) -> str:
        above = [part for parent in parents for part in ("-p", parent)]
        return git(self.root, "commit-tree", tree, *above, "-F", "-", stdin=message).strip()

    def verify_publishable(self, commit: str) -> None:
        """Require the exact reviewed HEAD and a scoped linear history from the pinned base."""
        tree, files = self.check_write_scope()
        head = git(self.worktree, "rev-parse", "HEAD", "HEAD^{tree}").split()
        index = git(self.worktree, "write-tree").strip()
        if head != [commit, tree] or index != tree:
            raise JailViolation("The worktree no longer matches the reviewed commit")
        # A final diff alone cannot see files added and removed in earlier commits. Check
        # every tree that the push would publish, including paths later reverted.
        log = ("rev-list", "--first-parent", "--reverse", "--no-commit-header", "--format=%H %T %P")
        rows = git(self.worktree, *log, f"{self.base_sha}..{commit}").splitlines()
        parent = self.base_sha
        touched = set(files)
        for row in rows:
            revision, snapshot, *parents = row.split()
            if parents != [parent]:
                raise JailViolation("Publication requires linear history from the pinned base")
            if revision != commit:
                touched.update(self._check_tree(snapshot, on_disk=False))
            parent = revision
        if not rows or parent != commit:
            raise JailViolation("Publication requires linear history from the pinned base")
        if len(touched) > self.budget.max_files:
            raise JailViolation(
                f"History exceeds the limit of {self.budget.max_files} files", touched
            )
        listing = ("status", "--porcelain", "--untracked-files=all", "--ignore-submodules=all")
        if status := git(self.worktree, *listing):
            raise JailViolation("The worktree has uncommitted changes", status.splitlines())

    def publish(self, remote: str, commit: str) -> None:
        """Create the branch on the configured remote. Never move an existing one."""
        self.verify_publishable(commit)
        only = ("--no-follow-tags", "--recurse-submodules=no", f"--force-with-lease={self.ref}:")
        self.verify_protected()
        try:
            git(self.root, "push", *only, remote, f"{commit}:{self.ref}")
        except GitError:
            if self.published(remote) != commit:  # It may have landed although the answer was lost.
                raise

    def published(self, remote: str) -> str | None:
        return next(iter(git(self.root, "ls-remote", remote, self.ref).split()), None)
