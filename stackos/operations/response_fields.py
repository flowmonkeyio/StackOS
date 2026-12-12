"""Common compact field selection and JSON Schema summaries."""

from __future__ import annotations

import copy
from typing import Any

_MAX_COMPACT_LIST_ITEMS = 25
_MAX_COMPACT_STRING_CHARS = 800
_MAX_SCHEMA_DESCRIPTION_CHARS = 240
_REF_FIELD_SUFFIXES = ("_id", "_ids", "_key", "_keys", "_ref", "_refs", "_token")
_URL_FIELD_SUFFIXES = ("_url", "_urls")
_SCALAR_KEEP_FIELDS = frozenset(
    {
        "id",
        "index",
        "key",
        "title",
        "name",
        "description",
        "domain",
        "version",
        "schema_version",
        "schema_ref",
        "schema_operation",
        "tool",
        "reason",
        "role",
        "role_class",
        "requirement",
        "label",
        "type",
        "required",
        "optional",
        "required_when",
        "recommended_tool",
        "approver",
        "agent_type",
        "skill_type",
        "generic_preset",
        "adaptation_required",
        "do_not_use_verbatim",
        "instruction",
        "required_agent_action",
        "ok",
        "valid",
        "status",
        "board_column",
        "state",
        "phase",
        "availability_status",
        "created",
        "updated",
        "update_mode",
        "deleted",
        "connected",
        "dry_run",
        "driver",
        "error",
        "count",
        "bytes",
        "sha256",
        "path",
        "uri",
        "json_path",
        "max_bytes",
        "content_available",
        "content_truncated",
        "content_type",
        "mime_type",
        "size_bytes",
        "hidden_count",
        "created_count",
        "updated_count",
        "deleted_count",
        "dependency_count",
        "warning_count",
        "error_count",
        "connected_count",
        "issue_count",
        "ready_count",
        "exposed_action_count",
        "executable_action_count",
        "hidden_action_count",
        "total_action_count",
        "required_action_count",
        "optional_action_count",
        "credential_count",
        "connected_credential_count",
        "rev",
        "etag",
        "run_id",
        "run_plan_id",
        "step_id",
        "next_step_id",
        "template_key",
        "workflow_key",
        "provider_key",
        "project_name",
        "project_slug",
        "action",
        "action_ref",
        "action_call_id",
        "message_ref",
        "message",
        "mission",
        "read_instructions",
        "operation",
        "thread_ref",
        "target_ref",
        "surface_ref",
        "actor_ref",
        "credential_ref",
        "record_id",
        "record_key",
        "resource_key",
        "resource",
        "capability",
        "auth_ref",
        "approval_ref",
        "plugin_slug",
        "public_base_url",
        "artifact_id",
        "artifact_ref",
        "learning_id",
        "category",
        "code",
        "binding_was_created",
        "binding_id",
        "binding_kind",
        "body_preview",
        "cron_expr",
        "enabled",
        "grant_policy",
        "kind",
        "monthly_budget_usd",
        "task_key",
        "ticket_key",
        "parent_ticket_key",
        "project_was_created",
        "read_only",
        "ready",
        "structurally_ready",
        "context_status",
        "required_providers_ready",
        "execution_ready",
        "route_group",
        "prerequisite_count",
        "mutating",
        "executable",
        "visible_by_default",
        "hidden_reason",
        "external_provider",
        "requires_integration",
        "requires_credential",
        "allows_credential",
        "exposure_state",
        "risk_level",
        "auth_type",
        "auth_method_key",
        "credential_state",
        "budget_state",
        "budget_kind",
        "remaining_usd",
        "secret_policy",
        "severity",
        "slug",
        "source",
        "source_kind",
        "source_provider",
        "setup",
        "summary",
        "used_usd",
        "auto_bootstrap",
        "global_session",
        "claimed_by",
        "daemon_reached",
        "check_source",
        "framework",
        "git_remote_url",
        "last_known_root",
        "needs_connect",
        "normalized_repo_name",
        "position",
        "project_scoped_tools_usable",
        "project_identity_required",
        "project_identity_guidance",
        "project_extension_enabled",
        "profile_complete",
        "purpose",
        "repairable",
        "repo_fingerprint",
        "runtime",
        "thread_id",
        "workspace_binding_id",
        "workspace_alias",
        "workspace_bound",
        "call_via",
        "base_url",
        "display_name",
        "provider_account_id",
        "profile_key",
        "setup_required",
        "connector_registered",
        "execution_available",
        "payload_format",
        "interactive",
        "input_context_truncated",
        "content_omitted",
    }
)
_LIST_KEEP_FIELDS = frozenset(
    {
        "allowed_tools",
        "accounts",
        "action_refs_json",
        "actions",
        "action_contracts",
        "agent_requirements",
        "applies_to_steps",
        "applies_to_workflows",
        "approval_gates",
        "approval_refs",
        "approval_refs_json",
        "attachment_refs",
        "auth_methods",
        "auth_requirements",
        "capability_requirements",
        "changed_fields",
        "cleared_fields",
        "cli_argv",
        "commands",
        "consistency_issues",
        "connections",
        "context_requirements",
        "context_refs",
        "context_refs_json",
        "default_input_keys",
        "dependency_keys",
        "depends_on",
        "depends_on_json",
        "errors",
        "examples",
        "file_refs",
        "fields",
        "guidance",
        "handoff_inputs",
        "handoff_outputs",
        "handoff_notes",
        "input_refs",
        "input_refs_json",
        "inputs",
        "instructions_json",
        "learning_hooks",
        "message_refs",
        "mention_patterns",
        "missing",
        "must_do",
        "must_not_do",
        "issues",
        "next_operations",
        "optional_agents",
        "optional_skill_presets",
        "output_refs",
        "output_refs_json",
        "outputs",
        "policies",
        "providers",
        "prerequisites",
        "profile_missing",
        "preserved_fields",
        "project_name",
        "project_slug",
        "prompt_assembly_order",
        "policy_refs_json",
        "provider_results",
        "recommended_agents",
        "recommended_skill_presets",
        "recommended_tools",
        "required_agents",
        "required_context_refs",
        "required_input_keys",
        "required_outputs",
        "required_skill_presets",
        "resource_refs",
        "resource_refs_json",
        "resource_contracts",
        "responsibilities",
        "returns",
        "route_groups",
        "routes",
        "safe_stopping_points",
        "scopes",
        "selected_context_keys",
        "self_check",
        "setup_guidance",
        "skill_requirements",
        "skill_preset_requirements",
        "steps",
        "success_criteria",
        "success_criteria_json",
        "template_override_keys",
        "ticket_keys",
        "unresolved_requirements",
        "unresolved_skill_preset_requirements",
        "warnings",
        "when_not_to_use",
        "when_to_use",
        "workflow_roles",
    }
)
_MAPPING_KEEP_FIELDS = frozenset(
    {
        "access",
        "access_policy",
        "account",
        "arguments",
        "artifact",
        "availability",
        "credential",
        "execution_context",
        "handoff_policy",
        "identity",
        "manifest",
        "next_action",
        "next_step",
        "operating_contract",
        "preset",
        "project_adaptation",
        "prompt_contract",
        "provider",
        "provider_setup",
        "project_extension",
        "recommended_arguments",
        "response_policy",
        "send_policy",
        "setup_state",
        "spec",
        "surfaces",
        "template",
        "tool_profile",
        "trigger",
        "trigger_policy",
        "ui_health",
    }
)
_SCHEMA_FIELD_NAMES = frozenset(
    {
        "input_schema",
        "input_schema_json",
        "output_schema",
        "output_schema_json",
        "schema",
        "schema_json",
    }
)
_CONTENT_OMIT_FIELDS = frozenset({"content"})
_VERBATIM_KEEP_FIELDS = frozenset(
    {
        "action_execution_guidance",
        "workflow_contract",
        "binding",
        "candidate_workspaces",
        "candidate_projects",
        "content_model_json",
        "direct_dependency_handoffs",
        "experience",
        "extension",
        "expected_outputs_json",
        "input_values_json",
        "project",
        "public",
        "repo_hints",
        "step_context_json",
        "exposure",
        "provenance",
        "setup",
        "ui_urls",
    }
)


def _compact_with_fields(data: dict[str, Any], *fields: str) -> dict[str, Any]:
    out = _compact_mapping(data)
    for field in fields:
        if field not in data:
            continue
        value = data[field]
        out[field] = _compact_value(value)
        if isinstance(value, list) and len(value) > _MAX_COMPACT_LIST_ITEMS:
            out[f"{field}_count"] = len(value)
            out[f"{field}_truncated"] = True
    return out


def _mapping_items(value: Any) -> list[dict[str, Any]]:
    return [item for item in value if isinstance(item, dict)] if isinstance(value, list) else []


def _string_items(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _safe_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}


def _compact_text(value: Any, *, limit: int = _MAX_COMPACT_STRING_CHARS) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return f"{value[:limit]}..."
    return value


_SCHEMA_FRAGMENT_KEYS = (
    "title",
    "type",
    "format",
    "const",
    "pattern",
    "minLength",
    "maxLength",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "minItems",
    "maxItems",
    "uniqueItems",
    "minProperties",
    "maxProperties",
)
_MAX_COMPACT_SCHEMA_DEPTH = 3


def _compact_schema(value: Any, *, include_properties: bool = True) -> dict[str, Any]:
    return _compact_schema_fragment(
        value,
        include_properties=include_properties,
        depth=0,
    )


def _compact_schema_fragment(
    value: Any,
    *,
    include_properties: bool,
    depth: int,
) -> dict[str, Any]:
    schema = _safe_dict(value)
    if not schema:
        return {}
    out: dict[str, Any] = {
        key: schema.get(key) for key in _SCHEMA_FRAGMENT_KEYS if schema.get(key) is not None
    }
    description = schema.get("description")
    if isinstance(description, str):
        out["description"] = _compact_text(
            description,
            limit=_MAX_SCHEMA_DESCRIPTION_CHARS,
        )
    default = schema.get("default")
    if isinstance(default, str | int | float | bool):
        out["default"] = _compact_text(default)
    enum = schema.get("enum")
    if isinstance(enum, list):
        out["enum"] = enum[:_MAX_COMPACT_LIST_ITEMS]
        out["enum_count"] = len(enum)
        if len(enum) > _MAX_COMPACT_LIST_ITEMS:
            out["enum_truncated"] = True
    required = schema.get("required")
    if isinstance(required, list):
        out["required"] = [str(item) for item in required if isinstance(item, str)]

    properties = schema.get("properties")
    if isinstance(properties, dict):
        names = [str(key) for key in properties]
        out["property_count"] = len(names)
        if include_properties and depth < _MAX_COMPACT_SCHEMA_DEPTH:
            out["properties"] = {
                key: _compact_schema_fragment(
                    properties.get(key),
                    include_properties=True,
                    depth=depth + 1,
                )
                for key in names[:_MAX_COMPACT_LIST_ITEMS]
            }
        else:
            out["property_names"] = names[:_MAX_COMPACT_LIST_ITEMS]
        if len(names) > _MAX_COMPACT_LIST_ITEMS:
            out["properties_truncated"] = True

    items = schema.get("items")
    if isinstance(items, dict):
        out["items"] = _compact_schema_fragment(
            items,
            include_properties=include_properties,
            depth=depth + 1,
        )

    for union_key in ("anyOf", "oneOf"):
        raw_union = schema.get(union_key)
        if not isinstance(raw_union, list):
            continue
        out[union_key] = [
            _compact_schema_fragment(
                option,
                include_properties=include_properties,
                depth=depth + 1,
            )
            for option in raw_union[:_MAX_COMPACT_LIST_ITEMS]
            if isinstance(option, dict)
        ]
        if len(raw_union) > _MAX_COMPACT_LIST_ITEMS:
            out[f"{union_key}_truncated"] = True

    additional_properties = schema.get("additionalProperties")
    if isinstance(additional_properties, bool):
        out["additionalProperties"] = additional_properties
    defs = schema.get("$defs")
    if isinstance(defs, dict):
        out["definition_count"] = len(defs)
    return {key: item for key, item in out.items() if item not in (None, {}, [])}


def _compact_mapping(value: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, item in value.items():
        if key in _CONTENT_OMIT_FIELDS:
            out[f"{key}_omitted"] = True
            continue
        if key in _SCHEMA_FIELD_NAMES:
            out[key] = _compact_schema(item) if isinstance(item, dict) else _compact_value(item)
            continue
        if key in _VERBATIM_KEEP_FIELDS:
            out[key] = copy.deepcopy(item)
            continue
        if key in _MAPPING_KEEP_FIELDS and isinstance(item, dict):
            out[key] = _compact_mapping(item)
            continue
        if (
            key in _SCALAR_KEEP_FIELDS
            or key.endswith(_REF_FIELD_SUFFIXES)
            or key.endswith(_URL_FIELD_SUFFIXES)
        ):
            out[key] = _compact_value(item)
            continue
        if key in _LIST_KEEP_FIELDS:
            out[key] = _compact_value(item)
            if isinstance(item, list):
                out[f"{key}_count"] = len(item)
                if len(item) > _MAX_COMPACT_LIST_ITEMS:
                    out[f"{key}_truncated"] = True
            continue
        if key in {"errors", "warnings"}:
            out[key] = _compact_value(item)
    return out


def _compact_value(value: Any) -> Any:
    if isinstance(value, dict):
        return _compact_mapping(value)
    if isinstance(value, list):
        return [_compact_value(item) for item in value[:_MAX_COMPACT_LIST_ITEMS]]
    return _compact_text(value)
