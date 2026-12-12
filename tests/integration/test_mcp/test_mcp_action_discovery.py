"""Follow action discovery hints via the default MCP response mode."""

from __future__ import annotations

import json

from stackos.mcp.bridge.protocol import bounded_stdio_response
from stackos.operations.actions import operation_specs

from .conftest import MCPClient


def test_action_list_setup_example_fits_the_bridge_and_finds_hidden_actions(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    spec = next(item for item in operation_specs() if item.name == "action.list")
    assert "plugin_slug" in spec.purpose and "provider_key" in spec.purpose
    example = next(
        ex for ex in spec.examples if ex.arguments.get("include_unavailable_integrations")
    )
    args = {**example.arguments, "project_id": seeded_project["data"]["id"]}
    reply = mcp_client.call_tool("action.list", args)
    rows = reply["result"]["structuredContent"]["items"]
    assert rows and all(row["provider_key"] == args["provider_key"] for row in rows)
    assert any(row["availability_status"] == "missing_credential" for row in rows)
    request = {
        "id": reply["id"],
        "method": "tools/call",
        "params": {"name": "action.list", "arguments": args},
    }
    wire = json.dumps(reply, separators=(",", ":"))
    assert bounded_stdio_response(wire, request_payload=request) == wire


def test_action_discovery_guides_context_selection_and_compatibility(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    project_id = seeded_project["data"]["id"]
    args = {"project_id": project_id, "action_ref": "trackbooth.catalog.search"}
    full = mcp_client.call_tool_structured(
        "action.list",
        {
            "project_id": project_id,
            "query": args["action_ref"],
            "include_unavailable_integrations": True,
        },
    )
    assert full["filters"]["query"] == args["action_ref"]
    item = next(row for row in full["items"] if row["action_ref"] == args["action_ref"])
    description = mcp_client.call_tool_structured("action.describe", args)["data"]
    assert description["agent_execute_available"] is False
    assert description["availability"]["reasons"] == item["availability_reasons"]
    assert item["availability_reasons"]
    assert "config_json" not in description["manifest"]
    assert "schema_recovery" not in description
    schema = description["manifest"]["provider_context_schema_json"]
    assert schema["properties"]["acting_as_account"]["type"] == "string"
    assert schema["additionalProperties"] is False
    guidance = description["execution_context"]
    assert guidance["decision_rule"]
    assert "use_when" not in guidance
    assert "notes" not in guidance["create"]
    assert guidance["payload_boundary"]["provider_context_json"].startswith("reusable")
    assert guidance["pass_context_ref_to"] == ["action.validate", "action.run", "action.execute"]
    assert guidance["provider_context_schema_source"] == "action.provider_context_schema_json"
    discover = guidance["discover"]
    assert discover["operation"] == "executionContext.discover"
    assert discover["arguments"] == {**args, "provider_key": "trackbooth"}
    contexts = mcp_client.call_tool_structured(discover["operation"], discover["arguments"])
    assert contexts["context_refs"] == []
    create = guidance["create"]
    assert create["operation"] == "executionContext.create"
    assert create["arguments"] == {
        **args,
        "provider_key": "trackbooth",
        "plugin_slug": "trackbooth",
        "name": "trackbooth.catalog.search context",
    }
    created = mcp_client.call_tool_structured(
        create["operation"],
        {
            **create["arguments"],
            "provider_context_json": {"acting_as_account": "fixture-account"},
            "provider_context_locked_fields_json": ["acting_as_account"],
            "output_policy_json": {"mode": "always_file"},
            "request_budget_json": {"max_parallel": 2, "notes": "x" * 900},
            "metadata_json": {"internal_notes": "not part of the execution contract"},
        },
    )
    resolve_args = {**args, "context_ref": created["data"]["context_ref"]}
    detail = mcp_client.call_tool_structured(
        "executionContext.get",
        {"project_id": args["project_id"], "context_ref": resolve_args["context_ref"]},
    )["data"]
    assert detail["credential_locked"] is False
    assert detail["provider_context_locked_fields_json"] == ["acting_as_account"]
    assert detail["request_budget_json"]["max_parallel"] == 2
    assert "metadata_json" not in detail
    resolved = mcp_client.call_tool_structured("executionContext.resolve", resolve_args)["data"]
    assert resolved["compatible"] is True
    assert resolved["context"]["provider_context_locked_fields_json"] == ["acting_as_account"]
    assert resolved["context"]["credential_locked"] is False
    assert resolved["provider_context_schema_json"] == schema
    assert resolved["provider_context_schema_source"] == args["action_ref"]
    assert resolved["next_call"] == {
        "context_ref": resolve_args["context_ref"],
        "action_ref": args["action_ref"],
    }
    assert resolved["provider_context_json"] == {"acting_as_account": "fixture-account"}
    assert "metadata_json" not in resolved["context"]
    assert resolved["output_policy_json"] == {"mode": "always_file"}
    assert "request_budget_json" not in resolved
    recovery = resolved["context_recovery"]
    assert recovery["operation"] == "executionContext.resolve"
    assert recovery["fields"] == ["request_budget_json"]
    assert recovery["arguments"] == {**resolve_args, "response_mode": "raw"}
    raw = mcp_client.call_tool_structured(recovery["operation"], recovery["arguments"])
    assert raw["request_budget_json"] == {"max_parallel": 2, "notes": "x" * 900}
    mismatch = mcp_client.call_tool_structured(
        "executionContext.resolve", {**resolve_args, "action_ref": "core.catalog.describe"}
    )["data"]
    assert mismatch["compatible"] is False
    assert "next_call" not in mismatch
    assert any(
        issue["path"] == "$.action_ref" and issue["code"] == "context_plugin_mismatch"
        for issue in mismatch["issues"]
    )


def test_full_action_index_fits_stdio_and_preserves_setup_decisions(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    args = {"project_id": seeded_project["data"]["id"], "include_unavailable_integrations": True}
    reply = mcp_client.call_tool("action.list", args)
    compact = reply["result"]["structuredContent"]
    raw = mcp_client.call_tool_structured("action.list", {**args, "response_mode": "raw"})
    assert compact["count"] == raw["count"] > 50
    assert compact["filters"] == raw["filters"]
    assert compact["hidden_count"] == raw["hidden_count"]
    exposures = compact["exposures"]
    assert (
        len(exposures)
        == len({json.dumps(row["exposure"], sort_keys=True) for row in raw["items"]})
        < compact["count"]
    )
    for summary, row in zip(compact["items"], raw["items"], strict=True):
        assert exposures[summary["exposure_ref"]] == row["exposure"]
        for key in (
            "action_ref",
            "plugin_slug",
            "provider_key",
            "capability_key",
            "risk_level",
            "operation",
            "availability_status",
            "availability_reasons",
            "executable",
            "credential_state",
            "budget_state",
        ):
            assert summary.get(key) == row[key]
        assert "description" not in summary
    request = {
        "id": reply["id"],
        "method": "tools/call",
        "params": {"name": "action.list", "arguments": args},
    }
    wire = json.dumps(reply, separators=(",", ":"))
    assert bounded_stdio_response(wire, request_payload=request) == wire
