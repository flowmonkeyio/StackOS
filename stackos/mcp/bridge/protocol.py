"""JSON-RPC and MCP protocol helpers for the agent bridge."""

from __future__ import annotations

import base64
import json
import math
import re
from typing import Any

from stackos import __version__

from .catalog import _bridge_canonical_call
from .constants import _TOOLBOX_CALL_TOOL, _TOOLBOX_DESCRIBE_TOOL

_PROTOCOL_VERSION_META_KEY = "io.modelcontextprotocol/protocolVersion"
_CLIENT_INFO_META_KEY = "io.modelcontextprotocol/clientInfo"
_CLIENT_CAPABILITIES_META_KEY = "io.modelcontextprotocol/clientCapabilities"
_SERVER_INFO_META_KEY = "io.modelcontextprotocol/serverInfo"
_NAME_BEARING_METHODS = {
    "prompts/get": "name",
    "resources/read": "uri",
    "tools/call": "name",
}
_HEADER_SAFE = re.compile(r"^[\x20-\x7E]*$")
_BASE64_SENTINEL = re.compile(r"^=\?base64\?.*\?=$")
_PROTOCOL_FAILURE_REASONS = frozenset(
    {"empty_response", "invalid_json", "invalid_envelope", "mismatched_id"}
)
# Product wire budget, not an assertion about any particular client's frame limit.
BRIDGE_MAX_RESPONSE_BYTES = 512 * 1024


def bounded_stdio_response(
    text: str,
    *,
    request_payload: object,
    runtime: str | None = None,
    tool_catalog: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Guard the final escaped/duplicated wire envelope; never replay execution."""
    size = len(text.encode("utf-8")) + (not text.endswith("\n"))
    if size <= BRIDGE_MAX_RESPONSE_BYTES:
        return text
    payload = _bridge_canonical_call(
        request_payload if isinstance(request_payload, dict) else {}, runtime
    )
    args = _bridge_tool_call_arguments(payload)
    method = payload.get("method")
    tool_name = _bridge_tool_call_name(payload) if method == "tools/call" else None
    if tool_name == _TOOLBOX_CALL_TOOL:
        nested_name = args.get("tool_name")
        tool_name = nested_name if isinstance(nested_name, str) else None
        nested_args = args.get("arguments")
        args = nested_args if isinstance(nested_args, dict) else {}
    spec = tool_catalog.get(tool_name, {}) if tool_catalog and tool_name else {}
    annotations = spec.get("annotations", {})
    read_only = isinstance(annotations, dict) and annotations.get("readOnlyHint") is True
    safe_read = (
        read_only
        or tool_name == _TOOLBOX_DESCRIBE_TOOL
        or method
        in {
            "ping",
            "initialize",
            "tools/list",
            "resources/read",
            "resources/list",
            "prompts/list",
            "prompts/get",
        }
    )
    repair = {
        "reason": "response_too_large",
        "actual_bytes": size,
        "max_bytes": BRIDGE_MAX_RESPONSE_BYTES,
        "response_delivered": False,
        "execution_may_have_occurred": not safe_read,
        "auto_retry": False,
        "hint": (
            "The response was withheld, not the operation. Inspect existing durable receipts "
            "before retrying any mutation; no request was replayed."
        ),
    }
    if isinstance(tool_name, str) and len(tool_name) <= 160:
        repair["tool_name"] = tool_name
    if tool_name == "tracker.get":
        repair["hint"] = (
            "Use response_mode=compact, projection=full, include_graph=false and page_size=20 "
            "(1..50) with task_index_only=true or an exact task_key. Follow page.next_cursor. "
            "For one detail_field omit paging and use task_key plus task_index_only=true or "
            "one ticket_keys entry. Set detail_max_bytes (4..16384) and continue with "
            "next_offset_bytes as detail_offset_bytes and sha256 as detail_sha256 until complete."
        )
    elif tool_name == "runPlan.get":
        repair["hint"] = (
            "For one step use runPlan.getStep with the same run_plan_id and the exact step_id. "
            "Check truncation before relying on the result. A step covers only part of the plan."
        )
    elif tool_name == "projectSetup.get":
        repair["hint"] = (
            "Use projectSetup.get with workflow_key in compact mode for the source index. "
            "Use detail_field=available_sources, successful or latest_result and add source_ref "
            "for one full source. Follow next_arguments until complete and verify total_bytes "
            "and sha256 before parsing the joined content_part."
        )
    elif tool_name in {"agentPreset.resolveForWorkflow", "skillPreset.resolveForWorkflow"}:
        together = (
            "For all contracts use include_contracts=true. "
            if tool_name == "agentPreset.resolveForWorkflow" and not args.get("include_contracts")
            else ""
        )
        repair["hint"] = (
            f"Keep the same workflow and project. {together}"
            "For individual roles use compact resolution without include_contracts, then follow "
            "preset_recovery for incomplete roles using agentPreset.describe or "
            "skillPreset.describe with the selected key and response_mode=raw."
        )
    elif tool_name == "actionCall.items":
        repair["hint"] = (
            "Keep action_call_id and after_id. Reduce limit and use response_mode=compact. "
            "Follow next_cursor as after_id. Do not resubmit the action."
        )
    elif tool_name in {"catalog.list", "catalog.describe"}:
        repair["hint"] = (
            "Use catalog.list or catalog.describe in compact mode. For action inventory "
            "use action.list with plugin_slug and include_unavailable_integrations=true."
        )
    elif tool_name == "action.list":
        repair["hint"] = (
            "Narrow action.list by provider_key or plugin_slug. Add query, capability_key "
            "or executable as needed. Reserve include_unavailable_integrations=true for "
            "a scoped setup search. For a known action_ref use action.describe directly."
        )
    correlation = {
        key: args[key]
        for key in ("intent_id", "idempotency_key", "run_id", "run_plan_id", "step_id")
        if key in args
        and (type(args[key]) is int or (isinstance(args[key], str) and len(args[key]) <= 160))
    }
    if correlation:
        repair["correlation"] = correlation
    request_id = payload.get("id")
    if isinstance(request_id, str) and len(request_id.encode()) > 1024:
        # An oversized caller ID itself cannot fit a bounded response.
        return bridge_error(None, -32600, "Request id is too large for a bounded response.")
    return _bridge_tool_result(request_id, repair, is_error=True)


class BridgeProtocolError(ValueError):
    """A malformed daemon response, without exposing its body or identifiers."""

    def __init__(self, reason: str) -> None:
        self.reason = reason if reason in _PROTOCOL_FAILURE_REASONS else "invalid_envelope"
        super().__init__("Daemon returned an invalid JSON-RPC response.")


def _bridge_encode_header_value(value: str) -> str:
    """Encode an MCP routing value that cannot round-trip as plain ASCII."""
    if (
        _HEADER_SAFE.fullmatch(value)
        and value == value.strip()
        and not _BASE64_SENTINEL.fullmatch(value)
    ):
        return value
    encoded = base64.b64encode(value.encode("utf-8")).decode("ascii")
    return f"=?base64?{encoded}?="


def _bridge_mcp_request_headers(payload: object) -> dict[str, str]:
    """Derive protocol 2026-07-28 HTTP routing headers from one request."""
    if not isinstance(payload, dict):
        return {}
    method = payload.get("method")
    params = payload.get("params")
    if not isinstance(method, str) or not isinstance(params, dict):
        return {}
    meta = params.get("_meta")
    if not isinstance(meta, dict):
        return {}
    protocol_version = meta.get(_PROTOCOL_VERSION_META_KEY)
    if not isinstance(protocol_version, str) or not protocol_version:
        return {}
    headers = {
        "MCP-Protocol-Version": protocol_version,
        "Mcp-Method": method,
    }
    name_field = _NAME_BEARING_METHODS.get(method)
    name = params.get(name_field) if name_field is not None else None
    if isinstance(name, str):
        headers["Mcp-Name"] = _bridge_encode_header_value(name)
    return headers


def _bridge_mcp_request_meta(payload: object) -> dict[str, Any] | None:
    """Extract reusable modern client metadata from one self-contained request."""
    if not isinstance(payload, dict):
        return None
    params = payload.get("params")
    if not isinstance(params, dict):
        return None
    meta = params.get("_meta")
    if not isinstance(meta, dict):
        return None
    protocol_version = meta.get(_PROTOCOL_VERSION_META_KEY)
    if not isinstance(protocol_version, str) or not protocol_version:
        return None
    reusable = {_PROTOCOL_VERSION_META_KEY: protocol_version}
    for key in (_CLIENT_INFO_META_KEY, _CLIENT_CAPABILITIES_META_KEY):
        if key in meta:
            reusable[key] = meta[key]
    return reusable


def _bridge_response_text(text: str) -> str:
    """Extract a JSON-RPC body from either JSON or single-event SSE text."""
    stripped = text.strip()
    if not stripped.startswith(("event:", "data:", "id:", "retry:", ":")):
        return stripped
    data: list[str] = []
    event_finished = False
    for line in stripped.splitlines():
        if not line and data:
            event_finished = True
        if line.startswith("data:"):
            if event_finished:
                # This adapter accepts one response, not an arbitrary event stream.
                raise BridgeProtocolError("invalid_envelope")
            data.append(line.removeprefix("data:").removeprefix(" "))
    return "\n".join(data).strip() if data else stripped


def _bridge_reject_json_constant(_value: str) -> None:
    raise BridgeProtocolError("invalid_json")


def _bridge_validate_response_text(text: str, *, request_payload: object) -> str:
    """Validate the response envelope before forwarding any daemon text to stdio."""
    is_notification = (
        isinstance(request_payload, dict)
        and request_payload.get("jsonrpc") == "2.0"
        and isinstance(request_payload.get("method"), str)
        and "id" not in request_payload
    )
    if not text:
        if is_notification:
            return text
        raise BridgeProtocolError("empty_response")
    if is_notification:
        raise BridgeProtocolError("invalid_envelope")
    try:
        envelope = json.loads(text, parse_constant=_bridge_reject_json_constant)
    except (ValueError, RecursionError):
        raise BridgeProtocolError("invalid_json") from None
    if (
        not isinstance(envelope, dict)
        or envelope.get("jsonrpc") != "2.0"
        or "id" not in envelope
        or ("result" in envelope) == ("error" in envelope)
        or "method" in envelope
    ):
        raise BridgeProtocolError("invalid_envelope")
    response_id = envelope["id"]
    if response_id is not None and (
        isinstance(response_id, bool)
        or not isinstance(response_id, (str, int, float))
        or (isinstance(response_id, float) and not math.isfinite(response_id))
    ):
        raise BridgeProtocolError("invalid_envelope")
    if isinstance(request_payload, dict) and "id" in request_payload:
        request_id = request_payload["id"]
        if isinstance(request_id, bool) or response_id != request_id:
            raise BridgeProtocolError("mismatched_id")
    if "error" in envelope:
        error = envelope["error"]
        if (
            not isinstance(error, dict)
            or not isinstance(error.get("code"), int)
            or isinstance(error.get("code"), bool)
            or not isinstance(error.get("message"), str)
        ):
            raise BridgeProtocolError("invalid_envelope")
    if "\n" in text or "\r" in text:
        # stdio uses one JSON-RPC message per line, including for multiline SSE data.
        try:
            return json.dumps(envelope, allow_nan=False)
        except (ValueError, RecursionError):
            raise BridgeProtocolError("invalid_json") from None
    return text


def _bridge_negotiated_protocol_version(response_text: str) -> str | None:
    """Read the protocol revision selected by a legacy initialize response."""
    try:
        envelope = json.loads(response_text)
    except json.JSONDecodeError:
        return None
    if not isinstance(envelope, dict):
        return None
    result = envelope.get("result")
    if not isinstance(result, dict):
        return None
    value = result.get("protocolVersion")
    return value if isinstance(value, str) and value else None


def bridge_error(request_id: object, code: int, message: str) -> str:
    return json.dumps(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "error": {"code": code, "message": message},
        }
    )


def _bridge_tool_call_name(payload: dict[str, Any]) -> str | None:
    params = payload.get("params")
    if not isinstance(params, dict):
        return None
    name = params.get("name")
    return name if isinstance(name, str) else None


def _bridge_tool_call_arguments(payload: dict[str, Any]) -> dict[str, Any]:
    params = payload.get("params")
    if not isinstance(params, dict):
        return {}
    arguments = params.get("arguments")
    return arguments if isinstance(arguments, dict) else {}


def _bridge_as_int(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _bridge_tool_result(request_id: object, structured: dict[str, Any], *, is_error: bool) -> str:
    text = json.dumps(structured, default=str, sort_keys=True)
    return json.dumps(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "result": {
                "content": [{"type": "text", "text": text}],
                "structuredContent": structured,
                "isError": is_error,
                "resultType": "complete",
                "_meta": {
                    _SERVER_INFO_META_KEY: {
                        "name": "stackos-agent-bridge",
                        "version": __version__,
                    }
                },
            },
        },
        default=str,
    )


def _bridge_call_error(
    request_id: object,
    code: int,
    message: str,
    data: dict[str, Any] | None = None,
) -> str:
    return _bridge_tool_result(
        request_id,
        {"code": code, "message": message, "data": data or {}},
        is_error=True,
    )


def _bridge_make_tool_call_payload(
    request_id: object,
    tool_name: str,
    arguments: dict[str, Any],
) -> str:
    return json.dumps(
        {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": arguments},
        },
        default=str,
    )


def _bridge_structured_content(response_text: str) -> dict[str, Any] | None:
    try:
        envelope = json.loads(response_text)
    except json.JSONDecodeError:
        return None
    if not isinstance(envelope, dict):
        return None
    result = envelope.get("result")
    if not isinstance(result, dict):
        return None
    structured = result.get("structuredContent")
    return structured if isinstance(structured, dict) else result


def _bridge_extract_project_id(response_text: str) -> int | None:
    structured = _bridge_structured_content(response_text)
    if structured is None:
        return None
    value = _bridge_as_int(structured.get("project_id"))
    if value is not None:
        return value
    data = structured.get("data")
    if isinstance(data, dict):
        value = _bridge_as_int(data.get("project_id"))
        if value is not None:
            return value
    binding = structured.get("binding")
    if isinstance(binding, dict):
        return _bridge_as_int(binding.get("project_id"))
    return None


def _bridge_replace_tool_call_arguments(
    payload: dict[str, Any],
    *,
    arguments: dict[str, Any],
) -> str:
    cloned = json.loads(json.dumps(payload, default=str))
    params = cloned.setdefault("params", {})
    if isinstance(params, dict):
        params["arguments"] = arguments
    return json.dumps(cloned, default=str)
