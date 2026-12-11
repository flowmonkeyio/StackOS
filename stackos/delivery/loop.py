"""Main task-delivery execution loop: ticket activation, baseline, pre-launch, and invocation."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import partial
from hashlib import sha256
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING, Any, Literal, cast

from apscheduler.schedulers.base import BaseScheduler
from sqlmodel import Session

from stackos.db.models import TrackerItemStatus, TrackerTask
from stackos.delivery._seam import resolve_seam
from stackos.delivery.abort import delivery_mode, detached_delivery_ctx, session_target
from stackos.delivery.capacity import release_delivery
from stackos.delivery.connected import run_connected_agent
from stackos.delivery.evaluation import evaluate_phase_result, normalize_phase_result
from stackos.delivery.managed_upgrade import (
    checkpoint_task,
    ticket_agents,
    validate_upgrade_checkpoint,
)
from stackos.delivery.prompts import build_agent_instructions, build_work_prompt
from stackos.delivery.receipts import (
    archive_attempt,
    record_execution_transition,
    record_native_session,
    retain_account_interruption,
    runtime_checkpoint,
    save_evidence,
)
from stackos.delivery.roles import (
    ACTOR,
    MAX_REPAIR_PASSES,
    RESULT_SCHEMA,
    assignment_occurrence,
    phase_agent,
    reporting_basis,
    ticket_role,
    validate_agent_assignments,
    validate_execution_requirements,
    validate_ticket_execution,
)
from stackos.delivery.selection import (
    delivery_active,
    excluded_child,
    get_task,
    no_ready_context,
    replacement_error,
    select_work,
    update_delivery,
    workflow_scope,
)
from stackos.delivery.settlement import commit_phase_outcome, handle_delivery_exception
from stackos.delivery.worktree import (
    archive_directory,
    candidate_commit,
    committed_head,
    evidence_only_candidate,
    launch_baseline,
    run_git,
)
from stackos.execution_context import (
    ExecutionContext,
    bind_execution_context,
    current_execution_context,
)
from stackos.host_mcp.agent_execution import managed_launch_lock
from stackos.host_mcp.result import AgentRunResult
from stackos.host_mcp.service import ActiveInvocation, AgentExecutionScope, run_agent
from stackos.logging import get_logger
from stackos.repositories.base import ConflictError, NotFoundError, ValidationError
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.tracker.schema import TrackerTaskOut, TrackerTicketOut
from stackos.task_candidates import archive_candidate

if TYPE_CHECKING:
    from stackos.local_runtime.exchange import InvocationExchange
    from stackos.repositories.run_plan_views import RunPlanStepOut

_log = get_logger("stackos.delivery")


@dataclass
class LoopContext:
    """Mutable per-handoff execution state shared across loop phases and callbacks."""

    session_factory: Callable[[], Session]
    project_id: int
    task_key: str
    handoff_id: str
    scheduler: BaseScheduler | None
    local_invocations: InvocationExchange | None
    bind_from_session: Callable[[Session], ExecutionContext | Session]
    cancellation: Event | None = None
    ticket_key: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    phase: str | None = None
    failure_code: str = "unknown"
    delivery_started_logged: bool = False
    last_state: dict[str, Any] = field(default_factory=dict)

    def invocation_cancelled(self) -> bool:
        """Return True once an active invocation has been flagged for cancellation."""
        return self.cancellation is not None and self.cancellation.is_set()

    def launch_allowed(self) -> bool:
        """Check whether the project and task handoff remain eligible for native launch."""
        task_fn = resolve_seam(get_task, "_task", "get_task")
        active_fn = resolve_seam(delivery_active, "_delivery_active", "delivery_active")
        with self.session_factory() as session:
            from stackos.db.models import Project

            target = self.bind_from_session(session)
            project = session.get(Project, self.project_id)
            if project is None or project.cleanup_json is not None:
                return False
            repo = TrackerRepository(target)
            return not self.invocation_cancelled() and active_fn(
                task_fn(repo, self.project_id, self.task_key), self.handoff_id
            )

    def execution_changed(self, call: ActiveInvocation, active: bool) -> None:
        """Mirror invocation start/finish metadata into live evidence and DB observations."""
        retain_fn = resolve_seam(
            retain_account_interruption,
            "_retain_account_interruption",
            "retain_account_interruption",
        )
        record_fn = resolve_seam(
            record_execution_transition,
            "_record_execution_transition",
            "record_execution_transition",
        )
        if active:
            retain_fn(self.evidence, call)
        receipt = self.evidence.get(call.scope.phase or "")
        if isinstance(receipt, dict) and (
            receipt.get("execution", {}).get("invocation_id") not in {None, call.invocation_id}
            or (not active and "execution" not in receipt)
        ):
            return  # A late predecessor callback cannot own a reporting continuation.
        # Keep the original native fence after its registry/readers retire. A
        # canonical reopen authorizes new work, never this cancelled return.
        self.cancellation = call.cancelled
        if (
            call.scope.phase is not None
            and call.scope.ticket_key == self.ticket_key
            and call.scope.attempt == self.evidence.get("attempt")
        ):
            receipt = self.evidence.get(call.scope.phase)
            if isinstance(receipt, dict):
                receipt["execution"] = call.projection()
                if not active:
                    receipt["finished_at"] = call.finished_at
                if call.usage is not None:
                    receipt["usage"] = deepcopy(call.usage)
                elif not active:
                    receipt.pop("usage", None)
        record_fn(self.session_factory, call, active, handoff_id=self.handoff_id)

    def log_agent_completed(
        self,
        task_id_val: int | None,
        state_val: Mapping[str, Any],
        phase_val: str | None,
        attempt_val: Any,
        exit_code_val: int | None,
        outcome_val: str,
        duration_ms_val: int,
    ) -> None:
        """Emit the structured ``delivery.agent.completed`` audit log entry."""
        _log.info(
            "delivery.agent.completed",
            project_id=self.project_id,
            task_id=task_id_val,
            run_id=state_val.get("controller_run_id"),
            role="review" if phase_val == "review" else "delivery",
            attempt=attempt_val,
            exit_code=exit_code_val,
            outcome=outcome_val,
            duration_ms=duration_ms_val,
        )


@dataclass
class TicketWork:
    """Selected ticket scope and transition flags across its delivery/review phases."""

    state: dict[str, Any]
    selected: TrackerTicketOut
    workflow_step: RunPlanStepOut | None
    selected_agents: dict[str, dict[str, Any]]
    role: str
    replacement: str | None
    reconciliation: str | None
    review_only: str | None
    runtime_cursor: dict[str, Any]
    upgrading: bool
    upgrade_phase: str | None
    baseline_pending: bool = True
    candidate_required: bool = False
    baseline_clean: bool = False
    reporting_correction: dict[str, Any] | None = None


@dataclass
class _PhaseIdentity:
    selected_role: str
    agent: dict[str, Any]
    native_session: dict[str, Any] | None
    sandbox: str
    session_snapshot: dict[str, Any]
    host_key: str
    selection: dict[str, Any]
    identity: dict[str, Any]
    resume_thread_id: str | None


@dataclass
class PrelaunchContext:
    """Durable pre-launch snapshot captured under ``managed_launch_lock`` before invocation."""

    launch: dict[str, Any]
    occurrence: dict[str, Any]
    brief: dict[str, Any]
    completed_tickets: list[dict[str, Any]]
    child_dispositions: list[dict[str, Any]]
    completed_ticket_keys: set[str]
    setup_context: dict[str, Any] | None


def _validate_continuations_locked(
    ctx: LoopContext,
    session: Session,
    repo: TrackerRepository,
    task: TrackerTaskOut,
    state: dict[str, Any],
) -> bool:
    validate_cp_fn = resolve_seam(
        validate_upgrade_checkpoint,
        "_validate_upgrade_checkpoint",
        "validate_upgrade_checkpoint",
    )
    checkpoint_fn = resolve_seam(checkpoint_task, "_checkpoint_task", "checkpoint_task")
    update_fn = resolve_seam(update_delivery, "_update_delivery", "update_delivery")

    runtime_cursor = state.get("runtime_continuation") or {}
    if runtime_cursor.get("handoff_id") == ctx.handoff_id:
        validate_cp_fn(
            session,
            cast(TrackerTask, task),
            state,
            state["continuation_intent"],
            consumed=True,
        )
    cursor = state.get("upgrade_continuation") or {}
    if cursor.get("handoff_id") == ctx.handoff_id:
        checkpoint = deepcopy(state["upgrade_checkpoint"])
        try:
            validate_cp_fn(session, cast(TrackerTask, task), state, checkpoint, consumed=True)
        except (ValidationError, NotFoundError, ConflictError, OSError) as error:
            checkpoint.update(status="held", issues=[str(error)])
            checkpoint_fn(session, cast(TrackerTask, task), checkpoint)
            session.commit()
            update_fn(repo, ctx.project_id, ctx.task_key, status="stopped", reason=str(error))
            _log.warning(
                "delivery.stopped",
                project_id=ctx.project_id,
                task_id=task.id,
                run_id=state.get("controller_run_id"),
                mode=delivery_mode(state),
                outcome="stopped",
                reason_code="upgrade_checkpoint_held",
                error_type=type(error).__name__,
            )
            return False
    return True


def _prepare_ticket_attempt_state(
    ctx: LoopContext,
    state: dict[str, Any],
    ticket_key: str,
    workflow_step_obj: RunPlanStepOut | None,
    selected_agents: dict[str, dict[str, Any]],
    runtime_cursor: dict[str, Any],
) -> tuple[str | None, str | None, str | None, bool, str | None]:
    archive_dir_fn = resolve_seam(archive_directory, "_archive_directory", "archive_directory")
    archive_cand_fn = resolve_seam(archive_candidate, "archive_candidate")
    archive_attempt_fn = resolve_seam(archive_attempt, "_archive_attempt", "archive_attempt")
    replace_err_fn = resolve_seam(replacement_error, "_replacement_error", "replacement_error")

    evidence = ctx.evidence
    if workflow_step_obj is None:
        evidence.setdefault("repair_count", int(bool(evidence.get("repair_pass_used"))))
    replacement = evidence.get("review_replacement_pending")
    continuation = evidence.get("review_replacement_active")
    reconciliation = evidence.get("candidate_reconciliation_pending") or evidence.get(
        "candidate_reconciliation_active"
    )
    review_only = replacement or continuation
    cursor = state.get("upgrade_continuation") or runtime_cursor
    upgrading = cursor.get("handoff_id") == ctx.handoff_id
    upgrade_phase = (
        cursor.get("phase")
        if cursor.get("handoff_id") == ctx.handoff_id and cursor.get("ticket_key") == ticket_key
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
                    else {"handoff_id": ctx.handoff_id}
                ),
                "attempt": evidence["attempt"],
                "phase": upgrade_phase,
                "receipt": deepcopy(evidence.get(upgrade_phase)),
            }
        )
    elif reconciliation:
        recovery = state.get("candidate_reconciliation", {})
        if (
            workflow_step_obj is not None
            or recovery.get("reconciliation_id") != reconciliation
            or recovery.get("ticket_key") != ticket_key
            or recovery.get("attempt") != evidence.get("attempt")
            or recovery.get("repair_count") != evidence.get("repair_count")
            or recovery.get("candidate") != evidence.get("candidate")
            or recovery.get("review_thread_id")
            != evidence.get("sessions", {}).get("review", {}).get("thread_id")
        ):
            raise ValidationError("Candidate reconciliation transition changed")
        archive_cand_fn(archive_dir_fn(state), evidence["candidate"])
        if evidence.get("candidate_reconciliation_active") and evidence.get("review"):
            receipt = evidence["review"]
            if any(key in receipt for key in ("exit_code", "result", "validation_error")):
                raise ValidationError("Candidate reconciliation review already returned")
            evidence.setdefault("runtime_interruptions", []).append(
                {
                    "handoff_id": ctx.handoff_id,
                    "attempt": evidence["attempt"],
                    "phase": "review",
                    "receipt": deepcopy(receipt),
                }
            )
    elif review_only:
        recovery = state.get("review_replacement", {})
        if (
            workflow_step_obj is not None
            or recovery.get("replacement_id") != review_only
            or recovery.get("target", {}).get("ticket_key") != ticket_key
            or recovery.get("reviewer_snapshot_digest")
            != sha256(
                json.dumps(selected_agents["review_agent"], sort_keys=True).encode()
            ).hexdigest()
            or recovery.get("candidate_commit_sha")
            != evidence.get("candidate", {}).get("commit_sha")
        ):
            raise replace_err_fn("transition", "Review replacement transition lost ownership")
        if continuation:
            receipt = evidence.get("review", {})
            if not evidence.get("sessions", {}).get("review") or any(
                key in receipt for key in ("exit_code", "result", "validation_error")
            ):
                raise replace_err_fn(
                    "continuation",
                    "Interrupted replacement requires its saved review session",
                )
            # Preserve the interrupted invocation in attempt history,
            # while retaining the same delivered candidate and writer.
            delivered = evidence["delivery"]
            delivery_attempt = evidence["delivery_reused_from_attempt"]
            archive_attempt_fn(evidence)
            evidence["delivery"] = delivered
            evidence["delivery_reused_from_attempt"] = delivery_attempt
    else:
        archive_attempt_fn(evidence)
    return replacement, reconciliation, review_only, upgrading, upgrade_phase


def _select_and_activate_ticket(ctx: LoopContext) -> Literal["continue", "done"] | TicketWork:
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    task_fn = resolve_seam(get_task, "_task", "get_task")
    active_fn = resolve_seam(delivery_active, "_delivery_active", "delivery_active")
    excluded_fn = resolve_seam(excluded_child, "_excluded_child", "excluded_child")
    update_fn = resolve_seam(update_delivery, "_update_delivery", "update_delivery")
    scope_fn = resolve_seam(workflow_scope, "_workflow_scope", "workflow_scope")
    select_fn = resolve_seam(select_work, "_select_work", "select_work")
    no_ready_fn = resolve_seam(no_ready_context, "_no_ready_context", "no_ready_context")
    ticket_agents_fn = resolve_seam(ticket_agents, "_ticket_agents", "ticket_agents")
    validate_assign_fn = resolve_seam(
        validate_agent_assignments, "_validate_agent_assignments", "validate_agent_assignments"
    )
    role_fn = resolve_seam(ticket_role, "_ticket_role", "ticket_role")
    validate_ticket_fn = resolve_seam(
        validate_ticket_execution, "_validate_ticket_execution", "validate_ticket_execution"
    )

    with lock, ctx.session_factory() as session:
        target = ctx.bind_from_session(session)
        repo = TrackerRepository(target)
        task = task_fn(repo, ctx.project_id, ctx.task_key)
        if ctx.invocation_cancelled() or not active_fn(task, ctx.handoff_id, allow_completion=True):
            return "done"
        state = (task.metadata_json or {})["delivery"]
        ctx.last_state = state
        runtime_cursor = state.get("runtime_continuation") or {}
        if not _validate_continuations_locked(ctx, session, repo, task, state):
            return "done"
        snapshot = repo.get(project_id=ctx.project_id, task_key=ctx.task_key, include_graph=False)
        tickets_by_key = {t.key: t for t in snapshot.tickets}
        if snapshot.tickets and all(
            t.status == TrackerItemStatus.COMPLETE or excluded_fn(t, tickets_by_key)
            for t in snapshot.tickets
        ):
            update_fn(
                repo, ctx.project_id, ctx.task_key, status="complete", ticket_key=None, reason=None
            )
            _log.info(
                "delivery.completed",
                project_id=ctx.project_id,
                task_id=task.id,
                run_id=state.get("controller_run_id"),
                mode=delivery_mode(state),
                outcome="complete",
            )
            return "done"
        if task.status == TrackerItemStatus.COMPLETE:
            return "done"  # Completion permits controller closeout only, never native dispatch.
        scope_fn(repo, ctx.project_id, task, state.get("run_plan_id"), state.get("step_id"))
        plans = RunPlanRepository(target)
        if state.get("run_plan_id"):
            plans.validate_delivery_controller(
                run_plan_id=state["run_plan_id"],
                project_id=ctx.project_id,
                run_id=state["controller_run_id"],
            )
        selected, workflow_step_obj, progressed = select_fn(
            repo, plans, ctx.project_id, ctx.task_key, state
        )
        if progressed:
            return "continue"
        if selected is None:
            update_fn(
                repo,
                ctx.project_id,
                ctx.task_key,
                status="stopped",
                ticket_key=None,
                reason="No pending ticket is ready for delivery.",
                stop_context=no_ready_fn(snapshot.tickets, plans, state, ctx.project_id),
            )
            _log.info(
                "delivery.stopped",
                project_id=ctx.project_id,
                task_id=task.id,
                run_id=state.get("controller_run_id"),
                mode=delivery_mode(state),
                outcome="stopped",
                reason_code="no_ready_work",
            )
            return "done"
        ctx.ticket_key = selected.key
        ctx.failure_code = "unknown"
        ctx.evidence = deepcopy(
            (selected.completion_evidence_json or {}).get("automatic_delivery", {})
        )
        if any(
            item.get("status") != "accepted"
            for item in ctx.evidence.get("reporting_corrections", [])
        ):
            raise ValidationError(
                "Reporting correction allowance already consumed; "
                "explicit reconciliation required without replaying work"
            )
        selected_agents = ticket_agents_fn(state, ctx.evidence)
        validate_assign_fn(
            selected_agents,
            state.get("agent_assignments", {}),
            {ticket.key for ticket in snapshot.tickets},
        )
        role = role_fn(selected_agents, state.get("agent_assignments", {}), selected.key)
        validate_ticket_fn(
            selected_agents, role, ctx.evidence, workflow=workflow_step_obj is not None
        )
        (
            replacement,
            reconciliation,
            review_only,
            upgrading,
            upgrade_phase,
        ) = _prepare_ticket_attempt_state(
            ctx,
            state,
            selected.key,
            workflow_step_obj,
            selected_agents,
            runtime_cursor,
        )
        if workflow_step_obj is None:
            repo.update_ticket(
                project_id=ctx.project_id,
                ticket_key=selected.key,
                patch_json={
                    "status": "in-progress",
                    "assignee": state.get("agents", state)[role]["name"],
                },
                actor=ACTOR,
            )
        update_fn(repo, ctx.project_id, ctx.task_key, status="running", ticket_key=selected.key)
        if not ctx.delivery_started_logged:
            ctx.delivery_started_logged = True
            _log.info(
                "delivery.started",
                project_id=ctx.project_id,
                task_id=task.id,
                run_id=state.get("controller_run_id"),
                mode=delivery_mode(state),
                **({"connection_id": state["connection_id"]} if state.get("connection_id") else {}),
            )
        return TicketWork(
            state=state,
            selected=selected,
            workflow_step=workflow_step_obj,
            selected_agents=selected_agents,
            role=role,
            replacement=replacement,
            reconciliation=reconciliation,
            review_only=review_only,
            runtime_cursor=runtime_cursor,
            upgrading=upgrading,
            upgrade_phase=upgrade_phase,
        )


def _prepare_phase_identity(
    ctx: LoopContext,
    work: TicketWork,
    phase: str,
) -> _PhaseIdentity:
    validate_req_fn = resolve_seam(
        validate_execution_requirements,
        "_validate_execution_requirements",
        "validate_execution_requirements",
    )
    phase_agent_fn = resolve_seam(phase_agent, "_phase_agent", "phase_agent")
    archive_dir_fn = resolve_seam(archive_directory, "_archive_directory", "archive_directory")
    archive_cand_fn = resolve_seam(archive_candidate, "archive_candidate")

    state = work.state
    evidence = ctx.evidence
    selected_role = (
        work.role if work.workflow_step is not None or phase == "delivery" else "review_agent"
    )
    agent = work.selected_agents[selected_role]
    sessions = evidence.setdefault("sessions", {})
    native_session = sessions.get(phase)
    sandbox = validate_req_fn(selected_role, agent, phase=phase, native_session=native_session)
    agent = phase_agent_fn(agent, native_session)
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

        with ctx.session_factory() as binding_session:
            binding_target = ctx.bind_from_session(binding_session)
            matching = {
                b.project_id
                for b in WorkspaceRepository(binding_target).list_bindings()
                if b.last_known_root
                and Path(b.last_known_root).resolve() == Path(state["project_dir"]).resolve()
            }
        if matching != {ctx.project_id}:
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
        **({"connection_id": state["connection_id"]} if state.get("connection_id") else {}),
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
            raise ValidationError("Ticket role session selection changed; cannot resume")
        resume_thread_id = native_session["thread_id"]
    elif any(phase in attempt for attempt in evidence["attempts"]) and not work.replacement:
        raise ValidationError(f"Cannot resume {phase}: missing native session ID")
    if phase == "review" and evidence.get("candidate", {}).get("kind") == "archives":
        ctx.failure_code = "candidate_validation"
        archive_cand_fn(archive_dir_fn(state), evidence["candidate"])
    return _PhaseIdentity(
        selected_role=selected_role,
        agent=agent,
        native_session=native_session,
        sandbox=sandbox,
        session_snapshot=session_snapshot,
        host_key=host_key,
        selection=selection,
        identity=identity,
        resume_thread_id=resume_thread_id,
    )


def _resolve_launch_baseline(
    ctx: LoopContext,
    work: TicketWork,
    phase: str,
    native_session: dict[str, Any] | None,
) -> None:
    if not work.baseline_pending:
        return
    launch_base_fn = resolve_seam(launch_baseline, "_launch_baseline", "launch_baseline")
    commit_fn = resolve_seam(candidate_commit, "_candidate_commit", "candidate_commit")
    git_fn = resolve_seam(run_git, "_git", "run_git")

    state = work.state
    evidence = ctx.evidence
    assert ctx.ticket_key is not None
    work.candidate_required = bool(
        work.workflow_step is None
        and evidence.get("candidate", {}).get("kind") != "archives"
        and (
            evidence.get("candidate", {}).get("commit_sha")
            or any(
                "commit_sha"
                in json.loads(
                    (attempt.get("delivery", {}).get("result") or {}).get("outputs", "{}")
                )
                for attempt in evidence["attempts"]
            )
        )
    )
    ctx.failure_code = "candidate_validation"
    if state.get("connection_id"):
        evidence["candidate"] = deepcopy(
            evidence.get("candidate")
            or (
                {"base_commit_sha": state["base_commit_sha"]}
                if state.get("base_commit_sha")
                else {}
            )
        )
    elif work.upgrade_phase:
        # The checkpoint validated the exact source and candidate.
        # Do not replace the original delivery base or replay review.
        if evidence.get("owned_work"):
            launch_base_fn(state["project_dir"], ctx.ticket_key, evidence, phase, native_session)
    elif work.review_only:
        commit_fn(
            state["project_dir"],
            evidence["candidate"]["commit_sha"],
            evidence["candidate"].get("base_commit_sha"),
        )
    else:
        evidence["candidate"] = launch_base_fn(
            state["project_dir"], ctx.ticket_key, evidence, phase, native_session
        )
    work.baseline_clean = bool(
        evidence["candidate"].get("base_commit_sha")
        and not state.get("connection_id")
        and not git_fn(state["project_dir"], "status", "--porcelain", "--untracked-files=all")
    )
    work.baseline_pending = False
    evidence.setdefault("launch_baseline_clean", work.baseline_clean)
    ctx.failure_code = "unknown"


def _persist_prelaunch_state(
    ctx: LoopContext,
    work: TicketWork,
    phase: str,
    ident: _PhaseIdentity,
) -> PrelaunchContext | None:
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    task_fn = resolve_seam(get_task, "_task", "get_task")
    active_fn = resolve_seam(delivery_active, "_delivery_active", "delivery_active")
    scope_fn = resolve_seam(workflow_scope, "_workflow_scope", "workflow_scope")
    basis_fn = resolve_seam(reporting_basis, "_reporting_basis", "reporting_basis")
    occurrence_fn = resolve_seam(
        assignment_occurrence, "_assignment_occurrence", "assignment_occurrence"
    )
    evidence_only_fn = resolve_seam(
        evidence_only_candidate, "_evidence_only_candidate", "evidence_only_candidate"
    )
    head_fn = resolve_seam(committed_head, "_committed_head", "committed_head")
    update_fn = resolve_seam(update_delivery, "_update_delivery", "update_delivery")
    save_fn = resolve_seam(save_evidence, "_save_evidence", "save_evidence")
    checkpoint_fn = resolve_seam(runtime_checkpoint, "_runtime_checkpoint", "runtime_checkpoint")
    excluded_fn = resolve_seam(excluded_child, "_excluded_child", "excluded_child")
    max_repair_passes = resolve_seam(MAX_REPAIR_PASSES, "MAX_REPAIR_PASSES")

    state = work.state
    evidence = ctx.evidence
    assert ctx.ticket_key is not None
    ticket_key = ctx.ticket_key

    with lock, ctx.session_factory() as session:
        target = ctx.bind_from_session(session)
        repo = TrackerRepository(target)
        task = task_fn(repo, ctx.project_id, ctx.task_key)
        if ctx.invocation_cancelled() or not active_fn(task, ctx.handoff_id):
            return None
        scope_fn(repo, ctx.project_id, task, state.get("run_plan_id"), state.get("step_id"))
        if (
            work.reporting_correction is not None
            and basis_fn(
                repo,
                RunPlanRepository(target),
                ctx.project_id,
                ticket_key,
                state,
                work.workflow_step,
            )
            != work.reporting_correction["basis"]
        ):
            raise ValidationError("Reporting correction state changed before resume")
        brief = repo.brief(project_id=ctx.project_id, ticket_key=ticket_key).model_dump(mode="json")
        occurrence = occurrence_fn(
            brief,
            evidence,
            work.selected_agents[ident.selected_role],
            ident.agent,
            ident.resume_thread_id,
        )
        if work.workflow_step is None:
            # Reject impossible corrections before recording a launch or
            # charging a repair. Final validation still checks returned work.
            ctx.failure_code = "candidate_validation"
            admitted = evidence_only_fn(occurrence, evidence, state["project_dir"], brief)
            if admitted is not None:
                evidence["candidate"] = deepcopy(admitted)
                occurrence["candidate"] = deepcopy(admitted)
            if (
                phase == "delivery"
                and work.candidate_required
                and not state.get("connection_id")
                and not work.baseline_clean
                and "owned_work" not in evidence
            ):
                head_fn(state["project_dir"])
            ctx.failure_code = "unknown"
        if (
            work.workflow_step is None
            and phase == "delivery"
            and not work.upgrade_phase
            and work.reporting_correction is None
            and evidence["attempts"]
            and evidence["attempts"][-1].get("review", {}).get("validated_outcome") == "repair"
        ):
            if evidence["repair_count"] >= max_repair_passes:
                raise ValidationError(
                    f"Automatic repair limit reached ({max_repair_passes} passes)"
                )
            # Requeue resumes the same counted pass; a pending rejected
            # review consumes the next pass only after candidate admission.
            evidence["repair_count"] += 1
            occurrence["repair_count"] = evidence["repair_count"]
        launch = {
            **ident.identity,
            "sandbox": ident.sandbox,
            "started_at": datetime.now(UTC).isoformat(),
            **({"resume_thread_id": ident.resume_thread_id} if ident.resume_thread_id else {}),
        }
        evidence[phase] = {
            "agent": ident.agent["name"],
            "selected_role": ident.selected_role,
            "launch": launch,
            "occurrence": occurrence,
        }
        if work.reconciliation:
            evidence.pop("candidate_reconciliation_pending", None)
            evidence["candidate_reconciliation_active"] = work.reconciliation
        if work.replacement:
            evidence.pop("review_replacement_pending")
            evidence["review_replacement_active"] = work.replacement
            evidence["review_replacements"][-1]["replacement_attempt"] = evidence["attempt"]
            work.replacement = None
        if work.upgrading:
            continuation_changes: dict[str, Any] = {
                "runtime_continuation" if work.runtime_cursor else "upgrade_continuation": None
            }
            if not work.runtime_cursor:
                # Preserve the upgrade owner's observed settlement
                # when a later ordinary continuation rotates the task fence.
                checkpoint = deepcopy(
                    (task_fn(repo, ctx.project_id, ctx.task_key).metadata_json or {})["delivery"][
                        "upgrade_checkpoint"
                    ]
                )
                checkpoint["continuation_settled_handoff_id"] = ctx.handoff_id
                continuation_changes["upgrade_checkpoint"] = checkpoint
            update_fn(repo, ctx.project_id, ctx.task_key, **continuation_changes)
            work.upgrade_phase = None
            work.upgrading = False
        work.review_only = None
        save_fn(repo, ctx.project_id, ticket_key, evidence)
        current = task_fn(repo, ctx.project_id, ctx.task_key)
        current_state = (current.metadata_json or {})["delivery"]
        if current_state.get("continuation_intent") and work.reporting_correction is None:
            update_fn(
                repo,
                ctx.project_id,
                ctx.task_key,
                continuation_intent=checkpoint_fn(
                    session, current, current_state, evidence, phase=phase
                ),
            )
        brief = repo.brief(project_id=ctx.project_id, ticket_key=ticket_key).model_dump(mode="json")
        task_tickets = repo.get(
            project_id=ctx.project_id, task_key=ctx.task_key, include_graph=False
        ).tickets
        completed_tickets = [
            t.model_dump(mode="json")
            for t in task_tickets
            if t.status == TrackerItemStatus.COMPLETE
        ]
        tickets_by_key = {t.key: t for t in task_tickets}
        child_dispositions = [
            t.model_dump(mode="json") for t in task_tickets if excluded_fn(t, tickets_by_key)
        ]
        # Progress detection must retain the full set even when a ticket
        # is outside the model's current prerequisite/integration scope.
        completed_ticket_keys = {ticket["key"] for ticket in completed_tickets}
        from stackos.project_setup_execution import assignment_context

        setup_context = assignment_context(
            session, ctx.project_id, current, work.selected, phase, completed_tickets
        )
        if (
            work.reporting_correction is not None
            and work.reporting_correction.get("setup_revision") is not None
            and (
                setup_context is None
                or {key: setup_context[key] for key in ("request_id", "expected_revision")}
                != work.reporting_correction["setup_revision"]
            )
        ):
            ctx.failure_code = "output_validation"
            raise ValidationError(
                "Reporting correction setup revision changed before resume; "
                "explicit reconciliation required"
            )
        return PrelaunchContext(
            launch=launch,
            occurrence=occurrence,
            brief=brief,
            completed_tickets=completed_tickets,
            child_dispositions=child_dispositions,
            completed_ticket_keys=completed_ticket_keys,
            setup_context=setup_context,
        )


def _invoke_phase_agent(
    ctx: LoopContext,
    work: TicketWork,
    phase: str,
    ident: _PhaseIdentity,
    prelaunch: PrelaunchContext,
) -> tuple[AgentRunResult, Any, int]:
    from stackos.repositories.tracker.agent_stats import _receipt_items

    evidence = ctx.evidence
    state = work.state
    assert ctx.ticket_key is not None

    prior_review = next(
        (attempt["review"] for attempt in reversed(evidence["attempts"]) if "review" in attempt),
        None,
    )
    # Earlier approvals describe historical candidates. Current ticket
    # context is authoritative when an agent reopens accepted work.
    if prior_review and prior_review.get("validated_outcome") != "repair":
        prior_review = None
    previous = next(
        (
            receipt.get("usage")
            for (_, receipt_phase, _), receipt in reversed(
                _receipt_items({"automatic_delivery": evidence}, require_launch=False).items()
            )
            if receipt_phase == phase and receipt is not evidence[phase]
        ),
        None,
    )
    handoffs: list[Any] = []
    if state.get("connection_id"):
        assert ctx.local_invocations is not None
        connected_runner = resolve_seam(
            run_connected_agent, "_run_connected_agent", "run_connected_agent"
        )
        runner: Callable[..., Any] = partial(
            connected_runner,
            session_factory=ctx.session_factory,
            connection_id=state["connection_id"],
            exchange=ctx.local_invocations,
            candidate=evidence["candidate"],
            handoffs=handoffs,
        )
    else:
        runner = resolve_seam(run_agent, "run_agent")

    captured_identity = deepcopy(ident.identity)
    captured_snapshot = deepcopy(ident.session_snapshot)

    def _on_process_started(call: ActiveInvocation) -> None:
        resolve_seam(
            record_execution_transition,
            "_record_execution_transition",
            "record_execution_transition",
        )(
            ctx.session_factory,
            call,
            True,
            handoff_id=ctx.handoff_id,
            process_only=True,
        )

    def _on_session_attached(call: ActiveInvocation) -> None:
        resolve_seam(
            record_native_session,
            "_record_native_session",
            "record_native_session",
        )(
            ctx.session_factory,
            call,
            handoff_id=ctx.handoff_id,
            evidence=evidence,
            identity=captured_identity,
            session_snapshot=captured_snapshot,
        )

    schema = RESULT_SCHEMA
    prompt_text = build_work_prompt(
        workflow_step=work.workflow_step,
        phase=phase,
        reporting_correction=work.reporting_correction,
        setup_context=prelaunch.setup_context,
        occurrence=prelaunch.occurrence,
        brief=prelaunch.brief,
        evidence=evidence,
        prior_review=prior_review,
        completed_tickets=prelaunch.completed_tickets,
        child_dispositions=prelaunch.child_dispositions,
    )
    agent_started = time.perf_counter()
    raw_result = runner(
        ident.host_key,
        state["project_dir"] or "",
        build_agent_instructions(ident.agent),
        prompt_text,
        schema,
        sandbox=ident.sandbox,
        execution_scope=AgentExecutionScope(
            project_id=ctx.project_id,
            task_key=ctx.task_key,
            ticket_key=ctx.ticket_key,
            agent=ident.agent["name"],
            attempt=evidence["attempt"],
            phase=phase,
        ),
        on_execution_change=ctx.execution_changed,
        on_process_started=_on_process_started,
        on_session_attached=_on_session_attached,
        launch_allowed=ctx.launch_allowed,
        **(
            {"mcp_route_identity": state["mcp_route_identities"][ident.selected_role]}
            if ident.selected_role in state.get("mcp_route_identities", {})
            else {}
        ),
        **(
            {"mcp_config_ref": state["mcp_config_ref"]}
            if state.get("mcp_config_ref") is not None
            else {}
        ),
        **({"previous_usage": previous} if previous is not None else {}),
        **ident.selection,
        **(
            {"native_settings": ident.agent["native_settings"]}
            if ident.agent.get("source_ref")
            else {}
        ),
        **({"resume_thread_id": ident.resume_thread_id} if ident.resume_thread_id else {}),
    )
    agent_duration_ms = int((time.perf_counter() - agent_started) * 1000)
    remote_handoff = handoffs[0] if handoffs else None
    result = normalize_phase_result(
        result=raw_result,
        schema=schema,
        host_key=ident.host_key,
        agent=ident.agent,
        selected_role=ident.selected_role,
        phase=phase,
        launch=prelaunch.launch,
        occurrence=prelaunch.occurrence,
        evidence=evidence,
        previous_usage=previous,
    )
    return result, remote_handoff, agent_duration_ms


def run_delivery_body(
    *,
    session_factory: Callable[[], Session],
    project_id: int,
    task_key: str,
    handoff_id: str,
    scheduler: BaseScheduler | None = None,
    local_invocations: InvocationExchange | None = None,
    bind_from_session: Callable[[Session], ExecutionContext | Session],
) -> None:
    """Execute one delivery handoff across ready tickets until completion, stop, or cancel."""
    ctx = LoopContext(
        session_factory=session_factory,
        project_id=project_id,
        task_key=task_key,
        handoff_id=handoff_id,
        scheduler=scheduler,
        local_invocations=local_invocations,
        bind_from_session=bind_from_session,
    )
    archive_attempt_fn = resolve_seam(archive_attempt, "_archive_attempt", "archive_attempt")
    try:
        while True:
            selection = _select_and_activate_ticket(ctx)
            if selection == "done":
                return
            if selection == "continue":
                continue
            work = selection
            phase = work.upgrade_phase or (
                "review"
                if work.review_only
                or work.reconciliation
                or (work.workflow_step is not None and work.role == "review_agent")
                else "delivery"
            )
            ctx.phase = phase
            while True:
                ident = _prepare_phase_identity(ctx, work, phase)
                _resolve_launch_baseline(ctx, work, phase, ident.native_session)
                prelaunch = _persist_prelaunch_state(ctx, work, phase, ident)
                if prelaunch is None:
                    return
                result, remote_handoff, agent_duration_ms = _invoke_phase_agent(
                    ctx, work, phase, ident, prelaunch
                )
                assert ctx.ticket_key is not None
                evaluated = evaluate_phase_result(
                    result=result,
                    state=work.state,
                    ticket_key=ctx.ticket_key,
                    workflow_step=work.workflow_step,
                    phase=phase,
                    host_key=ident.host_key,
                    identity=ident.identity,
                    session_snapshot=ident.session_snapshot,
                    resume_thread_id=ident.resume_thread_id,
                    evidence=ctx.evidence,
                    occurrence=prelaunch.occurrence,
                    brief=prelaunch.brief,
                    candidate_required=work.candidate_required,
                    baseline_clean=work.baseline_clean,
                    reporting_correction=work.reporting_correction,
                    reconciliation=work.reconciliation,
                )
                work.reconciliation = evaluated.reconciliation
                outcome = commit_phase_outcome(
                    ctx,
                    work,
                    phase,
                    result,
                    remote_handoff,
                    prelaunch,
                    evaluated,
                    agent_duration_ms,
                )
                if outcome == "return":
                    return
                if outcome == "correction":
                    continue
                if outcome == "break":
                    break
                if evaluated.repair:
                    rejected_archive = (
                        deepcopy(ctx.evidence["candidate"])
                        if ctx.evidence["candidate"].get("kind") == "archives"
                        else None
                    )
                    rejected_sha = ctx.evidence["candidate"].get("commit_sha")
                    archive_attempt_fn(ctx.evidence)
                    ctx.evidence["candidate"] = rejected_archive or (
                        {"base_commit_sha": rejected_sha} if rejected_sha else {}
                    )
                    phase = "delivery"
                    ctx.phase = phase
                elif phase == "delivery" and work.workflow_step is None:
                    phase = "review"
                    ctx.phase = phase
                else:
                    break
            ctx.ticket_key = None
            ctx.phase = None
            ctx.failure_code = "unknown"
    except Exception as error:
        handle_delivery_exception(ctx, error)
    finally:
        if scheduler is not None:
            release_fn = resolve_seam(release_delivery, "release_delivery")
            release_fn(
                session_factory=session_factory,
                scheduler=scheduler,
                project_id=project_id,
                task_key=task_key,
                handoff_id=handoff_id,
            )


def run_delivery(
    *,
    session_factory: Callable[[], Session],
    project_id: int,
    task_key: str,
    handoff_id: str,
    scheduler: BaseScheduler | None = None,
    local_invocations: InvocationExchange | None = None,
    execution_context: ExecutionContext | None = None,
) -> None:
    """Bind detached project execution context and run the delivery controller loop."""
    with ExitStack() as ctx_stack:
        session_ctx_bound = False
        active_ctx = (
            execution_context if execution_context is not None else current_execution_context()
        )
        if active_ctx is not None:
            ctx_stack.enter_context(
                bind_execution_context(detached_delivery_ctx(active_ctx, project_id=project_id))
            )

        def _bind_from_session(session: Session) -> ExecutionContext | Session:
            nonlocal session_ctx_bound
            _, target = session_target(session)
            if isinstance(target, ExecutionContext) and not session_ctx_bound:
                ctx_stack.enter_context(
                    bind_execution_context(detached_delivery_ctx(target, project_id=project_id))
                )
                session_ctx_bound = True
            return target

        resolve_seam(run_delivery_body, "_run_delivery_body", "run_delivery_body")(
            session_factory=session_factory,
            project_id=project_id,
            task_key=task_key,
            handoff_id=handoff_id,
            scheduler=scheduler,
            local_invocations=local_invocations,
            bind_from_session=_bind_from_session,
        )


__all__ = [
    "LoopContext",
    "PrelaunchContext",
    "TicketWork",
    "run_delivery",
    "run_delivery_body",
]
