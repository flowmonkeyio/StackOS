"""Work selection, delivery metadata state transitions, stop context, and recovery staging."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from typing import TYPE_CHECKING, Any, cast
from uuid import uuid4

from sqlmodel import Session

from stackos.db.models import (
    RunPlanStatus,
    RunPlanStepStatus,
    TrackerItemStatus,
    TrackerSourceKind,
    TrackerTask,
    TrackerTicketKind,
)
from stackos.delivery._seam import resolve_seam
from stackos.delivery.managed_upgrade import upgrade_checkpoint
from stackos.delivery.roles import ACTOR, resolve_delivery_settings, result_outputs
from stackos.delivery.worktree import archive_directory, candidate_commit
from stackos.execution_context import ExecutionContext, resolve_session_and_context
from stackos.repositories.base import NotFoundError, ValidationError
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.tracker.schema import (
    TaskDeliveryStopContextOut,
    TrackerDeliveryScopeExclusion,
    TrackerTaskOut,
    TrackerTicketOut,
    TrackerTicketSummaryOut,
)
from stackos.repositories.tracker.utils import TERMINAL_TRACKER_STATUSES
from stackos.repositories.tracker.workflow import workflow_step_ticket_key
from stackos.task_candidates import archive_candidate, archive_source_digest

if TYPE_CHECKING:
    from stackos.repositories.run_plan_views import RunPlanStepOut


def _session_target(
    session_or_ctx: Session | ExecutionContext,
) -> tuple[Session, ExecutionContext | Session]:
    session, ctx = resolve_session_and_context(session_or_ctx)
    return session, ctx if ctx is not None else session


def delivery_active(
    task: TrackerTask | TrackerTaskOut,
    handoff_id: str | None,
    *,
    allow_completion: bool = False,
) -> bool:
    """Return True when the task still belongs to an active, uncheckpointed delivery handoff."""
    state = (task.metadata_json or {}).get("delivery", {})
    checkpoint_fn = resolve_seam(upgrade_checkpoint, "_upgrade_checkpoint", "upgrade_checkpoint")
    return (
        (
            task.status not in TERMINAL_TRACKER_STATUSES
            or (allow_completion and task.status == TrackerItemStatus.COMPLETE)
        )
        and state.get("handoff_id") == handoff_id
        and state.get("status") in {"queued", "running"}
        and not checkpoint_fn(cast(TrackerTask, task), handoff_id)
    )


def workflow_scope(
    repo: TrackerRepository,
    project_id: int,
    task: TrackerTask | TrackerTaskOut,
    run_plan_id: int | None,
    step_id: str | None,
    *,
    starting: bool = False,
) -> str | None:
    """Validate workflow delivery scope and return the parent step ticket key, if any."""
    if (run_plan_id is None) != (step_id is None):
        raise ValidationError("run_plan_id and step_id must be provided together")
    if run_plan_id is None or step_id is None:
        if task.source_kind == TrackerSourceKind.WORKFLOW:
            raise ValidationError("Workflow delivery requires run_plan_id and step_id")
        return None
    context = repo.workflow_step_ticket_context(
        project_id=project_id,
        run_plan_id=run_plan_id,
        step_id=step_id,
    )
    if context["task_key"] != task.key:
        raise ValidationError("task_key must match the selected workflow task")
    if context["run_plan_status"] != RunPlanStatus.STARTED or (
        starting and context["step_status"] != RunPlanStepStatus.RUNNING
    ):
        raise ValidationError("Automatic delivery requires a running workflow step")
    return context["parent_ticket_key"]


def descendants(
    tickets: Sequence[TrackerTicketOut | TrackerTicketSummaryOut],
    parent_key: str,
) -> list[TrackerTicketOut | TrackerTicketSummaryOut]:
    """Return all transitive child tickets under ``parent_key``."""
    keys = {parent_key}
    while True:
        expanded = keys | {t.key for t in tickets if t.parent_ticket_key in keys}
        if expanded == keys:
            return [t for t in tickets if t.key in keys and t.key != parent_key]
        keys = expanded


def workflow_step(
    plans: RunPlanRepository,
    state: Mapping[str, Any],
    ticket: TrackerTicketOut | TrackerTicketSummaryOut,
) -> RunPlanStepOut | None:
    """Resolve the mirrored workflow run-plan step for ``ticket``, if applicable."""
    if state.get("run_plan_id") is None:
        return None
    plan = plans.get(state["run_plan_id"])
    return next(
        (
            step
            for step in plan.steps
            if ticket.key == workflow_step_ticket_key(plan.id, step.step_id)
            and ticket.run_plan_step_id == step.id
            and ticket.parent_ticket_id is None
            and ticket.source_kind == TrackerSourceKind.WORKFLOW
        ),
        None,
    )


def excluded_child(
    ticket: TrackerTicketOut | TrackerTicketSummaryOut,
    tickets_by_key: Mapping[str, TrackerTicketOut | TrackerTicketSummaryOut],
) -> bool:
    """Legacy/malformed markers remain obligations; scope is attachment-specific."""
    parent = (
        tickets_by_key.get(ticket.parent_ticket_key)
        if ticket.parent_ticket_key is not None
        else None
    )
    if (
        parent is None
        or parent.id == ticket.id
        or parent.id != ticket.parent_ticket_id
        or parent.task_id != ticket.task_id
        or parent.project_id != ticket.project_id
    ):
        return False
    try:
        return (
            TrackerDeliveryScopeExclusion.from_metadata(
                ticket.metadata_json, status=ticket.status, parent_ticket_key=parent.key
            )
            is not None
        )
    except ValueError:
        return False


def select_work(
    repo: TrackerRepository,
    plans: RunPlanRepository,
    project_id: int,
    task_key: str,
    state: Mapping[str, Any],
) -> tuple[TrackerTicketOut | None, RunPlanStepOut | None, bool]:
    """Activate containers through their owner; dispatch only executable work."""
    step_fn = resolve_seam(workflow_step, "_workflow_step", "workflow_step")
    descendants_fn = resolve_seam(descendants, "_descendants", "descendants")
    excluded_fn = resolve_seam(excluded_child, "_excluded_child", "excluded_child")
    replace_err_fn = resolve_seam(replacement_error, "_replacement_error", "replacement_error")

    tickets = cast(
        list[TrackerTicketOut],
        repo.get(project_id=project_id, task_key=task_key, include_graph=False).tickets,
    )
    tickets_by_key = {ticket.key: ticket for ticket in tickets}
    reconciliation = state.get("candidate_reconciliation", {})
    reconciled_key = reconciliation.get("ticket_key")
    reconciled = tickets_by_key.get(reconciled_key) if isinstance(reconciled_key, str) else None
    if reconciled:
        retained = (reconciled.completion_evidence_json or {}).get("automatic_delivery", {})
        marker = retained.get("candidate_reconciliation_pending") or retained.get(
            "candidate_reconciliation_active"
        )
        if marker and marker == reconciliation.get("reconciliation_id"):
            if (
                reconciled.status != TrackerItemStatus.IN_PROGRESS
                or reconciled.blocked_by
                or reconciled.blocker_reason
            ):
                raise ValidationError("Reconciled candidate review prerequisites changed")
            if reconciled.run_plan_step_id is not None:
                assert reconciled.run_plan_id is not None
                bound = next(
                    s
                    for s in plans.get(reconciled.run_plan_id, project_id=project_id).steps
                    if s.id == reconciled.run_plan_step_id
                )
                if bound.status != RunPlanStepStatus.RUNNING:
                    raise ValidationError(
                        "Reconciled candidate review attachment is no longer running"
                    )
            return reconciled, None, False
    cursor = state.get("upgrade_continuation") or state.get("runtime_continuation") or {}
    cursor_key = cursor.get("ticket_key")
    target = tickets_by_key.get(cursor_key) if isinstance(cursor_key, str) else None
    if cursor.get("handoff_id") == state.get("handoff_id") and target and cursor.get("phase"):
        if target.status != TrackerItemStatus.IN_PROGRESS or target.blocked_by:
            raise ValidationError("Upgrade continuation prerequisites changed")
        step = step_fn(plans, state, target)
        if target.run_plan_step_id is not None:
            assert target.run_plan_id is not None
            plan = plans.get(target.run_plan_id, project_id=project_id)
            bound = next(s for s in plan.steps if s.id == target.run_plan_step_id)
            if bound.status != RunPlanStepStatus.RUNNING:
                raise ValidationError("Upgrade continuation attachment is no longer running")
        return (
            target,
            (
                plans.get_step(
                    state["run_plan_id"], step.step_id, project_id=project_id, full_context=True
                )
                if step
                else None
            ),
            False,
        )
    recovery = state.get("review_replacement", {})
    recovery_key = recovery.get("target", {}).get("ticket_key")
    target = tickets_by_key.get(recovery_key) if isinstance(recovery_key, str) else None
    if target and (target.completion_evidence_json or {}).get("automatic_delivery", {}).get(
        "review_replacement_pending"
    ) == recovery.get("replacement_id"):
        if target.status != TrackerItemStatus.IN_PROGRESS or target.blocked_by:
            raise replace_err_fn("prerequisites", "Replacement review prerequisites changed")
        if target.run_plan_step_id is not None:
            assert target.run_plan_id is not None
            plan = plans.get(target.run_plan_id, project_id=project_id)
            if (
                next(s for s in plan.steps if s.id == target.run_plan_step_id).status
                != RunPlanStepStatus.RUNNING
            ):
                raise replace_err_fn(
                    "prerequisites", "Replacement review attachment step is not running"
                )
        return target, None, False
    for ticket in repo.delivery_ready(project_id=project_id, task_key=task_key):
        step = step_fn(plans, state, ticket)
        children = descendants_fn(tickets, ticket.key)
        if step is not None:
            children = [
                t
                for t in tickets
                if t.key != ticket.key and (t in children or t.run_plan_step_id == step.id)
            ]
            if step.status == RunPlanStepStatus.PENDING:
                if any(
                    s.status == RunPlanStepStatus.RUNNING
                    for s in plans.get(state["run_plan_id"]).steps
                ):
                    continue
                plans.claim_step(
                    run_plan_id=state["run_plan_id"],
                    run_id=state["controller_run_id"],
                    step_id=step.step_id,
                    project_id=project_id,
                    claimed_by=ACTOR,
                )
                return None, None, True
            if step.status != RunPlanStepStatus.RUNNING:
                continue
            if any(
                child.status != TrackerItemStatus.COMPLETE
                and not excluded_fn(child, tickets_by_key)
                for child in children
            ):
                continue
            return (
                ticket,
                plans.get_step(
                    state["run_plan_id"], step.step_id, project_id=project_id, full_context=True
                ),
                False,
            )
        if ticket.run_plan_step_id is not None:
            assert ticket.run_plan_id is not None
            plan = plans.get(ticket.run_plan_id, project_id=project_id)
            bound = next(s for s in plan.steps if s.id == ticket.run_plan_step_id)
            if bound.status != RunPlanStepStatus.RUNNING:
                continue
        if ticket.kind == TrackerTicketKind.GROUP:
            settled = all(
                child.status == TrackerItemStatus.COMPLETE or excluded_fn(child, tickets_by_key)
                for child in children
            )
            # Empty groups retain structural completion. An all-excluded
            # group has no successful current work to roll up.
            has_success = not children or any(
                child.parent_ticket_id == ticket.id and child.status == TrackerItemStatus.COMPLETE
                for child in children
            )
            status = "complete" if settled and has_success else "in-progress"
            if ticket.status != status:
                repo.update_ticket(
                    project_id=project_id,
                    ticket_key=ticket.key,
                    patch_json={"status": status},
                    actor=ACTOR,
                )
                return None, None, True
        elif ticket.status == TrackerItemStatus.NOT_STARTED:
            return ticket, None, False
    return None, None, False


def get_task(repo: TrackerRepository, project_id: int, task_key: str) -> TrackerTaskOut:
    """Fetch the task projection for ``task_key`` or raise ``NotFoundError``."""
    tasks = repo.get(project_id=project_id, task_key=task_key, include_graph=False).tasks
    if not tasks:
        raise NotFoundError("tracker task not found", data={"task_key": task_key})
    task = tasks[0]
    assert isinstance(task, TrackerTaskOut)
    return task


def update_delivery(
    repo: TrackerRepository,
    project_id: int,
    task_key: str,
    **changes: Any,
) -> dict[str, Any]:
    """Merge ``changes`` into ``task.metadata_json['delivery']`` with canonical stop context."""
    task_fn = resolve_seam(get_task, "_task", "get_task")
    task = task_fn(repo, project_id, task_key)
    metadata = dict(task.metadata_json or {})
    state = {**metadata.get("delivery", {}), **changes, "updated_at": datetime.now(UTC).isoformat()}
    if "status" in changes:
        # Every stop owns its facts. Resumes and unrelated stops cannot inherit
        # a previous next action; existing tracker revisions retain the history.
        context = TaskDeliveryStopContextOut.from_value(changes.get("stop_context"))
        state.pop("stop_context", None)
        if changes["status"] == "stopped":
            state["stop_context"] = (
                context or TaskDeliveryStopContextOut(code="unknown")
            ).model_dump()
    metadata["delivery"] = state
    repo.update_task(
        project_id=project_id,
        task_key=task_key,
        patch_json={"metadata_json": metadata},
        actor=ACTOR,
    )
    return state


def stop_context(
    code: str,
    *,
    ticket: TrackerTicketOut | None = None,
    phase: str | None = None,
    evidence: Mapping[str, Any] | None = None,
    facts: list[str] | None = None,
) -> dict[str, Any]:
    """Build a structured ``TaskDeliveryStopContextOut`` payload for a stopped delivery."""
    refs = []
    if ticket is not None:
        ref = f"tracker-ticket:{ticket.project_id}:{ticket.id}"
        attempt = (evidence or {}).get("attempt")
        if type(attempt) is int and attempt > 0 and phase in {"delivery", "review"}:
            ref += f":attempt:{attempt}:{phase}"
        refs.append(ref)
    return TaskDeliveryStopContextOut(
        code=cast(Any, code),
        phase=cast(Any, phase),
        evidence_refs=refs,
        facts=cast(Any, facts or []),
        next_owner="main_agent",
        next_action="reconcile_prerequisites"
        if code == "no_ready_work"
        else "reconcile_candidate"
        if code == "candidate_validation"
        else "resolve_blocker"
        if code == "agent_blocked"
        else "inspect_retained_evidence",
        resume_condition="prerequisites_ready"
        if code == "no_ready_work"
        else "valid_candidate"
        if code == "candidate_validation"
        else "explicit_rehandoff",
    ).model_dump()


def no_ready_context(
    tickets: Sequence[TrackerTicketOut | TrackerTicketSummaryOut],
    plans: RunPlanRepository,
    state: Mapping[str, Any],
    project_id: int,
) -> dict[str, Any]:
    """Explain the selector's current inputs without changing readiness or lifecycle."""
    step_fn = resolve_seam(workflow_step, "_workflow_step", "workflow_step")
    descendants_fn = resolve_seam(descendants, "_descendants", "descendants")
    excluded_fn = resolve_seam(excluded_child, "_excluded_child", "excluded_child")
    stop_ctx_fn = resolve_seam(stop_context, "_stop_context", "stop_context")

    by_key = {ticket.key: ticket for ticket in tickets}
    unfinished = [
        ticket
        for ticket in tickets
        if ticket.status != TrackerItemStatus.COMPLETE and not excluded_fn(ticket, by_key)
    ]
    facts = []
    if any(ticket.blocker_reason for ticket in unfinished):
        facts.append("explicit_blocker")
    if any(ticket.blocked_by for ticket in unfinished):
        facts.append("dependency_wait")
    if any(ticket.status != TrackerItemStatus.NOT_STARTED for ticket in unfinished):
        facts.append("non_pending_work")
    contained = False
    for ticket in unfinished:
        if ticket.blocked_by or ticket.blocker_reason:
            continue
        step = step_fn(plans, state, ticket)
        if step or ticket.kind == TrackerTicketKind.GROUP:
            children = descendants_fn(tickets, ticket.key)
            if step:
                children = [
                    child
                    for child in tickets
                    if child.key != ticket.key
                    and (child in children or child.run_plan_step_id == step.id)
                ]
            contained |= any(child in unfinished for child in children)
        if ticket.run_plan_step_id is not None:
            assert ticket.run_plan_id is not None
            plan = plans.get(ticket.run_plan_id, project_id=project_id)
            contained |= (
                next(s for s in plan.steps if s.id == ticket.run_plan_step_id).status
                != RunPlanStepStatus.RUNNING
            )
    if contained:
        facts.append("containment_wait")
    context = stop_ctx_fn("no_ready_work", facts=facts)
    context["evidence_refs"] = [f"tracker-ticket:{t.project_id}:{t.id}" for t in unfinished[:8]]
    return context


def candidate_reconciliation_replay(
    previous: Mapping[str, Any],
    request: Mapping[str, Any],
) -> bool:
    """Return True for an idempotent candidate reconciliation replay or raise on conflict."""
    receipt = previous.get("candidate_reconciliation") or {}
    digest = sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
    if receipt.get("request_digest") == digest:
        return True
    if (
        receipt.get("ticket_key") == request["ticket_key"]
        and receipt.get("attempt") == request["expected_attempt"]
    ):
        raise ValidationError(
            "Candidate reconciliation target already has different recovery intent"
        )
    return False


def prepare_candidate_reconciliation(
    session: Session | ExecutionContext,
    repo: TrackerRepository,
    project_id: int,
    task: TrackerTask | TrackerTaskOut,
    previous: dict[str, Any],
    request: dict[str, Any],
) -> dict[str, Any]:
    """Revalidate a stopped legacy artifact delivery; retain its original reviewer."""
    from stackos.artifacts import redact_secret_text
    from stackos.host_mcp.service import invocation_timings

    archive_dir_fn = resolve_seam(archive_directory, "_archive_directory", "archive_directory")
    step_fn = resolve_seam(workflow_step, "_workflow_step", "workflow_step")
    outputs_fn = resolve_seam(result_outputs, "_result_outputs", "result_outputs")
    commit_fn = resolve_seam(candidate_commit, "_candidate_commit", "candidate_commit")
    archive_cand_fn = resolve_seam(archive_candidate, "archive_candidate")
    archive_digest_fn = resolve_seam(archive_source_digest, "archive_source_digest")

    archive_dir_fn(previous)
    if previous.get("slot_reserved") or any(
        call["project_id"] == project_id and call.get("task_key") == task.key
        for call in invocation_timings()
    ):
        raise ValidationError(
            "Candidate reconciliation requires retired native and capacity owners"
        )
    ticket = repo.brief(project_id=project_id, ticket_key=request["ticket_key"]).ticket
    evidence = deepcopy((ticket.completion_evidence_json or {}).get("automatic_delivery", {}))
    delivery = evidence.get("delivery", {})
    sessions = evidence.get("sessions", {})
    writer, reviewer = sessions.get("delivery", {}), sessions.get("review", {})
    value = delivery.get("result") or {}
    prior = evidence.get("attempts", [])
    if (
        previous.get("status") != "stopped"
        or not previous.get("handoff_id")
        or previous.get("job_ref")
        != f"task-delivery:{project_id}:{task.id}:{previous['handoff_id']}"
        or previous.get("ticket_key") != ticket.key
        or previous.get("stop_context", {}).get("code") != "candidate_validation"
        or previous.get("stop_context", {}).get("phase") != "delivery"
        or task.status not in {TrackerItemStatus.IN_PROGRESS, TrackerItemStatus.FAILED}
        or ticket.task_id != task.id
        or ticket.kind != TrackerTicketKind.TICKET
        or ticket.status != TrackerItemStatus.FAILED
        or ticket.blocked_by
        or ticket.blocker_reason
        or step_fn(RunPlanRepository(_session_target(session)[1]), previous, ticket) is not None
        or delivery.get("validated_outcome") is not None
        or delivery.get("validation_error") != "Repair requires a new descendant commit"
        or delivery.get("exit_code") != 0
        or delivery.get("error") is not None
        or value.get("status") != "success"
        or not prior
        or prior[-1].get("review", {}).get("validated_outcome") != "repair"
        or evidence.get("review")
        or not writer.get("thread_id")
        or not reviewer.get("thread_id")
        or (writer.get("host_key"), writer.get("thread_id"))
        == (reviewer.get("host_key"), reviewer.get("thread_id"))
        or evidence.get("candidate_reconciliation_pending")
    ):
        raise ValidationError(
            "Candidate reconciliation requires the retained successful artifact repair "
            "rejected only by Git descendant validation"
        )
    if (
        evidence.get("attempt") != request["expected_attempt"]
        or evidence.get("repair_count") != request["expected_repair_count"]
        or writer["thread_id"] != request["expected_delivery_thread_id"]
        or reviewer["thread_id"] != request["expected_review_thread_id"]
        or delivery.get("thread_id") != writer["thread_id"]
        or prior[-1].get("review", {}).get("thread_id") != reviewer["thread_id"]
        or delivery.get("selected_role")
        != previous.get("agent_assignments", {}).get(ticket.key, "delivery_agent")
        or {
            key: value
            for key, value in writer.items()
            if key not in {"thread_id", "agent_snapshot"}
        }
        != {
            key: value
            for key, value in delivery.get("launch", {}).items()
            if key not in {"sandbox", "started_at", "resume_thread_id"}
        }
        or sha256(json.dumps(delivery, sort_keys=True).encode()).hexdigest()
        != request["expected_delivery_receipt_digest"]
    ):
        raise ValidationError("Candidate reconciliation receipt, attempt, count or session changed")
    outputs = outputs_fn(value.get("outputs", "{}"))
    backend = request["expected_backend_commit_sha"]
    if (
        outputs.get("commit_sha") != backend
        or evidence.get("candidate", {}).get("base_commit_sha") != backend
    ):
        raise ValidationError("Candidate reconciliation backend prerequisite changed")
    commit_fn(previous["project_dir"], backend, backend)
    candidate = archive_cand_fn(previous["project_dir"], request["candidate"])

    if any(
        not isinstance(outputs.get(output_key), dict)
        or any(
            candidate[key][field] != outputs[output_key].get(field) for field in ("path", "sha256")
        )
        for key, output_key in (("source", "source_archive"), ("build", "built_archive"))
    ):
        raise ValidationError(
            "Recovered archive paths and hashes must match the retained delivery output"
        )
    prior_outputs = outputs_fn(
        (prior[-1].get("delivery", {}).get("result") or {}).get("outputs", "{}")
    )
    prior_source = prior_outputs.get("source_archive")
    if not isinstance(prior_source, dict) or not all(
        prior_source.get(key) for key in ("path", "sha256")
    ):
        raise ValidationError("Rejected source archive identity is missing")
    if archive_digest_fn(previous["project_dir"], candidate) == archive_digest_fn(
        previous["project_dir"], {"source": prior_source}
    ):
        raise ValidationError("Recovered source must differ from the rejected source candidate")
    recovery_id = uuid4().hex
    recovery = {
        "reconciliation_id": recovery_id,
        "request_digest": sha256(json.dumps(request, sort_keys=True).encode()).hexdigest(),
        "ticket_key": ticket.key,
        "attempt": evidence["attempt"],
        "repair_count": evidence["repair_count"],
        "candidate": candidate,
        "backend_commit_sha": backend,
        "delivery_thread_id": writer["thread_id"],
        "review_thread_id": reviewer["thread_id"],
    }
    evidence.setdefault("candidate_reconciliations", []).append(
        {
            **recovery,
            "reason": redact_secret_text(request["reason"]),
            "created_at": datetime.now(UTC).isoformat(),
            "original_candidate": deepcopy(evidence.get("candidate", {})),
            "original_delivery": deepcopy(delivery),
        }
    )
    evidence["candidate"] = candidate
    evidence["candidate_reconciliation_pending"] = recovery_id
    evidence["delivery"] = {
        **delivery,
        "validated_outcome": "success",
        "candidate_reconciliation": recovery_id,
    }
    evidence["delivery"].pop("validation_error", None)
    repo.update_ticket(
        project_id=project_id,
        ticket_key=ticket.key,
        patch_json={
            "status": "in-progress",
            "outcome": None,
            "completion_evidence_json": {
                **(ticket.completion_evidence_json or {}),
                "automatic_delivery": evidence,
            },
        },
        actor=ACTOR,
        commit=False,
    )
    return {
        "status": "queued",
        "slot_reserved": False,
        "reason": None,
        "candidate_reconciliation": recovery,
    }


def replacement_error(code: str, message: str) -> ValidationError:
    """Build a structured ``ValidationError`` for review-replacement rejections."""
    return ValidationError(
        message,
        data={
            "code": f"review_replacement_{code}",
            "next_operations": ["tracker.get", "tracker.brief"],
            "recovery": (
                "Inspect the stopped review and obtain explicit authorization "
                "for its exact candidate and reviewer selection."
            ),
        },
    )


def review_replacement_replay(
    previous: Mapping[str, Any],
    request: Mapping[str, Any],
) -> bool:
    """Return True for an idempotent review-replacement replay or raise on conflict."""
    replace_err_fn = resolve_seam(replacement_error, "_replacement_error", "replacement_error")
    receipt = previous.get("review_replacement") or {}
    digest = sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
    if receipt.get("request_digest") == digest:
        return True
    if receipt.get("target") == {
        key: request[key] for key in ("ticket_key", "expected_attempt", "expected_review_thread_id")
    }:
        raise replace_err_fn(
            "conflict", "This retired review already has a different replacement request"
        )
    return False


def prepare_review_replacement(
    session: Session | ExecutionContext,
    repo: TrackerRepository,
    project_id: int,
    task: TrackerTask | TrackerTaskOut,
    previous: dict[str, Any],
    request: dict[str, Any],
) -> dict[str, Any]:
    """Validate and stage one transition inside the existing admission transaction."""
    from stackos.artifacts import redact_secret_text
    from stackos.delivery.receipts import archive_attempt
    from stackos.host_mcp.service import invocation_timings

    replace_err_fn = resolve_seam(replacement_error, "_replacement_error", "replacement_error")
    step_fn = resolve_seam(workflow_step, "_workflow_step", "workflow_step")
    commit_fn = resolve_seam(candidate_commit, "_candidate_commit", "candidate_commit")
    settings_fn = resolve_seam(resolve_delivery_settings, "resolve_delivery_settings")
    archive_fn = resolve_seam(archive_attempt, "_archive_attempt", "archive_attempt")

    if previous.get("slot_reserved") or any(
        call["project_id"] == project_id and call.get("task_key") == task.key
        for call in invocation_timings()
    ):
        raise replace_err_fn(
            "not_quiescent", "The previous task invocation or capacity owner has not retired"
        )
    ticket = repo.brief(project_id=project_id, ticket_key=request["ticket_key"]).ticket
    evidence = deepcopy((ticket.completion_evidence_json or {}).get("automatic_delivery", {}))
    review, delivery = evidence.get("review", {}), evidence.get("delivery", {})
    retired = evidence.get("sessions", {}).get("review", {})
    candidate = evidence.get("candidate", {})
    if (
        not previous.get("handoff_id")
        or previous.get("job_ref")
        != f"task-delivery:{project_id}:{task.id}:{previous['handoff_id']}"
        or task.status not in {TrackerItemStatus.IN_PROGRESS, TrackerItemStatus.FAILED}
        or ticket.task_id != task.id
        or ticket.kind != TrackerTicketKind.TICKET
        or ticket.status not in {TrackerItemStatus.IN_PROGRESS, TrackerItemStatus.FAILED}
        or previous.get("ticket_key") != ticket.key
        or step_fn(RunPlanRepository(_session_target(session)[1]), previous, ticket) is not None
        or ticket.blocked_by
        or delivery.get("validated_outcome") != "success"
        or delivery.get("selected_role")
        != (previous.get("agent_assignments") or {}).get(ticket.key, "delivery_agent")
        or delivery.get("selected_role") == "review_agent"
        or review.get("selected_role") != "review_agent"
        or review.get("validated_outcome") in {"success", "repair"}
        or not retired.get("thread_id")
        or not retired.get("agent_snapshot")
        or not evidence.get("sessions", {}).get("delivery")
        or evidence.get("review_replacement_pending")
    ):
        raise replace_err_fn(
            "ineligible",
            "Replacement requires an ordinary stopped independent review "
            "after successful candidate-ready delivery",
        )
    if (
        evidence.get("attempt") != request["expected_attempt"]
        or retired["thread_id"] != request["expected_review_thread_id"]
        or candidate.get("commit_sha") != request["expected_candidate_commit_sha"]
        or (review.get("thread_id") is not None and review["thread_id"] != retired["thread_id"])
        or any(
            review.get("launch", {}).get(key) != value
            for key, value in retired.items()
            if key not in {"thread_id", "agent_snapshot"}
        )
    ):
        raise replace_err_fn(
            "stale_target", "Stopped review attempt, native identity or candidate changed"
        )
    if previous.get("connection_id"):
        raise replace_err_fn(
            "unsupported_connection",
            "Reviewer replacement is not supported for connected computers",
        )
    directory = previous["project_dir"]
    try:
        commit_fn(directory, candidate["commit_sha"], candidate.get("base_commit_sha"))
    except ValidationError as error:
        raise replace_err_fn("candidate", str(error)) from None
    source = request.get("reviewer_source")
    settings = settings_fn(
        session,
        project_id=project_id,
        project_dir=directory,
        role_keys={"review_agent"},
        mcp_config_ref=previous.get("mcp_config_ref"),
        review_agent={"source_ref": source["source_ref"]} if source else None,
        _source_bindings={"review_agent": source["binding_id"]} if source else None,
    )
    reviewer = settings["agents"]["review_agent"]
    frozen_route = previous.get("mcp_route_identities", {}).get("review_agent")
    if frozen_route and frozen_route != settings.get("mcp_route_identities", {}).get(
        "review_agent"
    ):
        raise replace_err_fn("route_changed", "Replacement must retain the admitted native route")
    if source and reviewer.get("source_digest") != source["expected_digest"]:
        raise replace_err_fn("stale_source", "Selected reviewer source digest changed")
    digest = sha256(json.dumps(reviewer, sort_keys=True).encode()).hexdigest()
    if digest != request["expected_reviewer_snapshot_digest"]:
        raise replace_err_fn("stale_snapshot", "Current resolved reviewer snapshot changed")
    old_agent = retired["agent_snapshot"]
    if any(reviewer.get(key) != old_agent.get(key) for key in ("host_key", "provider", "profile")):
        raise replace_err_fn(
            "execution_identity", "Replacement must preserve reviewer host, provider and profile"
        )
    writer = evidence["sessions"]["delivery"]
    if (reviewer["host_key"], reviewer["name"]) == (writer["host_key"], writer["agent"]):
        raise replace_err_fn(
            "independence", "Delivery and review identities must remain independent"
        )
    replacement_id = uuid4().hex
    recovery = {
        "replacement_id": replacement_id,
        "request_digest": sha256(json.dumps(request, sort_keys=True).encode()).hexdigest(),
        "target": {
            key: request[key]
            for key in ("ticket_key", "expected_attempt", "expected_review_thread_id")
        },
        "candidate_commit_sha": candidate["commit_sha"],
        "reviewer_snapshot_digest": digest,
    }
    history = {
        **recovery,
        "reason": redact_secret_text(request["reason"]),
        "created_at": datetime.now(UTC).isoformat(),
        "session": deepcopy(retired),
        "replacement_agent": deepcopy(reviewer),
        **({"source_origin": deepcopy(source)} if source else {}),
    }
    evidence.setdefault("review_replacements", []).append(history)
    delivery_attempt = evidence.get("delivery_reused_from_attempt", evidence["attempt"])
    # history.target.expected_attempt identifies the archived review and candidate.
    archive_fn(evidence)
    evidence["delivery"] = delivery
    evidence["delivery_reused_from_attempt"] = delivery_attempt
    evidence["sessions"].pop("review")
    evidence["repair_count"] = evidence.get(
        "repair_count", int(bool(evidence.get("repair_pass_used")))
    )
    evidence["review_replacement_pending"] = replacement_id
    repo.update_ticket(
        project_id=project_id,
        ticket_key=ticket.key,
        patch_json={
            "status": "in-progress",
            "blocker_reason": None,
            "completion_evidence_json": {
                **(ticket.completion_evidence_json or {}),
                "automatic_delivery": evidence,
            },
        },
        actor=ACTOR,
        commit=False,
    )
    return {
        "status": "queued",
        "slot_reserved": False,
        "reason": None,
        "review_replacement": recovery,
    }


__all__ = [
    "candidate_reconciliation_replay",
    "delivery_active",
    "descendants",
    "excluded_child",
    "get_task",
    "no_ready_context",
    "prepare_candidate_reconciliation",
    "prepare_review_replacement",
    "replacement_error",
    "review_replacement_replay",
    "select_work",
    "stop_context",
    "update_delivery",
    "workflow_scope",
    "workflow_step",
]
