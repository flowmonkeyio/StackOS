"""A complete project for the headless runner that shares nothing with the packaged defaults.

The daemon app, SQLite schema, Git repositories and process groups are real. Only the
outside services are stand-ins: a tracker called "ticketry" with its own vocabulary, and
two agent apps, "workbench" and "auditor", whose turns are Python functions.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import yaml
from fastapi.testclient import TestClient
from sqlmodel import Session

from stackos.actions import DEFAULT_ACTION_CONNECTORS
from stackos.actions.connectors import ActionConnectorRequest, ActionConnectorResult
from stackos.cli_transport import DaemonAPIError
from stackos.config import Settings
from stackos.db.models import (
    Action,
    Plugin,
    PluginSource,
    Project,
    Provider,
    TaskTracker,
    WorkspaceBinding,
)
from stackos.headless.runner import WORKFLOW, Runner
from stackos.host_mcp import service as hosts
from stackos.host_mcp.result import AgentCapabilities, AgentRunResult
from stackos.repositories.tracker.utils import DEFAULT_TRACKER_KEY

PROOF = """import pathlib, sys
sys.exit(3 if "broken" in pathlib.Path("app.txt").read_text() else 0)
"""
OWNER, ROBOT, STRANGER = "person-owner", "person-robot", "person-stranger"


def git(cwd: Path, *args: str, check: bool = True) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=check, capture_output=True, text=True
    ).stdout.strip()


def make_repository(tmp_path: Path) -> tuple[Path, Path]:
    """Return a checkout with one pushed commit, and its bare local remote."""
    remote, root = (tmp_path / "remote.git").resolve(), (tmp_path / "site").resolve()
    git(tmp_path, "init", "-q", "--bare", "-b", "trunk", str(remote))
    git(tmp_path, "init", "-q", "-b", "trunk", str(root))
    git(root, "config", "user.name", "Unattended Test")
    git(root, "config", "user.email", "test@example.invalid")
    (root / "app.txt").write_text("one\n", encoding="utf-8")
    (root / "proof.py").write_text(PROOF, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "Start")
    git(root, "remote", "add", "origin", str(remote))
    git(root, "push", "-q", "-u", "origin", "trunk")
    git(root, "remote", "set-head", "origin", "trunk")
    return root, remote


class Ticketry:
    """An in-memory tracker behind one real StackOS action connector."""

    key = "test.ticketry"

    def __init__(self) -> None:
        self.states = ["Todo", "In Progress", "In Review", "Done"]
        self.labels = ["stackos", "needs-owner"]
        self.tickets: dict[str, dict[str, Any]] = {}
        self.notes: list[dict[str, Any]] = []
        self.calls: list[str] = []
        self.clock = datetime(2030, 1, 1, tzinfo=UTC)

    def add(self, key: str, *, stage: str = "Todo", tags: tuple[str, ...] = ("stackos",)) -> None:
        self.tickets[f"t-{key}"] = {
            "id": f"t-{key}",
            "code": key,
            "headline": f"Improve {key}",
            "text": "Append a line to app.txt.",
            "link": f"https://tickets.example/{key}",
            "stage": stage,
            "tags": list(tags),
        }

    def say(self, key: str, author: str, text: str) -> str:
        self.clock += timedelta(minutes=1)
        note = {
            "id": f"n-{len(self.notes)}",
            "ticket": f"t-{key}",
            "text": text,
            "who": author,
            "at": self.clock.isoformat(),
        }
        self.notes.append(note)
        return note["id"]

    def ticket(self, key: str) -> dict[str, Any]:
        return self.tickets[f"t-{key}"]

    def cards(self, key: str, title: str) -> list[str]:
        prefix = f"### StackOS {title}"
        return [
            n["text"]
            for n in self.notes
            if n["ticket"] == f"t-{key}" and n["text"].startswith(prefix)
        ]

    def validate(self, _request: ActionConnectorRequest) -> list[Any]:
        return []

    def estimate_cost_cents(self, _request: ActionConnectorRequest) -> int:
        return 0

    async def execute(self, request: ActionConnectorRequest) -> ActionConnectorResult:
        self.calls.append(request.operation)
        return ActionConnectorResult(
            output_json=getattr(self, f"do_{request.operation}")(**request.input_json)
        )

    @staticmethod
    def _page(rows: list[Any], size: int, start: str | None) -> dict[str, Any]:
        first = int(start or 0)
        more = first + size < len(rows)
        return {
            "rows": rows[first : first + size],
            "more": more,
            "next": str(first + size) if more else None,
        }

    def do_me(self) -> Any:
        return {"me": {"id": ROBOT}}

    def do_find(self, words: str, size: int, start: str | None = None) -> Any:
        return self._page(
            [t for t in self.tickets.values() if words.lower() in t["code"].lower()], size, start
        )

    def do_get(self, ticket: str) -> Any:
        return {"ticket": self.tickets[ticket]}

    def do_board(self, stage: str, tag: str, size: int, start: str | None = None) -> Any:
        rows = [
            t for t in self.tickets.values() if f"s-{t['stage']}" == stage and tag[2:] in t["tags"]
        ]
        return self._page(rows, size, start)

    def do_stages(self, size: int, start: str | None = None) -> Any:
        return self._page([{"id": f"s-{name}", "name": name} for name in self.states], size, start)

    def do_tags(self, size: int, start: str | None = None) -> Any:
        return self._page([{"id": f"g-{name}", "name": name} for name in self.labels], size, start)

    def do_notes(self, ticket: str, size: int, start: str | None = None) -> Any:
        return self._page([n for n in self.notes if n["ticket"] == ticket], size, start)

    def do_shift(self, ticket: str, stage: str) -> Any:
        self.tickets[ticket]["stage"] = stage[2:]
        return {"done": True}

    def do_tag(self, ticket: str, tag: str) -> Any:
        self.tickets[ticket]["tags"].append(tag[2:])
        return {"done": True}

    def do_untag(self, ticket: str, tag: str) -> Any:
        self.tickets[ticket]["tags"].remove(tag[2:])
        return {"done": True}

    def do_write(self, ticket: str, text: str) -> Any:
        self.say(ticket[2:], ROBOT, text)
        return {"done": True}


_LIST = {"records": "rows", "has_next": "more", "next_cursor": "next"}
_PAGE = {"page_size": "size", "page_cursor": "start"}
_TICKET = {
    **{"ref": "id", "key": "code", "title": "headline", "body": "text", "url": "link"},
    **{"state": "stage", "labels": "tags", "team_ref": "team"},
}
_NAMED = {"ref": "id", "name": "name", "team_ref": "team"}
_NOTE = {"ref": "id", "body": "text", "author_ref": "who", "created_at": "at"}
CONTRACTS: dict[str, tuple[str, dict[str, Any]]] = {
    "viewer": ("me", {"record": "me", "fields": {"ref": "id"}}),
    "search": ("find", {**_LIST, "input": {"term": "words", **_PAGE}, "fields": _TICKET}),
    "issue": ("get", {"input": {"issue": "ticket"}, "record": "ticket", "fields": _TICKET}),
    "queue": (
        "board",
        {**_LIST, "input": {"state": "stage", "label": "tag", **_PAGE}, "fields": _TICKET},
    ),
    "states": ("stages", {**_LIST, "input": _PAGE, "fields": _NAMED}),
    "labels": ("tags", {**_LIST, "input": _PAGE, "fields": _NAMED}),
    "comments": ("notes", {**_LIST, "input": {"issue": "ticket", **_PAGE}, "fields": _NOTE}),
    "move": ("shift", {"input": {"issue": "ticket", "state": "stage"}, "confirmed": "done"}),
    "escalate": ("tag", {"input": {"issue": "ticket", "label": "tag"}, "confirmed": "done"}),
    "deescalate": ("untag", {"input": {"issue": "ticket", "label": "tag"}, "confirmed": "done"}),
    "comment": ("write", {"input": {"issue": "ticket", "body": "text"}, "confirmed": "done"}),
}
_WRITES = {"move", "escalate", "deescalate", "comment"}

Turn = Callable[[Path, str], dict[str, Any] | AgentRunResult]


def approve(project_dir: Path, _prompt: str) -> dict[str, Any]:
    return {
        "verdict": "PASS",
        "candidate_commit": git(project_dir, "rev-parse", "HEAD"),
        "summary": "Does what the issue asks.",
        "findings": [],
    }


def append_line(project_dir: Path, _prompt: str) -> dict[str, Any]:
    with (project_dir / "app.txt").open("a", encoding="utf-8") as stream:
        stream.write("two\n")
    return {"status": "ready", "summary": "Appended the line.", "question": ""}


class World:
    """One configured project. Change its parts, then ask for a runner."""

    def __init__(
        self, api: TestClient, settings: Settings, tmp_path: Path, patch: pytest.MonkeyPatch
    ):
        self.api, self.settings, self.patch = api, settings, patch
        self.root, self.remote = make_repository(tmp_path)
        self.repos_file = tmp_path / "repos.yaml"
        self.tracker = Ticketry()
        self.turns: dict[str, list[Turn]] = {"workbench": [], "auditor": []}
        self.prompts: list[tuple[str, str]] = []
        self.launches: list[dict[str, Any]] = []
        self.list_repository(gateCommand=[sys.executable, "proof.py"])
        self._install_tracker()
        self._install_hosts()
        with self.session() as session:
            project = Project(
                slug="sample", name="Sample", domain="", niche="", locale="en-US", is_active=True
            )
            session.add(project)
            session.flush()
            assert project.id is not None
            self.project_id = project.id
            session.add(
                WorkspaceBinding(
                    project_id=self.project_id,
                    repo_fingerprint="path:sample",
                    git_remote_url=str(self.remote),
                    last_known_root=str(self.root),
                )
            )
            board = TaskTracker(project_id=self.project_id, key=DEFAULT_TRACKER_KEY, name="Main")
            session.add(board)
            session.commit()
        self.assign()
        self.extend()

    def session(self) -> Session:
        return Session(self.api.app.state.engine)  # type: ignore[attr-defined]

    def list_repository(self, **fields: Any) -> None:
        content = {"repos": {"sample": {"path": str(self.root), **fields}}}
        self.repos_file.write_text(yaml.safe_dump(content), encoding="utf-8")
        self.repos_file.chmod(0o600)

    def _install_tracker(self) -> None:
        self.patch.setitem(DEFAULT_ACTION_CONNECTORS._connectors, Ticketry.key, self.tracker)
        with self.session() as session:
            plugin = Plugin(
                slug="ticketry",
                name="Ticketry",
                version="1.0.0",
                source=PluginSource.PROJECT,
                manifest_json={},
            )
            session.add(plugin)
            session.flush()
            assert plugin.id is not None
            provider = Provider(
                plugin_id=plugin.id, key="ticketry", name="Ticketry", auth_type="none"
            )
            session.add(provider)
            session.flush()
            for key, (operation, _) in CONTRACTS.items():
                session.add(
                    Action(
                        plugin_id=plugin.id,
                        provider_id=provider.id,
                        key=f"board.{operation}",
                        name=operation,
                        risk_level="write" if key in _WRITES else "read",
                        input_schema_json={"type": "object"},
                        output_schema_json={"type": "object"},
                        config_json={
                            "schema_version": "stackos.action.v1",
                            "connector": Ticketry.key,
                            "operation": operation,
                            "requires_credential": False,
                        },
                    )
                )
            session.commit()

    def _install_hosts(self) -> None:
        def definition(key: str, model: str) -> hosts.HostMcpDefinition:
            capabilities = AgentCapabilities(
                sandboxes=("read-only", "workspace-write"),
                review_sandbox="read-only",
                models=(model,),
                managed_execution=True,
            )
            return hosts.HostMcpDefinition(
                adapter=SimpleNamespace(HOST_KEY=key),  # type: ignore[arg-type]
                policy=hosts.HostMcpPolicy(key, key.title(), "explicit", capabilities),
                run_agent=lambda *args, **options: self._turn(key, *args, **options),
                unattended=True,
            )

        installed = (definition("workbench", "wb-large-7"), definition("auditor", "aud-fine-2"))
        native = hosts._definitions
        self.patch.setattr(hosts, "_definitions", lambda: (*native(), *installed))

    def _turn(
        self,
        host: str,
        project_dir: Path,
        instructions: str,
        prompt: str,
        schema: Any,
        **options: Any,
    ) -> AgentRunResult:
        """Own a real process group, then let the scripted turn act and answer."""
        self.prompts.append((host, prompt))
        self.launches.append({"host": host, "instructions": instructions, **options})
        child = options["process_control"].spawn([sys.executable, "-c", ""])
        turn = (
            self.turns[host].pop(0)
            if self.turns[host]
            else {"workbench": append_line, "auditor": approve}[host]
        )
        answer = turn(project_dir, prompt)
        code = child.wait()
        if isinstance(answer, AgentRunResult):
            return answer
        return AgentRunResult(
            code,
            result=answer,
            thread_id=f"{host}-{len(self.prompts)}",
            raw_text=json.dumps(answer),
        )

    def assign(self, **roles: Any) -> None:
        agents = {
            "delivery_agent": {
                "name": "builder",
                "instructions": "Build it.\nSource preset: stackos.sdlc.delivery v0.7.34",
                "host_key": "workbench",
                "model": "wb-large-7",
            },
            "review_agent": {
                "name": "reviewer",
                "instructions": "Judge it.",
                "host_key": "auditor",
                "model": "aud-fine-2",
            },
            **roles,
        }
        self.configure({"agents": {key: value for key, value in agents.items() if value}})

    def configure(self, delivery: dict[str, Any]) -> None:
        from sqlmodel import select

        with self.session() as session:
            tracker = session.exec(
                select(TaskTracker).where(TaskTracker.project_id == self.project_id)
            ).one()
            tracker.config_json = {"delivery": delivery}
            session.add(tracker)
            session.commit()

    def bind(self, *, when: datetime | None = None, **facts: Any) -> None:
        """Bind a folder to the project, or to another one, at a chosen time."""
        fields = {"project_id": self.project_id, "last_known_root": str(self.root), **facts}
        fields.setdefault("repo_fingerprint", f"path:{len(str(facts))}")
        with self.session() as session:
            row = WorkspaceBinding(**fields)
            if when:
                row.updated_at = when
            session.add(row)
            session.commit()

    def second(self, tmp_path: Path, slug: str = "other") -> Path:
        """Add another configured project on the same tracker, in its own repository."""
        (tmp_path / slug).mkdir()
        root, remote = make_repository(tmp_path / slug)
        with self.session() as session:
            project = Project(slug=slug, name=slug, domain="", locale="en-US", is_active=True)
            session.add(project)
            session.flush()
            assert project.id is not None
            facts = {"repo_fingerprint": f"path:{slug}", "git_remote_url": str(remote)}
            session.add(WorkspaceBinding(project_id=project.id, last_known_root=str(root), **facts))
            session.add(TaskTracker(project_id=project.id, key=DEFAULT_TRACKER_KEY, name="Main"))
            session.commit()
            self.project_id, first = project.id, self.project_id
        self.assign()
        self.extend()
        self.project_id = first
        gate = [sys.executable, "proof.py"]
        repos = {"sample": self.root, slug: root}
        listed = {name: {"path": str(path), "gateCommand": gate} for name, path in repos.items()}
        self.repos_file.write_text(yaml.safe_dump({"repos": listed}), encoding="utf-8")
        return root

    def extend(
        self, *, action: str = "ticketry.board", enabled: bool = True, **inputs: Any
    ) -> None:
        contracts = [
            {
                "key": key,
                "action": f"{action}.{operation}",
                "provider": "ticketry",
                "risk_level": "write" if key in _WRITES else "read",
                "config": {"tracker_map": mapping},
            }
            for key, (operation, mapping) in CONTRACTS.items()
        ]
        self.call(
            "workflowExtension.upsert",
            {
                "project_id": self.project_id,
                "workflow_key": WORKFLOW,
                "enabled": enabled,
                "input_defaults_json": {"owner_principal_refs": [OWNER], **inputs},
                "template_overrides_json": {"action_contracts": contracts},
            },
        )

    def call(self, name: str, arguments: dict[str, Any]) -> Any:
        """The daemon transport, without a socket."""
        response = self.api.post(f"/api/v1/operations/{name}/call", json={"arguments": arguments})
        if response.status_code >= 400:
            raise DaemonAPIError(response.status_code, response.json())
        return response.json()

    def runner(self) -> Runner:
        return Runner(self.settings, call=self.call, repos_file=self.repos_file)

    def published(self, key: str) -> str | None:
        listed = git(self.root, "ls-remote", str(self.remote), f"refs/heads/stackos/{key}").split()
        return listed[0] if listed else None
