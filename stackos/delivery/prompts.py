"""Prompt and assignment contract assembly for delivery, review, and workflow-step runs."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from stackos.delivery._seam import resolve_seam
from stackos.delivery.roles import (
    LAUNCH_AUTHORITY_BOUNDARY,
    ORDINARY_CANDIDATE_OUTPUT_CONTRACT,
    report_correction_instruction,
    work_prompt_copy,
)

if TYPE_CHECKING:
    from stackos.repositories.run_plan_views import RunPlanStepOut


def build_agent_instructions(agent: Mapping[str, Any]) -> str:
    """Append the immutable launch-authority boundary to the resolved role instructions."""
    return f"{agent['instructions']}\n\n{LAUNCH_AUTHORITY_BOUNDARY}"


def build_assignment_instruction(
    *,
    workflow_step: RunPlanStepOut | None,
    phase: str,
    reporting_correction: dict[str, Any] | None,
) -> str:
    """Return the phase-appropriate assignment directive for an invocation."""
    if reporting_correction is not None:
        correction_fn = resolve_seam(
            report_correction_instruction,
            "_report_correction_instruction",
            "report_correction_instruction",
        )
        return correction_fn(reporting_correction)
    if workflow_step is not None:
        return (
            "Execute the remaining frozen workflow_step contract. "
            "Use accepted receipts and current operator inputs. "
            "Return declared outputs and explicit disposition."
        )
    if phase == "delivery":
        return (
            "Execute only this ticket under applicable project guidance. "
            "Use normal approval review for authorized writes; "
            "a denial stops that write and its dependent work. Never "
            "bypass the denial; continue unaffected checks and authorized "
            "alternatives. Missing required proof remains blocked. "
            "When review_result is present, repair only "
            "its scoped findings and run focused checks."
        )
    return (
        "Independently review this exact candidate and ticket outputs. "
        "Apply project guidance and assigned proof obligations. "
        "Do not modify the reviewed outputs. "
        "Reject only for scoped repairs; "
        "put unrelated findings in followups. "
        "Report scoped rejection as repair. "
        "If a required check cannot run, return blocked. "
        "Keep summary concise and meaningful: verdict, candidate, "
        "actual outcome/scope, decisive proof and material limits. "
        "Put detailed commands/results and actionable scoped repairs "
        "once in outputs or referenced existing evidence; retain "
        "required output fields and explicit failed/unexecuted checks."
    )


def build_result_contract(*, workflow_step: RunPlanStepOut | None) -> str:
    """Return the structured result contract string for ordinary or workflow-step runs."""
    base = (
        "Return status success/repair/blocked/failed explicitly. "
        "Map domain conclusions to that disposition explicitly. "
        "summary must retain the outcome/scope, candidate or revision "
        "and material limits for summary-only prerequisite readers. "
        "Detailed proof belongs once in outputs or existing evidence. "
        "outputs is a JSON-encoded object. followups are unrelated "
        "nonblocking text notes. Mirror repair without persisted "
        "reopened dependency work stops this task."
    )
    if workflow_step is None:
        return f"{base} {ORDINARY_CANDIDATE_OUTPUT_CONTRACT}"
    return base


def build_work_prompt(
    *,
    workflow_step: RunPlanStepOut | None,
    phase: str,
    reporting_correction: dict[str, Any] | None,
    setup_context: Mapping[str, Any] | None,
    occurrence: Mapping[str, Any],
    brief: Mapping[str, Any],
    evidence: Mapping[str, Any],
    prior_review: Mapping[str, Any] | None,
    completed_tickets: list[dict[str, Any]],
    child_dispositions: list[dict[str, Any]],
) -> str:
    """Assemble and serialize the projected work-prompt JSON payload."""
    prompt_copy_fn = resolve_seam(work_prompt_copy, "_work_prompt_copy", "work_prompt_copy")
    payload = prompt_copy_fn(
        {
            "assignment": build_assignment_instruction(
                workflow_step=workflow_step,
                phase=phase,
                reporting_correction=reporting_correction,
            ),
            "result_contract": build_result_contract(workflow_step=workflow_step),
            "phase": phase,
            **({"project_setup": setup_context} if setup_context else {}),
            "occurrence": occurrence,
            **(
                {"reporting_correction": reporting_correction["diagnostics"]}
                if reporting_correction is not None
                else {}
            ),
            "lifecycle": LAUNCH_AUTHORITY_BOUNDARY,
            "brief": brief,
            "delivery_result": evidence.get("delivery"),
            "review_result": prior_review,
            "candidate": evidence["candidate"],
            "workflow_step": workflow_step.model_dump(mode="json") if workflow_step else None,
            "accepted_receipts": completed_tickets,
            "child_dispositions": child_dispositions,
        }
    )
    return json.dumps(payload)


__all__ = [
    "build_agent_instructions",
    "build_assignment_instruction",
    "build_result_contract",
    "build_work_prompt",
]
