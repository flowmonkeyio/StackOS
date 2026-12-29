"""Exercise the host command against real worktrees and a local bare origin."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from stackos.cli import app
from stackos.cli.issue_run import load_repos, resolve_repo, summary

LINK = "https://github.com/example/project/pull/42"
TICKET = "ENG-123"
ISSUE = {
    "id": "issue-id",
    "identifier": TICKET,
    "title": "Fix the form",
    "description": "Repo: service-a\nDo not print deadbeef or raw logs",
    "team": {
        "name": "web-app",
        "id": "team",
        "states": {
            "nodes": [
                {"name": "In Progress", "id": "working"},
                {"name": "In Review", "id": "review"},
            ]
        },
    },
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
def test_config_error_before_linear_or_logs(tmp_path, monkeypatch, httpx_mock, case):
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
    result = CliRunner().invoke(app, ["run", TICKET], catch_exceptions=False)
    assert result.exit_code == 1
    assert "STACKOS_REPOS_FILE" in result.output
    assert "~/.config/stackos/repos.yaml" in result.output
    assert "untracked repos.yaml" in result.output
    assert len(result.output.splitlines()) <= 5
    assert not httpx_mock.get_requests()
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
        "web-app and service-a",
        "Repo: service-a, web-app",
        "Repo: service-a/other",
        "Repo: service-a\nRepo: web-app",
    ):
        with pytest.raises(ValueError):
            resolve_repo(config, dict(issue, description=description))


@pytest.fixture
def services(tmp_path, monkeypatch, httpx_mock):
    monkeypatch.setenv("LINEAR_API_KEY", "secret-key")
    monkeypatch.setenv("GH_REPO", "unrelated/checkout")
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("CI", "false")

    def executable(name, code):
        target = tmp_path / name
        target.write_text(
            f"#!{sys.executable}\n"
            "import os, sys, pathlib\n"
            "assert os.environ['CI'] == 'true'\n"
            "assert 'LINEAR_API_KEY' not in os.environ\n"
            "print('raw logs deadbeef', file=sys.stderr)\n" + code
        )
        target.chmod(0o700)
        return str(target)

    monkeypatch.setenv(
        "STACKOS_CODEX_BIN",
        executable(
            "builder",
            """
assert 'Fix the form' in sys.stdin.read()
assert pathlib.Path('DECISIONS.md').read_text().startswith('Keep')
for i in range(int(os.getenv('FILES', '1'))):
    pathlib.Path(f'change{i}').write_text('fixed')
print(os.getenv('PROOF', 'PROOF PASSED'))
""",
        ),
    )
    monkeypatch.setenv(
        "STACKOS_GEMINI_BIN",
        executable(
            "reviewer",
            """
assert 'plan' in sys.argv
brief = sys.stdin.read()
assert '+fixed' in brief and 'Keep the form accessible' in brief
assert not pathlib.Path('change0').exists()
print(os.getenv('VERDICT', 'PASS'))
""",
        ),
    )
    executable(
        "gh",
        f"""
assert sys.argv[1:3] == ['pr', 'create']
assert 'GH_REPO' not in os.environ
assert sys.argv[sys.argv.index('--base') + 1] == 'main'
print('{LINK}')
""",
    )

    def respond(field, content):
        httpx_mock.add_response(
            url="https://api.linear.app/graphql",
            method="POST",
            match_headers={"Authorization": "secret-key"},
            json={"data": {field: content}},
        )

    httpx_mock.add_response(
        json={
            "data": {
                "issue": ISSUE,
                "issueLabels": {
                    "nodes": [
                        {"id": "wrong", "team": {"id": "another"}},
                        {"id": "owner", "team": None},
                    ]
                },
            }
        }
    )
    respond("issueUpdate", {"success": True})
    return respond


def run_ticket(httpx_mock, success):
    result = CliRunner().invoke(app, ["run", TICKET.lower()], catch_exceptions=False)
    assert result.exit_code == (0 if success else 1), result.output
    assert 1 <= len(result.output.splitlines()) <= 5
    assert all(word not in result.output for word in ("deadbeef", "raw logs", "secret-key", "#"))
    requests = [json.loads(request.content) for request in httpx_mock.get_requests()]
    assert len(requests) == 4
    assert requests[0]["variables"] == {"id": TICKET}
    assert requests[1]["variables"] == {"id": "issue-id", "state": "working"}
    assert "commentCreate" in requests[-1]["query"]
    assert requests[-1]["variables"]["body"] == result.output.strip()
    return requests[2], result.output


def test_publish_reviewed_tree(checkout, services, httpx_mock):
    git(checkout, "config", "remote.origin.fetch", "+refs/heads/local:refs/remotes/origin/local")
    git(checkout, "branch", "-rd", "origin/main")
    services("issueUpdate", {"success": True})
    services("commentCreate", {"success": True})
    update, output = run_ticket(httpx_mock, True)
    assert update["variables"]["state"] == "review"
    assert LINK in output
    assert (checkout / "DECISIONS.md").read_text() == "Unrelated local edit"
    assert git(checkout, "branch", "--show-current") == "local"
    tree = checkout / ".worktrees" / TICKET
    assert git(tree, "rev-parse", "HEAD^") == git(checkout, "rev-parse", "origin/main")
    assert git(checkout.parent / "origin.git", "show", f"stackos/{TICKET}:change0") == "fixed"
    logs = Path(".stackos/runs") / TICKET
    assert any("raw logs" in p.read_text() for p in logs.glob("*-review.err"))
    assert all("secret-key" not in p.read_text() for p in logs.iterdir())
    assert CliRunner().invoke(app, ["run", TICKET]).exit_code == 1
    assert len(httpx_mock.get_requests()) == 4


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("FILES", "6"),
        ("FILES", "0"),
        ("VERDICT", "BLOCK"),
        ("VERDICT", "NOT PASS"),
        ("PROOF", "FAILED"),
    ],
)
def test_blocked_before_push(checkout, services, httpx_mock, monkeypatch, key, value):
    monkeypatch.setenv(key, value)
    services("issueAddLabel", {"success": True})
    services("commentCreate", {"success": True})
    update, output = run_ticket(httpx_mock, False)
    assert "issueAddLabel" in update["query"]
    assert update["variables"]["label"] == "owner"
    assert LINK not in output
    assert git(checkout.parent / "origin.git", "branch", "--list") == "* main"


def test_invalid_identifier_and_missing_key(tmp_path, monkeypatch):
    (tmp_path / "repos.yaml").write_text("service-a: checkout\n")
    monkeypatch.delenv("LINEAR_API_KEY", raising=False)
    for arg in ("../ENG-123", TICKET):
        assert CliRunner().invoke(app, ["run", arg]).exit_code == 1
    assert not Path(".stackos").exists()


def test_summary_has_a_hard_limit():
    assert len(summary("finish", LINK, True, True).splitlines()) == 5
    assert "deadbeef" not in summary("publish", LINK + "\ntrace: deadbeef")


def test_partial_linear_failure_preserves_pr_and_comments_once(checkout, services, httpx_mock):
    httpx_mock.add_response(json={"errors": [{"message": "raw logs deadbeef"}]})
    services("issueAddLabel", {"success": True})
    services("commentCreate", {"success": True})
    result = CliRunner().invoke(app, ["run", TICKET])
    assert result.exit_code == 1
    assert LINK in result.output and "deadbeef" not in result.output
    requests = [json.loads(request.content) for request in httpx_mock.get_requests()]
    assert "issueAddLabel" in requests[-2]["query"]
    assert sum("commentCreate" in request["query"] for request in requests) == 1
    assert result.output.strip() == requests[-1]["variables"]["body"]


def test_existing_worktree_is_preserved(checkout, services, httpx_mock):
    tree = checkout / ".worktrees" / TICKET
    tree.mkdir(parents=True)
    (tree / "keep").write_text("existing work")
    services("issueAddLabel", {"success": True})
    services("commentCreate", {"success": True})
    run_ticket(httpx_mock, False)
    assert (tree / "keep").read_text() == "existing work"
