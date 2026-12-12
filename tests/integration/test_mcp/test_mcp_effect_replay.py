"""Explicit effect retries prove the original request before returning a receipt."""

import json

import pytest
from sqlmodel import Session, select

from stackos.db.models import ActionCall, IdempotencyKey
from stackos.repositories.agent_requests import AgentRequestRepository

from .test_mcp_actions import _create_mock_credential
from .test_mcp_communications import _seed_telegram_credential


def _conflict(client, operation, args):
    error = client.call_tool_error(operation, args)
    assert error["code"] == -32008
    assert error["data"]["retry_safe"] is False
    assert "actionCall." in error["data"]["hint"]
    assert "digest" not in json.dumps(error)
    return error["data"]


def _action_args(client, project_id):
    return {
        "project_id": project_id,
        "action_ref": "utils.mock.echo",
        "credential_ref": _create_mock_credential(client, project_id),
        "input_json": {"message": "original", "echo": {"a": 1, "b": 2}},
        "idempotency_key": "one-request",
    }


@pytest.mark.parametrize("dry_run", [False, True])
def test_action_key_binds_request_even_after_lost_response(mcp_client, seeded_project, dry_run):
    client = mcp_client
    args = {**_action_args(client, seeded_project["data"]["id"]), "dry_run": dry_run}
    first = client.call_tool_structured("action.run", args)
    call_id = first["data"]["action_call_id"]
    for changed in (
        {"input_json": {"message": "changed"}},
        {"action_ref": "utils.web.scrape"},
        {"credential_ref": "unrelated-account"},
        {"provider_context_json": {"selection": "other"}},
        {"dry_run": not dry_run},
    ):
        _conflict(client, "action.run", {**args, **changed})
    raw = client.call_tool_structured(
        "action.run",
        {
            **args,
            "input_json": {"echo": {"b": 2, "a": 1}, "message": "original"},
            "response_mode": "raw",
        },
    )
    assert raw["idempotency_replay"] and raw["data"]["action_call"]["id"] == call_id
    with Session(client.test_client.app.state.engine) as session:
        row = session.exec(
            select(IdempotencyKey).where(IdempotencyKey.tool_name == "action.run")
        ).one()
        assert row.response_json["data"] == raw["data"]
        private = set(row.response_json) - raw.keys()
        assert len(private) == 1
        digest = row.response_json[private.pop()]
        assert digest not in json.dumps([first, raw])
        # An upgrade can encounter a valid historical receipt with no identity proof.
        row.response_json = {k: v for k, v in raw.items() if k != "idempotency_replay"}
        session.commit()
    denied = _conflict(client, "action.run", args)
    assert denied["reason"] == "replay_identity_unavailable"
    receipt = client.call_tool_structured(
        "actionCall.get", {"project_id": args["project_id"], "action_call_id": call_id}
    )
    assert receipt["data"]["action_call_id"] == call_id
    with Session(client.test_client.app.state.engine) as session:
        assert [call.id for call in session.exec(select(ActionCall))] == [call_id]


def _start_plan(client, project_id):
    steps = [
        {"id": step, "title": step, "action_refs": ["utils.mock.echo"]}
        for step in ("first", "second")
    ]
    created = client.call_tool_structured(
        "runPlan.create",
        {
            "project_id": project_id,
            "run_plan_json": {
                "schema_version": "stackos.run-plan.v1",
                "key": "replay.run",
                "title": "Replay",
                "steps": steps,
                "grants": {
                    "mcp_tool_grants": [
                        {
                            "step_id": step["id"],
                            "tool": "action.execute",
                            "action_refs": step["action_refs"],
                        }
                        for step in steps
                    ]
                },
            },
        },
    )
    plan_id = created["data"]["id"]
    started = client.call_tool_structured(
        "runPlan.start", {"project_id": project_id, "run_plan_id": plan_id}
    )
    grant = {"run_plan_id": plan_id, "run_token": started["data"]["run_token"]}
    client.call_tool_structured("runPlan.claimStep", {**grant, "step_id": "first"})
    return grant


def test_action_execute_key_cannot_cross_two_equally_granted_steps_or_runs(
    mcp_client, seeded_project
):
    client = mcp_client
    project = seeded_project["data"]["id"]
    grant = _start_plan(client, project)
    args = {**_action_args(client, project), "run_token": grant["run_token"]}
    first = client.call_tool_structured("action.execute", args)
    raw = client.call_tool_structured("action.execute", {**args, "response_mode": "raw"})
    assert raw["idempotency_replay"]
    assert first["data"]["action_call_id"] == raw["data"]["action_call"]["id"]
    _conflict(client, "action.execute", {**args, "dry_run": True})
    client.call_tool_structured(
        "runPlan.recordStep",
        {**grant, "step_id": "first", "status": "success", "result_json": {"summary": "ok"}},
    )
    assert client.call_tool_error("action.execute", args)["code"] == -32007
    client.call_tool_structured("runPlan.claimStep", {**grant, "step_id": "second"})
    _conflict(client, "action.execute", args)
    second = _start_plan(client, project)
    _conflict(client, "action.execute", {**args, "run_token": second["run_token"]})
    with Session(client.test_client.app.state.engine) as session:
        assert len(session.exec(select(ActionCall)).all()) == 1
        rows = session.exec(select(IdempotencyKey)).all()
        assert grant["run_token"] not in json.dumps([row.response_json for row in rows])


@pytest.mark.parametrize(
    "operation", ["communication.send", "communication.sendBatch", "communication.reply"]
)
def test_delivery_replay_checks_recipient_and_content(mcp_client, seeded_project, operation):
    client = mcp_client
    project = seeded_project["data"]["id"]
    credential = _seed_telegram_credential(client, project)
    client.call_tool_structured(
        "communicationProfile.upsert",
        {
            "project_id": project,
            "key": "support",
            "identity": {"display_name": "Support"},
            "provider_facets": {"telegram": {"credential_ref": credential}},
        },
    )
    args = {
        "project_id": project,
        "text": "Sample",
        "dry_run": True,
        "from": "support",
        "idempotency_key": "one-delivery",
    }
    if operation == "communication.reply":
        with Session(client.test_client.app.state.engine) as session:
            request = (
                AgentRequestRepository(session)
                .create(
                    project_id=project,
                    request_key="telegram:fixture",
                    title="Fixture",
                    body_preview="Sample",
                    source_provider="telegram",
                    source_kind="telegram_message",
                    source_message_ref="telegram-message:12345:11",
                    metadata_json={
                        "profile_key": "support",
                        "profile_ref": "communication-profile:support",
                        "chat_ref": "telegram-chat:12345",
                        "invoker_ref": "telegram-user:555",
                    },
                )
                .data
            )
            args["request_id"] = request.id
            changed = {"request_id": request.id + 1}
    else:
        batch = operation == "communication.sendBatch"
        client.call_tool_structured(
            "communicationTarget.upsert",
            {
                "project_id": project,
                "key": "notices",
                "provider_key": "telegram",
                "surface_ref": "telegram-chat:12345",
                "profile_ref": "communication-profile:support",
                "metadata_json": {"action_mode": "auto"},
                "send_policy": {
                    "mode": "explicit-target",
                    **({"destination_mode": "recipient-list"} if batch else {}),
                    "allowed_profile_refs": ["communication-profile:support"],
                    "allowed_target_refs": ["communication-target:notices"],
                },
            },
        )
        args["to"] = "notices"
        if batch:
            args["recipients"] = ["telegram-user:501"]
        changed = {"recipients": ["telegram-user:502"]} if batch else {"to": "other"}
    first = client.call_tool_structured(operation, args)
    assert first["data"]["status"] == "validated"
    _conflict(client, operation, {**args, "text": "changed"})
    _conflict(client, operation, {**args, **changed})
    args["from_ref"] = args.pop("from")
    repeat = client.call_tool_structured(operation, args)
    assert repeat["idempotency_replay"] and repeat["data"] == first["data"]
    assert "request_digest" not in json.dumps([first, repeat])
    with Session(client.test_client.app.state.engine) as session:
        assert len(session.exec(select(ActionCall)).all()) == 1
