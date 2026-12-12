"""Action-specific compact fields stay bounded and recoverable."""

from __future__ import annotations

from copy import deepcopy

import pytest

from stackos.operations.actions import operation_specs
from stackos.operations.responses import shape_operation_response


def test_partial_action_schemas_keep_the_raw_recovery_call_in_project_scope() -> None:
    spec = next(item for item in operation_specs() if item.name == "action.describe")
    action_ref = "example.reports.run"
    args = {"action_ref": action_ref, "project_id": 42}
    source = {
        "manifest": {
            "action_ref": action_ref,
            "input_schema_json": {
                "type": "object",
                "properties": {"filter": {"$ref": "#/$defs/Filter"}},
                "$defs": {"Filter": {"type": "string", "pattern": "^report"}},
            },
            "provider_context_schema_json": {
                "type": "object",
                "properties": {
                    f"key{i}": {"type": "string", "description": "x" * 200} for i in range(26)
                },
            },
            "output_schema_json": {
                "type": "object",
                "properties": {"status": {"enum": ["active", "pending"]}},
            },
            "required_scopes": ["reports.read"],
            "enforce_budget": True,
            "config_json": {"internal": "omitted"},
        },
        "execution_context": {
            "discover": {"operation": "executionContext.discover", "arguments": args},
        },
        "availability": {
            "credential_refs": [f"opaque-{index}" for index in range(30)],
            "reasons": ["blocked"],
        },
    }
    original = deepcopy(source)
    compact = shape_operation_response(spec, source, response_mode="compact")["data"]
    manifest = compact["manifest"]
    assert "config_json" not in manifest
    assert manifest["required_scopes"] == ["reports.read"]
    assert manifest["enforce_budget"] is True
    assert manifest["input_schema_json"] == source["manifest"]["input_schema_json"]
    assert len(manifest["provider_context_schema_json"]["property_names"]) == 25
    assert manifest["provider_context_schema_json"]["properties_truncated"] is True
    assert compact["partial_schemas"] == ["provider_context_schema_json"]
    assert compact["schema_recovery"] == {
        "operation": "action.describe",
        "arguments": {**args, "response_mode": "raw"},
    }
    assert len(compact["availability"]["credential_refs"]) == 25
    assert compact["availability"]["credential_refs_count"] == 30
    assert compact["availability"]["credential_refs_truncated"] is True
    assert source == original
    assert shape_operation_response(spec, source, response_mode="raw") == original


@pytest.mark.parametrize(
    "fragment",
    [
        {"type": "string", "enum": list("abcdefghijklmnopqrstuvwxyz")},
        {"type": "number", "multipleOf": 2},
        {"type": "object", "additionalProperties": {"type": "string"}},
    ],
)
def test_small_nested_schema_preserves_uncommon_constraints_without_another_call(fragment) -> None:
    spec = next(item for item in operation_specs() if item.name == "action.describe")
    source = {
        "manifest": {
            "action_ref": "example.reports.run",
            "input_schema_json": {"oneOf": [{"type": "array", "items": fragment}]},
        }
    }
    compact = shape_operation_response(spec, source, response_mode="compact")["data"]
    assert compact["manifest"]["input_schema_json"] == source["manifest"]["input_schema_json"]
    assert "schema_recovery" not in compact
    assert "partial_schemas" not in compact


def test_compact_action_schema_limits_cross_products_and_large_single_fields() -> None:
    spec = next(item for item in operation_specs() if item.name == "action.describe")
    record = {
        "oneOf": [
            {
                "type": "object",
                "properties": {
                    "type": {"const": index},
                    "value": {"type": "string", "description": "x" * 200},
                },
            }
            for index in range(24)
        ]
    }
    source = {
        "manifest": {
            "action_ref": "example.records.create",
            "input_schema_json": {
                "type": "object",
                "required": ["record"],
                "properties": {"record": record},
            },
            "output_schema_json": {"const": "x" * 5000},
        },
    }
    compact = shape_operation_response(spec, source, response_mode="compact")["data"]
    summary = compact["manifest"]["input_schema_json"]
    assert summary["required"] == ["record"]
    assert summary["property_names"] == ["record"]
    assert "properties" not in summary
    assert compact["manifest"]["output_schema_json"] == {"schema_omitted": True}
    assert compact["partial_schemas"] == ["input_schema_json", "output_schema_json"]
    assert compact["schema_recovery"]["arguments"]["response_mode"] == "raw"
    assert shape_operation_response(spec, source, response_mode="raw") == source
