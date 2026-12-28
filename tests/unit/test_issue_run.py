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
from stackos.cli.issue_run import resolve_repo, summary

LINK = "https://github.com/example/project/pull/42"
TICKET = "MYB-123"
ISSUE = {
    "id": "issue-id",
    "identifier": TICKET,
    "title": "Fix the form",
    "description": "Repo: FormABrick\nDo not print deadbeef or raw logs",
    "team": {
        "name": "myBrickStack",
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


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_AUTHOR_NAME", "Test")
    monkeypatch.setenv("GIT_AUTHOR_EMAIL", "test@example.org")
    monkeypatch.setenv("GIT_COMMITTER_NAME", "Test")
    monkeypatch.setenv("GIT_COMMITTER_EMAIL", "test@example.org")
    git(tmp_path, "init", "--bare", "-b", "main", "origin.git")
    git(tmp_path, "init", "-b", "main", "FormABrick")
    repo = tmp_path / "FormABrick"
    git(repo, "remote", "add", "origin", str(tmp_path / "origin.git"))
    (repo / "DECISIONS.md").write_text("Keep the form accessible.\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "base")
    git(repo, "push", "origin", "main")
    git(repo, "switch", "-c", "local")
    (repo / "DECISIONS.md").write_text("Unrelated local edit")
    git(tmp_path, "init", "myBrickStack")
    (tmp_path / "repos.yaml").write_text(
        "repos:\n  FormABrick: FormABrick\n  myBrickStack: myBrickStack\n"
    )
    return repo


def test_routing(checkout):
    config = Path.cwd() / "repos.yaml"
    assert resolve_repo(config, ISSUE) == checkout
    issue = dict(ISSUE, description=None)
    assert resolve_repo(config, issue) == checkout.parent / "myBrickStack"
    issue["project"] = {"name": "FormABrick"}
    assert resolve_repo(config, issue) == checkout
    issue["description"] = "- **Repo:** `myBrickStack`"
    assert resolve_repo(config, issue) == checkout.parent / "myBrickStack"
    for description in (
        "Repo: unknown",
        "myBrickStack and FormABrick",
        "Repo: FormABrick, myBrickStack",
        "Repo: FormABrick/other",
        "Repo: FormABrick\nRepo: myBrickStack",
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
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("LINEAR_API_KEY", raising=False)
    for arg in ("../MYB-123", TICKET):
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
