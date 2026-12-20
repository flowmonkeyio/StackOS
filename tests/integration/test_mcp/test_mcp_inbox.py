"""Inbox delivery through the installed bridge path and local REST adapters."""

import json

import pytest
from sqlalchemy import event
from sqlmodel import Session, select
from typer.testing import CliRunner

import stackos.cli.operation_commands as cli_commands
from stackos.auth import derive_ui_token
from stackos.cli import app
from stackos.db.models import AgentRequest, IdempotencyKey, ProjectEvent
from stackos.operations.registry import build_operation_registry
from stackos.workflows.run_plan_grants import parse_run_plan_mcp_tool_grants

from .test_mcp_bridge_agent_path import (
    _bridge,
    _create_project,
    _initialize,
    _is_bridge_scope_error,
    _operation_data,
    _scoped_bridge,
    _structured,
    _tool_call,
    _toolbox_call,
)

READS = {"inbox.destinations", "inbox.list", "inbox.get"}
WRITES = {"inbox.send", "inbox.markRead", "inbox.archive"}


def report(destination):
    return {
        "to_project_id": destination,
        "kind": "failure",
        "subject": "Import failed",
        "body": "Import **stopped** on a blank cell.\nNo records saved.",
        "idempotency_key": "import-report-123",
    }


@pytest.mark.parametrize("mode", ["compact", "raw"])
def test_inbox_startup_and_count_only_never_read_messages(mcp_client, tmp_path, mode):
    root = tmp_path / "target"
    root.mkdir()

    def start(**args):
        proxy, client = (
            _bridge(mcp_client)
            if args.get("global_session")
            else _scoped_bridge(mcp_client, cwd=str(root))
        )
        _initialize(proxy, client)
        response = _tool_call(
            proxy, client, "workspace.startSession", args | {"response_mode": mode}
        )
        assert not response["result"].get("isError")
        return _operation_data(_structured(response))

    assert start(auto_bootstrap=False).get("inbox_unread_count") is None
    fresh = start()
    assert fresh["inbox_unread_count"] == 0
    receiver = fresh["project_id"]
    sender = _create_project(mcp_client, "private-sender")
    read = mcp_client.call_tool_structured
    receipt = read("inbox.send", {"project_id": sender, **report(receiver)})["data"]
    read("inbox.send", {"project_id": receiver, **report(sender)})
    read("inbox.send", {"project_id": sender, **report(sender), "idempotency_key": "self"})

    queries = []

    def capture(_conn, _cursor, statement, *_args):
        if "inbox_messages" in statement.lower():
            queries.append(statement.lower())

    engine = mcp_client.test_client.app.state.engine
    event.listen(engine, "before_cursor_execute", capture)
    try:
        assert start(global_session=True).get("inbox_unread_count") is None
        assert not queries
        for session in (start(), start(global_session=True, project_id=receiver)):
            assert session["inbox_unread_count"] == 1
            for hidden in ("Private Sender", "Import failed", "blank cell", receipt["message_id"]):
                assert hidden not in str(session)
        assert start(global_session=True, project_id=sender)["inbox_unread_count"] == 2
        page = read(
            "inbox.list", {"project_id": receiver, "count_only": True, "response_mode": mode}
        )
        assert page == {"items": [], "next_cursor": None, "unread_count": 1}
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert len(queries) == 4
    assert all(query.startswith("select count(") for query in queries)
    read("inbox.markRead", {"project_id": receiver, "message_id": receipt["message_id"]})
    assert start()["inbox_unread_count"] == 0


def test_project_inbox_bridge_and_privacy(mcp_client, tmp_path):
    owner = tmp_path / "sender"
    owner.mkdir()
    proxy, client = _scoped_bridge(mcp_client, cwd=str(owner))
    _initialize(proxy, client)
    _tool_call(proxy, client, "workspace.startSession")
    sender = proxy.scoped_project_id
    receiver = _create_project(mcp_client, "idle-receiver")
    third = _create_project(mcp_client, "other")
    assert sender and len({sender, receiver, third}) == 3

    def call(name, **args):
        result = _toolbox_call(proxy, client, name, args)
        assert not result["result"].get("isError"), result
        return _structured(result)

    directory = call("inbox.destinations", query="receiver")
    assert directory == {"items": [{"id": receiver, "name": "Idle Receiver"}], "next_cursor": None}
    described = _structured(
        _tool_call(proxy, client, "toolbox.describe", {"tool_names": sorted(READS | WRITES)})
    )
    assert {s["name"] for s in described["tool_statuses"] if s["allowed"]} == READS | WRITES
    args = report(receiver)
    for tool in ("inbox.list", "inbox.send"):
        assert _is_bridge_scope_error(_toolbox_call(proxy, client, tool, {"project_id": receiver}))
    for invalid in (
        {"from_project_id": third},
        {"agent_id": 7},
        {"reply_to": "other"},
        {"to_project_id": True},
        {"idempotency_key": " "},
        {"run_token": "invalid"},
    ):
        failure = _toolbox_call(proxy, client, "inbox.send", {**args, **invalid})
        assert failure["result"]["isError"]
        assert "blank cell" not in str(failure)

    read = mcp_client.call_tool_structured
    assert read("inbox.list", {"project_id": receiver})["items"] == []
    receipt = call("inbox.send", **args)
    assert receipt["project_id"] == receipt["data"]["from_project_id"] == sender
    assert receipt["data"]["to_project_id"] == receiver
    assert set(receipt["data"]) == {"message_id", "created_at", "from_project_id", "to_project_id"}
    assert call("inbox.list")["items"] == []
    selected = {"message_id": receipt["data"]["message_id"]}
    assert len(selected["message_id"]) == 32
    for tool in ("inbox.get", "inbox.markRead", "inbox.archive"):
        error = mcp_client.call_tool_error
        foreign = error(tool, {**selected, "project_id": third})
        missing = error(tool, {"message_id": "a" * 32, "project_id": third})
        assert foreign == missing and foreign["code"] == -32004 and "blank cell" not in str(foreign)
        assert _toolbox_call(proxy, client, tool, selected)["result"]["isError"]
    global_proxy, global_client = _bridge(mcp_client)
    _initialize(global_proxy, global_client)
    _tool_call(global_proxy, global_client, "workspace.startSession", {"global_session": True})
    assert _is_bridge_scope_error(_toolbox_call(global_proxy, global_client, "inbox.list"))
    selected["project_id"] = receiver
    assert (
        _structured(_toolbox_call(global_proxy, global_client, "inbox.get", selected))["body"]
        == args["body"]
    )
    assert "body" not in read("inbox.get", {**selected, "response_mode": "compact"})
    filtered = _structured(
        _toolbox_call(
            global_proxy,
            global_client,
            "inbox.list",
            {"project_id": receiver, "from_project_id": sender, "sender_query": "Send"},
        )
    )
    page = read("inbox.list", {"project_id": receiver, "folder": "unread"})
    assert filtered == page
    assert page["unread_count"] == 1 and "body" not in page["items"][0]
    assert page["items"][0]["message_id"] == selected["message_id"]
    assert read("inbox.markRead", selected)["data"]["read_at"]
    assert read("inbox.archive", selected)["data"]["archived_at"]
    assert call("inbox.send", **args, response_mode="raw") == receipt
    assert read("inbox.list", {"project_id": receiver})["items"] == []
    with Session(mcp_client.test_client.app.state.engine) as session:
        assert not session.exec(select(AgentRequest)).all()
        assert not session.exec(
            select(IdempotencyKey).where(IdempotencyKey.idempotency_key == args["idempotency_key"])
        ).all()
        events = [e for e in session.exec(select(ProjectEvent)) if e.source_type == "inbox"]
        assert [(e.event_type, e.project_id) for e in sorted(events, key=lambda e: e.id)] == [
            ("inbox.send", sender),
            ("inbox.received", receiver),
            ("inbox.markRead", receiver),
            ("inbox.archive", receiver),
        ]
        assert all(
            args[field] not in str(events) for field in ("subject", "body", "idempotency_key")
        )


def test_run_authority_and_replay(mcp_client, tmp_path):
    root = tmp_path / "granted"
    root.mkdir()
    proxy, client = _scoped_bridge(mcp_client, cwd=str(root))
    _initialize(proxy, client)
    _tool_call(proxy, client, "workspace.startSession")
    sender = proxy.scoped_project_id
    receiver = _create_project(mcp_client, "target")
    assert sender and sender != receiver
    plan = {
        "schema_version": "stackos.run-plan.v1",
        "key": "ops.inbox-test.run",
        "title": "Inbox test",
        "grants": {
            "mcp_tool_grants": [
                {"step_id": "report", "tool": "inbox.send", "targets": [f"project:{receiver}"]},
                {"step_id": "triage", "tool": "inbox.send", "targets": [f"project:{sender}"]},
                {"step_id": "triage", "tool": "inbox.markRead"},
            ]
        },
        "steps": [
            {"id": "report", "title": "Report"},
            {"id": "triage", "title": "Triage", "depends_on": ["report"]},
        ],
    }
    read = mcp_client.call_tool_structured
    deny = mcp_client.call_tool_error
    manual = read("run.start", {"project_id": sender, "kind": "skill-run"})["data"]
    ungranted = {"project_id": sender, "run_token": manual["run_token"], **report(receiver)}
    assert deny("inbox.send", ungranted)["code"] == -32007
    seeded = read("inbox.send", {"project_id": receiver, **report(sender)})["data"]
    selected = {"message_id": seeded["message_id"]}
    plan_id = read("runPlan.create", {"project_id": sender, "run_plan_json": plan})["data"]["id"]
    started = read("runPlan.start", {"project_id": sender, "run_plan_id": plan_id})["data"]
    run_id = started["run_id"]
    scope = {"project_id": sender, "run_token": started["run_token"]}
    args = report(receiver)

    def scoped(tool, **params):
        return _tool_call(
            proxy,
            client,
            "toolbox.call",
            {"tool_name": tool, "arguments": params, "run_id": run_id},
        )

    assert _is_bridge_scope_error(scoped("inbox.send", **args))
    assert deny("inbox.send", {**scope, **args})["code"] == -32007
    step = {"step_id": "report", "run_plan_id": plan_id}
    assert _structured(scoped("runPlan.claimStep", **step))["data"]["allowed_tools"] == [
        "inbox.send"
    ]
    assert _is_bridge_scope_error(scoped("inbox.send", **report(sender)))
    assert deny("inbox.send", {**scope, **args, "project_id": receiver})["code"] == -32007
    assert deny("inbox.markRead", {**scope, **selected})["code"] == -32007
    assert read("inbox.list", scope)["unread_count"] == 1
    assert read("inbox.list", {"project_id": receiver})["items"] == []
    delivered = _structured(scoped("inbox.send", **args))
    assert delivered["run_id"] == run_id
    assert delivered == read("inbox.send", {**scope, **args})
    assert read("inbox.list", {"project_id": receiver})["unread_count"] == 1
    assert (
        _structured(scoped("runPlan.recordStep", **step, status="success"))["data"]["status"]
        == "started"
    )
    step["step_id"] = "triage"
    assert _structured(scoped("runPlan.claimStep", **step))["data"]["status"] == "running"
    # The tool remains granted, but the allowed target has changed.
    assert _is_bridge_scope_error(scoped("inbox.send", **args))
    assert deny("inbox.send", {**scope, **args})["code"] == -32007
    assert _structured(scoped("inbox.markRead", **selected))["data"]["read_at"]
    assert _is_bridge_scope_error(scoped("inbox.archive", **selected))
    assert read("inbox.get", {**scope, **selected})["archived_at"] is None
    assert (
        _structured(scoped("runPlan.recordStep", **step, status="success"))["data"]["status"]
        == "completed"
    )
    assert deny("inbox.markRead", {**scope, **selected})["code"] == -32007
    with Session(mcp_client.test_client.app.state.engine) as session:
        events = [
            e
            for e in session.exec(select(ProjectEvent))
            if e.source_type == "inbox" and e.run_id == run_id
        ]
        assert {e.event_type for e in events} == {"inbox.send", "inbox.markRead"}
        assert len(events) == 2 and all(e.project_id == sender for e in events)


@pytest.mark.parametrize(
    "targets",
    [
        [],
        ["*"],
        ["project:*"],
        ["project:0"],
        ["project:01"],
        ["42"],
        ["project:42", "agent:5"],
        [f"project:{2**63}"],
    ],
)
def test_inbox_grants_require_canonical_project_targets(targets):
    grant = {"step_id": "send", "tools": ["inbox.send"], "targets": targets}
    with pytest.raises(ValueError, match="targets"):
        parse_run_plan_mcp_tool_grants({"tool_grants": [grant]})


def test_inbox_grants_reject_targetless_shorthand():
    with pytest.raises(ValueError, match="targets"):
        parse_run_plan_mcp_tool_grants({"step_tools": {"send": ["inbox.send"]}})


def test_cli_rest_and_browser_scope(mcp_client, monkeypatch):
    sender = _create_project(mcp_client, "sender")
    receiver = _create_project(mcp_client, "receiver")
    admin = {"Authorization": f"Bearer {mcp_client.auth_token}"}
    ui = {"Authorization": f"Bearer {derive_ui_token(mcp_client.auth_token)}"}
    client = mcp_client.test_client

    def call(name, project_id, headers=ui, **arguments):
        return client.post(
            f"/api/v1/operations/inbox.{name}/call",
            headers=headers,
            json={"arguments": {"project_id": project_id, **arguments}},
        )

    args = report(receiver)
    assert call("send", sender, {}, **args).status_code == 401
    assert call("destinations", sender).status_code == 403
    assert call("send", sender, **args).status_code == 403
    assert call("send", sender, admin, **args, response_mode="ack").status_code == 422
    for bad in (
        {"body": "token=do-not-persist"},
        {"body": "é" * 8193},
        {"idempotency_key": None},
        {"idempotency_key": ""},
        {"subject": "s" * 161},
        {"run_token": ""},
    ):
        refused = call("send", sender, admin, **{**args, **bad})
        assert refused.status_code == 422 and "do-not-persist" not in refused.text
    assert call("list", receiver).json()["unread_count"] == 0

    def cli_transport(method, path, *, body=None, **kwargs):
        response = client.request(
            method, path, json=body, headers={**admin, "X-StackOS-Client-Surface": "cli"}
        )
        response.raise_for_status()
        assert response.headers["cache-control"] == "no-store"
        return response.json()

    monkeypatch.setattr(cli_commands, "_api_request", cli_transport)

    def cli(name, project_id, **arguments):
        result = CliRunner().invoke(
            app,
            ["ops", "call", f"inbox.{name}", "--project", str(project_id), "--input", "-"],
            input=json.dumps(arguments),
            catch_exceptions=False,
        )
        assert result.exit_code == 0
        return json.loads(result.stdout)

    assert cli("destinations", sender, query="receiver")["items"] == [
        {"id": receiver, "name": "Receiver"}
    ]
    receipt = cli("send", sender, **args)
    assert receipt == call("send", sender, admin, **args).json()
    assert call("send", sender, admin, **{**args, "body": "changed"}).status_code == 409
    selected = {"message_id": receipt["data"]["message_id"]}
    for name in ("get", "archive", "markRead"):
        foreign = call(name, sender, **selected)
        missing = call(name, sender, message_id="a" * 32)
        assert foreign.status_code == missing.status_code == 404
        assert foreign.json() == missing.json() and args["subject"] not in foreign.text
    content = call("get", receiver, **selected)
    assert content.headers["cache-control"] == "no-store"
    assert content.json() == cli("get", receiver, **selected)
    assert content.json()["body"] == args["body"]
    assert call("list", receiver).json()["unread_count"] == 1
    for bad in (
        {"from_project_id": True},
        {"from_project_id": 0},
        {"sender_query": " "},
        {"sender_query": "x" * 201},
        {"count_only": "true"},
        {"count_only": True, "cursor": selected["message_id"]},
    ):
        assert call("list", receiver, **bad).status_code == 422
    for query, expected in (
        ({"from_project_id": sender, "sender_query": "end"}, [selected["message_id"]]),
        ({"from_project_id": receiver}, []),
        ({"count_only": True}, []),
    ):
        page = call("list", receiver, **query).json()
        assert page == cli("list", receiver, **query)
        assert page["unread_count"] == 1 and page["next_cursor"] is None
        assert [item["message_id"] for item in page["items"]] == expected
    assert call("markRead", receiver, **selected).json() == cli("markRead", receiver, **selected)
    assert cli("archive", receiver, **selected) == call("archive", receiver, **selected).json()
    assert (
        cli("list", receiver, folder="archived")["items"][0]["message_id"] == selected["message_id"]
    )
    assert cli("send", sender, **args) == receipt


def test_inbox_surface_contract():
    registry = build_operation_registry()
    for surface in ("mcp", "rest", "cli"):
        specs = {s.name: s for s in registry.by_surface(surface) if s.name.startswith("inbox.")}
        assert set(specs) == READS | WRITES
        assert {n for n, s in specs.items() if s.surfaces.rest.browser_safe} == {
            "inbox.list",
            "inbox.get",
            "inbox.markRead",
            "inbox.archive",
        }
        for name, spec in specs.items():
            spec.input_model.model_validate(spec.examples[0].arguments)
            assert set(spec.effective_response_policy.allowed_modes) == {"raw", "compact"}
            assert spec.read_only == (name in READS)
            assert name not in WRITES or spec.idempotency_policy == "handler"
    assert (
        "idempotency_key" in registry.get("inbox.send").input_model.model_json_schema()["required"]
    )
