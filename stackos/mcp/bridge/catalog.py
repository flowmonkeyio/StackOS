"""Tool catalog filtering and schema shaping for the agent bridge."""

from __future__ import annotations

import json
from typing import Any

from .constants import (
    _AGENT_COMPACT_DEFAULT_TOOL_NAMES,
    _AGENT_RESPONSE_MODE_FIELD,
    _AGENT_VISIBLE_TOOL_ORDER,
    _TOOLBOX_CALL_TOOL,
    _TOOLBOX_DESCRIBE_TOOL,
    _TOOLBOX_TOOL_NAMES,
)


def _bridge_public_name(name: str, runtime: str | None) -> str:
    """Only the outer MCP name is host-specific. Nested operation names stay canonical."""
    return name.replace(".", "_") if runtime == "antigravity" else name


_ANTIGRAVITY_PUBLIC_NAMES = {
    _bridge_public_name(name, "antigravity"): name
    for name in (*_AGENT_VISIBLE_TOOL_ORDER, *_TOOLBOX_TOOL_NAMES)
}


def _bridge_canonical_call(payload: dict[str, Any], runtime: str | None) -> dict[str, Any]:
    """Decode only advertised outer aliases, leaving hidden and nested names untouched."""
    if runtime != "antigravity" or payload.get("method") != "tools/call":
        return payload
    params = payload.get("params")
    if (
        isinstance(params, dict)
        and isinstance(name := params.get("name"), str)
        and (canonical := _ANTIGRAVITY_PUBLIC_NAMES.get(name))
    ):
        return {**payload, "params": {**params, "name": canonical}}
    return payload


def _bridge_toolbox_specs() -> list[dict[str, Any]]:
    """Return bridge-local virtual tools shown to agent MCP clients."""
    flexible_object = {"type": "object", "additionalProperties": True}
    return [
        {
            "name": _TOOLBOX_DESCRIBE_TOOL,
            "annotations": {"readOnlyHint": True, "idempotentHint": True},
            "description": (
                "Get input schemas and access requirements for exact operation names in "
                "tool_names. Group related names in one call. Reuse a current description. "
                "If names are unknown, call operation.list with surface=mcp and mode=grouped."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "tool_names": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Exact dotted names. Omit for discovery help.",
                    },
                    "run_id": {
                        "type": "integer",
                        "description": "Run id used to refresh run-plan grants.",
                    },
                    "project_id": {
                        "type": "integer",
                        "description": "Explicit project for global run-scoped discovery.",
                    },
                    "run_plan_id": {"type": "integer"},
                    "include_schemas": {
                        "type": "boolean",
                        "description": (
                            "Diagnostics only. Refresh the catalog after a daemon change. "
                            "tool_names must contain exact tool names. Broad schema dumps "
                            "are rejected. Exact descriptions already include schemas."
                        ),
                        "default": False,
                    },
                },
                "additionalProperties": False,
            },
            "outputSchema": flexible_object,
            "_meta": {"stackos_bridge_virtual": True},
        },
        {
            "name": _TOOLBOX_CALL_TOOL,
            "annotations": {"readOnlyHint": False, "idempotentHint": False},
            "description": (
                "Call one dotted StackOS operation with its arguments. Bound sessions inject "
                "project_id. Global sessions require arguments.project_id for scoped calls. "
                "For execution grants pass outer run_id so the bridge can refresh authority "
                "and inject the run token. Keep read target IDs inside arguments."
            ),
            "inputSchema": {
                "type": "object",
                "properties": {
                    "tool_name": {"type": "string", "description": "Exact daemon tool name."},
                    "arguments": {
                        "type": "object",
                        "additionalProperties": True,
                        "description": "Arguments for the daemon tool.",
                    },
                    "run_id": {
                        "type": "integer",
                        "description": "Run id for step-scoped run-plan grants.",
                    },
                },
                "required": ["tool_name", "arguments"],
                "additionalProperties": False,
            },
            "outputSchema": flexible_object,
            "_meta": {"stackos_bridge_virtual": True},
        },
    ]


def _bridge_tool_catalog(response_text: str) -> dict[str, dict[str, Any]]:
    try:
        envelope = json.loads(response_text)
    except json.JSONDecodeError:
        return {}
    if not isinstance(envelope, dict):
        return {}
    result = envelope.get("result")
    if not isinstance(result, dict):
        return {}
    tools = result.get("tools")
    if not isinstance(tools, list):
        return {}
    catalog: dict[str, dict[str, Any]] = {}
    for tool in tools:
        if isinstance(tool, dict) and isinstance(tool.get("name"), str):
            catalog[tool["name"]] = tool
    return catalog


def _bridge_filter_tool_list_response(
    response_text: str,
    *,
    scoped_project_id: int | None = None,
    injected_fields: set[str] | frozenset[str] | None = None,
    global_session: bool = False,
    runtime: str | None = None,
) -> str:
    """Filter daemon ``tools/list`` down to the agent-facing bridge surface."""
    try:
        envelope = json.loads(response_text)
    except json.JSONDecodeError:
        return response_text
    if not isinstance(envelope, dict):
        return response_text
    result = envelope.get("result")
    if not isinstance(result, dict):
        return response_text
    tools = result.get("tools")
    if not isinstance(tools, list):
        return response_text

    by_name = {
        tool["name"]: tool
        for tool in tools
        if isinstance(tool, dict) and isinstance(tool.get("name"), str)
    }
    filtered = [by_name[name] for name in _AGENT_VISIBLE_TOOL_ORDER if name in by_name]
    injected = set(injected_fields or ())
    if scoped_project_id is not None:
        injected.add("project_id")
    filtered = [
        _bridge_agent_tool_schema(tool, injected_fields=injected, global_session=global_session)
        for tool in filtered
    ]
    filtered.extend(_bridge_toolbox_specs())
    if runtime == "antigravity":
        # Antigravity's function-name validator rejects dots in public MCP names.
        for tool in filtered:
            tool["name"] = _bridge_public_name(tool["name"], runtime)
    result["tools"] = filtered
    return json.dumps(envelope, default=str)


def _schema_examples(schema: dict[str, Any]) -> list[dict[str, Any]]:
    examples = schema.get("examples")
    items = [schema.get("example"), *(examples if isinstance(examples, list) else [])]
    return [sample for sample in items if isinstance(sample, dict)]


def _bridge_agent_tool_schema(
    tool: dict[str, Any],
    *,
    injected_fields: set[str],
    global_session: bool = False,
) -> dict[str, Any]:
    clone = _bridge_relax_injected_schema(tool, injected_fields=injected_fields)
    name = clone.get("name")
    if name in {
        "workspace.startSession",
        "workspace.resolve",
        "workspace.bootstrap",
        "workspace.connect",
    }:
        # Host paths and git anchors in direct-daemon examples are never agent inputs.
        schema = clone.get("inputSchema", {})
        bound = "project_id" in injected_fields
        if name == "workspace.connect" and not bound:
            schema["example"] = {"project_id": 1, "workspace_alias": "acme"}
        elif name == "workspace.bootstrap" and not bound:
            schema["example"] = {"project_name": "Acme"}
        elif name == "workspace.startSession" and global_session:
            schema["example"] = {"global_session": True}
        elif name == "workspace.resolve" and global_session:
            schema["example"] = {"workspace_alias": "acme"}
        else:
            schema["example"] = {}
    if global_session:
        from .constants import _AGENT_GLOBAL_DISCOVERY_TOOL_NAMES

        schema = clone.get("inputSchema", {})
        if "project_id" in schema.get("properties", {}) and (
            name not in _AGENT_GLOBAL_DISCOVERY_TOOL_NAMES or name == "workspace.connect"
        ):
            schema["required"] = sorted(set(schema.get("required", [])) | {"project_id"})
            # Global samples require explicit scope even for a daemon-optional field.
            for sample in _schema_examples(schema):
                sample.setdefault("project_id", 1)
    if clone.get("name") == "operation.list":
        surface = clone.get("inputSchema", {}).get("properties", {}).get("surface")
        if isinstance(surface, dict):
            surface["default"] = "mcp"
            surface["description"] = "Bridge defaults to MCP. Set null for all surfaces."
    if clone.get("name") == "integration.list":
        schema = clone.get("inputSchema")
        properties = schema.get("properties") if isinstance(schema, dict) else None
        include_unavailable = (
            properties.get("include_unavailable") if isinstance(properties, dict) else None
        )
        if isinstance(include_unavailable, dict):
            include_unavailable["default"] = False
            include_unavailable["description"] = (
                "Agent bridge default: false, returning the current ready/repair view. "
                "Set true for deliberate provider setup/catalog inventory, including "
                "disconnected providers and hidden actions."
            )
    if clone.get("name") in _AGENT_COMPACT_DEFAULT_TOOL_NAMES:
        clone = _bridge_add_response_mode_schema(clone)
    return clone


def _bridge_relax_injected_schema(
    tool: dict[str, Any],
    *,
    injected_fields: set[str],
) -> dict[str, Any]:
    """Make bridge-injected fields optional in advertised schemas."""
    clone = json.loads(json.dumps(tool, default=str))
    schema = clone.get("inputSchema")
    if not isinstance(schema, dict):
        return clone
    properties = schema.get("properties")
    if not isinstance(properties, dict):
        return clone
    present = injected_fields & set(properties)
    if not present:
        return clone
    # An example project id can contradict the binding or invite a scope denial.
    for sample in _schema_examples(schema):
        for key in present:
            sample.pop(key, None)
    required = schema.get("required")
    if isinstance(required, list):
        schema["required"] = [item for item in required if item not in present]
    for field in present:
        prop = properties.get(field)
        if isinstance(prop, dict):
            description = prop.get("description")
            suffix = "Injected from the current workspace by the StackOS bridge."
            prop["description"] = f"{description} {suffix}".strip() if description else suffix
    return clone


def _bridge_add_response_mode_schema(tool: dict[str, Any]) -> dict[str, Any]:
    clone = json.loads(json.dumps(tool, default=str))
    schema = clone.get("inputSchema")
    if not isinstance(schema, dict):
        return clone
    properties = schema.setdefault("properties", {})
    if not isinstance(properties, dict):
        return clone
    properties.setdefault(
        _AGENT_RESPONSE_MODE_FIELD,
        {
            "type": "string",
            "enum": ["compact", "raw", "ack", "standard", "verbose"],
            "default": "compact",
            "description": (
                "Agent response shape. compact is default for internal agent calls; "
                "raw/standard/verbose return the full redacted daemon payload; ack "
                "returns a minimal success envelope for safe internal writes."
            ),
        },
    )
    return clone


def _bridge_tool_accepts_project_id(catalog: dict[str, dict[str, Any]], tool_name: str) -> bool:
    return _bridge_tool_accepts_field(catalog, tool_name, "project_id")


def _bridge_tool_accepts_field(
    catalog: dict[str, dict[str, Any]],
    tool_name: str,
    field: str,
) -> bool:
    schema = catalog.get(tool_name, {}).get("inputSchema")
    if not isinstance(schema, dict):
        return False
    properties = schema.get("properties")
    return isinstance(properties, dict) and field in properties
