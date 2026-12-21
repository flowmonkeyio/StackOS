"""Structural receipt checks for tracked delivery. Reviewers judge the actual evidence."""

from typing import Any, TypeGuard

from sqlmodel import Session

from stackos.db.models import RunPlanStep, TrackerItemStatus, TrackerTicket, TrackerTicketKind
from stackos.repositories.base import json_equal
from stackos.repositories.tracker.workflow import is_workflow_step_mirror_ticket


def requires_review(step: RunPlanStep) -> bool:
    """Use the policy frozen when the run plan was built, including on resume."""
    return "require_child_review" in step.policy_refs_json


def review_step_child(session: Session, ticket: TrackerTicket) -> bool:
    if ticket.run_plan_id is None or ticket.run_plan_step_id is None:
        return False
    step = session.get(RunPlanStep, ticket.run_plan_step_id)
    return bool(
        step
        and step.run_plan_id == ticket.run_plan_id
        and requires_review(step)
        and not is_workflow_step_mirror_ticket(ticket, step)
    )


def reviewed_child(session: Session, ticket: TrackerTicket) -> bool:
    return ticket.kind != TrackerTicketKind.GROUP and review_step_child(session, ticket)


def _text(value: Any) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip())


def _current(record: dict[str, Any]) -> bool:
    return record.get("lifecycle_state", "current") == "current" and not record.get("superseded_by")


def accepted(ticket: TrackerTicket, evidence: Any, *, runner_accepted: bool = False) -> bool:
    if not isinstance(evidence, dict):
        return False
    # Only the runner can attest a new automatic acceptance. After a takeover,
    # historical automatic attempts can coexist with the current manual receipt.
    if runner_accepted or (
        ticket.status == TrackerItemStatus.COMPLETE and "independent_review" not in evidence
    ):
        auto = evidence.get("automatic_delivery")
        criteria = ticket.definition_of_done_json
        return (
            bool(criteria)
            and all(_text(c) for c in criteria or [])
            and isinstance(auto, dict)
            and all(
                isinstance(auto.get(phase), dict)
                and auto[phase].get("validated_outcome") == "success"
                for phase in ("delivery", "review")
            )
        )
    return manual_review_accepted(
        ticket_key=ticket.key,
        context_json=ticket.context_json,
        definition_of_done_json=ticket.definition_of_done_json,
        review=evidence.get("independent_review"),
    )


def manual_review_accepted(
    *, ticket_key: str, context_json: Any, definition_of_done_json: Any, review: Any
) -> bool:
    """Validate the same receipt in persisted tickets and agent prompt projections."""
    basis = context_json.get("review_basis") if isinstance(context_json, dict) else None
    if not isinstance(basis, dict) or not isinstance(review, dict):
        return False
    if not all(_text(basis.get(k)) for k in ("candidate_revision", "contract_revision", "author")):
        return False
    # The runner also consumes the ticket's top-level contract revision.
    # Existing tickets can carry an integer revision rather than a string.
    revision = context_json.get("contract_revision")
    if revision is not None and str(revision) != basis["contract_revision"]:
        return False
    if review.get("decision") != "approved" or not _current(review):
        return False
    reviewer = review.get("reviewer")
    if not _text(reviewer) or reviewer.strip().casefold() == basis["author"].strip().casefold():
        return False
    if not json_equal(review.get("basis"), basis) or review.get("ticket_key") != ticket_key:
        return False
    checks = review.get("checks")
    criteria = definition_of_done_json
    if (
        not isinstance(criteria, list)
        or not criteria
        or not isinstance(checks, list)
        or len(checks) != len(criteria)
    ):
        return False
    return all(
        isinstance(check, dict)
        and _text(criterion)
        and check.get("criterion") == criterion
        and check.get("status") == "passed"
        and _current(check)
        and check.get("executed") is True
        and _text(check.get("environment"))
        and isinstance(check.get("evidence_refs"), list)
        and bool(check["evidence_refs"])
        and all(_text(ref) for ref in check["evidence_refs"])
        for criterion, check in zip(criteria, checks, strict=True)
    )
