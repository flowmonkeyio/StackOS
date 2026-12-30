"""Exercise the host command against real worktrees and a local bare origin."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from plugins.engineering.scripts import bounded_slice
from plugins.engineering.scripts.bounded_slice import (
    load_repos,
    main,
    prepare,
    resolve_repo,
    summary,
    verify,
)

LINK = "https://github.com/example/project/pull/42"
TICKET = "ENG-123"
ISSUE = {
    "id": "issue-id",
    "identifier": TICKET,
    "title": "Fix the form",
    "description": "Repo: service-a\nDo not print deadbeef or raw logs",
    "team": {"name": "web-app"},
    "project": None,
    "labels": {"nodes": []},
}


def git(path, *args):
    return subprocess.check_output(["git", *args], cwd=path, text=True).strip()


@pytest.fixture(autouse=True)
def local_config(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("STACKOS_REPOS_FILE", raising=False)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.org")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.org")
    git(tmp_path, "init", "--bare", "-b", "main", "origin.git")
    git(tmp_path, "init", "-b", "main", "service-a")
    repo = tmp_path / "service-a"
    git(repo, "remote", "add", "origin", str(tmp_path / "origin.git"))
    (repo / "DECISIONS.md").write_text("Keep the form accessible.\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "base")
    git(repo, "push", "origin", "main")
    git(repo, "switch", "-c", "local")
    (repo / "DECISIONS.md").write_text("Unrelated local edit")
    git(tmp_path, "init", "web-app")
    (tmp_path / "repos.yaml").write_text("repos:\n  service-a: service-a\n  web-app: web-app\n")
    return repo


def test_config_precedence_and_relative_paths(tmp_path, monkeypatch):
    git(tmp_path, "init")
    (tmp_path / ".gitignore").write_text("repos.yaml\n")
    (tmp_path / "repos.yaml").write_text("service-a: local\n")
    assert load_repos() == {"service-a": tmp_path / "local"}
    home = tmp_path / ".config/stackos/repos.yaml"
    home.parent.mkdir(parents=True)
    home.write_text("repos:\n  web-app: ./checkout\n")
    assert load_repos() == {"web-app": home.parent / "checkout"}
    custom = tmp_path / "custom.yaml"
    custom.write_text("service-a: ~/projects/backend\n")
    monkeypatch.setenv("STACKOS_REPOS_FILE", str(custom))
    assert load_repos() == {"service-a": tmp_path / "projects/backend"}


@pytest.mark.parametrize("case", ["missing", "tracked", "invalid", "empty", "missing-override"])
def test_config_error_before_linear_or_logs(tmp_path, monkeypatch, capsys, case):
    monkeypatch.setenv("LINEAR_API_KEY", "secret-key")
    config = tmp_path / "repos.yaml"
    if case == "tracked":
        git(tmp_path, "init")
        config.write_text("service-a: checkout\n")
        git(tmp_path, "add", "--force", "repos.yaml")
    elif case == "invalid":
        config.write_text("repos: [")
    elif case == "empty":
        config.write_text("repos: {}")
    elif case == "missing-override":
        config.write_text("service-a: checkout\n")
        monkeypatch.setenv("STACKOS_REPOS_FILE", str(tmp_path / "missing.yaml"))
    assert main(["check", TICKET]) == 1
    message = capsys.readouterr().err
    assert "STACKOS_REPOS_FILE" in message
    assert "~/.config/stackos/repos.yaml" in message
    assert "untracked repos.yaml" in message
    assert len(message.splitlines()) <= 5
    assert not (tmp_path / ".stackos").exists()


def test_routing(checkout):
    config = load_repos()
    assert resolve_repo(config, ISSUE) == checkout
    issue = dict(ISSUE, description=None)
    assert resolve_repo(config, issue) == checkout.parent / "web-app"
    issue["project"] = {"name": "service-a"}
    assert resolve_repo(config, issue) == checkout
    issue["description"] = "- **Repo:** `web-app`"
    assert resolve_repo(config, issue) == checkout.parent / "web-app"
    for description in (
        "Repo: unknown",
        "Repo: service-a, web-app",
        "Repo: service-a/other",
        "Repo: service-a\nRepo: web-app",
    ):
        with pytest.raises(ValueError):
            resolve_repo(config, dict(issue, description=description))


@pytest.mark.parametrize("project", [{}, {"name": ""}, {"name": 1}, False, [], "service-a"])
def test_incomplete_project_never_selects_team(checkout, project):
    issue = dict(ISSUE, description=None, project=project)
    with pytest.raises(ValueError):
        resolve_repo(load_repos(), issue)
    issue.pop("project")
    with pytest.raises(ValueError):
        resolve_repo(load_repos(), issue)


@pytest.mark.parametrize(
    "config",
    [
        "service-a: a\nservice-a: b\n",
        "repos: {service-a: a, service-a: b}",
        "repos: {service-a: a}\nrepos: {service-a: b}",
    ],
)
def test_duplicate_mapping_fails_before_checkout(tmp_path, config):
    (tmp_path / "repos.yaml").write_text(config)
    assert main(["check", TICKET]) == 1
    assert not (tmp_path / ".stackos").exists()


def test_project_route_ignores_incidental_repository_names(checkout):
    issue = dict(
        ISSUE,
        project={"name": "Service-A"},
        title="Follow up with web-app",
        labels={"nodes": [{"name": "web-app"}]},
        description="web-app and service-a\nhttps://linear.app/web-app/issue/ENG-123",
    )
    repos = load_repos()
    assert resolve_repo(repos, issue) == checkout
    with pytest.raises(ValueError, match="one registered"):
        resolve_repo(repos, dict(issue, project={"name": "unknown"}))
    with pytest.raises(ValueError, match="one registered"):
        resolve_repo({**repos, "SERVICE-A": checkout.parent / "web-app"}, issue)
    with pytest.raises(ValueError, match="one registered"):
        resolve_repo(repos, dict(issue, project=None, team=None))


@pytest.fixture
def worktree(checkout):
    logs = Path.cwd() / ".stackos" / "runs" / TICKET
    repos = load_repos()
    tree = prepare(logs, repos, ISSUE, "main", 42)
    return logs, repos, tree


@pytest.fixture
def approvals(monkeypatch):
    # Git-only tests have no daemon. The workflow CLI test exercises the real
    # receipt checks against an isolated application and temporary repository.
    accepted = set()

    def require_approval(issue, plan, snapshot, rejected_tree):
        assert (issue, plan) == (TICKET, 42)
        assert snapshot != rejected_tree
        if snapshot not in accepted:
            raise ValueError("Missing independent review")

    monkeypatch.setattr(bounded_slice, "_verify_handoff", require_approval)
    return accepted


def test_proof_and_review(checkout, worktree, monkeypatch, approvals):
    logs, repos, tree = worktree
    monkeypatch.setenv("LINEAR_API_KEY", "secret-key")
    monkeypatch.setenv("CI", "false")
    assert (tree / "DECISIONS.md").read_text().startswith("Keep")
    (tree / "change").write_text("fixed")
    proof = [
        sys.executable,
        "-c",
        "import os; assert os.environ['CI']=='true'; "
        "assert 'LINEAR_API_KEY' not in os.environ; print('full logs')",
    ]
    snapshot = verify(logs, repos, 1, proof=proof)
    assert "full logs" in (logs / "proof.log").read_text()
    assert json.loads((logs / "proof.json").read_text())["tree"] == snapshot
    with pytest.raises(ValueError):
        verify(logs, repos, 1)
    approvals.add(snapshot)
    commit = verify(logs, repos, 1)
    assert git(tree, "rev-parse", f"{commit}^") == git(checkout, "rev-parse", "origin/main")
    assert git(tree, "show", f"{commit}:change") == "fixed"
    assert (checkout / "DECISIONS.md").read_text() == "Unrelated local edit"
    assert git(checkout, "branch", "--show-current") == "local"
    assert git(checkout.parent / "origin.git", "branch", "--list") == "* main"


@pytest.mark.parametrize("count", [0, 2])
def test_budget_before_proof(worktree, count):
    logs, repos, tree = worktree
    for i in range(count):
        (tree / f"file{i}").touch()
    with pytest.raises(ValueError, match="file budget"):
        verify(logs, repos, 1, proof=[sys.executable, "-V"])
    assert not (logs / "proof.log").exists()


def test_failed_proof_cannot_be_published(worktree):
    logs, repos, tree = worktree
    (tree / "change").touch()
    with pytest.raises(subprocess.CalledProcessError):
        verify(logs, repos, 2, proof=[sys.executable, "-c", "raise SystemExit(1)"])
    assert not (logs / "proof.json").exists()
    assert not (logs / "proof.log").exists()
    proof = [sys.executable, "-V"]
    first = verify(logs, repos, 2, proof=proof)
    (tree / "change").write_text("self-fix")
    updated = verify(logs, repos, 2, proof=proof)
    assert updated != first
    assert json.loads((logs / "proof.json").read_text())["tree"] == updated


def test_one_repair_requires_changed_proof_and_fresh_approval(worktree, approvals):
    logs, repos, tree = worktree
    proof = [sys.executable, "-V"]
    change = tree / "change"
    change.write_text("before")
    original = verify(logs, repos, 1, proof=proof)
    first_log = (logs / "proof.log").read_bytes()
    with pytest.raises(ValueError, match="Rejection"):
        verify(logs, repos, 1, rejected="stale")
    change.write_text("unstaged")
    with pytest.raises(ValueError, match="Worktree changed"):
        verify(logs, repos, 1, rejected=original)
    assert git(tree, "write-tree") == original
    change.write_text("before")
    assert main(["repair", TICKET, "--limit", "1", "--rejected", original]) == 0
    with pytest.raises(FileExistsError):
        verify(logs, repos, 1, rejected=original)
    approvals.add(original)
    with pytest.raises(ValueError, match="Rejected tree"):
        verify(logs, repos, 1)
    with pytest.raises(ValueError, match="Rejected tree"):
        verify(logs, repos, 1, proof=proof)

    change.write_text("fixed")
    repaired = verify(logs, repos, 1, proof=proof)
    assert repaired != original
    assert (logs / "proof.log").read_bytes() == first_log
    assert json.loads((logs / "proof.json").read_text())["tree"] == original
    assert json.loads((logs / "proof-repair.json").read_text())["tree"] == repaired
    with pytest.raises(ValueError, match="independent review"):
        verify(logs, repos, 1)
    with pytest.raises(FileExistsError):
        verify(logs, repos, 1, proof=proof)
    approvals.add(repaired)
    commit = verify(logs, repos, 1)
    assert git(tree, "rev-parse", f"{commit}^{{tree}}") == repaired


def test_failed_repair_cannot_fall_back_to_first_proof(worktree, approvals):
    logs, repos, tree = worktree
    change = tree / "change"
    change.touch()
    original = verify(logs, repos, 1, proof=[sys.executable, "-V"])
    verify(logs, repos, 1, rejected=original)
    change.write_text("bad fix")
    proof = [
        sys.executable,
        "-c",
        "from pathlib import Path; text = Path('change').read_text(); "
        "print(text); assert text == 'fixed'",
    ]
    with pytest.raises(subprocess.CalledProcessError):
        verify(logs, repos, 1, proof=proof)
    with pytest.raises(FileNotFoundError):
        verify(logs, repos, 1)
    change.write_text("")
    with pytest.raises(ValueError, match="Rejected tree"):
        verify(logs, repos, 1)
    change.write_text("fixed")
    assert main(["prove", TICKET, "--limit", "1", "--", *proof]) == 0
    repaired = json.loads((logs / "proof-repair.json").read_text())["tree"]
    assert repaired != original
    assert json.loads((logs / "proof.json").read_text())["tree"] == original
    assert "bad fix" in next(logs.glob("proof-repair.attempt-*.log")).read_text()
    assert (logs / "proof-repair.log").read_text().strip() == "fixed"
    assert main(["seal", TICKET, "--limit", "1"]) == 1
    approvals.add(repaired)
    assert main(["seal", TICKET, "--limit", "1"]) == 0
    assert git(tree, "rev-parse", "HEAD^{tree}") == repaired


@pytest.mark.parametrize("value", [None, "", "not a time", 123, "0001-01-01T00:00:00+01:00"])
def test_handoff_rejects_invalid_timestamps(value):
    with pytest.raises(ValueError):
        bounded_slice._utc_timestamp(value)


def test_cannot_raise_workflow_budget(worktree):
    logs, repos, tree = worktree
    (tree / "change").touch()
    with pytest.raises(ValueError, match="file budget"):
        verify(logs, repos, 6, proof=[sys.executable, "-V"])


def test_changed_candidate_is_rejected(worktree, approvals):
    logs, repos, tree = worktree
    (tree / "change").touch()
    snapshot = verify(logs, repos, 1, proof=[sys.executable, "-V"])
    approvals.add(snapshot)
    (tree / "change").write_text("different")
    with pytest.raises(ValueError, match="independent review"):
        verify(logs, repos, 1)


def test_existing_worktree_is_preserved(worktree):
    logs, repos, tree = worktree
    (tree / "keep").write_text("existing work")
    with pytest.raises(ValueError):
        prepare(logs, repos, ISSUE, "main", 42)
    assert (tree / "keep").read_text() == "existing work"


def test_summary_contains_no_untrusted_output():
    assert LINK in summary(LINK)
    assert max(len(summary(url).splitlines()) for url in (LINK, None)) <= 5
    with pytest.raises(ValueError):
        summary(LINK + "\ntrace: deadbeef")


def test_prepare_seeds_gitignored_node_modules_and_strips_caches(tmp_path):
    git(tmp_path, "init", "--bare", "-b", "main", "origin-nm.git")
    git(tmp_path, "init", "-b", "main", "js-app")
    repo = tmp_path / "js-app"
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.org")
    git(repo, "remote", "add", "origin", str(tmp_path / "origin-nm.git"))
    (repo / ".gitignore").write_text("node_modules/\n")
    (repo / "package-lock.json").write_text('{"name":"js-app","lockfileVersion":3}\n')
    git(repo, "add", ".")
    git(repo, "commit", "-m", "init")
    git(repo, "push", "origin", "main")

    # Populate gitignored node_modules with an internal .bin symlink and branch caches
    pkg_bin = repo / "node_modules" / "pkg" / "cli.js"
    pkg_bin.parent.mkdir(parents=True)
    pkg_bin.write_text("console.log('ok')\n")
    dot_bin = repo / "node_modules" / ".bin"
    dot_bin.mkdir()
    os.symlink("../pkg/cli.js", dot_bin / "pkg")
    (repo / "node_modules" / ".cache" / "babel").mkdir(parents=True)
    (repo / "node_modules" / ".cache" / "babel" / "stale.json").write_text("{}")
    (repo / "node_modules" / ".vite").mkdir()

    (tmp_path / "repos.yaml").write_text("repos:\n  js-app: js-app\n")
    issue = dict(ISSUE, description="Repo: js-app")
    logs = tmp_path / ".stackos" / "runs" / "ENG-201"
    tree = prepare(logs, load_repos(), dict(issue, identifier="ENG-201"), "main", 51)
    assert (tree / "node_modules" / "pkg" / "cli.js").is_file()
    assert (tree / "node_modules" / ".bin" / "pkg").is_symlink()
    assert not (tree / "node_modules" / ".cache").exists()
    assert not (tree / "node_modules" / ".vite").exists()
    assert git(tree, "status", "--porcelain", "--untracked-files=all") == ""

    # Mismatched outer package-lock.json or escaping symlink must skip seeding cleanly
    (repo / "package-lock.json").write_text('{"name":"js-app","lockfileVersion":2}\n')
    logs2 = tmp_path / ".stackos" / "runs" / "ENG-202"
    tree2 = prepare(logs2, load_repos(), dict(issue, identifier="ENG-202"), "main", 52)
    assert not (tree2 / "node_modules").exists()

    (repo / "package-lock.json").write_text('{"name":"js-app","lockfileVersion":3}\n')
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("secret")
    os.symlink(str(outside), repo / "node_modules" / "escape")
    logs3 = tmp_path / ".stackos" / "runs" / "ENG-203"
    tree3 = prepare(logs3, load_repos(), dict(issue, identifier="ENG-203"), "main", 53)
    assert not (tree3 / "node_modules").exists()


def test_unchanged_verification_flow_and_summary(worktree, monkeypatch):
    logs, _repos, tree = worktree
    accepted = set()

    def require_verification_approval(
        issue,
        plan,
        snapshot,
        rejected_tree,
        *,
        template_key="engineering.bounded-slice",
        build_step="build",
    ):
        assert (issue, plan, rejected_tree) == (TICKET, 42, None)
        assert (template_key, build_step) == ("engineering.bounded-verification", "verify")
        if snapshot not in accepted:
            raise ValueError("Missing independent review")

    monkeypatch.setattr(bounded_slice, "_verify_handoff", require_verification_approval)

    # Dirty checkout or mutating proof command is rejected
    (tree / "untracked").write_text("dirty")
    assert main(["prove-unchanged", TICKET, "--", sys.executable, "-V"]) == 1
    (tree / "untracked").unlink()
    assert (
        main(
            [
                "prove-unchanged",
                TICKET,
                "--",
                sys.executable,
                "-c",
                "from pathlib import Path; Path('mutated').write_text('no')",
            ]
        )
        == 1
    )
    assert not (logs / "proof-unchanged.json").exists()
    (tree / "mutated").unlink()

    # Clean unchanged checkout passes prove-unchanged and verify-unchanged after approval
    assert (
        main(["prove-unchanged", TICKET, "--", sys.executable, "-c", "print('verified ok')"]) == 0
    )
    saved = json.loads((logs / "proof-unchanged.json").read_text())
    assert saved["unchanged"] is True
    assert "verified ok" in (logs / "proof-unchanged.log").read_text()
    assert main(["verify-unchanged", TICKET]) == 1
    accepted.add(saved["tree"])
    assert main(["verify-unchanged", TICKET]) == 0

    assert "Ready for owner sign-off." in summary(None, verified=True)
    with pytest.raises(ValueError):
        summary(LINK, verified=True)
