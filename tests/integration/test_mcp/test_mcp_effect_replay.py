"""Explicit effect retries prove the original request before returning a receipt."""

import json
from datetime import timedelta

import pytest
from sqlmodel import Session, select

from stackos.actions import ActionRepository
from stackos.db.models import ActionCall, DurableActionJob, IdempotencyKey, RunPlanStep
from stackos.repositories import runs
from stackos.repositories.agent_requests import AgentRequestRepository
from stackos.repositories.base import ConflictError
from tests.integration.test_repositories.test_action_background_execution import (
    _GatedConnector,
    _registry,
    _seed_action,
)
from tests.integration.test_repositories.test_durable_action_runtime import _new_action_call

from .test_mcp_actions import _create_mock_credential, _create_wordpress_credential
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


def test_direct_intent_replays_one_write_at_the_action_owner(
    mcp_client, seeded_project, httpx_mock
):
    project = seeded_project["data"]["id"]
    httpx_mock.add_response(
        method="POST", url="https://wp.example/wp-json/wp/v2/posts", json={"id": 55}
    )
    args = {
        "project_id": project,
        "action_ref": "publishing.wordpress.post.create",
        "input_json": {"post": {"title": "Review", "content": "Draft", "status": "draft"}},
        "credential_ref": _create_wordpress_credential(mcp_client, project),
        "confirm_direct": True,
        "intent_id": "one-draft",
        "intent_summary": "Create one draft.",
    }
    first = mcp_client.call_tool_structured("action.run", args)
    raw = mcp_client.call_tool_structured("action.run", {**args, "response_mode": "raw"})
    assert raw["data"]["replayed"]
    assert raw["data"]["action_call"]["id"] == first["data"]["action_call_id"]
    assert len(httpx_mock.get_requests()) == 1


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


@pytest.mark.parametrize("direct_first", [True, False])
def test_action_receipt_never_crosses_direct_and_workflow_scope(
    mcp_client, seeded_project, direct_first
):
    project = seeded_project["data"]["id"]
    args = _action_args(mcp_client, project)
    grant = _start_plan(mcp_client, project)
    direct = ("action.run", args)
    workflow = ("action.execute", {**args, "run_token": grant["run_token"]})
    original, other = (direct, workflow) if direct_first else (workflow, direct)
    first = mcp_client.call_tool_structured(*original)["data"]
    # Each operation has its own dispatcher key. The shared ActionCall still
    # belongs only to the original scope.
    assert _conflict(mcp_client, *other)["reason"] == "replay_identity_mismatch"
    retry = mcp_client.call_tool_structured(*original)
    assert retry["idempotency_replay"] and retry["data"] == first
    with Session(mcp_client.test_client.app.state.engine) as session:
        assert [row.id for row in session.exec(select(ActionCall))] == [first["action_call_id"]]


@pytest.mark.asyncio
async def test_background_reservation_rechecks_the_winning_calls_scope(mcp_client, seeded_project):
    project = seeded_project["data"]["id"]
    grant = _start_plan(mcp_client, project)
    connector = _GatedConnector()
    with Session(mcp_client.test_client.app.state.engine) as session:
        repo = ActionRepository(session, connectors=_registry(connector))
        args = {
            "project_id": project,
            "action_ref": _seed_action(session, background=True),
            "input_json": {"path": "/fixture"},
            "idempotency_key": "background",
        }
        first = (await repo.execute(**args)).data
        try:
            retry = (await repo.execute(**args)).data
            assert retry.replayed and retry.action_call.id == first.action_call.id
            with pytest.raises(ConflictError) as error:
                await repo.execute(**args, run_plan_id=grant["run_plan_id"])
            assert error.value.data["reason"] == "replay_identity_mismatch"
            with pytest.raises(ConflictError) as error:
                await repo.execute(**args, dry_run=True, run_plan_id=grant["run_plan_id"])
            assert error.value.data["reason"] == "replay_identity_mismatch"
            assert len(session.exec(select(ActionCall)).all()) == 1
            args["idempotency_key"] = "simulation"
            await repo.execute(**args, dry_run=True)
            with pytest.raises(ConflictError) as error:
                await repo.execute(**args, run_plan_id=grant["run_plan_id"])
            assert error.value.data["reason"] == "replay_identity_mismatch"
            assert len(session.exec(select(ActionCall)).all()) == 2
        finally:
            connector.release.set()
            await connector.finishing.wait()
        assert connector.calls == 1


def test_durable_job_key_is_bound_to_the_original_calls_step(mcp_client, seeded_project):
    project = seeded_project["data"]["id"]
    credential = _seed_telegram_credential(mcp_client, project)
    grant = _start_plan(mcp_client, project)
    with Session(mcp_client.test_client.app.state.engine) as session:
        repo = ActionRepository(session)
        steps = session.exec(
            select(RunPlanStep).where(RunPlanStep.run_plan_id == grant["run_plan_id"])
        ).all()
        first, second = [
            _new_action_call(session, project_id=project, credential_ref=credential) for _ in steps
        ]
        for call_id, step in zip((first, second), steps, strict=True):
            call = session.get(ActionCall, call_id)
            call.run_plan_id = step.run_plan_id
            call.run_plan_step_id = step.id
            session.add(call)
        session.commit()
        args = {
            "project_id": project,
            "action_ref": "communications.telegram.message.send",
            "credential_ref": credential,
            "items": [{"destination_ref": "one", "input_json": {"text": "fixture"}}],
            "idempotency_key": "durable",
        }
        original = repo.create_durable_action_job(**args, action_call_id=first)
        assert repo.create_durable_action_job(**args, action_call_id=first).id == original.id
        with pytest.raises(ConflictError) as error:
            repo.create_durable_action_job(**args, action_call_id=second)
        assert error.value.data["reason"] == "replay_identity_mismatch"
        assert len(session.exec(select(DurableActionJob)).all()) == 1


@pytest.mark.parametrize("reclaim", [False, True])
def test_expired_dispatcher_key_recovers_only_the_same_step_claim(
    mcp_client, seeded_project, monkeypatch, reclaim
):
    project = seeded_project["data"]["id"]
    grant = _start_plan(mcp_client, project)
    args = {**_action_args(mcp_client, project), "run_token": grant["run_token"]}
    first = mcp_client.call_tool_structured("action.execute", args)["data"]["action_call_id"]
    if reclaim:
        step = {**grant, "step_id": "first"}
        mcp_client.call_tool_structured(
            "runPlan.recordStep", {**step, "status": "success", "result_json": {"summary": "ok"}}
        )
        mcp_client.call_tool_structured(
            "runPlan.reopen",
            {
                "project_id": project,
                "run_plan_id": grant["run_plan_id"],
                "step_id": "first",
                "reason": "Recheck a completed fixture",
            },
        )
        mcp_client.call_tool_structured("runPlan.claimStep", step)
    with Session(mcp_client.test_client.app.state.engine) as session:
        call = session.get(ActionCall, first)
        claimed_at = session.get(RunPlanStep, call.run_plan_step_id).claimed_at
        assert (call.created_at < claimed_at) is reclaim

    expired = runs._utcnow() + runs.IDEMPOTENCY_WINDOW + timedelta(seconds=1)
    monkeypatch.setattr(runs, "_utcnow", lambda: expired)
    if reclaim:
        assert _conflict(mcp_client, "action.execute", args)["reason"] == "replay_identity_mismatch"
    else:
        retry = mcp_client.call_tool_structured("action.execute", {**args, "response_mode": "raw"})
        assert not retry.get("idempotency_replay")
        assert retry["data"]["replayed"] and retry["data"]["action_call"]["id"] == first
    with Session(mcp_client.test_client.app.state.engine) as session:
        assert [row.id for row in session.exec(select(ActionCall))] == [first]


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
