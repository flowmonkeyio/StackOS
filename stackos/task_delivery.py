"""Dependency-driven task execution; agents supply every work decision."""

from __future__ import annotations

import json
import re
import time
from collections.abc import Callable, Mapping
from contextlib import ExitStack, suppress
from copy import deepcopy
from dataclasses import asdict, replace
from datetime import UTC, datetime
from functools import partial
from hashlib import sha256
from pathlib import Path
from threading import Event
from typing import Any
from uuid import uuid4

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.base import BaseScheduler
from pydantic import ValidationError as SchemaValidationError
from sqlmodel import Session, select

from stackos.db.models import (
    RunPlan,
    RunPlanStatus,
    RunPlanStepStatus,
    TrackerItemStatus,
    TrackerSourceKind,
    TrackerTask,
    TrackerTicketKind,
)
from stackos.delivery.capacity import (
    admission_id,
    bound_session_factory,
    continue_delivery_task,
    lock_delivery_admission,
    queue_delivery,
    release_delivery_slot,
    request_delivery_drain,
    reserve_delivery,
    retain_reservation,
)
from stackos.delivery.capacity import (
    continue_delivery as continue_delivery,
)
from stackos.delivery.capacity import (
    delivery_capacity as delivery_capacity,
)
from stackos.delivery.capacity import (
    drain_delivery as drain_delivery,
)
from stackos.delivery.capacity import (
    missed_delivery_job as missed_delivery_job,
)
from stackos.delivery.capacity import (
    release_delivery as release_delivery,
)
from stackos.delivery.connected import (
    connection_execution_state as connection_execution_state,
)
from stackos.delivery.connected import (
    mark_interrupted_connected_deliveries as mark_interrupted_connected_deliveries,
)
from stackos.delivery.connected import (
    reconcile_connected_delivery as reconcile_connected_delivery,
)
from stackos.delivery.connected import (
    run_connected_agent,
)
from stackos.delivery.managed_upgrade import (
    checkpoint_task,
    retained_lifetime_error,
    ticket_agents,
    upgrade_authority_digest,
    upgrade_checkpoint,
    upgrade_evidence,
    upgrade_evidence_digest,
    upgrade_settings_digest,
    validate_upgrade_checkpoint,
)
from stackos.delivery.managed_upgrade import (
    finish_managed_upgrade as finish_managed_upgrade,
)
from stackos.delivery.managed_upgrade import (
    prepare_managed_upgrade as prepare_managed_upgrade,
)
from stackos.delivery.roles import (
    _INVALID_AGENT_ROLE_DETAIL as _INVALID_AGENT_ROLE_DETAIL,
)
from stackos.delivery.roles import (
    _INVALID_DELIVERY_AGENT_DETAIL as _INVALID_DELIVERY_AGENT_DETAIL,
)
from stackos.delivery.roles import (
    _INVALID_REVIEW_AGENT_DETAIL as _INVALID_REVIEW_AGENT_DETAIL,
)
from stackos.delivery.roles import (
    ACTOR as ACTOR,
)
from stackos.delivery.roles import (
    LAUNCH_AUTHORITY_BOUNDARY as LAUNCH_AUTHORITY_BOUNDARY,
)
from stackos.delivery.roles import (
    MAX_REPAIR_PASSES as MAX_REPAIR_PASSES,
)
from stackos.delivery.roles import (
    ORDINARY_CANDIDATE_OUTPUT_CONTRACT as ORDINARY_CANDIDATE_OUTPUT_CONTRACT,
)
from stackos.delivery.roles import (
    RESULT_SCHEMA as RESULT_SCHEMA,
)
from stackos.delivery.roles import (
    assignment_error,
    assignment_occurrence,
    invalid_agent_role_detail,
    phase_agent,
    prepare_report_correction,
    project_agent_source,
    prompt_copy,
    relevant_receipts,
    report_correction_instruction,
    report_fields_only,
    report_labels_only,
    report_structure_diagnostics,
    reporting_basis,
    result_outputs,
    ticket_evidence_ref,
    ticket_prompt_copy,
    ticket_role,
    validate_agent_assignments,
    validate_execution_requirements,
    validate_ticket_execution,
    work_prompt_copy,
)
from stackos.delivery.roles import (
    resolve_delivery_settings as resolve_delivery_settings,
)
from stackos.delivery.roles import (
    workflow_agent_assignments as workflow_agent_assignments,
)
from stackos.delivery.worktree import (
    archive_directory,
    baseline,
    candidate_commit,
    committed_head,
    evidence_only_candidate,
    launch_baseline,
    owned_work_receipt,
    recovery_review_present,
    require_delivery_directory,
    retain_directory,
    retain_mcp_config,
    run_git,
    same_directory,
    snapshot_integrity,
    worktree_snapshot,
)
from stackos.execution_context import (
    ExecutionContext,
    bind_execution_context,
    current_execution_context,
    resolve_session_and_context,
)
from stackos.host_mcp.agent_execution import (
    ManagedProcessControl as ManagedProcessControl,
)
from stackos.host_mcp.agent_execution import (
    managed_launch_lock,
)
from stackos.host_mcp.result import normalize_usage, validate_agent_result
from stackos.host_mcp.service import (
    ActiveInvocation,
    AgentExecutionScope,
    cancel_task_invocations,
    retire_invocation,
    run_agent,
)
from stackos.host_mcp.service import (
    agent_review_sandbox as agent_review_sandbox,
)
from stackos.host_mcp.service import (
    agent_selection_error as agent_selection_error,
)
from stackos.logging import get_logger
from stackos.repositories.base import ConflictError, NotFoundError, ValidationError
from stackos.repositories.run_plan_output_contracts import validate_step_expected_outputs
from stackos.repositories.run_plans import RunPlanRepository, RunPlanSecretValidationError
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.tracker.board import task_column
from stackos.repositories.tracker.events import record_execution_change
from stackos.repositories.tracker.schema import (
    TaskDeliveryStateOut,
    TaskDeliveryStopContextOut,
    TrackerDeliveryScopeExclusion,
    TrackerTicketOut,
)
from stackos.repositories.tracker.setup import (
    _delivery_role_defaults as _delivery_role_defaults,
)
from stackos.repositories.tracker.utils import TERMINAL_TRACKER_STATUSES
from stackos.repositories.tracker.workflow import workflow_step_ticket_key
from stackos.task_candidates import archive_candidate, archive_layout, archive_source_digest
from stackos.workflows.run_plan_schema import (
    find_run_plan_secret_findings as find_run_plan_secret_findings,
)
from stackos.workflows.run_plan_schema import (
    find_run_plan_secret_paths,
)

# Facade aliases preserving legacy private imports and monkeypatch seams.
_admission_id = admission_id
_bound_session_factory = bound_session_factory
_continue_delivery_task = continue_delivery_task
_lock_delivery_admission = lock_delivery_admission
_queue_delivery = queue_delivery
_release_delivery_slot = release_delivery_slot
_request_delivery_drain = request_delivery_drain
_reserve_delivery = reserve_delivery
_retain_reservation = retain_reservation
_run_connected_agent = run_connected_agent
_checkpoint_task = checkpoint_task
_retained_lifetime_error = retained_lifetime_error
_ticket_agents = ticket_agents
_upgrade_authority_digest = upgrade_authority_digest
_upgrade_checkpoint = upgrade_checkpoint
_upgrade_evidence = upgrade_evidence
_upgrade_evidence_digest = upgrade_evidence_digest
_upgrade_settings_digest = upgrade_settings_digest
_validate_upgrade_checkpoint = validate_upgrade_checkpoint
_assignment_error = assignment_error
_assignment_occurrence = assignment_occurrence
_invalid_agent_role_detail = invalid_agent_role_detail
_phase_agent = phase_agent
_prepare_report_correction = prepare_report_correction
_project_agent_source = project_agent_source
_prompt_copy = prompt_copy
_relevant_receipts = relevant_receipts
_report_correction_instruction = report_correction_instruction
_report_fields_only = report_fields_only
_report_labels_only = report_labels_only
_report_structure_diagnostics = report_structure_diagnostics
_reporting_basis = reporting_basis
_result_outputs = result_outputs
_ticket_evidence_ref = ticket_evidence_ref
_ticket_prompt_copy = ticket_prompt_copy
_ticket_role = ticket_role
_validate_agent_assignments = validate_agent_assignments
_validate_execution_requirements = validate_execution_requirements
_validate_ticket_execution = validate_ticket_execution
_work_prompt_copy = work_prompt_copy
_archive_directory = archive_directory
_baseline = baseline
_candidate_commit = candidate_commit
_committed_head = committed_head
_evidence_only_candidate = evidence_only_candidate
_launch_baseline = launch_baseline
_owned_work_receipt = owned_work_receipt
_recovery_review_present = recovery_review_present
_require_delivery_directory = require_delivery_directory
_retain_directory = retain_directory
_retain_mcp_config = retain_mcp_config
_git = run_git
_same_directory = same_directory
_snapshot_integrity = snapshot_integrity
_worktree_snapshot = worktree_snapshot


_log = get_logger("stackos.delivery")


def _delivery_mode(state: Mapping[str, Any]) -> str:
    return "connected" if state.get("connection_id") else "local"


def _session_target(
    session_or_ctx: Session | ExecutionContext,
) -> tuple[Session, ExecutionContext | Session]:
    session, ctx = resolve_session_and_context(session_or_ctx)
    return session, ctx if ctx is not None else session


def _detached_delivery_ctx(ctx: ExecutionContext, *, project_id: int) -> ExecutionContext:
    return replace(
        ctx.without_session(),
        project_id=project_id,
        run_id=None,
    )


def abort_run_plan(
    session, *, run_plan_id, project_id=None, reason=None, actor=None, scheduler=None
):
    """Coordinate the existing lifecycle owner and exact registered native launches."""
    from stackos.repositories.project_access import user_principal

    session, target = _session_target(session)
    ctx = target if isinstance(target, ExecutionContext) else None
    principal = user_principal(target)
    server_environment_id = session.info.get("server_environment_id")
    if principal is not None:
        actor = f"server-user:{principal.environment_id}:{principal.user_id}"
    with managed_launch_lock:
        plans = RunPlanRepository(target)
        plan = plans.get(run_plan_id, project_id=project_id)
        project_id = plan.project_id
        repo = TrackerRepository(target)
        task = session.exec(
            select(TrackerTask).where(
                TrackerTask.project_id == project_id, TrackerTask.key == f"workflow-{run_plan_id}"
            )
        ).first()
        state = (task.metadata_json or {}).get("delivery", {}) if task else {}
        if task and (task.source_json or {}).get("run_plan_id") != run_plan_id:
            raise ValidationError("Workflow task does not match its stored run-plan link")
        if state and (state.get("run_plan_id"), state.get("controller_run_id")) != (
            run_plan_id,
            plan.run_id,
        ):
            raise ValidationError("Automatic delivery controller does not match the run plan")
        expected = False
        if task and state:
            snapshot = repo.get(project_id=project_id, task_key=task.key, include_graph=False)
            expected = any(
                isinstance(receipt, dict)
                and receipt.get("launch")
                and "exit_code" not in receipt
                and "result" not in receipt
                for ticket in snapshot.tickets
                for phase in ("delivery", "review")
                for receipt in [
                    (getattr(ticket, "completion_evidence_json", None) or {})
                    .get("automatic_delivery", {})
                    .get(phase)
                ]
            )
            expected = expected or bool(
                state.get("needs_attention")
                and state.get("cancellation", {}).get("status") == "stop_unconfirmed"
            )
        env = plans.abort(
            run_plan_id=run_plan_id, project_id=project_id, reason=reason, actor=actor
        )
        calls = cancel_task_invocations(project_id, task.key) if task else []
        if state:
            _update_delivery(
                repo,
                project_id,
                task.key,
                status="stopped",
                reason=reason or "Run aborted.",
                **(
                    {"needs_attention": True, "cancellation": {"status": "stop_unconfirmed"}}
                    if state.get("connection_id")
                    else {}
                ),
            )
            _log.warning(
                "delivery.aborted",
                project_id=project_id,
                task_id=task.id if task else None,
                run_id=state.get("controller_run_id"),
                mode=_delivery_mode(state),
                outcome="aborted",
                reason_code="run_aborted",
            )
    outcomes = [retire_invocation(call) for call in calls]
    retired = all(
        outcome == "prevented" or call.retired.wait(2)
        for call, outcome in zip(calls, outcomes, strict=True)
    )
    unconfirmed = "unconfirmed" in outcomes or not retired or (expected and not calls)
    cancellation = {
        "status": "stop_unconfirmed"
        if unconfirmed
        else "managed_stopped"
        if calls
        else "state_only",
        "invocation_count": len(calls),
        "stopped_count": outcomes.count("stopped"),
        "prevented_count": outcomes.count("prevented"),
        "external_sessions_terminated": False,
    }
    if state and state.get("connection_id"):
        with managed_launch_lock:
            session.expire_all()
            current = (_task(repo, project_id, task.key).metadata_json or {}).get("delivery", {})
            if current.get("handoff_id") == state.get("handoff_id"):
                _update_delivery(
                    repo,
                    project_id,
                    task.key,
                    cancellation=cancellation,
                    needs_attention=unconfirmed or bool(current.get("uncertain_invocation")),
                )
    if unconfirmed:
        raise ConflictError(
            "Run aborted, but managed process termination could not be confirmed. "
            "External sessions were not terminated.",
            data={
                "run_plan_id": run_plan_id,
                "status": "aborted",
                "cancellation": cancellation,
                "next_operations": ["runPlan.get", "runPlan.abort"],
            },
        )
    if scheduler is not None and state.get("job_ref"):
        with suppress(JobLookupError):
            scheduler.remove_job(state["job_ref"], jobstore="memory")
    bound_factory = _bound_session_factory(
        lambda: Session(session.get_bind()),
        principal,
        server_environment_id,
        trace_id=ctx.trace_id if ctx is not None else None,
        project_id=project_id,
    )
    if task and state.get("slot_reserved") and state.get("handoff_id"):
        # Only confirmed termination/prevention can free an aborted handoff's
        # slot. Native I/O stays outside the launch lock, and a newer handoff
        # must never be released by this abort's late confirmation.
        _release_delivery_slot(
            session_factory=bound_factory,
            project_id=project_id,
            task_key=task.key,
            handoff_id=state["handoff_id"],
        )
    if scheduler is not None:
        _request_delivery_drain(bound_factory, scheduler)
    return env, cancellation


def abort_audit_run(session, run_id, *, cascade=False, project_id=None, scheduler=None):
    """Keep legacy explicit audit abort adapters on the same workflow stop boundary."""
    from stackos.repositories.runs import RunRepository

    session, target = _session_target(session)
    runs = RunRepository(target)
    root = runs.get(run_id)
    if project_id is not None and root.project_id != project_id:
        raise ValidationError("Run does not belong to the project")
    targets = [root]
    if cascade:
        for target_run in targets:
            targets.extend(runs.children(target_run.id))
    for target_run in targets:
        plan = session.exec(select(RunPlan).where(RunPlan.run_id == target_run.id)).first()
        if plan and plan.status in {
            RunPlanStatus.DRAFT,
            RunPlanStatus.STARTED,
            RunPlanStatus.ABORTED,
        }:
            abort_run_plan(
                target,
                run_plan_id=plan.id,
                project_id=root.project_id,
                reason="run-aborted",
                scheduler=scheduler,
            )
    return runs.abort(run_id, cascade=cascade, project_id=project_id)


def _begin_manual_task_rejection(
    session: Session | ExecutionContext,
    *,
    project_id: int,
    task_key: str,
    reason: str,
    actor: str | None = None,
) -> tuple[Any, dict[str, Any], list[ActiveInvocation], bool]:
    """Reject a manual task and fence any active managed invocations on the caller session."""
    from stackos.repositories.project_access import user_principal

    session, target = _session_target(session)
    principal = user_principal(target)
    if principal is not None:
        actor = f"server-user:{principal.environment_id}:{principal.user_id}"
    with managed_launch_lock:
        repo = TrackerRepository(target)
        task = session.exec(
            select(TrackerTask).where(
                TrackerTask.project_id == project_id, TrackerTask.key == task_key
            )
        ).first()
        state = deepcopy((task.metadata_json or {}).get("delivery", {})) if task else {}
        expected = False
        if task and state:
            snapshot = repo.get(project_id=project_id, task_key=task.key, include_graph=False)
            expected = any(
                isinstance(receipt, dict)
                and receipt.get("launch")
                and "exit_code" not in receipt
                and "result" not in receipt
                for ticket in snapshot.tickets
                for phase in ("delivery", "review")
                for receipt in [
                    (getattr(ticket, "completion_evidence_json", None) or {})
                    .get("automatic_delivery", {})
                    .get(phase)
                ]
            )
            expected = expected or bool(
                state.get("needs_attention")
                and state.get("cancellation", {}).get("status") == "stop_unconfirmed"
            )
        env = repo.reject_task(
            project_id=project_id,
            task_key=task_key,
            run_plan_id=None,
            reason=reason,
            actor=actor,
            allow_workflow_reject=False,
        )
        calls = cancel_task_invocations(project_id, task_key)
        if state and (state.get("status") in {"queued", "running"} or calls or expected):
            _update_delivery(
                repo,
                project_id,
                task_key,
                status="stopped",
                reason=reason,
                **(
                    {"needs_attention": True, "cancellation": {"status": "stop_unconfirmed"}}
                    if state.get("connection_id")
                    else {}
                ),
            )
            _log.warning(
                "delivery.aborted",
                project_id=project_id,
                task_id=task.id if task else None,
                run_id=state.get("controller_run_id"),
                mode=_delivery_mode(state),
                outcome="aborted",
                reason_code="task_rejected",
            )
    return env, state, calls, expected


def _retire_cancelled_invocations(
    calls: list[ActiveInvocation], expected: bool
) -> tuple[dict[str, Any], bool]:
    """Retire cancelled invocations outside locks and return cancellation summary."""
    outcomes = [retire_invocation(call) for call in calls]
    retired = all(
        outcome == "prevented" or call.retired.wait(2)
        for call, outcome in zip(calls, outcomes, strict=True)
    )
    unconfirmed = "unconfirmed" in outcomes or not retired or (expected and not calls)
    cancellation = {
        "status": "stop_unconfirmed"
        if unconfirmed
        else "managed_stopped"
        if calls
        else "state_only",
        "invocation_count": len(calls),
        "stopped_count": outcomes.count("stopped"),
        "prevented_count": outcomes.count("prevented"),
        "external_sessions_terminated": False,
    }
    return cancellation, unconfirmed


def _finish_manual_task_rejection(
    session: Session | ExecutionContext,
    *,
    project_id: int,
    task_key: str,
    state: dict[str, Any],
    calls: list[ActiveInvocation],
    cancellation: dict[str, Any],
    unconfirmed: bool,
    scheduler: Any = None,
) -> None:
    """Persist cancellation confirmation, release slot reservation, and request drain."""
    from stackos.repositories.project_access import user_principal

    session, target = _session_target(session)
    ctx = target if isinstance(target, ExecutionContext) else None
    principal = user_principal(target)
    server_environment_id = session.info.get("server_environment_id")
    repo = TrackerRepository(target)
    if state and state.get("connection_id"):
        with managed_launch_lock:
            session.expire_all()
            current = (_task(repo, project_id, task_key).metadata_json or {}).get("delivery", {})
            if current.get("handoff_id") == state.get("handoff_id"):
                _update_delivery(
                    repo,
                    project_id,
                    task_key,
                    cancellation=cancellation,
                    needs_attention=unconfirmed or bool(current.get("uncertain_invocation")),
                )
    if unconfirmed:
        raise ConflictError(
            "Task rejected, but managed process termination could not be confirmed. "
            "External sessions were not terminated.",
            data={
                "task_key": task_key,
                "status": "aborted",
                "cancellation": cancellation,
                "next_operations": ["tracker.get", "tracker.rejectTask"],
            },
        )
    if scheduler is not None and state.get("job_ref"):
        with suppress(JobLookupError):
            scheduler.remove_job(state["job_ref"], jobstore="memory")
    if state.get("slot_reserved") and state.get("handoff_id"):
        with managed_launch_lock:
            session.expire_all()
            loaded = session.exec(
                select(TrackerTask).where(
                    TrackerTask.project_id == project_id, TrackerTask.key == task_key
                )
            ).first()
            current_state = (loaded.metadata_json or {}).get("delivery", {}) if loaded else {}
            if current_state.get("handoff_id") == state["handoff_id"] and current_state.get(
                "slot_reserved"
            ):
                _update_delivery(repo, project_id, task_key, slot_reserved=False)
    if scheduler is not None and (calls or state.get("slot_reserved") or state.get("job_ref")):
        bound_factory = _bound_session_factory(
            lambda: Session(session.get_bind()),
            principal,
            server_environment_id,
            trace_id=ctx.trace_id if ctx is not None else None,
            project_id=project_id,
        )
        _request_delivery_drain(bound_factory, scheduler)


def reject_manual_task_delivery(
    session: Session | ExecutionContext,
    *,
    project_id: int,
    task_key: str,
    reason: str,
    actor: str | None = None,
    scheduler: Any = None,
) -> Any:
    """Reject a manual tracker task and cancel/retire any active managed invocations."""
    _, target = _session_target(session)
    env, state, calls, expected = _begin_manual_task_rejection(
        target,
        project_id=project_id,
        task_key=task_key,
        reason=reason,
        actor=actor,
    )
    cancellation, unconfirmed = _retire_cancelled_invocations(calls, expected)
    _finish_manual_task_rejection(
        target,
        project_id=project_id,
        task_key=task_key,
        state=state,
        calls=calls,
        cancellation=cancellation,
        unconfirmed=unconfirmed,
        scheduler=scheduler,
    )
    return env


def _delivery_active(task, handoff_id, *, allow_completion=False):
    state = (task.metadata_json or {}).get("delivery", {})
    return (
        (
            task.status not in TERMINAL_TRACKER_STATUSES
            or (allow_completion and task.status == TrackerItemStatus.COMPLETE)
        )
        and state.get("handoff_id") == handoff_id
        and state.get("status") in {"queued", "running"}
        and not _upgrade_checkpoint(task, handoff_id)
    )


def _workflow_scope(repo, project_id, task, run_plan_id, step_id, *, starting=False):
    if (run_plan_id is None) != (step_id is None):
        raise ValidationError("run_plan_id and step_id must be provided together")
    if run_plan_id is None:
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


def _descendants(tickets, parent_key):
    keys = {parent_key}
    while True:
        expanded = keys | {t.key for t in tickets if t.parent_ticket_key in keys}
        if expanded == keys:
            return [t for t in tickets if t.key in keys and t.key != parent_key]
        keys = expanded


def _workflow_step(plans, state, ticket):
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


def _excluded_child(ticket, tickets_by_key):
    """Legacy/malformed markers remain obligations; scope is attachment-specific."""
    parent = tickets_by_key.get(ticket.parent_ticket_key)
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


def _select_work(repo, plans, project_id, task_key, state):
    """Activate containers through their owner; dispatch only executable work."""
    tickets = repo.get(project_id=project_id, task_key=task_key, include_graph=False).tickets
    tickets_by_key = {ticket.key: ticket for ticket in tickets}
    reconciliation = state.get("candidate_reconciliation", {})
    reconciled = tickets_by_key.get(reconciliation.get("ticket_key"))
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
    target = tickets_by_key.get(cursor.get("ticket_key"))
    if cursor.get("handoff_id") == state.get("handoff_id") and target and cursor.get("phase"):
        if target.status != TrackerItemStatus.IN_PROGRESS or target.blocked_by:
            raise ValidationError("Upgrade continuation prerequisites changed")
        step = _workflow_step(plans, state, target)
        if target.run_plan_step_id is not None:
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
    target = tickets_by_key.get(recovery.get("target", {}).get("ticket_key"))
    if target and (target.completion_evidence_json or {}).get("automatic_delivery", {}).get(
        "review_replacement_pending"
    ) == recovery.get("replacement_id"):
        if target.status != TrackerItemStatus.IN_PROGRESS or target.blocked_by:
            raise _replacement_error("prerequisites", "Replacement review prerequisites changed")
        if target.run_plan_step_id is not None:
            plan = plans.get(target.run_plan_id, project_id=project_id)
            if (
                next(s for s in plan.steps if s.id == target.run_plan_step_id).status
                != RunPlanStepStatus.RUNNING
            ):
                raise _replacement_error(
                    "prerequisites", "Replacement review attachment step is not running"
                )
        return target, None, False
    for ticket in repo.delivery_ready(project_id=project_id, task_key=task_key):
        step = _workflow_step(plans, state, ticket)
        children = _descendants(tickets, ticket.key)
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
                and not _excluded_child(child, tickets_by_key)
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
            plan = plans.get(ticket.run_plan_id, project_id=project_id)
            bound = next(s for s in plan.steps if s.id == ticket.run_plan_step_id)
            if bound.status != RunPlanStepStatus.RUNNING:
                continue
        if ticket.kind == TrackerTicketKind.GROUP:
            settled = all(
                child.status == TrackerItemStatus.COMPLETE or _excluded_child(child, tickets_by_key)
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


def _task(repo: TrackerRepository, project_id: int, task_key: str):
    tasks = repo.get(project_id=project_id, task_key=task_key, include_graph=False).tasks
    if not tasks:
        raise NotFoundError("tracker task not found", data={"task_key": task_key})
    return tasks[0]


def _update_delivery(repo, project_id, task_key, **changes) -> dict[str, Any]:
    task = _task(repo, project_id, task_key)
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


def _stop_context(code, *, ticket=None, phase=None, evidence=None, facts=None):
    refs = []
    if ticket is not None:
        ref = f"tracker-ticket:{ticket.project_id}:{ticket.id}"
        attempt = (evidence or {}).get("attempt")
        if type(attempt) is int and attempt > 0 and phase in {"delivery", "review"}:
            ref += f":attempt:{attempt}:{phase}"
        refs.append(ref)
    return TaskDeliveryStopContextOut(
        code=code,
        phase=phase,
        evidence_refs=refs,
        facts=facts or [],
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


def _no_ready_context(tickets, plans, state, project_id):
    """Explain the selector's current inputs without changing readiness or lifecycle."""
    by_key = {ticket.key: ticket for ticket in tickets}
    unfinished = [
        ticket
        for ticket in tickets
        if ticket.status != TrackerItemStatus.COMPLETE and not _excluded_child(ticket, by_key)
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
        step = _workflow_step(plans, state, ticket)
        if step or ticket.kind == TrackerTicketKind.GROUP:
            children = _descendants(tickets, ticket.key)
            if step:
                children = [
                    child
                    for child in tickets
                    if child.key != ticket.key
                    and (child in children or child.run_plan_step_id == step.id)
                ]
            contained |= any(child in unfinished for child in children)
        if ticket.run_plan_step_id is not None:
            plan = plans.get(ticket.run_plan_id, project_id=project_id)
            contained |= (
                next(s for s in plan.steps if s.id == ticket.run_plan_step_id).status
                != RunPlanStepStatus.RUNNING
            )
    if contained:
        facts.append("containment_wait")
    context = _stop_context("no_ready_work", facts=facts)
    context["evidence_refs"] = [f"tracker-ticket:{t.project_id}:{t.id}" for t in unfinished[:8]]
    return context


def _candidate_reconciliation_replay(previous, request):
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


def _prepare_candidate_reconciliation(session, repo, project_id, task, previous, request):
    """Revalidate a stopped legacy artifact delivery; retain its original reviewer."""
    from stackos.artifacts import redact_secret_text
    from stackos.host_mcp.service import invocation_timings

    _archive_directory(previous)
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
        or _workflow_step(RunPlanRepository(_session_target(session)[1]), previous, ticket)
        is not None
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
    outputs = _result_outputs(value.get("outputs", "{}"))
    backend = request["expected_backend_commit_sha"]
    if (
        outputs.get("commit_sha") != backend
        or evidence.get("candidate", {}).get("base_commit_sha") != backend
    ):
        raise ValidationError("Candidate reconciliation backend prerequisite changed")
    _candidate_commit(previous["project_dir"], backend, backend)
    candidate = archive_candidate(previous["project_dir"], request["candidate"])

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
    prior_outputs = _result_outputs(
        (prior[-1].get("delivery", {}).get("result") or {}).get("outputs", "{}")
    )
    prior_source = prior_outputs.get("source_archive")
    if not isinstance(prior_source, dict) or not all(
        prior_source.get(key) for key in ("path", "sha256")
    ):
        raise ValidationError("Rejected source archive identity is missing")
    if archive_source_digest(previous["project_dir"], candidate) == archive_source_digest(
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


def _replacement_error(code, message):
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


def _review_replacement_replay(previous, request):
    receipt = previous.get("review_replacement") or {}
    digest = sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
    if receipt.get("request_digest") == digest:
        return True
    if receipt.get("target") == {
        key: request[key] for key in ("ticket_key", "expected_attempt", "expected_review_thread_id")
    }:
        raise _replacement_error(
            "conflict", "This retired review already has a different replacement request"
        )
    return False


def _prepare_review_replacement(session, repo, project_id, task, previous, request):
    """Validate and stage one transition inside the existing admission transaction."""
    from stackos.artifacts import redact_secret_text
    from stackos.host_mcp.service import invocation_timings

    if previous.get("slot_reserved") or any(
        call["project_id"] == project_id and call.get("task_key") == task.key
        for call in invocation_timings()
    ):
        raise _replacement_error(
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
        or _workflow_step(RunPlanRepository(_session_target(session)[1]), previous, ticket)
        is not None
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
        raise _replacement_error(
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
        raise _replacement_error(
            "stale_target", "Stopped review attempt, native identity or candidate changed"
        )
    if previous.get("connection_id"):
        raise _replacement_error(
            "unsupported_connection",
            "Reviewer replacement is not supported for connected computers",
        )
    directory = previous["project_dir"]
    try:
        _candidate_commit(directory, candidate["commit_sha"], candidate.get("base_commit_sha"))
    except ValidationError as error:
        raise _replacement_error("candidate", str(error)) from None
    source = request.get("reviewer_source")
    settings = resolve_delivery_settings(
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
        raise _replacement_error(
            "route_changed", "Replacement must retain the admitted native route"
        )
    if source and reviewer.get("source_digest") != source["expected_digest"]:
        raise _replacement_error("stale_source", "Selected reviewer source digest changed")
    digest = sha256(json.dumps(reviewer, sort_keys=True).encode()).hexdigest()
    if digest != request["expected_reviewer_snapshot_digest"]:
        raise _replacement_error("stale_snapshot", "Current resolved reviewer snapshot changed")
    old_agent = retired["agent_snapshot"]
    if any(reviewer.get(key) != old_agent.get(key) for key in ("host_key", "provider", "profile")):
        raise _replacement_error(
            "execution_identity", "Replacement must preserve reviewer host, provider and profile"
        )
    writer = evidence["sessions"]["delivery"]
    if (reviewer["host_key"], reviewer["name"]) == (writer["host_key"], writer["agent"]):
        raise _replacement_error(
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
    _archive_attempt(evidence)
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


def _receipt(task_key: str, state: dict[str, Any]) -> dict[str, Any]:
    return {
        "task_key": task_key,
        "status": state["status"],
        "ticket_key": state.get("ticket_key"),
        "job_ref": state["job_ref"],
        "run_plan_id": state.get("run_plan_id"),
        "step_id": state.get("step_id"),
        **(
            {"candidate_reconciliation": state["candidate_reconciliation"]}
            if state.get("candidate_reconciliation")
            else {}
        ),
        **(
            {"review_replacement": state["review_replacement"]}
            if state.get("review_replacement")
            else {}
        ),
        **({"mcp_config_ref": state["mcp_config_ref"]} if state.get("mcp_config_ref") else {}),
        "recommended_tool": "tracker.get",
        "message": "Inspect this task with tracker.get, task_key and response_mode=raw.",
    }


def _archive_attempt(evidence: dict[str, Any]) -> None:
    if "delivery" in evidence or "review" in evidence:
        evidence.setdefault("attempts", []).append(
            {
                key: deepcopy(evidence[key])
                for key in (
                    "attempt",
                    "candidate",
                    "delivery",
                    "review",
                    "owned_work",
                    "repair_count",
                    "delivery_reused_from_attempt",
                )
                if key in evidence
            }
        )
    evidence.pop("delivery", None)
    evidence.pop("review", None)
    evidence.pop("delivery_reused_from_attempt", None)
    evidence["attempt"] = len(evidence.setdefault("attempts", [])) + 1


def _save_evidence(
    repo, project_id, ticket_key, evidence, *, accepted=False, _commit=True, **patch
) -> None:
    ticket = repo.brief(project_id=project_id, ticket_key=ticket_key).ticket
    repo.update_ticket(
        project_id=project_id,
        ticket_key=ticket_key,
        patch_json={
            "completion_evidence_json": {
                **(ticket.completion_evidence_json or {}),
                "automatic_delivery": evidence,
            },
            **patch,
        },
        actor=ACTOR,
        commit=False,
    )
    _refresh_runtime_evidence(
        repo, project_id, ticket.task_key, ticket_key, evidence, accepted=accepted
    )
    if _commit:
        repo._s.commit()
    else:
        repo._s.flush()


def _runtime_checkpoint(session, task, state, evidence, *, phase):
    """Future handoffs opt in at their existing admission/phase writer only."""
    if state.get("connection_id"):
        # Native process/source identity lives on the connected computer. Keep
        # its existing explicit reconciliation instead of inspecting server Git.
        return None
    return {
        "schema_version": 1,
        "kind": "runtime",
        "handoff_id": state["handoff_id"],
        "admission_id": state["admission_id"],
        "ticket_key": state.get("ticket_key"),
        "phase": phase,
        "attempt": evidence.get("attempt"),
        "settings_digest": _upgrade_settings_digest(state),
        "authority_digest": _upgrade_authority_digest(session, task, state),
        "evidence_digest": _upgrade_evidence_digest(evidence),
        "worktree_snapshot": _worktree_snapshot(state["project_dir"])
        if _baseline(state["project_dir"])
        else None,
        "launch_baseline_clean": evidence.get("launch_baseline_clean"),
        "native_never_spawned": phase is None,
    }


def _refresh_runtime_evidence(repo, project_id, task_key, ticket_key, evidence, *, accepted=False):
    task = _task(repo, project_id, task_key)
    metadata = deepcopy(task.metadata_json or {})
    intent = metadata.get("delivery", {}).get("continuation_intent")
    if not accepted and not _delivery_active(task, metadata.get("delivery", {}).get("handoff_id")):
        return  # Retired callbacks cannot rewrite an explicit stop's task state.
    if intent and intent.get("ticket_key") == ticket_key:
        if accepted and task.status not in TERMINAL_TRACKER_STATUSES:
            # Canonical acceptance advances authority/source state (including
            # completed mirror steps). Capture that cursor, never replay its
            # successful producer after loss between controller calls.
            intent = _runtime_checkpoint(repo._s, task, metadata["delivery"], evidence, phase=None)
            metadata["delivery"]["continuation_intent"] = intent
        elif accepted:
            intent.update(status="settled", phase=None)
        intent["evidence_digest"] = _upgrade_evidence_digest(evidence)
        repo.update_task(
            project_id=project_id,
            task_key=task_key,
            patch_json={"metadata_json": metadata},
            actor=ACTOR,
            commit=False,
        )


def _validate_start_placement(task, *, workflow: bool) -> None:
    """Check canonical placement before a queued snapshot can change projection.

    A running workflow step has its own validated launch scope. Explicit retained-
    handoff recovery may also carry prior invocation history. The caller checks
    that scope and freezes prepared agents without resetting lifecycle or history.
    """
    if task.status not in {TrackerItemStatus.NOT_STARTED, TrackerItemStatus.IN_PROGRESS}:
        raise ValidationError("Task must be open before starting delivery")
    column = task_column(task)
    retained = TaskDeliveryStateOut.from_metadata(task.metadata_json)
    if column == "todo" or (
        column in {"stopped", "in-progress"}
        and (workflow or (retained is not None and retained.status in {"stopped", "complete"}))
    ):
        return
    raise ValidationError(
        "Fresh automatic delivery requires a prepared Todo task. "
        "Place Backlog work in Todo before an explicit handoff; manually active work stays manual.",
        data={"board_column": column, "next_operations": ["tracker.get", "tracker.placeTask"]},
    )


def start_delivery(
    *,
    session: Session | ExecutionContext,
    session_factory: Callable[[], Session],
    scheduler: BaseScheduler,
    project_id: int,
    task_key: str,
    project_dir: str | None = None,
    connection_id: str | None = None,
    base_commit_sha: str | None = None,
    local_invocations=None,
    host_key: str | None = None,
    delivery_agent: dict[str, Any] | None = None,
    review_agent: dict[str, Any] | None = None,
    run_plan_id: int | None = None,
    step_id: str | None = None,
    agent_assignments: Mapping[str, str] | None = None,
    controller_run_id: int | None = None,
    mcp_config_ref: dict[str, str] | None = None,
    agents: Mapping[str, dict[str, Any]] | None = None,
    replace_review: dict[str, Any] | None = None,
    reconcile_candidate: dict[str, Any] | None = None,
    _resolved_settings: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Freeze handoff settings; schedules may retain their internal preflight snapshot.

    _resolved_settings is daemon-internal and absent from operation input schemas.
    It carries source settings already validated for this project and directory.
    """
    session, target = _session_target(session)
    repo = TrackerRepository(target)
    task = _task(repo, project_id, task_key)
    previous = (task.metadata_json or {}).get("delivery", {})
    replaying = False
    if reconcile_candidate is not None:
        from stackos.operations.tracker.schemas import CandidateReconciliation

        _archive_directory(
            previous
            if previous.get("connection_id")
            else {"connection_id": connection_id, "project_dir": project_dir}
        )
        if (
            replace_review is not None
            or _resolved_settings is not None
            or any(
                value is not None
                for value in (host_key, delivery_agent, review_agent, agents, agent_assignments)
            )
        ):
            raise ValidationError("Candidate reconciliation cannot override execution settings")
        reconcile_candidate = CandidateReconciliation.model_validate(
            reconcile_candidate
        ).model_dump(exclude_none=True)
        if (previous.get("run_plan_id"), previous.get("step_id")) != (run_plan_id, step_id):
            raise ValidationError(
                "Candidate reconciliation must retain the admitted workflow scope"
            )
        if controller_run_id is not None and previous.get("controller_run_id") != controller_run_id:
            raise ValidationError("Candidate reconciliation controller run changed")
        replaying = _candidate_reconciliation_replay(previous, reconcile_candidate)
    if replace_review is not None:
        from stackos.operations.tracker.schemas import ReviewReplacement

        if _resolved_settings is not None or any(
            value is not None
            for value in (
                host_key,
                delivery_agent,
                review_agent,
                agents,
                agent_assignments,
            )
        ):
            raise _replacement_error(
                "settings_override", "Review replacement cannot override execution settings"
            )
        replace_review = ReviewReplacement.model_validate(replace_review).model_dump(
            exclude_none=True
        )
        if (previous.get("run_plan_id"), previous.get("step_id")) != (run_plan_id, step_id):
            raise _replacement_error("scope", "Replacement must retain its admitted workflow scope")
        if controller_run_id is not None and previous.get("controller_run_id") != controller_run_id:
            raise _replacement_error("scope", "Replacement controller run changed")
        replaying = _review_replacement_replay(previous, replace_review)
    if not replaying:
        _workflow_scope(repo, project_id, task, run_plan_id, step_id)
    plan = (
        RunPlanRepository(target).get(run_plan_id, project_id=project_id) if run_plan_id else None
    )
    setup_request_id = (plan.metadata_json or {}).get("project_setup_request_id") if plan else None
    if setup_request_id:
        from stackos.project_setup_workflow import read_admission

        assert plan is not None
        read_admission(
            session,
            project_id=project_id,
            request_id=setup_request_id,
            run_plan_id=plan.id,
            task_id=task.id,
        )
        if plan.template_key != "core.project-setup":
            raise ValidationError("Setup bootstrap requires the packaged control workflow")
        if previous.get("agents"):
            if any(
                value is not None
                for value in (
                    agents,
                    delivery_agent,
                    review_agent,
                    host_key,
                    _resolved_settings,
                )
            ):
                raise ValidationError("Setup continuation retains its admitted role settings")
            _resolved_settings = {
                key: deepcopy(previous[key])
                for key in (
                    "project_dir",
                    "host_key",
                    "agents",
                    "mcp_config_ref",
                    "mcp_route_identities",
                )
                if key in previous
            }
            _resolved_settings["project_id"] = project_id
            agent_assignments = previous.get("agent_assignments", {})
    if plan and controller_run_id is not None and controller_run_id != plan.run_id:
        raise ValidationError("Delivery controller run does not match the workflow plan")
    if plan and not replaying:
        RunPlanRepository(target).validate_delivery_controller(
            run_plan_id=plan.id, project_id=project_id, run_id=plan.run_id
        )
    if (project_dir is None) == (connection_id is None):
        raise ValidationError("select exactly one local directory or connected computer")
    directory = Path(project_dir).expanduser().resolve() if project_dir else None
    if directory is not None and not directory.is_dir():
        raise ValidationError("project_dir must be an existing working directory")
    previous = (task.metadata_json or {}).get("delivery", {})
    if previous.get("uncertain_invocation") or previous.get("needs_attention"):
        raise ConflictError("Invocation outcome needs manual reconciliation before admission")
    if connection_id:
        from stackos.repositories.workspaces import LocalRuntimeConnectionRepository

        row = LocalRuntimeConnectionRepository(target).owned(project_id, connection_id)
        if LocalRuntimeConnectionRepository.public(row)["status"] != "authorized":
            raise ValidationError("Computer authorization unavailable")
        if local_invocations is None:
            raise ValidationError("Connected delivery requires the server invocation exchange")
        scheduler.local_invocations = local_invocations
        local_invocations.require_available(row)
        if previous and previous.get("connection_id") != connection_id:
            raise ValidationError("Task delivery must retain its connected computer")
        if mcp_config_ref is not None:
            raise ValidationError("Connected computer MCP configuration stays local")
    else:
        assert directory is not None
        _retain_directory(previous, directory)
        _require_delivery_directory(session, task, directory, _admission_id(scheduler))
    # Omission on rehandoff preserves the frozen route, including its digest.
    mcp_config_ref = mcp_config_ref or previous.get("mcp_config_ref")
    if mcp_config_ref is not None:
        from stackos.host_mcp.toml_config import mcp_config_identity

        try:
            mcp_config_ref = mcp_config_identity(mcp_config_ref)
        except ValueError as route_error:
            raise ValidationError(str(route_error)) from None
    _retain_mcp_config(previous, mcp_config_ref)
    if previous.get("project_dir"):
        directory = Path(previous["project_dir"])
    if replace_review is not None or reconcile_candidate is not None:
        with managed_launch_lock:
            state, queued = _queue_delivery(
                session,
                repo,
                project_id,
                task_key,
                status="queued",
                admission_id=_admission_id(scheduler),
                slot_reserved=False,
                project_dir=str(directory),
                mcp_config_ref=mcp_config_ref,
                run_plan_id=run_plan_id,
                step_id=step_id,
                replace_review=replace_review,
                reconcile_candidate=reconcile_candidate,
            )
        if queued:
            drain_delivery(session_factory=session_factory, scheduler=scheduler)
        return _receipt(task_key, state)
    if previous.get("status") in {"queued", "running"}:
        if (previous.get("run_plan_id"), previous.get("step_id")) != (run_plan_id, step_id):
            raise ValidationError("Task already has automatic delivery for a different scope")
        return _receipt(task_key, previous)
    _retain_reservation(previous, _admission_id(scheduler))
    _workflow_scope(repo, project_id, task, run_plan_id, step_id, starting=True)
    _validate_start_placement(task, workflow=run_plan_id is not None)
    snapshot = repo.get(project_id=project_id, task_key=task_key, include_graph=False)
    tickets_by_key = {ticket.key: ticket for ticket in snapshot.tickets}
    excluded_keys = {
        ticket.key for ticket in snapshot.tickets if _excluded_child(ticket, tickets_by_key)
    }
    retained_agents = None
    saved_agents = previous.get("agents") or {
        role: previous[role] for role in ("delivery_agent", "review_agent") if previous.get(role)
    }
    if (
        previous.get("status") == "stopped"
        and not setup_request_id
        and previous.get("handoff_id")
        and previous.get("job_ref")
        == f"task-delivery:{project_id}:{task.id}:{previous['handoff_id']}"
        and any(
            agent.get("host_key", previous.get("host_key")) == "codex"
            and not agent.get("source_ref")
            for agent in saved_agents.values()
        )
    ):
        # A pre-upgrade task was already admitted. Preserve its whole selection,
        # including untouched tickets; this is not fresh inline Codex admission.
        if (
            _resolved_settings is not None
            or (host_key is not None and host_key != previous.get("host_key"))
            or run_plan_id != previous.get("run_plan_id")
        ):
            raise ValidationError("Task delivery must retain its admitted execution scope")
        supplied = list((agents or {}).items())
        for role, override in (("delivery_agent", delivery_agent), ("review_agent", review_agent)):
            if override is not None:
                supplied.append((role, override))
        if any(
            role not in saved_agents
            or any(
                key != "execution_requirements" and saved_agents[role].get(key) != value
                for key, value in override.items()
            )
            for role, override in supplied
        ) or any(
            (previous.get("agent_assignments") or {}).get(key) != role
            for key, role in (agent_assignments or {}).items()
        ):
            raise ValidationError("Task delivery must retain its admitted agent selection")
        retained_agents = deepcopy(saved_agents)
        current_defaults = repo.delivery_defaults(project_id=project_id)
        for role, agent in retained_agents.items():
            current = _delivery_role_defaults(current_defaults, role)
            for supplied_role, override in supplied:
                if supplied_role == role:
                    current = {**current, **override}
            if "execution_requirements" in current:
                # Current obligations do not refresh the admitted native selection.
                agent["execution_requirements"] = current["execution_requirements"]
        host_key = previous["host_key"]
        agents = retained_agents
        delivery_agent = review_agent = None
        agent_assignments = previous.get("agent_assignments") or {}
    mirror_keys = (
        {workflow_step_ticket_key(plan.id, step.step_id) for step in plan.steps} if plan else set()
    )
    ordinary = [
        ticket
        for ticket in snapshot.tickets
        if ticket.key not in mirror_keys
        and ticket.key not in excluded_keys
        and ticket.kind == TrackerTicketKind.TICKET
        and ticket.status != TrackerItemStatus.COMPLETE
    ]
    assignments = dict(agent_assignments or {})
    declared = (plan.template_snapshot_json or {}).get("agent_requirements", []) if plan else []
    selected_roles = None
    defaults = (
        {"agents": retained_agents}
        if retained_agents is not None
        else repo.delivery_defaults(project_id=project_id)
    )
    if declared:
        assert plan is not None
        declared_roles = {requirement["role"] for requirement in declared}
        if agents and set(agents) - declared_roles - {"delivery_agent", "review_agent"}:
            raise ValidationError("Selected agents must bind declared workflow roles")
    if ordinary or declared:
        # Resolve the roles admitted work needs, independent of selection argument form.
        selected_roles = set(assignments.values())
        if ordinary:
            if any(
                (
                    _delivery_role_defaults(defaults, "review_agent"),
                    review_agent,
                    (agents or {}).get("review_agent"),
                )
            ):
                selected_roles.add("review_agent")
            # Missing reviewer bindings still reject at the independent-review guard below.
            selected_roles.update(
                assignments.get(ticket.key, "delivery_agent") for ticket in ordinary
            )
        if plan:
            available_roles = set(defaults.get("agents") or {}) | set(agents or {})
            for step in plan.steps:
                if step.status in {RunPlanStepStatus.SUCCESS, RunPlanStepStatus.SKIPPED}:
                    continue
                key = workflow_step_ticket_key(plan.id, step.step_id)
                explicit = assignments.get(key) or (step.metadata_json or {}).get(
                    "agent_assignment"
                )
                if explicit:
                    selected_roles.add(explicit)
                elif declared:
                    selected_roles.update(
                        req["role"]
                        for req in declared
                        if (req.get("requirement") == "required" or req["role"] in available_roles)
                        and (
                            not req.get("applies_to_steps")
                            or step.step_id in req["applies_to_steps"]
                        )
                    )
                else:
                    selected_roles.add("delivery_agent")
    if _resolved_settings is None:
        settings = resolve_delivery_settings(
            session,
            project_id=project_id,
            project_dir=str(directory) if directory is not None else None,
            host_key=host_key,
            delivery_agent=delivery_agent,
            review_agent=review_agent,
            agents=agents,
            role_keys=selected_roles,
            mcp_config_ref=mcp_config_ref,
            _retained_agents=retained_agents,
            _defer_requirements_to_tickets=True,
            _verify_native_routes=bool(
                not previous.get("project_dir") or previous.get("mcp_route_identities")
            ),
        )
    else:
        if _resolved_settings.get("project_id") != project_id or _resolved_settings.get(
            "project_dir"
        ) != (str(directory) if directory is not None else None):
            raise ValidationError("Preflight settings must match the handoff project and directory")
        settings = deepcopy(_resolved_settings)
        if selected_roles is not None:
            if selected_roles - settings["agents"].keys():
                raise ValidationError("Preflight settings have no selected workflow role binding")
            settings["agents"] = {
                role: agent for role, agent in settings["agents"].items() if role in selected_roles
            }
    host_key = settings["host_key"]
    mcp_config_ref = settings.get("mcp_config_ref")
    resolved = settings["agents"]
    route_identities = settings.get("mcp_route_identities", {})
    if (
        previous.get("mcp_route_identities")
        and previous["mcp_route_identities"] != route_identities
    ):
        raise ValidationError("Task delivery must retain its frozen native MCP routes")
    if ordinary:
        if "review_agent" not in resolved:
            raise ValidationError("Ordinary tickets require an independent review_agent binding")
        # Workflow aliases of the reviewer are not ordinary implementation workers.
        # Compare only the native identities that will actually deliver these tickets.
        for role in {assignments.get(ticket.key, "delivery_agent") for ticket in ordinary}:
            if role not in resolved:
                raise _assignment_error(None, role, "missing_role_binding")
            agent = resolved[role]
            if role != "review_agent" and (agent["host_key"], agent["name"]) == (
                resolved["review_agent"]["host_key"],
                resolved["review_agent"]["name"],
            ):
                raise ValidationError("Ordinary delivery and review identities must be independent")
    if plan:
        declared_roles = {requirement["role"] for requirement in declared}
        if declared_roles and set(resolved) - declared_roles - {"delivery_agent", "review_agent"}:
            raise ValidationError("Selected agents must bind declared workflow roles")
        pending_steps = {
            step.step_id: (step.metadata_json or {}).get("agent_assignment")
            for step in plan.steps
            if step.status not in {RunPlanStepStatus.SUCCESS, RunPlanStepStatus.SKIPPED}
        }
        selected_steps = workflow_agent_assignments(
            requirements=declared,
            steps=pending_steps,
            selected_roles=set(resolved),
            assignments={
                step: assignments[key]
                for step in pending_steps
                if (key := workflow_step_ticket_key(plan.id, step)) in assignments
            },
        )
        assignments.update(
            (workflow_step_ticket_key(plan.id, step), role) for step, role in selected_steps.items()
        )
    for ticket in ordinary:
        assignments.setdefault(ticket.key, "delivery_agent")
        if assignments[ticket.key] == "review_agent":
            raise ValidationError("An ordinary ticket cannot be delivered by its reviewer")
    keys = {ticket.key for ticket in snapshot.tickets}
    _validate_agent_assignments(resolved, assignments, keys)
    for ticket in snapshot.tickets:
        if ticket.status == TrackerItemStatus.COMPLETE or ticket.key in excluded_keys:
            continue
        ticket_role = assignments.get(ticket.key)
        if ticket_role is not None:
            assert isinstance(ticket, TrackerTicketOut)
            _validate_ticket_execution(
                resolved,
                ticket_role,
                (ticket.completion_evidence_json or {}).get("automatic_delivery", {}),
                workflow=ticket.key in mirror_keys,
            )
    state, queued = _queue_delivery(
        session,
        repo,
        project_id,
        task_key,
        status="queued",
        admission_id=_admission_id(scheduler),
        slot_reserved=False,
        ticket_key=None,
        reason=None,
        project_dir=str(directory) if directory is not None else None,
        **(
            {"connection_id": connection_id, "base_commit_sha": base_commit_sha}
            if connection_id
            else {}
        ),
        **({"mcp_config_ref": mcp_config_ref} if mcp_config_ref is not None else {}),
        **({"mcp_route_identities": route_identities} if route_identities else {}),
        host_key=host_key,
        agents=resolved,
        **{
            role: agent
            for role, agent in resolved.items()
            if role in {"delivery_agent", "review_agent"}
        },
        run_plan_id=run_plan_id,
        step_id=step_id,
        agent_assignments=assignments,
        controller_run_id=plan.run_id if plan else None,
    )
    if not queued:
        return _receipt(task_key, state)
    with managed_launch_lock:
        session.expire_all()
        if not _delivery_active(_task(repo, project_id, task_key), state["handoff_id"]):
            return _receipt(task_key, {**state, "status": "stopped"})
    drain_delivery(session_factory=session_factory, scheduler=scheduler)
    with managed_launch_lock:
        session.expire_all()
        task = _task(repo, project_id, task_key)
        if not _delivery_active(task, state["handoff_id"]):
            with suppress(JobLookupError):
                scheduler.remove_job(state["job_ref"], jobstore="memory")
            current = (task.metadata_json or {}).get("delivery", {})
            state = (
                current
                if current.get("handoff_id") == state["handoff_id"]
                else {**state, "status": "stopped"}
            )
    return _receipt(task_key, state)


def _record_native_session(
    session_factory: Callable[[], Session],
    call: ActiveInvocation,
    *,
    handoff_id: str,
    evidence: dict[str, Any],
    identity: dict[str, Any],
    session_snapshot: dict[str, Any],
) -> None:
    """Commit the announced identity only into this still-owned phase receipt."""
    phase = call.scope.phase
    task_key, ticket_key = call.scope.task_key, call.scope.ticket_key
    if task_key is None or ticket_key is None or phase is None:
        raise ValidationError("Native session persistence requires a task phase")
    with managed_launch_lock, session_factory() as session, ExitStack() as transition_stack:
        _, target = _session_target(session)
        if isinstance(target, ExecutionContext):
            transition_stack.enter_context(
                bind_execution_context(
                    _detached_delivery_ctx(target, project_id=call.scope.project_id)
                )
            )
        repo = TrackerRepository(target)
        task = _task(repo, call.scope.project_id, task_key)
        ticket = repo.brief(project_id=call.scope.project_id, ticket_key=ticket_key).ticket
        automatic = deepcopy((ticket.completion_evidence_json or {}).get("automatic_delivery", {}))
        receipt = automatic.get(phase)
        expected = evidence.get(phase, {})
        if (
            call.finished
            or call.cancelled.is_set()
            or not call.thread_id
            or not _delivery_active(task, handoff_id)
            or (task.metadata_json or {}).get("delivery", {}).get("ticket_key") != ticket.key
            or ticket.task_key != call.scope.task_key
            or ticket.status != TrackerItemStatus.IN_PROGRESS
            or phase not in {"delivery", "review"}
            or automatic.get("attempt") != call.scope.attempt
            or call.scope.agent != identity["agent"]
            or call.host_key != identity["host_key"]
            or not isinstance(receipt, dict)
            or any(key in receipt for key in ("exit_code", "result", "finished_at"))
            or receipt.get("execution", {}).get("invocation_id") != call.invocation_id
            or receipt.get("launch") != expected.get("launch")
            or receipt.get("occurrence") != expected.get("occurrence")
        ):
            raise ValidationError("Native session persistence lost current phase ownership")
        retained = {**identity, "thread_id": call.thread_id, **session_snapshot}
        sessions = automatic.setdefault("sessions", {})
        previous = sessions.get(phase)
        other = sessions.get("review" if phase == "delivery" else "delivery")
        if (
            (previous is not None and previous != retained)
            or (
                other
                and other["host_key"] == call.host_key
                and other["thread_id"] == call.thread_id
            )
            or any(
                item.get("session", {}).get("host_key") == call.host_key
                and item.get("session", {}).get("thread_id") == call.thread_id
                for item in automatic.get("review_replacements", [])
            )
        ):
            raise ValidationError("Native session persistence identity mismatch")
        sessions[phase] = retained
        _save_evidence(repo, call.scope.project_id, ticket.key, automatic)
        # Keep the controller's eventual terminal write consistent with the
        # independent committed receipt, including its exception path.
        evidence.setdefault("sessions", {})[phase] = deepcopy(retained)


def _retain_account_interruption(automatic: dict[str, Any], call: ActiveInvocation) -> None:
    """Replace only the exact retired predecessor in this same assignment."""
    phase = call.scope.phase
    receipt = automatic.get(phase or "")
    native = automatic.get("sessions", {}).get(phase, {})
    if (
        call.restart_of
        and automatic.get("attempt") == call.scope.attempt
        and isinstance(receipt, dict)
        and receipt.get("execution", {}).get("invocation_id") == call.restart_of
        and receipt.get("launch", {}).get("host_key") == call.host_key
        and native.get("thread_id")
        and "finished_at" in receipt
        and "exit_code" not in receipt
        and "result" not in receipt
    ):
        automatic.setdefault("account_interruptions", []).append(
            {"attempt": call.scope.attempt, "phase": phase, "receipt": deepcopy(receipt)}
        )
        receipt.pop("finished_at", None)
        receipt.pop("usage", None)
        receipt["launch"] = {
            **receipt["launch"],
            "started_at": call.started_at,
            "resume_thread_id": native["thread_id"],
        }
        receipt["execution"] = call.projection()


def _record_execution_transition(
    session_factory: Callable[[], Session],
    call: ActiveInvocation,
    active: bool,
    *,
    handoff_id: str | None = None,
    process_only: bool = False,
) -> None:
    assert call.scope.ticket_key is not None  # This callback belongs only to task delivery.
    assert call.scope.task_key is not None
    with managed_launch_lock, session_factory() as session, ExitStack() as transition_stack:
        _, target = _session_target(session)
        if isinstance(target, ExecutionContext):
            transition_stack.enter_context(
                bind_execution_context(
                    _detached_delivery_ctx(target, project_id=call.scope.project_id)
                )
            )
        if call.scope.phase is not None:
            repo = TrackerRepository(target)
            task = _task(repo, call.scope.project_id, call.scope.task_key)
            if (
                handoff_id is not None
                and (task.metadata_json or {}).get("delivery", {}).get("handoff_id") != handoff_id
            ):
                if process_only:
                    raise ValidationError("Native process persistence lost current handoff")
                return
            ticket = repo.brief(
                project_id=call.scope.project_id, ticket_key=call.scope.ticket_key
            ).ticket
            completion = deepcopy(ticket.completion_evidence_json or {})
            automatic = completion.get("automatic_delivery", {})
            if active:
                _retain_account_interruption(automatic, call)
            receipt = automatic.get(call.scope.phase)
            if (
                automatic.get("attempt") == call.scope.attempt
                and isinstance(receipt, dict)
                and "exit_code" not in receipt
                and "result" not in receipt
                and (
                    receipt.get("execution", {}).get("invocation_id") == call.invocation_id
                    or (active and "execution" not in receipt)
                )
            ):
                # Persist actual identity and bounded observations, never an outcome.
                # Native result and candidate validation continue below unchanged.
                receipt["execution"] = call.projection()
                if not active:
                    receipt["finished_at"] = call.finished_at
                if call.usage is not None:
                    receipt["usage"] = deepcopy(call.usage)
                elif not active:
                    receipt.pop("usage", None)
                repo.update_ticket(
                    project_id=call.scope.project_id,
                    ticket_key=call.scope.ticket_key,
                    patch_json={"completion_evidence_json": completion},
                    actor=ACTOR,
                    commit=False,
                )
                _refresh_runtime_evidence(
                    repo, call.scope.project_id, call.scope.task_key, ticket.key, automatic
                )
            elif process_only:
                raise ValidationError("Native process persistence lost current phase receipt")
        if process_only:
            session.commit()
        else:
            record_execution_change(session, call, active)


def run_delivery(
    *,
    session_factory: Callable[[], Session],
    project_id: int,
    task_key: str,
    handoff_id: str,
    scheduler: BaseScheduler | None = None,
    local_invocations=None,
) -> None:
    with ExitStack() as ctx_stack:
        session_ctx_bound = False
        active_ctx = current_execution_context()
        if active_ctx is not None:
            ctx_stack.enter_context(
                bind_execution_context(_detached_delivery_ctx(active_ctx, project_id=project_id))
            )

        def _bind_from_session(session: Session) -> ExecutionContext | Session:
            nonlocal session_ctx_bound
            _, target = _session_target(session)
            if isinstance(target, ExecutionContext) and not session_ctx_bound:
                ctx_stack.enter_context(
                    bind_execution_context(_detached_delivery_ctx(target, project_id=project_id))
                )
                session_ctx_bound = True
            return target

        _run_delivery_body(
            session_factory=session_factory,
            project_id=project_id,
            task_key=task_key,
            handoff_id=handoff_id,
            scheduler=scheduler,
            local_invocations=local_invocations,
            bind_from_session=_bind_from_session,
        )


def _run_delivery_body(
    *,
    session_factory: Callable[[], Session],
    project_id: int,
    task_key: str,
    handoff_id: str,
    scheduler: BaseScheduler | None = None,
    local_invocations=None,
    bind_from_session: Callable[[Session], ExecutionContext | Session],
) -> None:
    cancellation: Event | None = None

    def invocation_cancelled() -> bool:
        return cancellation is not None and cancellation.is_set()

    def launch_allowed() -> bool:
        with session_factory() as session:
            from stackos.db.models import Project

            target = bind_from_session(session)
            project = session.get(Project, project_id)
            if project is None or project.cleanup_json is not None:
                return False
            repo = TrackerRepository(target)
            return not invocation_cancelled() and _delivery_active(
                _task(repo, project_id, task_key), handoff_id
            )

    def execution_changed(call: ActiveInvocation, active: bool) -> None:
        nonlocal cancellation
        if active:
            _retain_account_interruption(evidence, call)
        receipt = evidence.get(call.scope.phase or "")
        if isinstance(receipt, dict) and (
            receipt.get("execution", {}).get("invocation_id") not in {None, call.invocation_id}
            or (not active and "execution" not in receipt)
        ):
            return  # A late predecessor callback cannot own a reporting continuation.
        # Keep the original native fence after its registry/readers retire. A
        # canonical reopen authorizes new work, never this cancelled return.
        cancellation = call.cancelled
        if (
            call.scope.phase is not None
            and call.scope.ticket_key == ticket_key
            and call.scope.attempt == evidence.get("attempt")
        ):
            receipt = evidence.get(call.scope.phase)
            if isinstance(receipt, dict):
                receipt["execution"] = call.projection()
                if not active:
                    receipt["finished_at"] = call.finished_at
                if call.usage is not None:
                    receipt["usage"] = deepcopy(call.usage)
                elif not active:
                    receipt.pop("usage", None)
        _record_execution_transition(session_factory, call, active, handoff_id=handoff_id)

    ticket_key = None
    evidence: dict[str, Any] = {}
    phase = None
    failure_code = "unknown"
    delivery_started_logged = False
    last_state: dict[str, Any] = {}

    def _log_agent_completed(
        task_id_val: int | None,
        state_val: Mapping[str, Any],
        phase_val: str | None,
        attempt_val: Any,
        exit_code_val: int | None,
        outcome_val: str,
        duration_ms_val: int,
    ) -> None:
        _log.info(
            "delivery.agent.completed",
            project_id=project_id,
            task_id=task_id_val,
            run_id=state_val.get("controller_run_id"),
            role="review" if phase_val == "review" else "delivery",
            attempt=attempt_val,
            exit_code=exit_code_val,
            outcome=outcome_val,
            duration_ms=duration_ms_val,
        )

    try:
        while True:
            with managed_launch_lock, session_factory() as session:
                target = bind_from_session(session)
                repo = TrackerRepository(target)
                task = _task(repo, project_id, task_key)
                if invocation_cancelled() or not _delivery_active(
                    task, handoff_id, allow_completion=True
                ):
                    return
                state = (task.metadata_json or {})["delivery"]
                last_state = state
                runtime_cursor = state.get("runtime_continuation") or {}
                if runtime_cursor.get("handoff_id") == handoff_id:
                    _validate_upgrade_checkpoint(
                        session, task, state, state["continuation_intent"], consumed=True
                    )
                cursor = state.get("upgrade_continuation") or {}
                if cursor.get("handoff_id") == handoff_id:
                    checkpoint = deepcopy(state["upgrade_checkpoint"])
                    try:
                        _validate_upgrade_checkpoint(
                            session, task, state, checkpoint, consumed=True
                        )
                    except (ValidationError, NotFoundError, ConflictError, OSError) as error:
                        checkpoint.update(status="held", issues=[str(error)])
                        _checkpoint_task(session, task, checkpoint)
                        session.commit()
                        _update_delivery(
                            repo, project_id, task_key, status="stopped", reason=str(error)
                        )
                        _log.warning(
                            "delivery.stopped",
                            project_id=project_id,
                            task_id=task.id,
                            run_id=state.get("controller_run_id"),
                            mode=_delivery_mode(state),
                            outcome="stopped",
                            reason_code="upgrade_checkpoint_held",
                            error_type=type(error).__name__,
                        )
                        return
                snapshot = repo.get(project_id=project_id, task_key=task_key, include_graph=False)
                tickets_by_key = {t.key: t for t in snapshot.tickets}
                if snapshot.tickets and all(
                    t.status == TrackerItemStatus.COMPLETE or _excluded_child(t, tickets_by_key)
                    for t in snapshot.tickets
                ):
                    _update_delivery(
                        repo, project_id, task_key, status="complete", ticket_key=None, reason=None
                    )
                    _log.info(
                        "delivery.completed",
                        project_id=project_id,
                        task_id=task.id,
                        run_id=state.get("controller_run_id"),
                        mode=_delivery_mode(state),
                        outcome="complete",
                    )
                    return
                if task.status == TrackerItemStatus.COMPLETE:
                    return  # Completion permits controller closeout only, never native dispatch.
                _workflow_scope(
                    repo, project_id, task, state.get("run_plan_id"), state.get("step_id")
                )
                plans = RunPlanRepository(target)
                if state.get("run_plan_id"):
                    plans.validate_delivery_controller(
                        run_plan_id=state["run_plan_id"],
                        project_id=project_id,
                        run_id=state["controller_run_id"],
                    )
                selected, workflow_step, progressed = _select_work(
                    repo, plans, project_id, task_key, state
                )
                if progressed:
                    continue
                if selected is None:
                    _update_delivery(
                        repo,
                        project_id,
                        task_key,
                        status="stopped",
                        ticket_key=None,
                        reason="No pending ticket is ready for delivery.",
                        stop_context=_no_ready_context(snapshot.tickets, plans, state, project_id),
                    )
                    _log.info(
                        "delivery.stopped",
                        project_id=project_id,
                        task_id=task.id,
                        run_id=state.get("controller_run_id"),
                        mode=_delivery_mode(state),
                        outcome="stopped",
                        reason_code="no_ready_work",
                    )
                    return
                ticket_key = selected.key
                failure_code = "unknown"
                evidence = deepcopy(
                    (selected.completion_evidence_json or {}).get("automatic_delivery", {})
                )
                if any(
                    item.get("status") != "accepted"
                    for item in evidence.get("reporting_corrections", [])
                ):
                    raise ValidationError(
                        "Reporting correction allowance already consumed; "
                        "explicit reconciliation required without replaying work"
                    )
                selected_agents = _ticket_agents(state, evidence)
                _validate_agent_assignments(
                    selected_agents,
                    state.get("agent_assignments", {}),
                    {ticket.key for ticket in snapshot.tickets},
                )
                role = _ticket_role(selected_agents, state.get("agent_assignments", {}), ticket_key)
                _validate_ticket_execution(
                    selected_agents, role, evidence, workflow=workflow_step is not None
                )
                if workflow_step is None:
                    evidence.setdefault("repair_count", int(bool(evidence.get("repair_pass_used"))))
                replacement = evidence.get("review_replacement_pending")
                continuation = evidence.get("review_replacement_active")
                reconciliation = evidence.get("candidate_reconciliation_pending") or evidence.get(
                    "candidate_reconciliation_active"
                )
                review_only = replacement or continuation
                cursor = state.get("upgrade_continuation") or runtime_cursor
                upgrading = cursor.get("handoff_id") == handoff_id
                upgrade_phase = (
                    cursor.get("phase")
                    if cursor.get("handoff_id") == handoff_id
                    and cursor.get("ticket_key") == ticket_key
                    else None
                )
                if upgrade_phase:
                    evidence.setdefault(
                        "runtime_interruptions" if runtime_cursor else "upgrade_interruptions", []
                    ).append(
                        {
                            **(
                                {"upgrade_id": cursor["upgrade_id"]}
                                if not runtime_cursor
                                else {"handoff_id": handoff_id}
                            ),
                            "attempt": evidence["attempt"],
                            "phase": upgrade_phase,
                            "receipt": deepcopy(evidence.get(upgrade_phase)),
                        }
                    )
                elif reconciliation:
                    recovery = state.get("candidate_reconciliation", {})
                    if (
                        workflow_step is not None
                        or recovery.get("reconciliation_id") != reconciliation
                        or recovery.get("ticket_key") != ticket_key
                        or recovery.get("attempt") != evidence.get("attempt")
                        or recovery.get("repair_count") != evidence.get("repair_count")
                        or recovery.get("candidate") != evidence.get("candidate")
                        or recovery.get("review_thread_id")
                        != evidence.get("sessions", {}).get("review", {}).get("thread_id")
                    ):
                        raise ValidationError("Candidate reconciliation transition changed")
                    archive_candidate(_archive_directory(state), evidence["candidate"])
                    if evidence.get("candidate_reconciliation_active") and evidence.get("review"):
                        receipt = evidence["review"]
                        if any(
                            key in receipt for key in ("exit_code", "result", "validation_error")
                        ):
                            raise ValidationError(
                                "Candidate reconciliation review already returned"
                            )
                        evidence.setdefault("runtime_interruptions", []).append(
                            {
                                "handoff_id": handoff_id,
                                "attempt": evidence["attempt"],
                                "phase": "review",
                                "receipt": deepcopy(receipt),
                            }
                        )
                elif review_only:
                    recovery = state.get("review_replacement", {})
                    if (
                        workflow_step is not None
                        or recovery.get("replacement_id") != review_only
                        or recovery.get("target", {}).get("ticket_key") != ticket_key
                        or recovery.get("reviewer_snapshot_digest")
                        != sha256(
                            json.dumps(selected_agents["review_agent"], sort_keys=True).encode()
                        ).hexdigest()
                        or recovery.get("candidate_commit_sha")
                        != evidence.get("candidate", {}).get("commit_sha")
                    ):
                        raise _replacement_error(
                            "transition", "Review replacement transition lost ownership"
                        )
                    if continuation:
                        receipt = evidence.get("review", {})
                        if not evidence.get("sessions", {}).get("review") or any(
                            key in receipt for key in ("exit_code", "result", "validation_error")
                        ):
                            raise _replacement_error(
                                "continuation",
                                "Interrupted replacement requires its saved review session",
                            )
                        # Preserve the interrupted invocation in attempt history,
                        # while retaining the same delivered candidate and writer.
                        delivered = evidence["delivery"]
                        delivery_attempt = evidence["delivery_reused_from_attempt"]
                        _archive_attempt(evidence)
                        evidence["delivery"] = delivered
                        evidence["delivery_reused_from_attempt"] = delivery_attempt
                else:
                    _archive_attempt(evidence)
                baseline_pending = True
                if workflow_step is None:
                    repo.update_ticket(
                        project_id=project_id,
                        ticket_key=ticket_key,
                        patch_json={
                            "status": "in-progress",
                            "assignee": state.get("agents", state)[role]["name"],
                        },
                        actor=ACTOR,
                    )
                _update_delivery(
                    repo, project_id, task_key, status="running", ticket_key=ticket_key
                )
                if not delivery_started_logged:
                    delivery_started_logged = True
                    _log.info(
                        "delivery.started",
                        project_id=project_id,
                        task_id=task.id,
                        run_id=state.get("controller_run_id"),
                        mode=_delivery_mode(state),
                        **(
                            {"connection_id": state["connection_id"]}
                            if state.get("connection_id")
                            else {}
                        ),
                    )

            phase = upgrade_phase or (
                "review"
                if review_only
                or reconciliation
                or (workflow_step is not None and role == "review_agent")
                else "delivery"
            )
            reporting_correction = None
            while True:
                schema = RESULT_SCHEMA
                selected_role = (
                    role if workflow_step is not None or phase == "delivery" else "review_agent"
                )
                agent = selected_agents[selected_role]
                sessions = evidence.setdefault("sessions", {})
                native_session = sessions.get(phase)
                sandbox = _validate_execution_requirements(
                    selected_role, agent, phase=phase, native_session=native_session
                )
                agent = _phase_agent(agent, native_session)
                # New inline-host sessions need the same immutable contract as
                # source-backed sessions when project defaults change on rehandoff.
                # Preserve the identity shape of already admitted legacy sessions.
                session_snapshot = (
                    {"agent_snapshot": agent}
                    if native_session is None or native_session.get("agent_snapshot")
                    else {}
                )
                host_key = agent.get("host_key") or state["host_key"]
                if selected_role in state.get("mcp_route_identities", {}):
                    from stackos.repositories.workspaces import WorkspaceRepository

                    matching = {
                        b.project_id
                        for b in WorkspaceRepository(target).list_bindings()
                        if b.last_known_root
                        and Path(b.last_known_root).resolve()
                        == Path(state["project_dir"]).resolve()
                    }
                    if matching != {project_id}:
                        raise ValidationError("Task native MCP workspace project binding changed")
                selection = {
                    key: agent[key]
                    for key in ("model", "model_reasoning_effort", "provider", "profile")
                    if agent.get(key) is not None
                }
                identity = {
                    "agent": agent["name"],
                    "host_key": host_key,
                    "project_dir": state["project_dir"],
                    **(
                        {"connection_id": state["connection_id"]}
                        if state.get("connection_id")
                        else {}
                    ),
                    **selection,
                    **(
                        {
                            "source_ref": agent["source_ref"],
                            "source_digest": agent["source_digest"],
                            "native_settings": agent["native_settings"],
                        }
                        if agent.get("source_ref")
                        else {}
                    ),
                    **(
                        {"mcp_config_ref": state["mcp_config_ref"]}
                        if state.get("mcp_config_ref") is not None
                        else {}
                    ),
                    **(
                        {"mcp_route_identity": state["mcp_route_identities"][selected_role]}
                        if selected_role in state.get("mcp_route_identities", {})
                        else {}
                    ),
                }
                resume_thread_id = None
                if native_session is not None:
                    if {
                        key: value
                        for key, value in native_session.items()
                        if key not in {"thread_id", "agent_snapshot"}
                    } != identity:
                        raise ValidationError(
                            "Ticket role session selection changed; cannot resume"
                        )
                    resume_thread_id = native_session["thread_id"]
                elif any(phase in attempt for attempt in evidence["attempts"]) and not replacement:
                    raise ValidationError(f"Cannot resume {phase}: missing native session ID")
                if phase == "review" and evidence.get("candidate", {}).get("kind") == "archives":
                    failure_code = "candidate_validation"
                    archive_candidate(_archive_directory(state), evidence["candidate"])
                if baseline_pending:
                    candidate_required = bool(
                        workflow_step is None
                        and evidence.get("candidate", {}).get("kind") != "archives"
                        and (
                            evidence.get("candidate", {}).get("commit_sha")
                            or any(
                                "commit_sha"
                                in json.loads(
                                    (attempt.get("delivery", {}).get("result") or {}).get(
                                        "outputs", "{}"
                                    )
                                )
                                for attempt in evidence["attempts"]
                            )
                        )
                    )
                    failure_code = "candidate_validation"
                    if state.get("connection_id"):
                        evidence["candidate"] = deepcopy(
                            evidence.get("candidate")
                            or (
                                {"base_commit_sha": state["base_commit_sha"]}
                                if state.get("base_commit_sha")
                                else {}
                            )
                        )
                    elif upgrade_phase:
                        # The checkpoint validated the exact source and candidate.
                        # Do not replace the original delivery base or replay review.
                        if evidence.get("owned_work"):
                            _launch_baseline(
                                state["project_dir"], ticket_key, evidence, phase, native_session
                            )
                    elif review_only:
                        _candidate_commit(
                            state["project_dir"],
                            evidence["candidate"]["commit_sha"],
                            evidence["candidate"].get("base_commit_sha"),
                        )
                    else:
                        evidence["candidate"] = _launch_baseline(
                            state["project_dir"], ticket_key, evidence, phase, native_session
                        )
                    baseline_clean = bool(
                        evidence["candidate"].get("base_commit_sha")
                        and not state.get("connection_id")
                        and not _git(
                            state["project_dir"], "status", "--porcelain", "--untracked-files=all"
                        )
                    )
                    baseline_pending = False
                    evidence.setdefault("launch_baseline_clean", baseline_clean)
                    failure_code = "unknown"
                with managed_launch_lock, session_factory() as session:
                    target = bind_from_session(session)
                    repo = TrackerRepository(target)
                    task = _task(repo, project_id, task_key)
                    if invocation_cancelled() or not _delivery_active(task, handoff_id):
                        return
                    _workflow_scope(
                        repo, project_id, task, state.get("run_plan_id"), state.get("step_id")
                    )
                    if (
                        reporting_correction is not None
                        and _reporting_basis(
                            repo,
                            RunPlanRepository(target),
                            project_id,
                            ticket_key,
                            state,
                            workflow_step,
                        )
                        != reporting_correction["basis"]
                    ):
                        raise ValidationError("Reporting correction state changed before resume")
                    brief = repo.brief(project_id=project_id, ticket_key=ticket_key).model_dump(
                        mode="json"
                    )
                    occurrence = _assignment_occurrence(
                        brief,
                        evidence,
                        selected_agents[selected_role],
                        agent,
                        resume_thread_id,
                    )
                    if workflow_step is None:
                        # Reject impossible corrections before recording a launch or
                        # charging a repair. Final validation still checks returned work.
                        failure_code = "candidate_validation"
                        admitted = _evidence_only_candidate(
                            occurrence, evidence, state["project_dir"], brief
                        )
                        if admitted is not None:
                            evidence["candidate"] = deepcopy(admitted)
                            occurrence["candidate"] = deepcopy(admitted)
                        if (
                            phase == "delivery"
                            and candidate_required
                            and not state.get("connection_id")
                            and not baseline_clean
                            and "owned_work" not in evidence
                        ):
                            _committed_head(state["project_dir"])
                        failure_code = "unknown"
                    if (
                        workflow_step is None
                        and phase == "delivery"
                        and not upgrade_phase
                        and reporting_correction is None
                        and evidence["attempts"]
                        and evidence["attempts"][-1].get("review", {}).get("validated_outcome")
                        == "repair"
                    ):
                        if evidence["repair_count"] >= MAX_REPAIR_PASSES:
                            raise ValidationError(
                                f"Automatic repair limit reached ({MAX_REPAIR_PASSES} passes)"
                            )
                        # Requeue resumes the same counted pass; a pending rejected
                        # review consumes the next pass only after candidate admission.
                        evidence["repair_count"] += 1
                        occurrence["repair_count"] = evidence["repair_count"]
                    launch = {
                        **identity,
                        "sandbox": sandbox,
                        "started_at": datetime.now(UTC).isoformat(),
                        **({"resume_thread_id": resume_thread_id} if resume_thread_id else {}),
                    }
                    evidence[phase] = {
                        "agent": agent["name"],
                        "selected_role": selected_role,
                        "launch": launch,
                        "occurrence": occurrence,
                    }
                    if reconciliation:
                        evidence.pop("candidate_reconciliation_pending", None)
                        evidence["candidate_reconciliation_active"] = reconciliation
                    if replacement:
                        evidence.pop("review_replacement_pending")
                        evidence["review_replacement_active"] = replacement
                        evidence["review_replacements"][-1]["replacement_attempt"] = evidence[
                            "attempt"
                        ]
                        replacement = None
                    if upgrading:
                        continuation_changes: dict[str, Any] = {
                            "runtime_continuation"
                            if runtime_cursor
                            else "upgrade_continuation": None
                        }
                        if not runtime_cursor:
                            # Preserve the upgrade owner's observed settlement
                            # when a later ordinary continuation rotates the task fence.
                            checkpoint = deepcopy(
                                _task(repo, project_id, task_key).metadata_json["delivery"][
                                    "upgrade_checkpoint"
                                ]
                            )
                            checkpoint["continuation_settled_handoff_id"] = handoff_id
                            continuation_changes["upgrade_checkpoint"] = checkpoint
                        _update_delivery(
                            repo,
                            project_id,
                            task_key,
                            **continuation_changes,
                        )
                        upgrade_phase = None
                        upgrading = False
                    review_only = None
                    _save_evidence(repo, project_id, ticket_key, evidence)
                    current = _task(repo, project_id, task_key)
                    current_state = (current.metadata_json or {})["delivery"]
                    if current_state.get("continuation_intent") and reporting_correction is None:
                        _update_delivery(
                            repo,
                            project_id,
                            task_key,
                            continuation_intent=_runtime_checkpoint(
                                session, current, current_state, evidence, phase=phase
                            ),
                        )
                    brief = repo.brief(project_id=project_id, ticket_key=ticket_key).model_dump(
                        mode="json"
                    )
                    task_tickets = repo.get(
                        project_id=project_id, task_key=task_key, include_graph=False
                    ).tickets
                    completed_tickets = [
                        t.model_dump(mode="json")
                        for t in task_tickets
                        if t.status == TrackerItemStatus.COMPLETE
                    ]
                    tickets_by_key = {t.key: t for t in task_tickets}
                    child_dispositions = [
                        t.model_dump(mode="json")
                        for t in task_tickets
                        if _excluded_child(t, tickets_by_key)
                    ]
                    # Progress detection must retain the full set even when a ticket
                    # is outside the model's current prerequisite/integration scope.
                    completed_ticket_keys = {ticket["key"] for ticket in completed_tickets}
                    from stackos.project_setup_execution import assignment_context

                    setup_context = assignment_context(
                        session, project_id, current, selected, phase, completed_tickets
                    )
                    if (
                        reporting_correction is not None
                        and reporting_correction.get("setup_revision") is not None
                        and (
                            setup_context is None
                            or {
                                key: setup_context[key]
                                for key in ("request_id", "expected_revision")
                            }
                            != reporting_correction["setup_revision"]
                        )
                    ):
                        failure_code = "output_validation"
                        raise ValidationError(
                            "Reporting correction setup revision changed before resume; "
                            "explicit reconciliation required"
                        )
                prior_review = next(
                    (
                        attempt["review"]
                        for attempt in reversed(evidence["attempts"])
                        if "review" in attempt
                    ),
                    None,
                )
                # Earlier approvals describe historical candidates. Current ticket
                # context is authoritative when an agent reopens accepted work.
                if prior_review and prior_review.get("validated_outcome") != "repair":
                    prior_review = None
                from stackos.repositories.tracker.agent_stats import _receipt_items

                previous = next(
                    (
                        receipt.get("usage")
                        for (_, receipt_phase, _), receipt in reversed(
                            _receipt_items(
                                {"automatic_delivery": evidence}, require_launch=False
                            ).items()
                        )
                        if receipt_phase == phase and receipt is not evidence[phase]
                    ),
                    None,
                )
                handoffs: list = []
                runner = (
                    partial(
                        _run_connected_agent,
                        session_factory=session_factory,
                        connection_id=state["connection_id"],
                        exchange=local_invocations,
                        candidate=evidence["candidate"],
                        handoffs=handoffs,
                    )
                    if state.get("connection_id")
                    else run_agent
                )
                agent_started = time.perf_counter()
                result = runner(
                    host_key,
                    state["project_dir"] or "",
                    f"{agent['instructions']}\n\n{LAUNCH_AUTHORITY_BOUNDARY}",
                    json.dumps(
                        _work_prompt_copy(
                            {
                                "assignment": _report_correction_instruction(reporting_correction)
                                if reporting_correction is not None
                                else (
                                    "Execute the remaining frozen workflow_step contract. "
                                    "Use accepted receipts and current operator inputs. "
                                    "Return declared outputs and explicit disposition."
                                )
                                if workflow_step is not None
                                else (
                                    "Execute only this ticket under applicable project guidance. "
                                    "Use normal approval review for authorized writes; "
                                    "a denial stops that write and its dependent work. Never "
                                    "bypass the denial; continue unaffected checks and authorized "
                                    "alternatives. Missing required proof remains blocked. "
                                    "When review_result is present, repair only "
                                    "its scoped findings and run focused checks."
                                )
                                if phase == "delivery"
                                else (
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
                                ),
                                "result_contract": (
                                    "Return status success/repair/blocked/failed explicitly. "
                                    "Map domain conclusions to that disposition explicitly. "
                                    "summary must retain the outcome/scope, candidate or revision "
                                    "and material limits for summary-only prerequisite readers. "
                                    "Detailed proof belongs once in outputs or existing evidence. "
                                    "outputs is a JSON-encoded object. followups are unrelated "
                                    "nonblocking text notes. Mirror repair without persisted "
                                    "reopened dependency work stops this task."
                                )
                                + (
                                    " " + ORDINARY_CANDIDATE_OUTPUT_CONTRACT
                                    if workflow_step is None
                                    else ""
                                ),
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
                                "workflow_step": workflow_step.model_dump(mode="json")
                                if workflow_step
                                else None,
                                "accepted_receipts": completed_tickets,
                                "child_dispositions": child_dispositions,
                            }
                        )
                    ),
                    schema,
                    sandbox=sandbox,
                    execution_scope=AgentExecutionScope(
                        project_id=project_id,
                        task_key=task_key,
                        ticket_key=ticket_key,
                        agent=agent["name"],
                        attempt=evidence["attempt"],
                        phase=phase,
                    ),
                    on_execution_change=execution_changed,
                    on_process_started=partial(
                        _record_execution_transition,
                        session_factory,
                        active=True,
                        handoff_id=handoff_id,
                        process_only=True,
                    ),
                    on_session_attached=partial(
                        _record_native_session,
                        session_factory,
                        handoff_id=handoff_id,
                        evidence=evidence,
                        identity=deepcopy(identity),
                        session_snapshot=deepcopy(session_snapshot),
                    ),
                    launch_allowed=launch_allowed,
                    **(
                        {"mcp_route_identity": state["mcp_route_identities"][selected_role]}
                        if selected_role in state.get("mcp_route_identities", {})
                        else {}
                    ),
                    **(
                        {"mcp_config_ref": state["mcp_config_ref"]}
                        if state.get("mcp_config_ref") is not None
                        else {}
                    ),
                    **({"previous_usage": previous} if previous is not None else {}),
                    **selection,
                    **(
                        {"native_settings": agent["native_settings"]}
                        if agent.get("source_ref")
                        else {}
                    ),
                    **({"resume_thread_id": resume_thread_id} if resume_thread_id else {}),
                )
                agent_duration_ms = int((time.perf_counter() - agent_started) * 1000)
                # The shared schema owner also protects controlled/injected harnesses.
                remote_handoff = handoffs[0] if handoffs else None
                result = validate_agent_result(result, schema, host_key)
                observed = evidence[phase]
                if restart_of := observed.get("execution", {}).get("restart_of"):
                    previous = next(
                        (
                            item["receipt"].get("usage")
                            for item in reversed(evidence.get("account_interruptions", []))
                            if item["receipt"].get("execution", {}).get("invocation_id")
                            == restart_of
                        ),
                        None,
                    )
                final_usage = normalize_usage(
                    result.usage,
                    session_id=result.thread_id,
                    resumed=bool(observed.get("launch", {}).get("resume_thread_id")),
                    previous=previous,
                )
                if (
                    final_usage["status"] != "measured"
                    and observed.get("usage", {}).get("status") == "measured"
                ):
                    final_usage = observed["usage"]
                result_evidence = asdict(result)
                if result.result is not None:
                    # Every lifetime path below can persist this observation,
                    # including cancellation/reopen and nonzero native exits.
                    # Inspect decoded output with the shared guard before any
                    # receipt write; redacting its encoded text can leave raw
                    # dictionary keys behind. Keep the original for canonical
                    # validation, and retain safe results without rewriting them.
                    try:
                        receipt_outputs = _result_outputs(result.result["outputs"])
                    except (KeyError, TypeError, ValueError):
                        result_evidence["result"] = None
                        result_evidence["result_omitted"] = "unparseable_outputs"
                    else:
                        if find_run_plan_secret_paths(receipt_outputs):
                            result_evidence["result"] = None
                            result_evidence["result_omitted"] = "raw_secret"
                evidence[phase] = {
                    "agent": agent["name"],
                    "selected_role": selected_role,
                    "launch": launch,
                    "occurrence": occurrence,
                    **result_evidence,
                    **(
                        {"finished_at": observed["finished_at"]}
                        if "finished_at" in observed
                        else {}
                    ),
                    **({"execution": observed["execution"]} if "execution" in observed else {}),
                    "usage": final_usage,
                    "validated_outcome": None,
                }
                value = result.result or {}
                decision = value.get("status")
                outputs = {}
                validation_error = None
                validation_code = "output_validation"
                evidence_only = False
                valid = result.ok
                if valid:
                    try:
                        thread_id = result.thread_id
                        if not isinstance(thread_id, str) or not thread_id.strip():
                            raise ValidationError("Agent must return a native session ID")
                        if resume_thread_id is not None and thread_id != resume_thread_id:
                            raise ValidationError("Native session resume identity mismatch")
                        other_session = sessions.get(
                            "review" if phase == "delivery" else "delivery"
                        )
                        if (
                            other_session
                            and host_key == other_session["host_key"]
                            and thread_id == other_session["thread_id"]
                        ):
                            raise ValidationError(
                                "Delivery and review require distinct native sessions"
                            )
                        if any(
                            item.get("session", {}).get("host_key") == host_key
                            and item.get("session", {}).get("thread_id") == thread_id
                            for item in evidence.get("review_replacements", [])
                        ):
                            raise ValidationError(
                                "Replacement reviewer must use a fresh native session"
                            )
                        sessions[phase] = {
                            **identity,
                            "thread_id": thread_id,
                            **session_snapshot,
                        }
                        outputs = _result_outputs(value["outputs"])
                        if reporting_correction is not None and (
                            {key: item for key, item in value.items() if key != "outputs"}
                            != reporting_correction["envelope"]
                            or not (
                                _report_fields_only(
                                    reporting_correction["outputs"],
                                    outputs,
                                    reporting_correction["diagnostics"]["paths"],
                                )
                                if reporting_correction["diagnostics"].get("kind")
                                == "report_structure"
                                else _report_labels_only(reporting_correction["outputs"], outputs)
                            )
                        ):
                            raise ValidationError("Reporting correction changed report content")
                        returned_sha = outputs.get("commit_sha")
                        archive_contract = workflow_step is None and (
                            evidence.get("candidate", {}).get("kind") == "archives"
                            or (
                                isinstance(outputs.get("candidate"), dict)
                                and outputs["candidate"].get("kind") == "archives"
                            )
                        )
                        if archive_contract and state.get("connection_id"):
                            validation_code = "candidate_validation"
                            _archive_directory(state)
                        invalid_candidate_field = (
                            workflow_step is None
                            and "candidate" in outputs
                            and (
                                not isinstance(outputs["candidate"], dict)
                                or outputs["candidate"].get("kind") != "archives"
                            )
                        )
                        if invalid_candidate_field or (
                            archive_contract and "commit_sha" in outputs
                        ):
                            # Output shape does not diagnose a changed deliverable or
                            # authorize archive reconciliation. Preserve the raw report.
                            evidence[phase]["validation_context"] = {
                                "rule": "ordinary_candidate_report",
                                "paths": [
                                    "$.candidate" if invalid_candidate_field else "$.commit_sha"
                                ],
                                "operation": "tracker.startDelivery",
                                "phase": phase,
                                "expected_fields": {
                                    "git": ["commit_sha"],
                                    "archives": ["candidate"],
                                    "proof_only": [],
                                },
                            }
                            raise ValidationError(
                                "Invalid ordinary candidate report: Git uses outputs.commit_sha "
                                "and omits outputs.candidate; archives use outputs.candidate "
                                "with kind='archives' and omit outputs.commit_sha "
                                "(prerequisite revisions use outputs.backend_commit_sha); "
                                "proof-only work omits both. Do not echo the input candidate."
                            )
                        if archive_contract and decision in {"success", "repair", "blocked"}:
                            validation_code = "candidate_validation"
                            prior_candidate = evidence.get("candidate", {})
                            if prior_candidate.get("kind") != "archives" and (
                                candidate_required
                                or prior_candidate.get("commit_sha")
                                or any(
                                    attempt.get("candidate", {}).get("commit_sha")
                                    or "commit_sha"
                                    in _result_outputs(
                                        (attempt.get("delivery", {}).get("result") or {}).get(
                                            "outputs", "{}"
                                        )
                                    )
                                    for attempt in evidence.get("attempts", [])
                                )
                            ):
                                raise ValidationError(
                                    "Enrolled Git candidate requires explicit "
                                    "candidate reconciliation"
                                )
                            returned_candidate = outputs.get("candidate")
                            if not isinstance(returned_candidate, dict):
                                raise ValidationError(
                                    "Archive deliverable must return its candidate"
                                )
                            current_candidate = archive_candidate(
                                state["project_dir"], returned_candidate
                            )
                            if prior_candidate.get("kind") == "archives":
                                if archive_layout(current_candidate) != archive_layout(
                                    prior_candidate
                                ):
                                    raise ValidationError("Archive candidate live scope changed")
                                if phase == "review" and current_candidate != prior_candidate:
                                    raise ValidationError(
                                        "Review archive candidate differs from delivery"
                                    )
                                if (
                                    phase == "delivery"
                                    and decision != "blocked"
                                    and evidence.get("repair_count", 0)
                                    and archive_source_digest(
                                        state["project_dir"], current_candidate
                                    )
                                    == archive_source_digest(state["project_dir"], prior_candidate)
                                ):
                                    raise ValidationError(
                                        "Archive source repair requires changed source bytes"
                                    )
                            if phase == "delivery":
                                evidence["candidate"] = current_candidate
                        changed_candidate = False
                        if workflow_step is None:
                            # Proof-only approval must not erase a prior source change
                            # when a later correction has legacy/ambiguous intent.
                            for attempt in evidence["attempts"]:
                                prior = attempt.get("candidate", {})
                                if (
                                    attempt.get("review", {}).get("validated_outcome") == "success"
                                    and prior.get("commit_sha")
                                    and prior.get("base_commit_sha")
                                    and prior["commit_sha"] != prior["base_commit_sha"]
                                ):
                                    changed_candidate = True
                                    break
                        # A blocked delivery can explicitly retain a finished commit;
                        # unfinished dirty work keeps its separate ownership receipt.
                        blocked_commit = (
                            workflow_step is None
                            and phase == "delivery"
                            and decision == "blocked"
                            and "commit_sha" in outputs
                            and not state.get("connection_id")
                            and not _git(
                                state["project_dir"],
                                "status",
                                "--porcelain",
                                "--untracked-files=all",
                            )
                        )
                        if (
                            not archive_contract
                            and (
                                decision in {"success", "repair"}
                                or blocked_commit
                                or (
                                    workflow_step is None
                                    and phase == "review"
                                    and decision == "blocked"
                                )
                            )
                            and (
                                "commit_sha" in outputs
                                or candidate_required
                                or evidence["candidate"].get("commit_sha")
                                or changed_candidate
                                or (
                                    workflow_step is None
                                    and any(
                                        attempt.get("candidate", {}).get("commit_sha")
                                        for attempt in evidence["attempts"]
                                    )
                                )
                            )
                        ):
                            evidence_only = (
                                workflow_step is None
                                and not state.get("connection_id")
                                and _evidence_only_candidate(
                                    occurrence, evidence, state["project_dir"], brief
                                )
                                is not None
                            )
                            intent = occurrence.get("correction_intent") or {}
                            source_repair = (
                                intent.get("work_intent") == "source_repair"
                                and intent.get("target_attempt") == occurrence["attempt"]
                            )
                            validation_code = "candidate_validation"
                            if state.get("connection_id"):
                                # The local runner validates clean HEAD and ancestry.
                                if not isinstance(returned_sha, str) or not re.fullmatch(
                                    r"[0-9a-f]{40}", returned_sha
                                ):
                                    raise ValidationError(
                                        "Connected candidate requires an exact commit SHA"
                                    )
                                sha = returned_sha
                            else:
                                sha = _candidate_commit(
                                    state["project_dir"],
                                    returned_sha,
                                    evidence["candidate"].get("base_commit_sha"),
                                )
                            if (
                                evidence_only
                                and sha != occurrence["correction_intent"]["candidate_commit_sha"]
                            ):
                                raise ValidationError(
                                    "Evidence-only work requires the unchanged admitted candidate"
                                )
                            if workflow_step is not None or phase == "delivery":
                                if (
                                    workflow_step is None
                                    and not evidence_only
                                    and (
                                        evidence.get("repair_count", 0)
                                        or changed_candidate
                                        or source_repair
                                    )
                                    and sha == evidence["candidate"].get("base_commit_sha")
                                ):
                                    if not blocked_commit:
                                        raise ValidationError(
                                            "Repair requires a new descendant commit"
                                        )
                                    # An interrupted repair may report its unchanged
                                    # baseline without claiming a finished candidate.
                                else:
                                    evidence["candidate"]["commit_sha"] = sha
                            elif sha != evidence["candidate"].get("commit_sha"):
                                raise ValidationError(
                                    "Review commit_sha differs from the delivery candidate"
                                )
                    except (ValidationError, OSError, ValueError) as error:
                        validation_error = str(error)
                        evidence[phase]["validation_error"] = validation_error
                        valid = False
                # Error receipts can still identify the exact native session for explicit requeue.
                elif (
                    sessions.get(phase) is None
                    and result.thread_id
                    and not any(
                        item.get("session", {}).get("host_key") == host_key
                        and item.get("session", {}).get("thread_id") == result.thread_id
                        for item in evidence.get("review_replacements", [])
                    )
                ):
                    sessions[phase] = {
                        **identity,
                        "thread_id": result.thread_id,
                        **session_snapshot,
                    }

                if (
                    phase == "delivery"
                    and not (valid and decision in {"success", "repair"})
                    and result.thread_id
                    and {
                        key: value
                        for key, value in sessions.get("delivery", {}).items()
                        if key != "agent_snapshot"
                    }
                    == {**identity, "thread_id": result.thread_id}
                ):
                    receipt = (
                        None
                        if state.get("connection_id")
                        else _owned_work_receipt(
                            state["project_dir"],
                            ticket_key,
                            evidence,
                            baseline_clean=baseline_clean,
                        )
                    )
                    if receipt:
                        evidence["owned_work"] = receipt
                    else:
                        evidence.pop("owned_work", None)
                elif phase == "delivery" and valid and decision in {"success", "repair"}:
                    evidence.pop("owned_work", None)

                if workflow_step is None and valid:
                    evidence[phase]["validated_outcome"] = decision
                if phase == "review":
                    # Terminal results end this continuation even when blocked,
                    # invalid or rejected. Only controller loss retains it.
                    evidence.pop("review_replacement_active", None)
                    evidence.pop("candidate_reconciliation_active", None)
                    reconciliation = None

                repair = (
                    valid
                    and workflow_step is None
                    and phase == "review"
                    and decision == "repair"
                    and evidence["repair_count"] < MAX_REPAIR_PASSES
                )
                accepted = valid and decision == "success"
                with managed_launch_lock, session_factory() as session:
                    target = bind_from_session(session)
                    repo = TrackerRepository(target)
                    task = _task(repo, project_id, task_key)
                    if invocation_cancelled() or not _delivery_active(task, handoff_id):
                        evidence[phase]["validated_outcome"] = None
                        if checkpoint := _upgrade_checkpoint(task, handoff_id):
                            evidence[phase]["upgrade_interruption"] = checkpoint["upgrade_id"]
                        else:
                            evidence[phase]["cancelled"] = True
                        # A fresh handoff owns current evidence. Retired returns
                        # may retain observations only in their original handoff.
                        if (task.metadata_json or {}).get("delivery", {}).get(
                            "handoff_id"
                        ) == handoff_id:
                            _save_evidence(repo, project_id, ticket_key, evidence)
                            if remote_handoff and remote_handoff[2].stop_confirmed.is_set():
                                local_invocations.release(remote_handoff[0], remote_handoff[1])
                                _update_delivery(
                                    repo,
                                    project_id,
                                    task_key,
                                    uncertain_invocation=None,
                                    needs_attention=False,
                                )
                        _log_agent_completed(
                            task.id,
                            state,
                            phase,
                            evidence.get("attempt"),
                            result.exit_code,
                            "cancelled",
                            agent_duration_ms,
                        )
                        _log.warning(
                            "delivery.aborted",
                            project_id=project_id,
                            task_id=task.id,
                            run_id=state.get("controller_run_id"),
                            mode=_delivery_mode(state),
                            outcome="aborted",
                            reason_code="upgrade_interruption"
                            if _upgrade_checkpoint(task, handoff_id)
                            else "cancelled",
                        )
                        return
                    _workflow_scope(
                        repo, project_id, task, state.get("run_plan_id"), state.get("step_id")
                    )
                    if valid and evidence_only:
                        current_brief = repo.brief(project_id=project_id, ticket_key=ticket_key)
                        current_digest = sha256(
                            json.dumps(
                                current_brief.ticket.context_json or {}, sort_keys=True
                            ).encode()
                        ).hexdigest()
                        if current_digest != occurrence["context_digests"]["ticket"]:
                            validation_error = "Evidence-only correction changed during proof"
                            evidence[phase]["validation_error"] = validation_error
                            evidence[phase]["validated_outcome"] = None
                            valid = accepted = repair = False
                        else:
                            try:
                                # A dependency can be reopened or superseded during
                                # proof without moving HEAD or changing this intent.
                                _evidence_only_candidate(
                                    occurrence,
                                    evidence,
                                    state["project_dir"],
                                    current_brief.model_dump(mode="json"),
                                )
                            except (ValidationError, OSError, ValueError) as error:
                                validation_error = str(error)
                                evidence[phase]["validation_error"] = validation_error
                                evidence[phase]["validated_outcome"] = None
                                valid = accepted = repair = False
                    if reporting_correction is not None:
                        correction_receipt = evidence["reporting_corrections"][-1]
                        correction_receipt["status"] = "rejected"
                        if (
                            _reporting_basis(
                                repo,
                                RunPlanRepository(target),
                                project_id,
                                ticket_key,
                                state,
                                workflow_step,
                            )
                            != reporting_correction["basis"]
                        ):
                            validation_error = "Reporting correction changed candidate or state"
                            evidence[phase]["validation_error"] = validation_error
                            evidence[phase]["validated_outcome"] = None
                            valid = accepted = repair = False
                        correction_receipt["corrected_receipt"] = deepcopy(evidence[phase])
                    if valid and not find_run_plan_secret_paths(outputs):
                        context = deepcopy(task.context_json or {})
                        notes = context.setdefault("followups", [])
                        notes.extend(
                            {
                                "text": note["text"],
                                "source_ticket_key": ticket_key,
                                "source_attempt": evidence["attempt"],
                                "created_at": datetime.now(UTC).isoformat(),
                            }
                            for note in value["followups"]
                        )
                        repo.update_task(
                            project_id=project_id,
                            task_key=task_key,
                            patch_json={"context_json": context},
                            actor=ACTOR,
                        )
                    patch: dict[str, Any] = {}
                    if not accepted and not repair:
                        reason = (
                            validation_error
                            or result.error
                            or value.get("summary")
                            or f"{phase} failed"
                        )
                        if (
                            valid
                            and workflow_step is None
                            and phase == "review"
                            and decision == "repair"
                        ):
                            reason = (
                                f"Automatic repair limit reached ({MAX_REPAIR_PASSES} passes): "
                                f"{reason}"
                            )
                        if valid and workflow_step is None and decision == "blocked":
                            reason = value["summary"].strip() or f"{phase} blocked"
                            patch.update(
                                status="in-progress", blocker_reason=reason, outcome=reason
                            )
                        else:
                            patch.update(status="failed", outcome=reason)
                        failure_code = (
                            validation_code
                            if validation_error
                            else "native_failure"
                            if not result.ok
                            else "repair_limit"
                            if decision == "repair" and workflow_step is None and phase == "review"
                            else "workflow_changed"
                            if decision == "repair" and workflow_step is not None
                            else "agent_blocked"
                            if decision == "blocked"
                            else "agent_failed"
                        )
                    elif accepted and phase == "review":
                        patch.update(status="complete", outcome=value["summary"])
                    if workflow_step is not None:
                        plans = RunPlanRepository(target)
                        current_step = plans.get_step(
                            state["run_plan_id"], workflow_step.step_id, project_id=project_id
                        )
                        if current_step.status != RunPlanStepStatus.RUNNING:
                            # The agent may have rewound this occurrence through the
                            # canonical owner. Its return is evidence, not acceptance
                            # of the newly pending occurrence (even for success).
                            evidence[phase]["superseded"] = True
                            _save_evidence(repo, project_id, ticket_key, evidence)
                            if (
                                remote_handoff is not None
                                and remote_handoff[2].state == "completed"
                            ):
                                _update_delivery(
                                    repo, project_id, task_key, uncertain_invocation=None
                                )
                                local_invocations.release(*remote_handoff[:2])
                            # Requeued children may still await activation by their
                            # pending parent. Detect persisted progress here; the next
                            # selection applies dependency readiness and claims it.
                            if (
                                valid
                                and decision in {"success", "repair"}
                                and current_step.status == RunPlanStepStatus.PENDING
                                and any(
                                    t.key in completed_ticket_keys
                                    and t.status == TrackerItemStatus.NOT_STARTED
                                    for t in repo.get(
                                        project_id=project_id,
                                        task_key=task_key,
                                        include_graph=False,
                                    ).tickets
                                )
                            ):
                                _log_agent_completed(
                                    task.id,
                                    state,
                                    phase,
                                    evidence.get("attempt"),
                                    result.exit_code,
                                    "superseded",
                                    agent_duration_ms,
                                )
                                break
                            _update_delivery(
                                repo,
                                project_id,
                                task_key,
                                status="stopped",
                                stop_context=_stop_context(
                                    "workflow_changed",
                                    ticket=selected,
                                    phase=phase,
                                    evidence=evidence,
                                ),
                                reason=validation_error
                                or result.error
                                or (
                                    value.get("summary")
                                    if decision in {"blocked", "failed"}
                                    else None
                                )
                                or "Workflow occurrence changed without valid "
                                "reopened dependency work",
                            )
                            _log_agent_completed(
                                task.id,
                                state,
                                phase,
                                evidence.get("attempt"),
                                result.exit_code,
                                "superseded",
                                agent_duration_ms,
                            )
                            _log.warning(
                                "delivery.stopped",
                                project_id=project_id,
                                task_id=task.id,
                                run_id=state.get("controller_run_id"),
                                mode=_delivery_mode(state),
                                outcome="stopped",
                                reason_code="workflow_changed",
                            )
                            return
                        # Only the run-plan owner can validate outputs and advance mirrors.
                        # Preserve invocation identity before canonical validation,
                        # without persisting an as-yet-unvalidated native payload.
                        pending_evidence = deepcopy(evidence)
                        pending_evidence[phase].pop("result", None)
                        _save_evidence(
                            repo,
                            project_id,
                            ticket_key,
                            pending_evidence,
                            _commit=setup_context is None,
                        )
                        status = (
                            RunPlanStepStatus.SUCCESS
                            if accepted
                            else RunPlanStepStatus.BLOCKED
                            if decision in {"repair", "blocked"}
                            else RunPlanStepStatus.FAILED
                        )
                        try:
                            if (
                                setup_context is not None
                                and valid
                                and decision in {"success", "blocked"}
                            ):
                                from stackos.project_setup_execution import bind_verification
                                from stackos.project_setup_workflow import accept_result
                                from stackos.repositories.run_plans import _ensure_no_secrets

                                # Preserve the canonical output boundary before a domain
                                # failure can reach the retained failure-receipt writer.
                                _ensure_no_secrets(outputs, label="run plan step result")
                                evidence[phase]["validated_outcome"] = decision
                                _save_evidence(
                                    repo, project_id, ticket_key, evidence, _commit=False
                                )
                                setup_attempt = accept_result(
                                    session,
                                    project_id=project_id,
                                    request_id=setup_context["request_id"],
                                    run_plan_id=state["run_plan_id"],
                                    task_id=task.id,
                                    ticket_id=selected.id,
                                    attempt=evidence["attempt"],
                                    phase="review" if phase == "review" else "delivery",
                                    invocation_id=evidence[phase]["execution"]["invocation_id"],
                                    handoff_id=handoff_id,
                                    expected_revision=setup_context["expected_revision"],
                                )
                                if (
                                    accepted
                                    and workflow_step.step_id == "prepare"
                                    and setup_attempt.requested_scope == "ready_to_use"
                                ):
                                    bind_verification(session, project_id, task, setup_attempt)
                            plans.record_step(
                                run_plan_id=state["run_plan_id"],
                                run_id=state["controller_run_id"],
                                project_id=project_id,
                                step_id=workflow_step.step_id,
                                status=status,
                                result_json=None
                                if reporting_correction is not None and not valid
                                else outputs,
                                error=None
                                if accepted
                                else (validation_error or result.error or value.get("summary")),
                                _commit=setup_context is None,
                            )
                        except RunPlanSecretValidationError as error:
                            if setup_context is not None:
                                session.rollback()
                            # Only this producer's bounded contract is safe to retain;
                            # never forward arbitrary exception.data or rejected JSON.
                            evidence[phase].pop("result", None)
                            evidence[phase]["validated_outcome"] = None
                            evidence[phase]["validation_error"] = str(error)
                            evidence[phase]["validation_context"] = {
                                "rule": "raw_secret",
                                "paths": error.data["paths"],
                                "operation": "runPlan.recordStep",
                                "phase": phase,
                            }
                            scan = find_run_plan_secret_findings(outputs)
                            diagnostics = {"paths": scan.paths, **scan.model_dump()}
                            if (
                                accepted
                                and reporting_correction is None
                                and not state.get("connection_id")
                                and scan.classification_complete
                                and scan.findings
                                and all(item.kind == "key_name" for item in scan.findings)
                                and error.data.get("rule") == "raw_secret"
                                and all(
                                    error.data.get(key) == item for key, item in diagnostics.items()
                                )
                                and sessions.get(phase, {}).get("thread_id") == result.thread_id
                                and result.thread_id
                            ):
                                # Secret rejection occurs before schema, dependencies and
                                # outstanding actions are checked by record_step. Missing
                                # proof or an unknown action outcome cannot enter recovery.
                                raw_plan = plans._fetch_plan(state["run_plan_id"])
                                raw_step = plans._fetch_step(
                                    state["run_plan_id"], workflow_step.step_id
                                )
                                plans._ensure_no_running_step_actions(raw_plan, raw_step)
                                plans._ensure_dependencies_complete(state["run_plan_id"], raw_step)
                                validate_step_expected_outputs(raw_step, outputs)
                                evidence[phase]["validation_context"].update(diagnostics)
                                # Persist allowance and safe original identity before any
                                # continuation. Rehandoff/restart cannot mint a retry.
                                reporting_correction = _prepare_report_correction(
                                    repo,
                                    plans,
                                    project_id,
                                    ticket_key,
                                    state,
                                    workflow_step,
                                    evidence,
                                    phase,
                                    diagnostics,
                                    outputs,
                                    value,
                                    setup_context=setup_context,
                                )
                                _log_agent_completed(
                                    task.id,
                                    state,
                                    phase,
                                    evidence.get("attempt"),
                                    result.exit_code,
                                    "correction_requested",
                                    agent_duration_ms,
                                )
                                continue
                            failure_code = "output_validation"
                            raise
                        except SchemaValidationError as error:
                            if setup_context is not None:
                                session.rollback()
                                evidence[phase]["validated_outcome"] = None
                            structure_diagnostics = _report_structure_diagnostics(error)
                            scan = find_run_plan_secret_findings(outputs)
                            if (
                                setup_context is not None
                                and workflow_step.step_id == "prepare"
                                and accepted
                                and reporting_correction is None
                                and structure_diagnostics is not None
                                and scan.classification_complete
                                and not scan.findings
                                and sessions.get(phase, {}).get("thread_id") == result.thread_id
                                and result.thread_id
                            ):
                                raw_plan = plans._fetch_plan(state["run_plan_id"])
                                raw_step = plans._fetch_step(
                                    state["run_plan_id"], workflow_step.step_id
                                )
                                plans._ensure_no_running_step_actions(raw_plan, raw_step)
                                plans._ensure_dependencies_complete(state["run_plan_id"], raw_step)
                                validate_step_expected_outputs(raw_step, outputs)
                                evidence[phase]["validation_error"] = (
                                    "Setup report digest representation is invalid"
                                )
                                evidence[phase]["validation_context"] = structure_diagnostics
                                reporting_correction = _prepare_report_correction(
                                    repo,
                                    plans,
                                    project_id,
                                    ticket_key,
                                    state,
                                    workflow_step,
                                    evidence,
                                    phase,
                                    structure_diagnostics,
                                    outputs,
                                    value,
                                    setup_context=setup_context,
                                )
                                _log_agent_completed(
                                    task.id,
                                    state,
                                    phase,
                                    evidence.get("attempt"),
                                    result.exit_code,
                                    "correction_requested",
                                    agent_duration_ms,
                                )
                                continue
                            failure_code = "output_validation"
                            if structure_diagnostics is not None:
                                raise ValidationError(
                                    "Setup report digest representation is invalid; "
                                    "report-only correction unavailable or exhausted",
                                    data=structure_diagnostics,
                                ) from error
                            raise
                        except Exception:
                            if setup_context is not None:
                                session.rollback()
                                evidence[phase]["validated_outcome"] = None
                            raise
                        if valid:
                            evidence[phase]["validated_outcome"] = decision
                        if reporting_correction is not None:
                            correction_receipt = evidence["reporting_corrections"][-1]
                            correction_receipt["status"] = "accepted" if accepted else "rejected"
                            correction_receipt["corrected_receipt"] = deepcopy(evidence[phase])
                        _save_evidence(
                            repo,
                            project_id,
                            ticket_key,
                            evidence,
                            accepted=accepted,
                            _commit=setup_context is None,
                        )
                        if setup_context is not None:
                            session.commit()
                    else:
                        _save_evidence(
                            repo, project_id, ticket_key, evidence, accepted=accepted, **patch
                        )
                    agent_outcome = (
                        "success"
                        if accepted
                        else "repair"
                        if repair
                        else decision
                        if valid and isinstance(decision, str)
                        else failure_code
                    )
                    _log_agent_completed(
                        task.id,
                        state,
                        phase,
                        evidence.get("attempt"),
                        result.exit_code,
                        agent_outcome,
                        agent_duration_ms,
                    )
                    # Clear uncertainty only after the owning attempt receipt is durable.
                    if remote_handoff is not None and remote_handoff[2].state == "completed":
                        _update_delivery(repo, project_id, task_key, uncertain_invocation=None)
                        local_invocations.release(*remote_handoff[:2])
                    if accepted and phase == "review" and state.get("connection_id"):
                        _update_delivery(
                            repo,
                            project_id,
                            task_key,
                            base_commit_sha=evidence["candidate"].get("commit_sha"),
                        )
                    if not accepted and not repair:
                        _update_delivery(
                            repo,
                            project_id,
                            task_key,
                            status="stopped",
                            reason=reason,
                            stop_context=_stop_context(
                                failure_code, ticket=selected, phase=phase, evidence=evidence
                            ),
                        )
                        if failure_code == "agent_blocked":
                            _log.warning(
                                "delivery.stopped",
                                project_id=project_id,
                                task_id=task.id,
                                run_id=state.get("controller_run_id"),
                                mode=_delivery_mode(state),
                                outcome="blocked",
                                reason_code=failure_code,
                            )
                        else:
                            _log.error(
                                "delivery.failed",
                                project_id=project_id,
                                task_id=task.id,
                                run_id=state.get("controller_run_id"),
                                mode=_delivery_mode(state),
                                outcome="failed",
                                reason_code=failure_code,
                            )
                        return
                if repair:
                    rejected_archive = (
                        deepcopy(evidence["candidate"])
                        if evidence["candidate"].get("kind") == "archives"
                        else None
                    )
                    rejected_sha = evidence["candidate"].get("commit_sha")
                    _archive_attempt(evidence)
                    evidence["candidate"] = rejected_archive or (
                        {"base_commit_sha": rejected_sha} if rejected_sha else {}
                    )
                    phase = "delivery"
                elif phase == "delivery" and workflow_step is None:
                    phase = "review"
                else:
                    break
            ticket_key = None
            phase = None
            failure_code = "unknown"
    except Exception as error:
        evidence.pop("review_replacement_active", None)
        with managed_launch_lock, session_factory() as session:
            target = bind_from_session(session)
            repo = TrackerRepository(target)
            task = _task(repo, project_id, task_key)
            raw_meta = task.metadata_json if isinstance(task.metadata_json, Mapping) else {}
            raw_delivery = raw_meta.get("delivery")
            err_state: Mapping[str, Any] = (
                raw_delivery
                if isinstance(raw_delivery, Mapping)
                else (last_state if isinstance(last_state, Mapping) else {})
            )
            if invocation_cancelled() or not _delivery_active(task, handoff_id):
                if (
                    ticket_key is not None
                    and isinstance(raw_delivery, Mapping)
                    and raw_delivery.get("handoff_id") == handoff_id
                ):
                    if checkpoint := _upgrade_checkpoint(task, handoff_id):
                        evidence["upgrade_interruption"] = {
                            "upgrade_id": checkpoint["upgrade_id"],
                            "error": str(error),
                        }
                    else:
                        evidence["cancellation"] = {"status": "aborted", "error": str(error)}
                    _save_evidence(repo, project_id, ticket_key, evidence)
                _log.warning(
                    "delivery.aborted",
                    project_id=project_id,
                    task_id=task.id,
                    run_id=err_state.get("controller_run_id"),
                    mode=_delivery_mode(err_state),
                    outcome="aborted",
                    error_type=type(error).__name__,
                )
                return
            if ticket_key is not None:
                if isinstance(error, ValidationError) and (error.data or {}).get("code") == (
                    "invalid_agent_assignment"
                ):
                    evidence["assignment_error"] = deepcopy(error.data)
                if isinstance(error, ValidationError) and (error.data or {}).get("code") == (
                    "execution_requirement_mismatch"
                ):
                    evidence["execution_requirement_mismatch"] = deepcopy(error.data)
                plans = RunPlanRepository(target)
                ticket = repo.brief(project_id=project_id, ticket_key=ticket_key).ticket
                step = _workflow_step(plans, state, ticket)
                _save_evidence(
                    repo,
                    project_id,
                    ticket_key,
                    evidence,
                    **({} if step else {"status": "failed", "outcome": str(error)}),
                )
                if step and step.status == RunPlanStepStatus.RUNNING:
                    plans.record_step(
                        run_plan_id=state["run_plan_id"],
                        run_id=state["controller_run_id"],
                        project_id=project_id,
                        step_id=step.step_id,
                        status=RunPlanStepStatus.BLOCKED,
                        error=str(error),
                    )
            if isinstance(error, ValidationError) and (error.data or {}).get("code") == (
                "invalid_agent_assignment"
            ):
                failure_code = "workflow_changed"
            elif (
                isinstance(error, ValidationError)
                and (error.data or {}).get("code") == "execution_requirement_mismatch"
            ):
                failure_code = "execution_requirement"
            elif (
                isinstance(error, ValidationError)
                and (error.data or {}).get("code") == "step_output_validation"
            ):
                failure_code = "output_validation"
            _update_delivery(
                repo,
                project_id,
                task_key,
                status="stopped",
                reason=str(error),
                stop_context=_stop_context(
                    failure_code,
                    ticket=ticket if ticket_key else None,
                    phase=phase,
                    evidence=evidence,
                ),
            )
            _log.error(
                "delivery.failed",
                project_id=project_id,
                task_id=task.id,
                run_id=err_state.get("controller_run_id"),
                mode=_delivery_mode(err_state),
                outcome="failed",
                reason_code=failure_code,
                error_type=type(error).__name__,
            )
    finally:
        if scheduler is not None:
            release_delivery(
                session_factory=session_factory,
                scheduler=scheduler,
                project_id=project_id,
                task_key=task_key,
                handoff_id=handoff_id,
            )


_FACADE_ORIGINALS: dict[str, Any] = dict(globals())
