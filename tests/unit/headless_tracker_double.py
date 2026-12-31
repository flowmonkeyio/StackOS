"""Daemon double for headless tests: native Linear action results without a daemon."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlmodel import Session, SQLModel, create_engine

from stackos.config import Settings
from stackos.db.models import Project, WorkspaceBinding

BOT_REF = "provider-object:user-bot"
OWNER_REF = "provider-object:user-owner"
STATES = {
    name: {"workflow_state_ref": f"provider-object:state-{name}", "name": name, "type": kind}
    for name, kind in (("Todo", "unstarted"), ("In Progress", "started"), ("In Review", "started"))
}


def label(name: str) -> dict[str, Any]:
    return {"issue_label_ref": f"provider-object:label-{name}", "name": name}


def comment(ref: str, body: str, created_at: str, user_ref: str = OWNER_REF) -> dict[str, Any]:
    return {
        "comment_ref": f"provider-object:{ref}",
        "body": body,
        "createdAt": created_at,
        "user": {"user_ref": user_ref, "name": "Someone"},
    }


def issue_doc(
    identifier: str,
    *,
    repo: str,
    assignee: str | None = OWNER_REF,
    comments: list[dict[str, Any]] | None = None,
    labels: tuple[str, ...] = ("stackos",),
    **extra: Any,
) -> dict[str, Any]:
    return {
        "issue_ref": f"provider-object:{identifier}",
        "identifier": identifier,
        "title": f"Work on {identifier}",
        "description": f"Repo: {repo}",
        "url": "",
        "updatedAt": "2026-12-30T10:00:00Z",
        "assignee": {"user_ref": assignee, "name": "Owner"} if assignee else None,
        "state": STATES["Todo"],
        "team": {"team_ref": "provider-object:team", "key": "PROJ", "name": "PROJ"},
        "project": None,
        "labels": {"nodes": [label(name) for name in labels]},
        "comments": {"nodes": list(comments or [])},
        **extra,
    }


def bind_project(
    settings: Settings, repo: Path, *, project_id: int = 17, name: str = "acme-web"
) -> None:
    engine = create_engine(f"sqlite:///{settings.db_path}")
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(
            Project(
                id=project_id,
                slug=name.lower(),
                name=name,
                domain=f"{name.lower()}.example",
                locale="en-US",
                is_active=True,
                primary_workspace_binding_id=project_id,
            )
        )
        session.add(
            WorkspaceBinding(
                id=project_id,
                project_id=project_id,
                repo_fingerprint=f"path:{project_id}",
                normalized_repo_name=name,
                last_known_root=str(repo),
            )
        )
        session.commit()
    engine.dispose()


class FakeTrackerDaemon:
    """Answers `toolProfile.resolve` and the bounded-slice `action.run` reads and writes."""

    def __init__(
        self,
        *issues: dict[str, Any],
        on_issue_read: Callable[[int], None] | None = None,
        before: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.issues = {doc["issue_ref"]: doc for doc in issues}
        self.labels = [label(name) for name in ("stackos", "needs-owner", "urgent")]
        self.credential_by_project: dict[int, str] = {}
        self.on_issue_read = on_issue_read
        self.before = before
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.issue_reads = 0

    def requests(self, action_ref: str) -> list[dict[str, Any]]:
        return [args for name, args in self.calls if name == action_ref]

    def __call__(self, name: str, arguments: dict[str, Any]) -> Any:
        if name == "toolProfile.resolve":
            self.calls.append((name, arguments))
            ref = self.credential_by_project.get(arguments["project_id"], "credential:main")
            return {"data": {"ready": True, "credential": {"credential_ref": ref}}}
        assert name == "action.run", name
        action, params = arguments["action_ref"], arguments["input_json"]
        self.calls.append((action, arguments))
        if self.before is not None:
            self.before(action, arguments)
        root, value = self._answer(action, params)
        output = {"provider": "linear", "operation": "graphql.fixed", "data": {root: value}}
        return {"data": {"status": "success", "action_ref": action, "output_json": output}}

    def _answer(self, action: str, params: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        def page(nodes: list[dict[str, Any]]) -> dict[str, Any]:
            return {"nodes": nodes, "pageInfo": {"hasNextPage": False, "endCursor": None}}

        issue = self.issues.get(str(params.get("issue_ref")))
        if action == "linear.viewer.get":
            return "viewer", {"user_ref": BOT_REF, "name": "Bot"}
        if action == "linear.issues.search":
            hits = [doc for doc in self.issues.values() if doc["identifier"] == params["term"]]
            return "searchIssues", page(
                [{k: v for k, v in doc.items() if k != "labels"} for doc in hits]
            )
        if action == "linear.issues.list":
            return "issues", page(
                [
                    doc
                    for doc in self.issues.values()
                    if params.get("workflow_state_ref")
                    in (None, doc["state"]["workflow_state_ref"])
                    and params.get("issue_label_ref")
                    in (None, *(node["issue_label_ref"] for node in doc["labels"]["nodes"]))
                ]
            )
        if action == "linear.workflow_states.list":
            return "workflowStates", page(list(STATES.values()))
        if action == "linear.issue_labels.list":
            return "issueLabels", page([{"team": None, "isGroup": False, **x} for x in self.labels])
        assert issue is not None, action
        if action == "linear.issues.get":
            self.issue_reads += 1
            if self.on_issue_read is not None:
                self.on_issue_read(self.issue_reads)
            return "issue", {k: v for k, v in issue.items() if k != "comments"}
        if action == "linear.comments.list":
            return "comments", page(list(issue["comments"]["nodes"]))
        if action == "linear.issues.update":
            issue["state"] = next(
                s
                for s in STATES.values()
                if s["workflow_state_ref"] == params["workflow_state_ref"]
            )
            return "issueUpdate", {"success": True}
        if action == "linear.issues.labels.add":
            issue["labels"]["nodes"].append(
                next(x for x in self.labels if x["issue_label_ref"] == params["issue_label_ref"])
            )
            return "issueAddLabel", {"success": True}
        assert action == "linear.comments.create", action
        created = comment(
            f"bot-comment-{len(issue['comments']['nodes'])}",
            params["body"],
            datetime.now(tz=UTC).isoformat(),
            BOT_REF,
        )
        issue["comments"]["nodes"].append(created)
        return "commentCreate", {"success": True, "comment": created}
