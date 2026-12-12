"""Operation, action, resource and execution-context discovery responses."""

from __future__ import annotations

import copy
import json
from typing import Any

from stackos.operations.response_fields import (
    _MAX_COMPACT_STRING_CHARS,
    _compact_mapping,
    _compact_schema,
    _compact_text,
    _compact_value,
    _compact_with_fields,
    _safe_dict,
)


def _compact_operation_list(payload: dict[str, Any]) -> dict[str, Any]:
    items = payload.get("items")
    item_list = items if isinstance(items, list) else []
    compact_items = [
        _compact_operation_summary(item)
        for item in item_list
        if isinstance(item, dict) and isinstance(item.get("name"), str)
    ]
    out: dict[str, Any] = {
        "ok": True,
        "operation": "operation.list",
        "status": "success",
        "count": len(compact_items),
        "items": compact_items,
    }
    groups = payload.get("groups")
    if isinstance(groups, list):
        out["groups"] = [
            _compact_operation_group(item) for item in groups if isinstance(item, dict)
        ]
        # Grouped discovery intentionally omits the per-operation summary rows.
        if not compact_items:
            out["count"] = sum(len(group["operation_names"]) for group in out["groups"])
    return out


def _compact_operation_group(value: dict[str, Any]) -> dict[str, Any]:
    names = value.get("operation_names")
    return {
        "category": _compact_value(value.get("category")),
        "count": _compact_value(value.get("count")),
        "operation_names": [name for name in names if isinstance(name, str)]
        if isinstance(names, list)
        else [],
    }


def _compact_operation_summary(item: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {
        "name": item.get("name"),
        "category": item.get("category"),
        "summary": item.get("summary"),
        "read_only": item.get("read_only"),
        "mutating": item.get("mutating"),
        "grant_policy": item.get("grant_policy"),
        "idempotency_policy": item.get("idempotency_policy", "dispatcher"),
        "secret_policy": item.get("secret_policy"),
    }
    surfaces = item.get("surfaces")
    if isinstance(surfaces, dict):
        out["surfaces"] = [
            name
            for name, surface in surfaces.items()
            if isinstance(name, str)
            and isinstance(surface, dict)
            and surface.get("enabled") is True
        ]
    policy = item.get("response_policy")
    if isinstance(policy, dict):
        compact_policy: dict[str, Any] = {
            "default_mode": policy.get("default_mode"),
            "allowed_modes": policy.get("allowed_modes"),
            "ack_safe": policy.get("ack_safe"),
        }
        if policy.get("raw_only_reason"):
            compact_policy["raw_only_reason"] = policy.get("raw_only_reason")
        out["response_policy"] = compact_policy
    return {key: value for key, value in out.items() if value is not None}


def _compact_operation_description(data: dict[str, Any]) -> dict[str, Any]:
    """Examples are static operation contracts, not generic rows to filter by field name."""
    out = _compact_operation_summary(data)
    for key in ("purpose", "when_to_use", "prerequisites", "returns"):
        if data.get(key):
            out[key] = copy.deepcopy(data[key])
    out["schema_detail"] = "Summary only. Use response_mode=raw for full daemon schemas."
    for key in ("input_schema", "output_schema"):
        if isinstance(data.get(key), dict):
            out[key] = _compact_schema(data[key])
    examples = data.get("examples")
    if isinstance(examples, list) and examples:
        # Never publish a partial, potentially invalid request. Bound the whole list.
        sizes = [
            len(json.dumps(example, ensure_ascii=False, separators=(",", ":")).encode())
            for example in examples
        ]
        if max(sizes) <= 2048 and sum(sizes) <= 4096:
            out["examples"] = copy.deepcopy(examples)
        else:
            out["examples_count"] = len(examples)
            out["examples_recovery"] = {
                "tool_name": "operation.describe",
                "arguments": {"name": data.get("name"), "response_mode": "raw"},
            }
    return out


_INLINE_ACTION_LIMIT = 50
_ACTION_INDEX_FIELDS = (
    "action_ref",
    "plugin_slug",
    "provider_key",
    "capability_key",
    "risk_level",
    "operation",
    "executable",
    "availability_status",
    "availability_reasons",
    "credential_state",
    "budget_state",
)


def _compact_action_list(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep small searches self-contained and index repeated setup details in large lists."""
    items = payload["items"]
    out = {
        "ok": True,
        "operation": "action.list",
        "status": "success",
        "count": len(items),
        "hidden_count": payload.get("hidden_count", 0),
        "filters": copy.deepcopy(payload.get("filters", {})),
    }
    if len(items) <= _INLINE_ACTION_LIMIT:
        out["items"] = [_compact_with_fields(row, "availability_reasons") for row in items]
        return out

    # Two actions of one provider can differ in requirements, repair steps or visibility.
    # Share only an identical complete exposure, never infer one from the provider key.
    refs: dict[str, str] = {}
    exposures: dict[str, Any] = {}
    summaries = []
    for row in items:
        exposure = row["exposure"]
        key = json.dumps(exposure, sort_keys=True, separators=(",", ":"))
        if key not in refs:
            refs[key] = f"e{len(refs) + 1}"
            exposures[refs[key]] = copy.deepcopy(exposure)
        summary = {k: copy.deepcopy(row[k]) for k in _ACTION_INDEX_FIELDS if row.get(k) is not None}
        summary["exposure_ref"] = refs[key]
        summaries.append(summary)
    return {
        **out,
        "items": summaries,
        "exposures": exposures,
        "detail": (
            "Read exposures[exposure_ref] for visibility and setup. "
            "Use action.describe with action_ref for the selected contract."
        ),
    }


_ACTION_SCHEMA_FIELDS = ("input_schema_json", "provider_context_schema_json", "output_schema_json")
_MAX_COMPACT_SCHEMA_BYTES = 4096


def _bounded_schema(schema: dict[str, Any]) -> dict[str, Any]:
    # Preserve even uncommon constraints (e.g. multipleOf and nested $refs)
    # when the complete contract already fits. Otherwise return a marked preview.
    if len(json.dumps(schema, separators=(",", ":"))) <= _MAX_COMPACT_SCHEMA_BYTES:
        return copy.deepcopy(schema)
    summary = _compact_schema(schema, include_properties=False)
    if len(json.dumps(summary, separators=(",", ":"))) <= _MAX_COMPACT_SCHEMA_BYTES:
        return summary
    return {"schema_omitted": True}


def _compact_resource_definition(resource: dict[str, Any]) -> dict[str, Any]:
    out = _compact_mapping({k: v for k, v in resource.items() if k != "schema_json"})
    schema = resource.get("schema_json")
    if isinstance(schema, dict):
        out["schema_json"] = _bounded_schema(schema)
        if out["schema_json"] != schema:
            out["schema_json_truncated"] = True
            out["schema_recovery"] = {
                "tool_name": "resource.get",
                "arguments": {
                    "plugin_slug": resource["plugin_slug"],
                    "resource_key": resource["key"],
                    "response_mode": "raw",
                },
                "hint": "Keep the same project scope. In global sessions pass the same project_id.",
            }
    return out


def _compact_action_description(data: dict[str, Any]) -> dict[str, Any]:
    manifest = _safe_dict(data.get("manifest"))
    availability = _safe_dict(data.get("availability"))
    guidance = _safe_dict(data.get("execution_context"))
    out = _compact_with_fields(
        {
            k: v
            for k, v in data.items()
            if k not in {"manifest", "availability", "execution_context"}
        },
        "agent_execute_available",
    )
    # Discover already offers creation when no compatible context exists.
    # Include its full setup example here only for action-specific scope.
    context_keys = {"discover"}
    if manifest.get("provider_context_schema_json"):
        context_keys.update(
            (
                "create",
                "payload_boundary",
                "pass_context_ref_to",
                "provider_context_schema_source",
                "decision_rule",
            )
        )
    if guidance:
        context = {
            k: copy.deepcopy(v) for k, v in guidance.items() if k in context_keys and v is not None
        }
        if isinstance(context.get("create"), dict):
            context["create"].pop("notes", None)
        out["execution_context"] = context
    out["availability"] = _compact_with_fields(availability, "reasons", "credential_refs")
    summary = _compact_with_fields(
        {k: v for k, v in manifest.items() if k not in _ACTION_SCHEMA_FIELDS and v is not None},
        "required_scopes",
        "execution_mode",
        "enforce_budget",
    )
    for key in (
        "action_ref",
        "connector_key",
        "operation",
        "requires_credential",
        "allows_credential",
    ):
        if key in summary and summary[key] == out["availability"].get(key):
            out["availability"].pop(key, None)
    if (
        "connector_registered" in out
        and out["availability"].get("connector_registered") == out["connector_registered"]
    ):
        out["availability"].pop("connector_registered", None)
    out["manifest"] = summary
    reason = availability.get("deferred_reason") or manifest.get("deferred_reason")
    if reason and reason not in out["availability"].get("reasons", []):
        out["availability"]["deferred_reason"] = _compact_text(reason)
    partial = []
    for field in _ACTION_SCHEMA_FIELDS:
        schema = manifest.get(field)
        if not isinstance(schema, dict) or (field == "provider_context_schema_json" and not schema):
            continue
        summary[field] = _bounded_schema(schema)
        if schema != summary[field]:
            partial.append(field)
    if partial:
        discover = _safe_dict(guidance.get("discover"))
        project_id = _safe_dict(discover.get("arguments")).get("project_id")
        arguments = {"action_ref": manifest["action_ref"], "response_mode": "raw"}
        if project_id is not None:
            arguments["project_id"] = project_id
        out["partial_schemas"] = partial
        out["schema_recovery"] = {"operation": "action.describe", "arguments": arguments}
    return out


def _compact_execution_context_resolution(data: dict[str, Any]) -> dict[str, Any]:
    out = _compact_with_fields(
        data, "compatible", "provider_context_schema_source", "artifact_namespace"
    )
    context = _safe_dict(data.get("context"))
    out["context"] = _compact_with_fields(
        context, "credential_locked", "provider_context_locked_fields_json"
    )
    if data.get("compatible"):
        out["next_call"] = _compact_value(data.get("next_call"))
    schema = data.get("provider_context_schema_json")
    if schema:
        out["provider_context_schema_json"] = _bounded_schema(schema)
    # These are validated and redacted on storage. A clipped scope or policy
    # could misidentify the account or its limits, so keep each whole or refer
    # back to the same resolution in raw mode.
    omitted = []
    for key in ("provider_context_json", "output_policy_json", "request_budget_json"):
        value = data.get(key)
        if not value:
            continue
        if len(json.dumps(value, separators=(",", ":"))) <= _MAX_COMPACT_STRING_CHARS:
            out[key] = copy.deepcopy(value)
        else:
            omitted.append(key)
    if schema and schema != out["provider_context_schema_json"]:
        omitted.append("provider_context_schema_json")
    if omitted:
        out["context_recovery"] = {
            "operation": "executionContext.resolve",
            "arguments": {
                "project_id": context["project_id"],
                "context_ref": context["context_ref"],
                "action_ref": data.get("action_ref"),
                "response_mode": "raw",
            },
            "fields": omitted,
        }
    return out
