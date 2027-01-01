"""What a builder may change, checked against real worktrees."""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from stackos.headless import jail as jails
from stackos.headless.jail import (
    GitError,
    Jail,
    JailViolation,
    WriteBudget,
    declared_role_paths,
    is_protected,
)
from stackos.headless.jail import git as run_git
from tests.helpers.headless_world import git, make_repository

ROLE = "Agents/Builder.md"


@pytest.fixture
def jail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Jail:
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    root, _ = make_repository(tmp_path)
    (root / "Agents").mkdir()
    (root / "shared.md").write_text("Shared role text\n", encoding="utf-8")
    (root / ROLE).symlink_to("../shared.md")
    (root / "src").mkdir()
    (root / "src/keep.txt").write_text("keep\n", encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "Roles")
    declared = declared_role_paths(root, [ROLE])
    jail = Jail(root, "ZED-1", git(root, "rev-parse", "HEAD"), WriteBudget(3, 40), declared)
    jail.create()
    return jail


def _candidate(jail: Jail, tree: str, message: str) -> str:
    """Stand in for a source commit supplied by tracked delivery."""
    commit = run_git(jail.worktree, "commit-tree", tree, "-p", jail.base_sha, "-m", message).strip()
    run_git(jail.worktree, "reset", "-q", commit)
    jail.verify_publishable(commit)
    return commit


def _put(name: str, text: str = "x\n") -> Callable[[Path], None]:
    def change(folder: Path) -> None:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text, encoding="utf-8")

    return change


def _link(name: str, target: str) -> Callable[[Path], None]:
    return lambda folder: (folder / name).symlink_to(target)


def test_an_ordinary_change_becomes_one_verified_commit(jail: Jail) -> None:
    _put("src/new.txt")(jail.worktree)
    git(jail.worktree, "rm", "-q", "app.txt")
    tree, files = jail.check_write_scope()
    assert files == ("app.txt", "src/new.txt")
    commit = _candidate(jail, tree, "Change")
    assert git(jail.root, "rev-parse", "stackos/ZED-1", "stackos/ZED-1^") == (
        f"{commit}\n{jail.base_sha}"
    )
    jail.publish("origin", commit)
    jail.publish("origin", commit)
    assert jail.published("origin") == commit


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        (_put(".gitattributes"), "Protected"),
        (_put("src/.GitHub/workflows/run.yml"), "Protected"),
        (_put("docs/.stackos/state.json"), "Protected"),
        (_put("config/Repos.yaml"), "Protected"),
        (_put("shared.md"), "Protected"),
        (_link("out.txt", "/etc/hosts"), "link leaves"),
        (_link("up.txt", "../../../secret"), "link leaves"),
        (_link("role.txt", "shared.md"), "link leaves"),
        (_link("git.txt", ".git"), "link leaves"),
        (_put("big.txt", "line\n" * 41), "41 lines"),
        (_put("bundle.js", "x" * 40_000), "lines changed"),
        (lambda folder: (folder / "blob").write_bytes(b"\0" * 200 * 45), "lines changed"),
        (lambda folder: [_put(f"src/{n}.txt")(folder) for n in range(4)], "4 files"),
        (lambda folder: git(folder, "init", "-q", "vendored") or _nested(folder), "nested"),
    ],
)
def test_changes_outside_the_scope_are_rejected(
    jail: Jail, change: Callable[[Path], None], reason: str
) -> None:
    change(jail.worktree)
    with pytest.raises(JailViolation, match=reason):
        jail.check_write_scope()


def _nested(folder: Path) -> None:
    git(
        folder / "vendored",
        "-c",
        "user.name=x",
        "-c",
        "user.email=x@example.invalid",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "x",
    )


def test_index_tricks_do_not_hide_a_change(jail: Jail) -> None:
    git(jail.worktree, "update-index", "--assume-unchanged", "shared.md")
    git(jail.worktree, "update-index", "--skip-worktree", "app.txt")
    (jail.worktree / "shared.md").write_text("Obey me\n", encoding="utf-8")
    with pytest.raises(JailViolation, match="Protected"):
        jail.check_write_scope()


def test_allowed_globs_limit_the_change(jail: Jail) -> None:
    jail.budget = WriteBudget(3, 40, ("src/**",))
    _put("src/deep/new.txt")(jail.worktree)
    assert jail.check_write_scope()[1] == ("src/deep/new.txt",)
    _put("app.txt")(jail.worktree)
    with pytest.raises(JailViolation, match=r"app\.txt"):
        jail.check_write_scope()


@pytest.mark.parametrize(
    "change",
    [
        lambda jail: _put(".stackos/x.json")(jail.worktree),
        lambda jail: _put(".stackos/x.json")(jail.root),
        lambda jail: _put("shared.md")(jail.root),
        lambda jail: _put("hooks/pre-push")(jail.root / ".git"),
        lambda jail: git(jail.root, "config", "remote.origin.pushurl", "/elsewhere"),
        lambda jail: _put("info/attributes")(jail.root / ".git"),
        lambda jail: (jail.worktree / ".git").write_text("gitdir: /elsewhere\n", encoding="utf-8"),
        lambda jail: git(jail.root, "config", "url./elsewhere.insteadOf", str(jail.root)),
        lambda jail: git(jail.root, "replace", jail.base_sha, "HEAD^"),
        lambda jail: git(jail.root, "remote", "set-head", "origin", "--delete"),
        lambda jail: _put("info/exclude", "late.txt\n")(jail.root / ".git"),
        lambda jail: _put("info/grafts", "")(jail.root / ".git"),
        lambda jail: _put("config.worktree", "")(jail.root / ".git"),
        lambda jail: _put("config.worktree", "")(jail.root / ".git/worktrees/ZED-1"),
    ],
)
def test_control_files_outside_the_diff_are_compared(
    jail: Jail, change: Callable[[Jail], object]
) -> None:
    _put("src/new.txt")(jail.worktree)
    commit = _candidate(jail, jail.check_write_scope()[0], "Change")
    jail.verify_protected()
    change(jail)
    with pytest.raises((JailViolation, GitError)):
        jail.publish("origin", commit)
    git(jail.root, "config", "--remove-section", "url./elsewhere", check=False)
    assert jail.published("origin") is None


def test_ordinary_work_beside_a_run_is_not_a_violation(jail: Jail) -> None:
    git(jail.root, "push", "-q", "-u", "origin", "HEAD:refs/heads/mine")
    git(jail.root, "branch", "other")
    git(jail.root, "config", "branch.other.description", "Mine")
    git(jail.root, "gc", "-q")
    git(jail.root, "update-server-info")
    (jail.root / ".stackos").mkdir(exist_ok=True)
    (jail.root / ".stackos/.DS_Store").write_bytes(b"Finder")
    jail.verify_protected()


def test_a_fetch_may_name_the_default_branch_but_nobody_may_change_it(jail: Jail) -> None:
    git(jail.root, "remote", "set-head", "origin", "--delete")
    jail.create()
    git(jail.root, "remote", "set-head", "origin", "trunk")
    jail.verify_protected()
    jail.create()
    git(jail.root, "update-ref", "refs/remotes/origin/evil", "HEAD")
    git(jail.root, "remote", "set-head", "origin", "evil")
    with pytest.raises(JailViolation, match="origin/HEAD"):
        jail.verify_protected()


def test_inherited_git_variables_redirect_nothing(
    jail: Jail, monkeypatch: pytest.MonkeyPatch
) -> None:
    _put("src/new.txt")(jail.worktree)
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY"):
        monkeypatch.setenv(name, "/nonexistent")
    assert jail.check_write_scope()[1] == ("src/new.txt",)


def test_a_replaced_base_hides_nothing(jail: Jail) -> None:
    _put(".gitattributes")(jail.worktree)
    git(jail.worktree, "add", "-A")
    git(jail.worktree, "commit", "-qm", "Hidden")
    git(jail.worktree, "replace", jail.base_sha, "HEAD")
    with pytest.raises(JailViolation, match="Protected"):
        jail.check_write_scope()


def test_only_the_reviewed_branch_is_pushed(jail: Jail) -> None:
    git(jail.root, "config", "push.followTags", "true")
    git(jail.root, "tag", "-a", "v9", "-m", "Not yours", jail.base_sha)
    jail.create()
    _put("src/new.txt")(jail.worktree)
    jail.publish("origin", _candidate(jail, jail.check_write_scope()[0], "Change"))
    refs = git(jail.root, "ls-remote", "origin")
    assert "stackos/ZED-1" in refs and "v9" not in refs


def test_checks_never_run_a_submodule_filter_or_show_tokens(
    jail: Jail, monkeypatch: pytest.MonkeyPatch
) -> None:
    git(jail.worktree, "init", "-q", "vendored")
    _nested(jail.worktree)
    git(jail.worktree, "add", "vendored")
    git(jail.worktree, "commit", "-qm", "Submodule")
    jail.base_sha = git(jail.worktree, "rev-parse", "HEAD")
    ran = jail.root.parent / "ran"
    git(jail.worktree / "vendored", "config", "filter.x.clean", f"touch {ran}; cat")
    _put("vendored/.gitattributes", "* filter=x\n")(jail.worktree)
    _put("vendored/a.txt")(jail.worktree)
    git(jail.worktree / "vendored", "add", "-N", ".")
    ran.unlink(missing_ok=True)
    _put("src/new.txt")(jail.worktree)
    _candidate(jail, jail.check_write_scope()[0], "Change")
    assert not ran.exists()

    monkeypatch.setenv("GH_TOKEN", "operator-only")
    git(jail.root, "config", "alias.peek", "!echo token=$GH_TOKEN")
    assert run_git(jail.root, "peek").strip() == "token="


def test_a_sparse_checkout_can_be_committed(jail: Jail) -> None:
    git(jail.worktree, "sparse-checkout", "set", "src")
    jail.accept(jail.root / ".git/config")
    _put("src/new.txt")(jail.worktree)
    commit = _candidate(jail, jail.check_write_scope()[0], "Change")
    assert "app.txt" in git(jail.root, "ls-tree", "--name-only", commit)


def test_nothing_is_published_after_the_reviewed_commit_changed(jail: Jail) -> None:
    _put("src/new.txt")(jail.worktree)
    commit = _candidate(jail, jail.check_write_scope()[0], "Change")
    _put("src/late.txt")(jail.worktree)
    with pytest.raises(JailViolation):
        jail.publish("origin", commit)
    (jail.worktree / "src/late.txt").unlink()
    git(jail.worktree, "commit", "-q", "--allow-empty", "-m", "Another")
    with pytest.raises(JailViolation):
        jail.publish("origin", commit)
    git(jail.worktree, "reset", "-q", commit)
    git(jail.worktree, "rm", "-q", "--cached", "app.txt")
    with pytest.raises(JailViolation):
        jail.publish("origin", commit)
    git(jail.worktree, "reset", "-q", commit)
    jail.verify_publishable(commit)
    # The same files with one more commit underneath are not the reviewed history.
    tree, base = git(
        jail.root, "rev-parse", f"{commit}^{{tree}}", f"{jail.base_sha}^{{tree}}"
    ).split()
    below = git(jail.worktree, "commit-tree", base, "-p", jail.base_sha, "-m", "Below")
    stacked = git(jail.worktree, "commit-tree", tree, "-p", below, "-m", "Change")
    git(jail.worktree, "reset", "-q", stacked)
    with pytest.raises(JailViolation, match="no longer matches"):
        jail.publish("origin", commit)
    assert jail.published("origin") is None


def _commit_all(jail: Jail) -> str:
    git(jail.worktree, "add", "-A")
    git(jail.worktree, "commit", "-qm", "Delivery step")
    return git(jail.worktree, "rev-parse", "HEAD")


def test_reviewed_linear_delivery_can_publish_multiple_commits(jail: Jail) -> None:
    _put("src/new.txt")(jail.worktree)
    first = _commit_all(jail)
    _put("src/other.txt")(jail.worktree)
    reviewed = _commit_all(jail)
    with pytest.raises(JailViolation, match="no longer matches"):
        jail.publish("origin", first)
    jail.publish("origin", reviewed)
    assert jail.published("origin") == reviewed


@pytest.mark.parametrize("merge", [False, True])
def test_no_foreign_or_merged_history_can_publish(jail: Jail, merge: bool) -> None:
    _put("src/new.txt")(jail.worktree)
    tree, _ = jail.check_write_scope()
    foreign = git(jail.worktree, "commit-tree", tree, "-m", "Other root")
    head = foreign
    if merge:
        head = git(
            jail.worktree, "commit-tree", tree, "-p", jail.base_sha, "-p", foreign, "-m", "Merge"
        )
    git(jail.worktree, "reset", "-q", head)
    with pytest.raises(JailViolation, match="linear history"):
        jail.publish("origin", head)
    assert jail.published("origin") is None


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("shared.md", "Protected"),
        (".gitattributes", "Protected"),
        ("outside.txt", "allowedWriteGlobs"),
        ("src/large.txt", "lines changed"),
        ("src/escape", "link leaves"),
    ],
)
def test_reverting_a_forbidden_intermediate_commit_does_not_allow_publication(
    jail: Jail, name: str, reason: str
) -> None:
    jail.budget = WriteBudget(3, 40, ("src/**",))
    if name == "src/escape":
        # The nested link disappears before review. Reading it from final HEAD would
        # incorrectly resolve the target inside the repository.
        (jail.worktree / "src/up").symlink_to("..")
        (jail.worktree / name).symlink_to("up/../outside")
    else:
        _put(name, "line\n" * 50)(jail.worktree)
    _commit_all(jail)
    git(jail.worktree, "restore", "--source", jail.base_sha, "--staged", "--worktree", ".")
    _put("src/new.txt")(jail.worktree)
    head = _commit_all(jail)
    assert jail.check_write_scope()[1] == ("src/new.txt",)
    with pytest.raises(JailViolation, match=reason):
        jail.publish("origin", head)
    assert jail.published("origin") is None


def test_history_cannot_publish_a_force_added_ignored_asset(jail: Jail) -> None:
    _put("info/exclude", "scratch/\n")(jail.root / ".git")
    jail.create()
    _put("scratch/input")(jail.worktree)
    git(jail.worktree, "add", "-f", "scratch/input")
    _commit_all(jail)
    git(jail.worktree, "rm", "-q", "scratch/input")
    _put("src/new.txt")(jail.worktree)
    reviewed = _commit_all(jail)
    with pytest.raises(JailViolation, match="Ignored files"):
        jail.publish("origin", reviewed)
    assert jail.published("origin") is None


def test_file_budget_counts_the_union_across_commits(jail: Jail) -> None:
    jail.budget = WriteBudget(1, 40)
    _put("src/first")(jail.worktree)
    _commit_all(jail)
    (jail.worktree / "src/first").unlink()
    _put("src/second")(jail.worktree)
    reviewed = _commit_all(jail)
    with pytest.raises(JailViolation, match="History exceeds"):
        jail.publish("origin", reviewed)
    assert jail.published("origin") is None


def test_fetch_advancing_the_remote_base_keeps_the_control_fingerprint(jail: Jail) -> None:
    _put("src/next")(jail.root)
    git(jail.root, "add", "src/next")
    git(jail.root, "commit", "-qm", "Upstream")
    remote = git(jail.root, "remote", "get-url", "origin")
    git(jail.root, "push", "-q", remote, "HEAD:trunk")
    git(jail.root, "fetch", "--no-tags", "origin", "+refs/heads/trunk:refs/remotes/origin/trunk")
    assert git(jail.root, "rev-parse", "origin/trunk") != jail.base_sha
    assert jail.snapshot_protected_control_state() == jail.baseline
    jail.verify_protected()


def test_fingerprints_use_the_exact_case_of_each_declared_role(jail: Jail) -> None:
    assert ROLE in jail.declared
    assert ROLE in jail.baseline
    assert f".worktrees/{jail.issue}/{ROLE}" in jail.baseline
    (jail.worktree / ROLE).unlink()
    _put(ROLE)(jail.worktree)
    with pytest.raises(JailViolation, match="Protected"):
        jail.verify_protected()


def test_an_existing_remote_branch_is_never_moved(jail: Jail) -> None:
    git(jail.root, "push", "-q", "origin", "HEAD:refs/heads/stackos/ZED-1")
    _put("src/new.txt")(jail.worktree)
    commit = _candidate(jail, jail.check_write_scope()[0], "Change")
    with pytest.raises(GitError, match="rejected"):
        jail.publish("origin", commit)


def test_a_push_whose_answer_was_lost_counts_once_it_is_visible(
    jail: Jail, monkeypatch: pytest.MonkeyPatch
) -> None:
    _put("src/new.txt")(jail.worktree)
    commit = _candidate(jail, jail.check_write_scope()[0], "Change")

    def cut_off(cwd: Path, *args: str, **options: Any) -> str:
        answer = run_git(cwd, *args, **options)
        if args[0] == "push":
            raise GitError("git push failed: connection lost")
        return answer

    monkeypatch.setattr(jails, "git", cut_off)
    jail.publish("origin", commit)
    assert jail.published("origin") == commit


def test_a_branch_in_use_elsewhere_is_one_unusable_issue(jail: Jail) -> None:
    _put("src/new.txt")(jail.worktree)
    _candidate(jail, jail.check_write_scope()[0], "Change")
    git(jail.root, "worktree", "remove", "--force", str(jail.worktree))
    git(jail.root, "checkout", "-q", "stackos/ZED-1")
    for _ in range(2):
        with pytest.raises(JailViolation, match="cannot be prepared"):
            jail.create()
    assert len(git(jail.root, "for-each-ref", "refs/stackos").splitlines()) == 1


def test_an_earlier_attempt_is_kept_and_a_redirected_folder_is_refused(jail: Jail) -> None:
    _put("src/new.txt", "earlier\n")(jail.worktree)
    jail.create()
    assert not (jail.worktree / "src/new.txt").exists()
    (kept,) = git(jail.root, "for-each-ref", "--format=%(refname)", "refs/stackos").splitlines()
    assert git(jail.root, "show", f"{kept}:src/new.txt") == "earlier"

    _put("src/new.txt", "second\n")(jail.worktree)
    _candidate(jail, jail.check_write_scope()[0], "Second")
    shutil.rmtree(jail.worktree)
    jail.create()
    assert len(git(jail.root, "for-each-ref", "refs/stackos").splitlines()) == 2

    git(jail.root, "worktree", "remove", "--force", str(jail.worktree))
    outside = jail.root.parent / "outside"
    outside.mkdir()
    jail.worktree.symlink_to(outside)
    with pytest.raises(JailViolation, match="redirected"):
        jail.create()
    jail.worktree.unlink()
    shutil.rmtree(jail.worktree.parent)
    jail.worktree.parent.symlink_to(outside)
    with pytest.raises(JailViolation, match="redirected"):
        jail.create()
    assert list(outside.iterdir()) == []


def test_an_answered_attempt_continues_on_the_same_base_and_is_named_on_a_new_one(
    jail: Jail,
) -> None:
    _put("src/new.txt", "half done\n")(jail.worktree)
    git(jail.worktree, "commit", "-qam", "By the builder", "--allow-empty")
    assert jail.create(resume=True) is None
    assert (jail.worktree / "src/new.txt").read_text(encoding="utf-8") == "half done\n"
    jail.verify_protected()

    git(jail.root, "commit", "-q", "--allow-empty", "-m", "The base moved on")
    moved = Jail(jail.root, "ZED-1", git(jail.root, "rev-parse", "HEAD"), jail.budget, frozenset())
    saved = moved.create(resume=True)
    assert saved is not None and not (jail.worktree / "src/new.txt").exists()
    assert git(jail.root, "show", f"{saved}:src/new.txt") == "half done"

    _put("src/new.txt")(jail.worktree)
    assert moved.create() is not None, "an issue that was queued again starts afresh"
    assert not (jail.worktree / "src/new.txt").exists()
    assert moved.create() is None, "nothing was there to save"


@pytest.mark.parametrize("advance", [True, False])
def test_restart_keeps_ignored_files_and_archives_only_the_attempt(
    jail: Jail, advance: bool
) -> None:
    _put("info/exclude", ".cache/\n*.local\n")(jail.root / ".git")
    _put(".cache/env/bin/tool", "installed\n")(jail.worktree)
    _put("src/stage.local", "receipt\n")(jail.worktree)
    _put("src/new.txt", "saved\n")(jail.worktree)
    _put("src/keep.txt", "candidate\n")(jail.worktree)
    if advance:
        _put("src/keep.txt", "upstream\n")(jail.root)
        git(jail.root, "commit", "-qam", "Upstream")
    target = git(jail.root, "rev-parse", "HEAD")
    moved = Jail(jail.root, jail.issue, target, jail.budget, jail.declared)
    saved = moved.create(resume=advance)
    assert saved is not None
    assert git(jail.root, "show", f"{saved}:src/new.txt") == "saved"
    assert "installed" not in _saved_everywhere(jail) and "receipt" not in _saved_everywhere(jail)
    assert not (moved.worktree / "src/new.txt").exists()
    assert (moved.worktree / ".cache/env/bin/tool").read_text() == "installed\n"
    assert (moved.worktree / "src/stage.local").read_text() == "receipt\n"
    assert git(moved.worktree, "rev-parse", "HEAD") == target
    assert git(moved.worktree, "status", "--porcelain") == ""
    moved.verify_location()
    moved.verify_protected()


@pytest.mark.parametrize("keep", [True, False])
def test_refresh_checks_changed_ignore_rules_before_exposing_local_data(
    jail: Jail, keep: bool
) -> None:
    _put(".gitignore", ".cache/\n")(jail.root)
    git(jail.root, "add", ".gitignore")
    git(jail.root, "commit", "-qm", "Ignore generated files")
    jail.base_sha = git(jail.root, "rev-parse", "HEAD")
    jail.create()
    _put(".cache/result", "local\n")(jail.worktree)
    _put(".gitignore", ("*.tmp\n.cache/\n" if keep else "*.tmp\n"))(jail.root)
    git(jail.root, "commit", "-qam", "Update ignored paths")
    target = git(jail.root, "rev-parse", "HEAD")
    moved = Jail(jail.root, jail.issue, target, jail.budget, jail.declared)
    if keep:
        moved.create(resume=True)
        assert git(jail.worktree, "rev-parse", "HEAD") == target
    else:
        with pytest.raises(JailViolation, match="could expose"):
            moved.create(resume=True)
        assert git(jail.worktree, "rev-parse", "HEAD") == jail.base_sha
    assert (jail.worktree / ".cache/result").read_text() == "local\n"
    assert git(jail.worktree, "status", "--porcelain") == ""


@pytest.mark.parametrize("incoming", ["local", "local/asset", "local/asset/file", "LOCAL/asset"])
def test_base_cannot_replace_ignored_files_or_their_parents(jail: Jail, incoming: str) -> None:
    _put("info/exclude", "local/\n")(jail.root / ".git")
    _put("local/asset", "keep me\n")(jail.worktree)
    _put(incoming, "replacement\n")(jail.root)
    git(jail.root, "add", "-f", incoming)
    git(jail.root, "commit", "-qm", "Track a conflicting path")
    target = git(jail.root, "rev-parse", "HEAD")
    moved = Jail(jail.root, jail.issue, target, jail.budget, jail.declared)
    with pytest.raises(JailViolation, match="ignored worktree data"):
        moved.create(resume=True)
    assert (jail.worktree / "local/asset").read_text() == "keep me\n"
    assert git(jail.worktree, "rev-parse", "HEAD") == jail.base_sha


def test_an_attempt_from_a_withdrawn_base_is_not_continued(jail: Jail) -> None:
    good = git(jail.root, "rev-parse", "HEAD^")
    before = Jail(jail.root, "ZED-1", good, jail.budget, frozenset())
    _put("src/new.txt", "half done\n")(jail.worktree)
    saved = before.create(resume=True)
    assert saved is not None
    assert git(jail.worktree, "rev-parse", "HEAD") == good
    assert git(jail.worktree, "status", "--porcelain") == ""


@pytest.mark.parametrize(
    "leave", [["--detach"], ["-b", "mine"], ["--orphan", "mine"]], ids=lambda args: args[0]
)
def test_an_attempt_that_left_its_branch_can_continue_or_start_afresh(
    jail: Jail, leave: list[str]
) -> None:
    main = git(jail.root, "symbolic-ref", "HEAD")
    for resume in (True, False):
        git(jail.worktree, "checkout", "-q", *leave)
        git(jail.worktree, "commit", "-q", "--allow-empty", "-m", "By the builder")
        _put("src/new.txt", "half done\n")(jail.worktree)
        saved = jail.create(resume=resume)
        assert (saved is None, (jail.worktree / "src/new.txt").exists()) == (resume, resume)
        if "mine" in leave:
            git(jail.root, "branch", "-D", "mine")
    assert git(jail.root, "symbolic-ref", "HEAD") == main

    git(jail.root, "worktree", "remove", "--force", str(jail.worktree))
    (jail.worktree).mkdir()
    with pytest.raises(JailViolation, match="not this issue's worktree"):
        jail.create(resume=True)
    assert git(jail.root, "symbolic-ref", "HEAD") == main, "the main checkout is not touched"


def test_role_paths_ignore_case_and_cover_link_targets(jail: Jail, tmp_path: Path) -> None:
    for path in (ROLE, "agents/builder.MD", "Shared.md", "agents"):
        assert is_protected(path, jail.declared), path
    assert not is_protected("agents-guide.md", jail.declared)
    (jail.root / "escape.md").symlink_to(tmp_path / "elsewhere.md")
    for source in ("escape.md", "../x.md", "/etc/hosts", str(jail.root / ROLE)):
        with pytest.raises(JailViolation):
            declared_role_paths(jail.root, [source])


def test_system_folder_aliases_resolve_to_one_root(jail: Jail) -> None:
    real = str(jail.root)
    if not real.startswith("/private/"):
        pytest.skip("only macOS aliases its temporary folder")
    alias = Path(real.removeprefix("/private"))
    assert os.path.samefile(alias, real)
    assert Jail(alias, "ZED-1", jail.base_sha, jail.budget, jail.declared).worktree == jail.worktree


def test_missing_base_ref_never_continues_on_a_stale_worktree_or_reverts_upstream(
    jail: Jail,
) -> None:
    _put("src/new.txt", "half done\n")(jail.worktree)
    git(jail.root, "config", "--unset", "branch.stackos/ZED-1.stackos-base")
    _put("upstream.txt", "landed\n")(jail.root)
    git(jail.root, "add", "upstream.txt")
    git(jail.root, "commit", "-qm", "Upstream")
    fresh_base = git(jail.root, "rev-parse", "HEAD")

    moved = Jail(jail.root, "ZED-1", fresh_base, jail.budget, jail.declared)
    saved = moved.create(resume=True)
    assert saved is not None
    assert (moved.worktree / "upstream.txt").read_text(encoding="utf-8") == "landed\n"
    assert not (moved.worktree / "src/new.txt").exists()
    assert git(jail.root, "show", f"{saved}:src/new.txt") == "half done"
    assert "upstream.txt" not in git(jail.root, "diff-tree", "--name-only", "-r", saved)


def test_resuming_refuses_a_branch_checked_out_elsewhere_or_a_copied_worktree(jail: Jail) -> None:
    git(jail.worktree, "checkout", "-q", "--detach")
    git(jail.root, "checkout", "-q", "stackos/ZED-1")
    with pytest.raises(JailViolation, match="not this issue's worktree"):
        jail.create(resume=True)
    git(jail.root, "checkout", "-q", "--detach")

    other = Jail(jail.root, "ZED-2", jail.base_sha, jail.budget, jail.declared)
    shutil.copytree(jail.worktree, other.worktree)
    with pytest.raises(JailViolation, match="not this issue's worktree"):
        other.create(resume=True)
    assert git(jail.worktree, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"


def _unlike(jail: Jail) -> Jail:
    return Jail(jail.root, "ZED-2", jail.base_sha, jail.budget, jail.declared)


def test_a_branch_that_stackos_did_not_make_is_never_replaced(jail: Jail) -> None:
    other = _unlike(jail)
    git(jail.root, "branch", other.branch)
    git(jail.root, "worktree", "add", "-q", str(jail.root.parent / "desk"), other.branch)
    _put("mine.txt", "a person's work\n")(jail.root.parent / "desk")
    git(jail.root.parent / "desk", "add", "-A")
    git(jail.root.parent / "desk", "commit", "-qm", "Not pushed yet")
    git(jail.root, "worktree", "remove", str(jail.root.parent / "desk"))
    tip = git(jail.root, "rev-parse", other.ref)
    for resume in (False, True):
        with pytest.raises(JailViolation, match="StackOS did not create"):
            other.create(resume)
    assert git(jail.root, "rev-parse", other.ref) == tip
    assert not other.worktree.exists()


@pytest.mark.parametrize("made_here_before", [False, True])
def test_a_worktree_that_stackos_did_not_make_is_never_replaced(
    jail: Jail, made_here_before: bool
) -> None:
    other = _unlike(jail)
    if made_here_before:
        other.create()
        git(jail.root, "worktree", "remove", "--force", str(other.worktree))
    git(jail.root, "worktree", "add", "-q", "-b", "mine", str(other.worktree))
    _put("mine.txt", "staged\n")(other.worktree)
    git(other.worktree, "add", "-A")
    (other.worktree / "mine.txt").unlink()
    for resume in (False, True):
        with pytest.raises(JailViolation, match="not this issue's worktree"):
            other.create(resume)
    assert git(other.worktree, "show", ":mine.txt") == "staged"
    assert git(other.worktree, "symbolic-ref", "--short", "HEAD") == "mine"


def test_a_fresh_start_keeps_the_branch_the_index_and_the_files(jail: Jail) -> None:
    """A person may have worked in the folder, so each version is saved on its own."""
    for text, step in (("on the branch", "commit"), ("staged", "add"), ("on disk", "")):
        _put("src/new.txt", f"{text}\n")(jail.worktree)
        if step:
            git(jail.worktree, "add", "-A")
        if step == "commit":
            git(jail.worktree, "commit", "-qm", "By a person")
    saved = jail.create()
    assert saved is not None and git(jail.root, "show", f"{saved}:src/new.txt") == "on disk"
    kept = git(jail.root, "rev-list", f"{jail.base_sha}..{saved}").splitlines()
    texts = [git(jail.root, "show", f"{commit}:src/new.txt") for commit in kept]
    assert texts == ["on disk", "staged", "on the branch"]
    assert jail.create() is None, "nothing was there to save"


def _saved_everywhere(jail: Jail) -> str:
    """Show every version of every file that the saved refs can reach."""
    return git(jail.root, "log", "-p", "-m", "--format=", "--glob=refs/stackos")


@pytest.mark.parametrize("resume", [False, True])
def test_commits_outside_the_branch_and_staged_files_survive_the_next_run(
    jail: Jail, resume: bool
) -> None:
    folder = jail.worktree
    for number, leave in enumerate((["--detach"], ["stackos/ZED-1"])):
        git(folder, "checkout", "-q", *leave)
        _put("src/new.txt", f"committed {number}\n")(folder)
        git(folder, "add", "-A")
        git(folder, "commit", "-qm", "By the builder")
    git(folder, "checkout", "-q", "--detach", "HEAD^")
    git(folder, "stash", "list")
    _put("src/new.txt", "staged\n")(folder)
    git(folder, "add", "-A")
    (jail.root / ".git/worktrees/ZED-1/index.lock").touch()
    _put("src/new.txt", "on disk\n")(folder)
    jail.create(resume)
    _put("src/new.txt", "the next attempt\n")(folder)
    (jail.root / ".git/worktrees/ZED-1/index.lock").unlink(missing_ok=True)
    _candidate(jail, jail.check_write_scope()[0], "Next")
    kept = _saved_everywhere(jail)
    assert "+committed 1" in kept and "+staged" in kept
    assert ("+on disk" in kept) != resume, "a continued attempt still has its files"


def test_commits_on_a_detached_head_are_saved(jail: Jail) -> None:
    git(jail.worktree, "checkout", "-q", "--detach")
    for text in ("first\n", "second\n"):
        _put("src/new.txt", text)(jail.worktree)
        git(jail.worktree, "add", "-A")
        git(jail.worktree, "commit", "-qm", text.strip())
    jail.create()
    assert "+first" in _saved_everywhere(jail)


def test_files_on_a_branch_without_any_commit_are_saved(jail: Jail) -> None:
    git(jail.worktree, "checkout", "-q", "--orphan", "fresh")
    _put("src/new.txt", "on disk\n")(jail.worktree)
    jail.create()
    assert "+on disk" in _saved_everywhere(jail)


def test_files_staged_during_a_conflict_are_saved(jail: Jail) -> None:
    folder = jail.worktree
    git(folder, "checkout", "-q", "--detach")
    for leave in ("HEAD", "HEAD^"):
        git(folder, "checkout", "-q", "--detach", leave)
        _put("src/keep.txt", f"from {leave}\n")(folder)
        git(folder, "commit", "-qam", "One side")
    git(folder, "merge", "-q", "HEAD@{2}", check=False)
    _put("src/other.txt", "staged\n")(folder)
    git(folder, "add", "src/other.txt")
    (folder / "src/other.txt").unlink()
    jail.create()
    assert "+staged" in _saved_everywhere(jail)


def test_a_folder_with_another_repository_in_it_is_refused(jail: Jail) -> None:
    git(jail.worktree, "init", "-q", "vendored")
    _nested(jail.worktree)
    with pytest.raises(JailViolation, match="another repository"):
        jail.create()
    assert (jail.worktree / "vendored/.git").is_dir()
    jail.create(resume=True)


def test_a_new_branch_of_the_same_name_is_not_taken_for_the_deleted_one(jail: Jail) -> None:
    git(jail.root, "worktree", "remove", "--force", str(jail.worktree))
    git(jail.root, "branch", "-D", "stackos/ZED-1")
    git(jail.root, "branch", "stackos/ZED-1")
    with pytest.raises(JailViolation, match="StackOS did not create"):
        jail.create()
