"""Default MCP responses carry the next action without repeating a write."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from stackos.repositories.resources import ResourceRepository

from .conftest import MCPClient
from .test_mcp_agent_requests import _start_ingest_plan
from .test_mcp_communications import _seed_slack_credential


@pytest.mark.parametrize("blocked_count", [1, 27])
def test_ingress_compact_keeps_false_readiness_and_blocked_binding_repair(
    mcp_client: MCPClient, seeded_project: dict, blocked_count: int
) -> None:
    project_id = seeded_project["data"]["id"]
    scope = {"project_id": project_id}
    call = mcp_client.call_tool_structured
    missing = call("ingressEndpoint.status", scope)["data"]
    assert missing["configured"] is missing["ready"] is missing["endpoint_fresh"] is False
    assert missing["endpoint"] is None and missing["notes"]

    call("ingressEndpoint.configure", {**scope, "public_base_url": "https://hooks.example"})
    with Session(mcp_client.test_client.app.state.engine) as session:
        repo = ResourceRepository(session)
        for index in range(blocked_count):
            key = f"missing-{index:02d}"
            repo.upsert_record(
                project_id=project_id,
                plugin_slug="communications",
                resource_key="communication-profile",
                external_id=f"communication-profile:{key}",
                title="Missing binding",
                data_json={
                    "key": key,
                    "profile_ref": f"communication-profile:{key}",
                    "enabled": True,
                    "identity": {"display_name": "Missing"},
                    "provider_facets": {
                        "slack-bot": {
                            "credential_ref": f"cred_missing_{index}",
                            "ingress_enabled": True,
                        }
                    },
                },
            )
    status = call("ingressEndpoint.status", scope)["data"]
    raw = call("ingressEndpoint.status", {**scope, "response_mode": "raw"})
    assert status["endpoint_fresh"] is status["configured"] is True
    assert status["ready"] is False and status["notes"] == raw["notes"][:25]
    assert status["blocked_uses_count"] == len(raw["blocked_uses"]) == blocked_count
    assert len(status["blocked_uses"]) == min(blocked_count, 25)
    assert status.get("blocked_uses_truncated", False) == (blocked_count > 25)
    blocked = status["blocked_uses"][0]
    assert blocked["profile_ref"] == raw["blocked_uses"][0]["profile_ref"]
    assert blocked["binding_state"] == "missing_account"
    assert blocked["repair_message"] == raw["blocked_uses"][0]["repair_message"]


def test_ingress_compact_carries_manual_route_and_sync_receipts(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    project_id = seeded_project["data"]["id"]
    scope = {"project_id": project_id}
    call = mcp_client.call_tool_structured
    call(
        "communicationProfile.upsert",
        {
            **scope,
            "key": "support",
            "identity": {"display_name": "Support"},
            "provider_facets": {
                "slack-bot": {
                    "credential_ref": _seed_slack_credential(mcp_client, project_id),
                    "bot_user_id": "U123",
                }
            },
        },
    )
    call("ingressEndpoint.configure", {**scope, "public_base_url": "https://hooks.example"})
    routes = call("ingressEndpoint.routes", scope)["data"]
    assert routes["endpoint"]["public_base_url"] == "https://hooks.example"
    assert routes["routes_count"] == 1
    route = routes["routes"][0]
    assert route["action_required"] is True
    assert route["remote_status"] == "manual_provider_update_required"
    assert route["next_action"]["instructions"]
    assert route["next_action"]["url"] == route["ingress_url"]
    assert "Interactivity Request URL" in route["next_action"]["provider_fields"]

    synced = call("ingressEndpoint.sync", scope)["data"]
    refreshed = call(
        "ingressEndpoint.refresh",
        {**scope, "public_base_url": "https://fresh.example", "sync_profiles": True},
    )["data"]
    assert refreshed["endpoint"]["public_base_url"] == "https://fresh.example"
    assert refreshed["endpoint"]["last_refreshed_at"]
    for receipt in (synced, refreshed):
        assert receipt["endpoint"]["last_synced_at"]
        assert {"driver_config", "metadata_json"}.isdisjoint(receipt["endpoint"])
        assert receipt["updated_profile_refs"] == [route["profile_ref"]]
        outcome = receipt["provider_results"][0]
        assert outcome["status"] == "manual_provider_update_required"
        assert outcome["next_action"]["url"] == receipt["routes"][0]["ingress_url"]


@pytest.mark.parametrize("operation", ["agentRequest.claim", "agentRequest.prepareRunPlan"])
def test_request_compact_keeps_lease_and_linked_plan_on_raw_replay(
    mcp_client: MCPClient, seeded_project: dict, operation: str
) -> None:
    project_id = seeded_project["data"]["id"]
    call = mcp_client.call_tool_structured
    created = call(
        "agentRequest.create",
        {
            "project_id": project_id,
            "run_token": _start_ingest_plan(mcp_client, project_id),
            "request_key": "compact:lease",
            "title": "Review request",
        },
    )["data"]
    args = {
        "project_id": project_id,
        "request_id": created["id"],
        "claimed_by": "fixture-worker",
        "idempotency_key": "compact-lease",
    }
    if operation == "agentRequest.prepareRunPlan":
        args["run_plan_json"] = {
            "schema_version": "stackos.run-plan.v1",
            "key": "handle.request",
            "title": "Handle request",
            "steps": [{"id": "handle", "title": "Handle"}],
        }
    compact = call(operation, args)["data"]
    replay = call(operation, {**args, "response_mode": "raw"})["data"]
    assert compact["claim_token"] == replay["claim_token"]
    request = compact.get("request", compact)
    raw_request = replay.get("request", replay)
    assert request["id"] == created["id"] and request["claimed_by"] == "fixture-worker"
    assert request["claim_expires_at"] == raw_request["claim_expires_at"]
    assert request["claim_expires_at"] > request["claimed_at"]
    assert request["status"] == raw_request["status"]
    assert request["attention_status"] == raw_request["attention_status"]
    assert "metadata_json" not in request
    if operation == "agentRequest.prepareRunPlan":
        plan = compact["run_plan"]
        assert request["status"] == "run-created"
        assert request["run_plan_id"] == plan["id"] == replay["run_plan"]["id"]
        assert plan["status"] == replay["run_plan"]["status"]
        assert "steps" not in plan and replay["run_plan"]["steps"]
