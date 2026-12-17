"""Bounded execution context, grants and handoffs for run-plan operations."""

from __future__ import annotations

import copy
from collections import defaultdict
from typing import Any

from stackos.operations.response_fields import _compact_mapping, _compact_value
from stackos.repositories.run_plan_views import bounded_step_payload
from stackos.workflows.run_plan_grants import parse_run_plan_mcp_tool_grants


def _project_step_contract(step: dict[str, Any], out: dict[str, Any]) -> None:
    """Keep executable instructions intact or point to the exact persisted step."""
    plan_id = step.get("run_plan_id")
    if plan_id is None:
        return
    recovery = (
        f"Call runPlan.getStep with run_plan_id={plan_id}, step_id={step['step_id']!r}, "
        "and response_mode=raw for the complete step contract."
    )
    for field in (
        "purpose",
        "instructions_json",
        "success_criteria_json",
        "depends_on_json",
        "input_refs_json",
        "context_refs_json",
        "policy_refs_json",
        "approval_refs_json",
        "resource_refs_json",
        "action_refs_json",
        "output_refs_json",
        "allowed_tools",
    ):
        value = step.get(field)
        if value is None or value == out.get(field):
            continue
        # A few complete instruction lists fit within 8 KiB but contain
        # individual instructions longer than the generic 800-character preview.
        bounded, truncated = bounded_step_payload(
            {field: value},
            recovery=recovery,
            max_bytes=8192 if field == "instructions_json" else 4096,
        )
        if truncated:
            out[f"{field}_truncated"] = True
            out["step_contract_recovery"] = recovery
        elif bounded:
            out[field] = bounded[field]
            out.pop(f"{field}_truncated", None)
    expected = step.get("expected_outputs_json")
    if isinstance(expected, dict):
        # An output can embed a full JSON Schema. The bundled contracts reach
        # nearly 9 KiB and should remain usable on the initial claim.
        bounded, truncated = bounded_step_payload(expected, recovery=recovery, max_bytes=12 * 1024)
        out["expected_outputs_json"] = bounded or {}
        if truncated:
            out["expected_outputs_json_truncated"] = True
    if step.get("input_context_truncated"):
        # Even raw getStep contains the repository's bounded input/context view.
        out["input_context_recovery"] = (
            f"Call runPlan.get with run_plan_id={plan_id} and response_mode=raw "
            "for the declared input values and selected context."
        )
    dependencies = step.get("depends_on_json")
    handoffs = step.get("direct_dependency_handoffs")
    if (
        isinstance(dependencies, list)
        and isinstance(handoffs, list)
        and len(dependencies) > len(handoffs)
    ):
        out["direct_dependency_handoffs_truncated"] = True
        # The repository emits a prefix in declared dependency order.
        first_missing = dependencies[len(handoffs)]
        out["direct_dependency_handoffs_recovery"] = (
            f"Call runPlan.getStep with run_plan_id={plan_id}, step_id={first_missing!r}, "
            "and response_mode=raw. Repeat for each remaining missing depends_on_json ID."
        )


def _compact_run_plan_step(step: dict[str, Any]) -> dict[str, Any]:
    keys: tuple[str, ...] = (
        "id",
        "step_id",
        "title",
        "status",
        "position",
        "claimed_by",
        "run_id",
        "claimed_at",
        "started_at",
        "completed_at",
        "depends_on",
        "depends_on_json",
        "context_refs",
        "context_refs_json",
        "resource_refs",
        "resource_refs_json",
        "action_refs",
        "action_refs_json",
        "output_refs",
        "output_refs_json",
        "allowed_tools",
    )
    if step.get("status") == "running":
        keys += (
            "purpose",
            "input_refs_json",
            "policy_refs_json",
            "approval_refs_json",
            "instructions_json",
            "success_criteria_json",
        )
    out = {key: _compact_value(step[key]) for key in keys if step.get(key) is not None}
    if step.get("status") == "running":
        # These views are already scoped and bounded by RunPlanRepository._step_out.
        # Generic mapping removes the dependency results and their recovery hints.
        for key in (
            "input_values_json",
            "step_context_json",
            "input_context_truncated",
            "direct_dependency_handoffs",
            "action_execution_guidance",
        ):
            if step.get(key) is not None:
                out[key] = copy.deepcopy(step[key])
        _project_step_contract(step, out)
    out.update(_compact_approval_context(step))
    return out


def _compact_approval_context(data: dict[str, Any]) -> dict[str, Any]:
    approvals = data.get("approval_requests")
    if not isinstance(approvals, list):
        return {}
    if data.get("step_id") is not None:
        recovery = (
            f"Call runPlan.getStep with run_plan_id={data['run_plan_id']}, "
            f"step_id={data['step_id']!r}, and response_mode=raw for complete approval records."
        )
    else:
        recovery = (
            f"Call runPlan.get with run_plan_id={data.get('id')}, "
            "and response_mode=raw for complete approval records."
        )
    bounded, truncated = bounded_step_payload({"approval_requests": approvals}, recovery=recovery)
    if not truncated:
        return bounded or {}
    return {
        "approval_request_count": len(approvals),
        "approval_requests_truncated": True,
        "approval_requests_recovery": recovery,
    }


def _compact_run_plan_steps(steps: list[Any]) -> list[dict[str, Any]]:
    return [_compact_run_plan_step(step) for step in steps if isinstance(step, dict)]


def _compact_run_plan(data: dict[str, Any], *, validation: bool = False) -> dict[str, Any]:
    out = _compact_mapping(data)
    if data.get("step_id") is not None and data.get("run_plan_id") is not None:
        _project_step_contract(data, out)
    if "cancellation" in data:
        out["cancellation"] = data["cancellation"]
    if data.get("id") is not None and data.get("key") is not None:
        out["run_plan_id"] = data.get("id")
        out["run_plan_key"] = data.get("key")
    plan = data.get("plan")
    if isinstance(plan, dict):
        out["plan"] = _compact_mapping(plan)
        out["plan"].update(_compact_approval_context(plan))
        out["run_plan_id"] = plan.get("id")
        out["run_plan_key"] = plan.get("key")
        steps = plan.get("steps")
        if isinstance(steps, list):
            running = [
                step for step in steps if isinstance(step, dict) and step.get("status") == "running"
            ]
            out["step_count"] = len(steps)
            out["plan"]["step_count"] = len(steps)
            out["plan"]["steps"] = _compact_run_plan_steps(steps)
            if validation:
                by_step: dict[str, set[str]] = defaultdict(set)
                for grant in parse_run_plan_mcp_tool_grants(plan.get("grant_snapshot_json")):
                    by_step[grant.step_id].add(grant.tool_name)
                for step in out["plan"]["steps"]:
                    step["allowed_tools"] = sorted(by_step[step["id"]])
            if running:
                out["running_step_ids"] = [step.get("step_id") for step in running]
    run = data.get("run")
    if isinstance(run, dict):
        out["run"] = _compact_mapping(run)
    steps = data.get("steps")
    if isinstance(steps, list):
        out["step_count"] = len(steps)
        out["steps"] = _compact_run_plan_steps(steps)
    out.update(_compact_approval_context(data))
    return out
