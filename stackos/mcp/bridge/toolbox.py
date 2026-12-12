"""Bridge-local toolbox grants, descriptions, and run context cache."""

from __future__ import annotations

import json
from typing import Any

from stackos.mcp.permissions import RUN_PLAN_CONTROLLER_SKILL

from .catalog import _bridge_agent_tool_schema, _bridge_public_name
from .constants import (
    _AGENT_ADMIN_GATED_TOOL_NAMES,
    _AGENT_BASE_TOOLBOX_NAMES,
    _AGENT_RUN_PLAN_GATED_TOOL_NAMES,
    _AGENT_SETUP_TOOLBOX_NAMES,
    _AGENT_STEP_GATED_TOOL_NAMES,
    _AGENT_VISIBLE_TOOL_ORDER,
    _TOOLBOX_CALL_TOOL,
    _TOOLBOX_DESCRIBE_TOOL,
)
from .protocol import _bridge_as_int, _bridge_tool_result


def _bridge_step_context(structured: object) -> dict[str, Any] | None:
    if not isinstance(structured, dict):
        return None
    if (
        "run_token" in structured
        or "run_id" in structured
        or "allowed_tools" in structured
        or "plan" in structured
    ):
        return structured
    data = structured.get("data")
    if isinstance(data, dict) and (
        "run_token" in data or "run_id" in data or "allowed_tools" in data or "plan" in data
    ):
        return data
    return None


def _bridge_structured_content(response_text: str) -> dict[str, Any] | None:
    try:
        envelope = json.loads(response_text)
    except json.JSONDecodeError:
        return None
    if not isinstance(envelope, dict):
        return None
    result = envelope.get("result")
    if not isinstance(result, dict) or result.get("isError") is True:
        return None
    structured = result.get("structuredContent")
    return structured if isinstance(structured, dict) else None


def _bridge_cache_controller_run_context(
    response_text: str,
    *,
    allowed_by_run: dict[int, set[str]],
    tokens_by_run: dict[int, str],
    plans_by_run: dict[int, int] | None = None,
) -> None:
    structured = _bridge_structured_content(response_text)
    if structured is None:
        return
    data = structured.get("data") if isinstance(structured.get("data"), dict) else structured
    if not isinstance(data, dict):
        return
    run_id = _bridge_as_int(data.get("id")) or _bridge_as_int(structured.get("run_id"))
    if run_id is None:
        return
    metadata = data.get("metadata_json")
    if not isinstance(metadata, dict):
        return
    if metadata.get("skill_name") != RUN_PLAN_CONTROLLER_SKILL:
        return
    if data.get("status") != "running":
        return
    token = data.get("client_session_id")
    if not isinstance(token, str) or not token:
        return
    tokens_by_run[run_id] = token
    allowed_by_run.setdefault(run_id, set()).update(_AGENT_STEP_GATED_TOOL_NAMES)
    plan_id = _bridge_as_int(metadata.get("run_plan_id"))
    if plan_id is not None and plans_by_run is not None:
        plans_by_run[run_id] = plan_id


def _bridge_cache_step_context(
    response_text: str,
    *,
    allowed_by_run: dict[int, set[str]],
    tokens_by_run: dict[int, str],
    plans_by_run: dict[int, int] | None = None,
) -> None:
    structured = _bridge_structured_content(response_text)
    if structured is None:
        return
    context = _bridge_step_context(structured)
    if context is None:
        return
    run_id = _bridge_as_int(context.get("run_id"))
    if run_id is None:
        run_id = _bridge_as_int(structured.get("run_id"))
    data = context.get("data")
    if isinstance(data, dict) and run_id is None:
        run_id = _bridge_as_int(data.get("run_id"))
    if run_id is None:
        return
    run_token = context.get("run_token")
    if not isinstance(run_token, str) and isinstance(data, dict):
        run_token = data.get("run_token")
    if isinstance(run_token, str) and run_token:
        tokens_by_run[run_id] = run_token
    has_run_token = run_id in tokens_by_run
    plan = context.get("plan")
    if not isinstance(plan, dict) and isinstance(data, dict):
        plan = data.get("plan")
    if isinstance(plan, dict):
        plan_id = _bridge_as_int(plan.get("id"))
        if plan_id is not None and plans_by_run is not None:
            plans_by_run[run_id] = plan_id
    step_package = data if isinstance(data, dict) else context
    if isinstance(step_package, dict) and isinstance(step_package.get("step_id"), str):
        if not has_run_token:
            return
        allowed_tools = step_package.get("allowed_tools")
        if isinstance(allowed_tools, list):
            allowed_by_run[run_id] = set(_AGENT_STEP_GATED_TOOL_NAMES) | {
                name for name in allowed_tools if isinstance(name, str) and name
            }
            return
    plan_package = data if isinstance(data, dict) and "steps" in data else context
    if isinstance(plan_package, dict) and isinstance(plan_package.get("steps"), list):
        if not has_run_token:
            return
        running_step_tools: set[str] = set()
        for step in plan_package["steps"]:
            if not isinstance(step, dict) or step.get("status") != "running":
                continue
            allowed_tools = step.get("allowed_tools")
            if isinstance(allowed_tools, list):
                running_step_tools.update(
                    name for name in allowed_tools if isinstance(name, str) and name
                )
        allowed_by_run[run_id] = set(_AGENT_STEP_GATED_TOOL_NAMES) | running_step_tools
        return
    if isinstance(plan, dict) and isinstance(run_token, str) and run_token:
        allowed_by_run.setdefault(run_id, set()).update(_AGENT_STEP_GATED_TOOL_NAMES)


def _bridge_allowed_tool_names(
    run_id: int | None,
    allowed_by_run: dict[int, set[str]],
    *,
    catalog: dict[str, dict[str, Any]] | None = None,
) -> set[str]:
    allowed = set(_AGENT_BASE_TOOLBOX_NAMES)
    allowed.update(_bridge_direct_operation_tool_names(catalog))
    if run_id is not None:
        # A direct-use operation can also require an explicit grant inside a run.
        # Both discovery and dispatch must apply the same scoped decision.
        allowed.difference_update(_AGENT_RUN_PLAN_GATED_TOOL_NAMES)
        allowed.update(allowed_by_run.get(run_id, set()))
    return allowed


def _bridge_operation_backed_names(
    *,
    catalog: dict[str, dict[str, Any]],
    names: set[str],
) -> list[str]:
    backed: list[str] = []
    for name in names:
        meta = catalog.get(name, {}).get("_meta")
        if isinstance(meta, dict) and isinstance(meta.get("operation_name"), str):
            backed.append(name)
    return sorted(backed)


def _tool_operation_context(tool: dict[str, Any]) -> dict[str, Any] | None:
    meta = tool.get("_meta")
    if not isinstance(meta, dict) or not isinstance(meta.get("operation_name"), str):
        return None
    out: dict[str, Any] = {
        "name": meta["operation_name"],
        "describe_tool": "operation.describe",
        "describe_arguments": {"name": meta["operation_name"]},
    }
    for source_key, output_key in (
        ("operation_category", "category"),
        ("grant_policy", "grant_policy"),
        ("secret_policy", "secret_policy"),
    ):
        value = meta.get(source_key)
        if isinstance(value, str) and value:
            out[output_key] = value
    purpose = meta.get("purpose")
    if isinstance(purpose, str) and purpose:
        out["summary"] = purpose.split(". ", 1)[0].strip()
    response_policy = meta.get("response_policy")
    if isinstance(response_policy, dict):
        out["response_policy"] = response_policy
    return out


def _grant_policy_is_local_admin(grant_policy: str | None) -> bool:
    if grant_policy is None:
        return False
    normalized = grant_policy.strip().lower()
    return normalized == "admin-only" or normalized.startswith("local-admin")


def _grant_policy_is_agent_direct(grant_policy: str | None) -> bool:
    if grant_policy is None:
        return False
    normalized = grant_policy.strip().lower()
    return normalized.startswith("direct-") and not _grant_policy_is_local_admin(normalized)


def _bridge_direct_operation_tool_names(catalog: dict[str, dict[str, Any]] | None) -> set[str]:
    if not catalog:
        return set()
    names: set[str] = set()
    for name, tool in catalog.items():
        operation = _tool_operation_context(tool)
        if operation is None:
            continue
        grant_policy = operation.get("grant_policy")
        if isinstance(grant_policy, str) and _grant_policy_is_agent_direct(grant_policy):
            names.add(name)
    return names


def _denied_status(
    *,
    name: str,
    run_id: int | None,
    active_step_tools: set[str],
    grant_policy: str | None,
    awaiting_claim: bool,
) -> dict[str, Any]:
    if name in _AGENT_ADMIN_GATED_TOOL_NAMES or _grant_policy_is_local_admin(grant_policy):
        return {
            "reason_code": "local_admin_required",
            "category": "admin",
            "grant_policy": grant_policy,
            "repair": {
                "hint": (
                    "Use an explicit operator/admin setup flow; this is not available "
                    "to the normal agent toolbox."
                ),
            },
        }
    if run_id is not None and awaiting_claim and name in _AGENT_RUN_PLAN_GATED_TOOL_NAMES:
        return {
            "reason_code": "run_plan_step_grant_required",
            "category": "run_plan_step",
            "requires_active_step": True,
            "repair": {
                "hint": (
                    "This run is started with no running step. Use runPlan.claimStep "
                    "for the intended ready step and check its allowed_tools before retrying."
                ),
            },
        }
    if run_id is not None and not awaiting_claim and name not in active_step_tools:
        return {
            "reason_code": "not_granted_to_active_step",
            "category": "not_granted",
            "requires_active_step": True,
            "active_step_tool_names": sorted(active_step_tools),
            "repair": {
                "hint": (
                    "Use a tool granted to the running step, or move to a step "
                    "that grants this tool."
                ),
            },
        }
    if name in _AGENT_RUN_PLAN_GATED_TOOL_NAMES:
        return {
            "reason_code": "run_plan_step_grant_required",
            "category": "run_plan_step",
            "requires_run_id": True,
            "requires_active_step": True,
            "repair": {
                "steps": [
                    "Use the existing plan whose step grants this tool.",
                    "Use runPlan.start only for a draft, then runPlan.claimStep for a ready step.",
                    "Pass the existing outer run_id to refresh grants before retrying.",
                ],
            },
        }
    if name in _AGENT_STEP_GATED_TOOL_NAMES:
        return {
            "reason_code": "run_plan_controller_requires_run",
            "category": "run_plan_controller",
            "requires_run_id": True,
            "repair": {
                "hint": (
                    "Pass run_id from runPlan.start or runPlan.get so the bridge can "
                    "refresh controller grants."
                ),
            },
        }
    return {
        "reason_code": "tool_not_available_in_current_bridge_scope",
        "category": "not_available",
        "repair": {
            "hint": (
                "Use operation.list to find supported setup/workflow tools, or ask "
                "the operator for an admin flow."
            ),
        },
    }


def _unknown_tool_repair(*, runtime: str | None = None) -> dict[str, Any]:
    return {
        "hint": (
            "Find the dotted operation name in the relevant group. Describe only "
            "the selected names if their input or scope is unclear."
        ),
        "next_actions": [
            {
                "tool": _bridge_public_name(_TOOLBOX_CALL_TOOL, runtime),
                "arguments": {
                    "tool_name": "operation.list",
                    "arguments": {"surface": "mcp", "mode": "grouped", "response_mode": "compact"},
                },
            }
        ],
    }


def _bridge_tool_statuses(
    *,
    catalog: dict[str, dict[str, Any]],
    requested: list[str],
    allowed: set[str],
    run_id: int | None,
    active_step_tools: set[str],
    awaiting_claim: bool,
    scope_hints: dict[str, dict[str, Any]] | None = None,
    runtime: str | None = None,
) -> list[dict[str, Any]]:
    statuses: list[dict[str, Any]] = []
    for name in requested:
        tool = catalog.get(name)
        if tool is None:
            statuses.append(
                {
                    "name": name,
                    "exists": False,
                    "allowed": False,
                    "reason_code": "unknown_tool",
                    "repair": _unknown_tool_repair(runtime=runtime),
                }
            )
            continue
        allowed_now = name in allowed
        requires_grant = run_id is not None and name in _AGENT_RUN_PLAN_GATED_TOOL_NAMES
        direct_visible = name in _AGENT_VISIBLE_TOOL_ORDER and not requires_grant
        row: dict[str, Any] = {
            "name": name,
            "exists": True,
            "allowed": allowed_now,
            "call_via": ("direct_or_" if direct_visible else "")
            + _bridge_public_name(_TOOLBOX_CALL_TOOL, runtime),
        }
        operation = _tool_operation_context(tool)
        if operation is not None:
            row["operation"] = operation
        grant_policy = (
            operation.get("grant_policy")
            if isinstance(operation, dict) and isinstance(operation.get("grant_policy"), str)
            else None
        )
        if allowed_now:
            if scope_hints and name in scope_hints:
                row["scope_requirement"] = scope_hints[name]
            if name in _AGENT_STEP_GATED_TOOL_NAMES:
                row["reason_code"] = "run_plan_controller"
                row["category"] = "run_plan_controller"
            elif name in active_step_tools:
                row["reason_code"] = "active_step_granted"
                row["category"] = "run_plan_step"
                if requires_grant:
                    row["requires_run_id"] = True
            else:
                row["reason_code"] = "available"
                row["category"] = "setup"
            statuses.append(row)
            continue
        row.update(
            _denied_status(
                name=name,
                run_id=run_id,
                active_step_tools=active_step_tools,
                awaiting_claim=awaiting_claim,
                grant_policy=grant_policy,
            )
        )
        statuses.append(row)
    return statuses


def _compact_exact_description(tools: list[dict[str, Any]], statuses: list[dict[str, Any]]) -> None:
    """Trim duplicate presentation from per-request clones, never the cached catalog."""
    for tool in tools:
        meta = tool.get("_meta")
        if isinstance(meta, dict) and "operation_name" in meta:
            # Status already carries the operation and its access and response policies.
            for key in (
                "operation_name",
                "operation_category",
                "grant_policy",
                "secret_policy",
                "purpose",
                "response_policy",
            ):
                meta.pop(key, None)
            if meta.get("streaming") is False:
                meta.pop("streaming")
            if not meta:
                tool.pop("_meta")
        if tool.get("outputSchema") == {"additionalProperties": True, "type": "object"}:
            tool.pop("outputSchema")
        annotations = tool.get("annotations")
        if isinstance(annotations, dict) and annotations.get("title") == tool.get("name"):
            annotations.pop("title", None)
        schema = tool.get("inputSchema")
        if not isinstance(schema, dict):
            continue
        for key, prop in schema.get("properties", {}).items():
            if isinstance(prop, dict) and prop.get("title") == key.replace("_", " ").title():
                prop.pop("title")
    for status in statuses:
        operation = status.get("operation")
        if not isinstance(operation, dict):
            continue
        operation.pop("describe_arguments", None)
        if status.get("allowed"):
            operation.pop("summary", None)
        policy = operation.get("response_policy")
        if isinstance(policy, dict):
            operation["response_policy"] = {
                k: v for k, v in policy.items() if k != "compact_notes" and v is not None
            }


def _bridge_toolbox_describe(
    request_id: object,
    *,
    catalog: dict[str, dict[str, Any]],
    arguments: dict[str, Any],
    run_id: int | None,
    allowed_by_run: dict[int, set[str]],
    awaiting_claim: bool = False,
    injected_fields: set[str] | frozenset[str] | None = None,
    global_session: bool = False,
    scope_hints: dict[str, dict[str, Any]] | None = None,
    runtime: str | None = None,
) -> str:
    allowed = _bridge_allowed_tool_names(run_id, allowed_by_run, catalog=catalog)
    requested_raw = arguments.get("tool_names")
    requested = list(
        dict.fromkeys(
            name
            for name in (requested_raw if isinstance(requested_raw, list) else [])
            if isinstance(name, str) and name.strip()
        )
    )
    broad_schema_request = arguments.get("include_schemas") is True and not requested

    described = [
        _bridge_agent_tool_schema(
            catalog[name], injected_fields=set(injected_fields or ()), global_session=global_session
        )
        for name in requested
        if name in catalog and name in allowed
    ]
    denied = [name for name in requested if name in catalog and name not in allowed]
    unknown = [name for name in requested if name not in catalog]
    active_step_tool_set = allowed_by_run.get(run_id, set()) if run_id is not None else set()
    controller_tools = sorted(active_step_tool_set & _AGENT_STEP_GATED_TOOL_NAMES)
    step_granted_tools = sorted(active_step_tool_set - _AGENT_STEP_GATED_TOOL_NAMES)
    active_step_tools = [] if awaiting_claim else sorted(active_step_tool_set)
    statuses = _bridge_tool_statuses(
        catalog=catalog,
        requested=requested,
        allowed=allowed,
        run_id=run_id,
        active_step_tools=active_step_tool_set,
        awaiting_claim=awaiting_claim,
        scope_hints=scope_hints,
        runtime=runtime,
    )
    detail: dict[str, Any] = {
        "described_tools": described,
        "denied_tool_names": denied,
        "unknown_tool_names": unknown,
        "tool_statuses": statuses,
    }
    if requested and arguments.get("include_schemas") is not True:
        _compact_exact_description(described, statuses)
        if run_id is not None:
            detail.update(
                active_step_tool_names=active_step_tools,
                run_plan_controller_tool_names=controller_tools,
                step_granted_tool_names=step_granted_tools,
            )
        return _bridge_tool_result(request_id, detail, is_error=False)

    direct_visible = [
        _bridge_public_name(name, runtime)
        for name in (
            *_AGENT_VISIBLE_TOOL_ORDER,
            _TOOLBOX_DESCRIBE_TOOL,
            _TOOLBOX_CALL_TOOL,
        )
        if name in catalog or name in {_TOOLBOX_DESCRIBE_TOOL, _TOOLBOX_CALL_TOOL}
    ]
    repair = _unknown_tool_repair(runtime=runtime)
    discovery = {
        "normal_flow": (
            repair["hint"]
            if not requested or unknown
            else "Reuse these input schemas. Check each status for scope or grant requirements."
        ),
        "next_calls": repair["next_actions"] if not requested or unknown else [],
    }
    usage = (
        "Global session. Supply arguments.project_id for each scoped call and project_id "
        "on run-scoped discovery."
        if global_session
        else "Bound workspaces inject project_id. Follow any scope_requirement before calling."
    )
    if broad_schema_request:
        payload = {
            "visible_tool_names": direct_visible,
            "active_step_tool_names": active_step_tools,
            "run_plan_controller_tool_names": controller_tools,
            "step_granted_tool_names": step_granted_tools,
            "available_tool_count": len(allowed.intersection(catalog)),
            "described_tools": [],
            "error": {
                "code": "broad_schema_dump_requires_tool_names",
                "message": (
                    "toolbox.describe include_schemas=true requires exact tool_names. "
                    "Use operation.list grouped compact discovery first, then describe only "
                    "the exact tools you intend to call."
                ),
                "next_actions": discovery["next_calls"],
            },
        }
        return _bridge_tool_result(request_id, payload, is_error=True)
    payload = {
        "visible_tool_names": direct_visible,
        "active_step_tool_names": active_step_tools,
        "run_plan_controller_tool_names": controller_tools,
        "step_granted_tool_names": step_granted_tools,
        "available_tool_count": len(allowed.intersection(catalog)),
        **detail,
        "discovery": discovery,
        "usage": usage,
    }
    if requested:  # Explicit diagnostics retain the full category breakdown.
        payload["tool_categories"] = {
            "direct_visible": direct_visible,
            "setup_toolbox_count": len(
                (_AGENT_SETUP_TOOLBOX_NAMES | _bridge_direct_operation_tool_names(catalog))
                & set(catalog)
            ),
            "active_step": active_step_tools,
            "operation_backed": _bridge_operation_backed_names(
                catalog=catalog,
                names={tool["name"] for tool in described if isinstance(tool.get("name"), str)},
            ),
        }
    return _bridge_tool_result(request_id, payload, is_error=False)
