"""Headless delivery through the real `action.run` path, with only Linear HTTP mocked."""

from __future__ import annotations

import json
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pytest_httpx import HTTPXMock
from sqlmodel import Session, select

from stackos.cli_transport import DaemonAPIError
from stackos.config import Settings
from stackos.db.connection import make_engine
from stackos.db.models import ActionCall, Project, WorkspaceBinding
from stackos.headless.review import RawReviewerInvocation
from stackos.headless.runner import deliver_issue, watch_once
from stackos.headless.tracker import OperationCall, TrackerError, connect_tracker
from tests.integration.test_mcp.test_mcp_linear_actions import _seed_linear_credential
from tests.unit.test_headless_delivery import _init_repo_with_origin

_PR_URL = "https://github.com/example/acme-web/pull/7"
_STATES = [
    {"id": "state-todo", "name": "Todo", "type": "unstarted"},
    {"id": "state-working", "name": "In Progress", "type": "started"},
    {"id": "state-review", "name": "In Review", "type": "started"},
]
_LABELS = [
    {"id": "label-queue", "name": "stackos", "isGroup": False, "team": None},
    {"id": "label-owner", "name": "needs-owner", "isGroup": False, "team": None},
]
_OWNER = {"id": "user-owner", "name": "Owner", "displayName": "owner"}
_BOT = {"id": "user-bot", "name": "Bot", "displayName": "bot"}


class FakeLinear:
    """A stateful Linear GraphQL server that sees raw provider ids."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict[str, Any]]] = []
        self.fail_on: dict[str, Exception] = {}
        self.issue: dict[str, Any] = {
            "id": "issue-101",
            "identifier": "PROJ-101",
            "title": "Fix the retry cap",
            "description": "Repo: acme-web",
            "url": "https://linear.app/acme/issue/PROJ-101",
            "createdAt": "2026-12-30T09:00:00.000Z",
            "updatedAt": "2026-12-30T10:00:00.000Z",
            "team": {"id": "team-proj", "name": "PROJ", "key": "PROJ"},
            "state": _STATES[0],
            "assignee": _OWNER,
            "project": None,
            "labels": {"nodes": [_LABELS[0]]},
        }
        self.comments: list[dict[str, Any]] = []

    def add_comment(self, body: str, user: dict[str, Any], created: datetime) -> dict[str, Any]:
        node = {
            "id": f"comment-{len(self.comments) + 1}",
            "body": body,
            "createdAt": created.isoformat(),
            "editedAt": None,
            "user": user,
            "issue": {"id": self.issue["id"], "identifier": self.issue["identifier"]},
            "parent": None,
        }
        self.comments.append(node)
        return node

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        root = re.search(r"\{\s*(\w+)", body["query"]).group(1)  # type: ignore[union-attr]
        variables = body.get("variables") or {}
        self.requests.append((root, variables))
        if root in self.fail_on:
            raise self.fail_on[root]
        return httpx.Response(200, json={"data": {root: self._answer(root, variables)}})

    def _answer(self, root: str, variables: dict[str, Any]) -> Any:
        def page(nodes: list[dict[str, Any]]) -> dict[str, Any]:
            return {"nodes": nodes, "pageInfo": {"hasNextPage": False, "endCursor": None}}

        sent = json.dumps(variables)
        if root == "viewer":
            return {**_BOT, "organization": {"id": "org-1", "name": "Acme", "urlKey": "acme"}}
        if root == "searchIssues":
            return page([{k: v for k, v in self.issue.items() if k != "labels"}])
        if root == "issues":
            return page([self.issue] if self.issue["state"]["id"] in sent else [])
        if root == "issue":
            return self.issue
        if root == "comments":
            return page(self.comments)
        if root == "workflowStates":
            return page([{**x, "archivedAt": None, "team": self.issue["team"]} for x in _STATES])
        if root == "issueLabels":
            return page([{**x, "archivedAt": None} for x in _LABELS])
        if root == "issueUpdate":
            self.issue["state"] = next(x for x in _STATES if x["id"] in sent)
            return {"success": True, "issue": self.issue}
        if root == "issueAddLabel":
            self.issue["labels"]["nodes"].append(next(x for x in _LABELS if x["id"] in sent))
            return {"success": True, "issue": self.issue}
        assert root == "commentCreate", root
        node = self.add_comment(
            variables.get("body") or variables["input"]["body"], _BOT, datetime.now(tz=UTC)
        )
        return {"success": True, "comment": node}


@pytest.fixture
def call(api: TestClient) -> OperationCall:
    def run(name: str, arguments: dict[str, Any]) -> Any:
        response = api.post(f"/api/v1/operations/{name}/call", json={"arguments": arguments})
        if response.status_code >= 400:
            raise DaemonAPIError(response.status_code, response.json())
        return response.json()

    return run


@pytest.fixture
def linear(httpx_mock: HTTPXMock) -> FakeLinear:
    server = FakeLinear()
    httpx_mock.add_callback(
        server, url="https://api.linear.app/graphql", is_reusable=True, is_optional=True
    )
    return server


@pytest.fixture
def delivery_repo(
    tmp_path: Path, settings: Settings, project_id: int, monkeypatch: pytest.MonkeyPatch
) -> Path:
    monkeypatch.delenv("STACKOS_REPOS_FILE", raising=False)
    monkeypatch.delenv("LINEAR_API_KEY", raising=False)
    repo = _init_repo_with_origin(
        tmp_path,
        "acme-web",
        delivery_toml_name="delivery.toml",
        delivery_pin_line="Preset: stackos.sdlc.delivery v0.7.35 (required)",
        reviewer_toml_name="delivery-reviewer.toml",
        reviewer_pin_line="Preset: stackos.sdlc.delivery-reviewer v0.6.36 (required)",
    )
    config = tmp_path / ".config" / "stackos" / "repos.yaml"
    config.parent.mkdir(parents=True)
    config.write_text(
        f'repos:\n  acme-web:\n    path: "{repo}"\n    projectId: {project_id}\n'
        f'    gateCommand: ["{sys.executable}", "-c", "pass"]\n',
        encoding="utf-8",
    )
    engine = make_engine(settings.db_path)
    with Session(engine) as session:
        binding = WorkspaceBinding(
            project_id=project_id,
            repo_fingerprint="path:acme-web",
            normalized_repo_name="acme-web",
            last_known_root=str(repo),
        )
        session.add(binding)
        session.flush()
        project = session.get(Project, project_id)
        assert project is not None
        project.primary_workspace_binding_id = binding.id
        session.add(project)
        session.commit()
    engine.dispose()
    return repo


def _passing_reviewer(_c: Any, _wt: Path, _mode: Any, ctx: dict[str, Any]) -> list[Any]:
    verdict = {
        "verdict": "PASS",
        "tree": ctx["candidate_tree_sha"],
        "evidence": "Verified.",
        "findings": [],
    }
    return [("reviewer", lambda _attempt: RawReviewerInvocation(structured_output=verdict))]


def test_headless_delivery_escalates_and_resumes_through_action_run(
    call: OperationCall,
    settings: Settings,
    project_id: int,
    linear: FakeLinear,
    delivery_repo: Path,
    tmp_path: Path,
) -> None:
    credential_ref = _seed_linear_credential(settings=settings, project_id=project_id)
    blocked = deliver_issue(
        "PROJ-101",
        settings=settings,
        operation_call=call,
        home=tmp_path,
        fetch_remote=False,
        builder_fn=lambda *_a: {"status": "blocked", "summary": "Which retry cap applies?"},
        publish_fn=lambda *_a, **_k: _PR_URL,
    )
    assert blocked.status == "escalated_needs_owner"
    assert linear.issue["state"]["name"] == "In Progress"
    assert [x["name"] for x in linear.issue["labels"]["nodes"]] == ["stackos", "needs-owner"]
    assert linear.comments[-1]["body"].startswith("### StackOS Decision Card (PROJ-101)")

    later = datetime.now(tz=UTC) + timedelta(seconds=5)
    linear.issue["labels"]["nodes"].pop()
    linear.add_comment("Approved by the connected account itself.", _BOT, later)
    kwargs: dict[str, Any] = {
        "settings": settings,
        "operation_call": call,
        "home": tmp_path,
    }
    assert watch_once(**kwargs)["action"] == "idle"

    linear.add_comment("Use one retry.", _OWNER, later)
    replies: list[Any] = []

    def _build(_c: Any, worktree: Path, prompt: dict[str, Any]) -> dict[str, Any]:
        replies.append(prompt["owner_reply"])
        (worktree / "src" / "app.py").write_text("VALUE = 2\n", encoding="utf-8")
        return {"status": "ready", "summary": "Done"}

    tick = watch_once(
        **kwargs,
        deliver_fn=lambda issue_id, **kw: deliver_issue(
            issue_id,
            **kw,
            fetch_remote=False,
            builder_fn=_build,
            reviewer_factory=_passing_reviewer,
            publish_fn=lambda *_a, **_k: _PR_URL,
        ),
    )
    assert tick["action"] == "resumed_parked"
    assert tick["outcome"]["status"] == "published_draft_pr"
    assert replies == ["Use one retry."]
    assert linear.issue["state"]["name"] == "In Review"
    assert _PR_URL in linear.comments[-1]["body"]

    engine = make_engine(settings.db_path)
    with Session(engine) as session:
        writes = session.exec(
            select(ActionCall).where(ActionCall.idempotency_key.is_not(None))  # type: ignore[union-attr]
        ).all()
        assert len(writes) == 6
        assert len({row.idempotency_key for row in writes}) == 6
    engine.dispose()
    assert credential_ref


def test_single_owner_can_answer_through_the_connected_account(
    call: OperationCall,
    settings: Settings,
    project_id: int,
    linear: FakeLinear,
    delivery_repo: Path,
    tmp_path: Path,
) -> None:
    credential_ref = _seed_linear_credential(settings=settings, project_id=project_id)
    linear.issue["assignee"] = _BOT
    kwargs: dict[str, Any] = {"settings": settings, "operation_call": call, "home": tmp_path}
    blocked = {"status": "blocked", "summary": "Which retry cap applies?"}
    deliver_issue(
        "PROJ-101",
        **kwargs,
        fetch_remote=False,
        builder_fn=lambda *_a: blocked,
        publish_fn=lambda *_a, **_k: _PR_URL,
    )
    linear.issue["labels"]["nodes"].pop()
    later = datetime.now(tz=UTC) + timedelta(seconds=5)
    # Headless wrote this card. A later provider clock must not turn it into a reply.
    linear.comments[-1]["createdAt"] = later.isoformat()
    tick = watch_once(**kwargs)
    assert tick["action"] == "idle"
    assert "owner_principal_refs" in tick["parked_needs_attention"][0]["reason"]

    viewer = call(
        "action.run",
        {
            "project_id": project_id,
            "action_ref": "linear.viewer.get",
            "input_json": {},
            "credential_ref": credential_ref,
            "output_policy_json": {"mode": "inline"},
            "response_mode": "raw",
        },
    )
    viewer_ref = viewer["data"]["output_json"]["data"]["viewer"]["user_ref"]
    assert viewer_ref in tick["parked_needs_attention"][0]["reason"]
    call(
        "workflowExtension.upsert",
        {
            "project_id": project_id,
            "workflow_key": "engineering.bounded-slice",
            "input_defaults_json": {"owner_principal_refs": [viewer_ref]},
        },
    )
    tick = watch_once(**kwargs)
    assert (tick["action"], tick["parked_needs_attention"]) == ("idle", [])

    linear.add_comment("Use one retry.", _BOT, later + timedelta(seconds=1))
    replies: list[Any] = []

    def _build(_c: Any, _wt: Path, prompt: dict[str, Any]) -> dict[str, Any]:
        replies.append(prompt["owner_reply"])
        return blocked

    tick = watch_once(
        **kwargs,
        deliver_fn=lambda issue_id, **kw: deliver_issue(
            issue_id,
            **kw,
            fetch_remote=False,
            builder_fn=_build,
            publish_fn=lambda *_a, **_k: _PR_URL,
        ),
    )
    assert tick["action"] == "resumed_parked"
    assert replies == ["Use one retry."]


def test_poll_reads_are_not_stored_unless_they_are_too_large(
    call: OperationCall, settings: Settings, project_id: int, linear: FakeLinear
) -> None:
    _seed_linear_credential(settings=settings, project_id=project_id)
    tracker = connect_tracker(project_id, settings=settings, call=call)
    linear.issue["description"] = "stored-text-sentinel"
    assert [x["identifier"] for x in tracker.queue_candidates()] == ["PROJ-101"]
    assert {v["first"] for root, v in linear.requests if root == "issues"} == {25}

    def _stored() -> list[str]:
        engine = make_engine(settings.db_path)
        with Session(engine) as session:
            rows = [json.dumps(x.response_json) for x in session.exec(select(ActionCall)).all()]
        engine.dispose()
        return rows

    assert _stored()
    assert not any("stored-text-sentinel" in row for row in _stored())

    linear.add_comment("x" * 300_000, _OWNER, datetime.now(tz=UTC))
    issue = tracker.fetch_issue("PROJ-101")
    assert len(issue["comments"]["nodes"][0]["body"]) == 300_000
    assert [root for root, _ in linear.requests].count("comments") == 2


def test_headless_never_repeats_a_write_with_an_unknown_outcome(
    call: OperationCall,
    settings: Settings,
    project_id: int,
    linear: FakeLinear,
    delivery_repo: Path,
    tmp_path: Path,
) -> None:
    _seed_linear_credential(settings=settings, project_id=project_id)
    linear.fail_on["commentCreate"] = httpx.ReadTimeout("timed out")
    with pytest.raises(TrackerError) as caught:
        deliver_issue(
            "PROJ-101",
            settings=settings,
            operation_call=call,
            home=tmp_path,
            fetch_remote=False,
            builder_fn=lambda *_a: {"status": "blocked", "summary": "Which cap?"},
            publish_fn=lambda *_a, **_k: _PR_URL,
        )
    assert caught.value.code == "TRACKER_WRITE_OUTCOME_UNKNOWN"
    assert [root for root, _ in linear.requests].count("commentCreate") == 1
    parked = json.loads(
        (delivery_repo / ".stackos" / "runs" / "PROJ-101" / "parked.json").read_text()
    )
    assert parked["status"] == "escalation_incomplete"

    del linear.fail_on["commentCreate"]
    linear.issue["labels"]["nodes"].pop()
    linear.add_comment("Go.", _OWNER, datetime.now(tz=UTC) + timedelta(seconds=5))
    tick = watch_once(settings=settings, operation_call=call, home=tmp_path)
    assert tick["action"] == "idle"
    assert tick["parked_needs_attention"][0]["issue_id"] == "PROJ-101"


def test_headless_reports_missing_and_ambiguous_accounts(
    call: OperationCall, settings: Settings, project_id: int, linear: FakeLinear
) -> None:
    with pytest.raises(TrackerError) as missing:
        connect_tracker(project_id, settings=settings, call=call)
    assert missing.value.code == "TRACKER_ACCOUNT_NOT_CONNECTED"

    _seed_linear_credential(settings=settings, project_id=project_id)
    tracker = connect_tracker(project_id, settings=settings, call=call)
    assert tracker.viewer_ref().startswith("provider-object:")

    from tests.integration.account_test_support import seed_test_account

    engine = make_engine(settings.db_path)
    with Session(engine) as session:
        seed_test_account(
            session,
            project_id=project_id,
            provider_key="linear",
            display_name="Linear - Second",
            secret_payload=b"second-key-sentinel",
            config_json={"auth_method_key": "personal_api_key"},
        )
        session.commit()
    engine.dispose()
    linear.requests.clear()
    with pytest.raises(TrackerError) as ambiguous:
        connect_tracker(project_id, settings=settings, call=call)
    assert ambiguous.value.code == "TRACKER_ACCOUNT_AMBIGUOUS"
    assert linear.requests == []
