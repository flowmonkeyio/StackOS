"""Structural receipt checks for tracked delivery. Reviewers judge the actual evidence."""

from typing import Any

from sqlmodel import Session

from stackos.db.models import RunPlan, RunPlanStep, TrackerItemStatus, TrackerTicket
from stackos.repositories.tracker.workflow import is_workflow_step_mirror_ticket


def requires_review(plan: RunPlan, step: RunPlanStep) -> bool:
    return plan.template_key == "engineering.tracked-delivery" and step.step_id == "verify-delivery"


def reviewed_child(session: Session, ticket: TrackerTicket) -> bool:
    if ticket.run_plan_id is None or ticket.run_plan_step_id is None:
        return False
    plan = session.get(RunPlan, ticket.run_plan_id)
    step = session.get(RunPlanStep, ticket.run_plan_step_id)
    return bool(
        plan
        and step
        and requires_review(plan, step)
        and not is_workflow_step_mirror_ticket(ticket, step)
    )


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def accepted(ticket: TrackerTicket, evidence: Any, *, runner_accepted: bool = False) -> bool:
    if not isinstance(evidence, dict):
        return False
    # Only the native runner can attest a new automatic acceptance. Public JSON
    # cannot grant this authority, even by copying a previously accepted attempt.
    if runner_accepted or ticket.status == TrackerItemStatus.COMPLETE:
        auto = evidence.get("automatic_delivery")
        if isinstance(auto, dict) and all(
            isinstance(auto.get(phase), dict) and auto[phase].get("validated_outcome") == "success"
            for phase in ("delivery", "review")
        ):
            return True
    basis = (ticket.context_json or {}).get("review_basis")
    review = evidence.get("independent_review")
    if not isinstance(basis, dict) or not isinstance(review, dict):
        return False
    if not all(_text(basis.get(k)) for k in ("candidate_revision", "contract_revision", "author")):
        return False
    if review.get("decision") != "approved":
        return False
    reviewer = review.get("reviewer")
    if not _text(reviewer) or reviewer.strip().casefold() == basis["author"].strip().casefold():
        return False
    if review.get("basis") != basis or review.get("ticket_key") != ticket.key:
        return False
    checks = review.get("checks")
    criteria = ticket.definition_of_done_json
    if not criteria or not isinstance(checks, list) or len(checks) != len(criteria):
        return False
    return all(
        isinstance(check, dict)
        and _text(criterion)
        and check.get("criterion") == criterion
        and check.get("status") == "passed"
        and check.get("lifecycle_state", "current") == "current"
        and not check.get("superseded_by")
        and check.get("executed") is True
        and _text(check.get("environment"))
        and isinstance(check.get("evidence_refs"), list)
        and bool(check["evidence_refs"])
        and all(_text(ref) for ref in check["evidence_refs"])
        for criterion, check in zip(criteria, checks, strict=True)
    )
