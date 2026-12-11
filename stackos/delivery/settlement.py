"""Post-invocation commit, workflow-step settlement, reporting correction, and error handling."""

from __future__ import annotations

import json
from collections.abc import Mapping
from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from typing import TYPE_CHECKING, Any, Literal, cast

from pydantic import ValidationError as SchemaValidationError
from sqlmodel import Session

from stackos.db.models import RunPlanStepStatus, TrackerItemStatus, TrackerTask
from stackos.delivery._seam import resolve_seam
from stackos.delivery.abort import delivery_mode
from stackos.delivery.evaluation import EvaluatedPhaseOutcome
from stackos.delivery.managed_upgrade import upgrade_checkpoint
from stackos.delivery.receipts import save_evidence
from stackos.delivery.roles import (
    ACTOR,
    MAX_REPAIR_PASSES,
    prepare_report_correction,
    report_structure_diagnostics,
    reporting_basis,
)
from stackos.delivery.selection import (
    delivery_active,
    get_task,
    stop_context,
    update_delivery,
    workflow_scope,
    workflow_step,
)
from stackos.delivery.worktree import evidence_only_candidate
from stackos.execution_context import ExecutionContext
from stackos.host_mcp.agent_execution import managed_launch_lock
from stackos.host_mcp.result import AgentRunResult
from stackos.logging import get_logger
from stackos.repositories.base import ValidationError
from stackos.repositories.run_plan_output_contracts import validate_step_expected_outputs
from stackos.repositories.run_plans import RunPlanRepository, RunPlanSecretValidationError
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.tracker.schema import TrackerTaskOut, TrackerTicketOut
from stackos.workflows.run_plan_schema import (
    find_run_plan_secret_findings,
    find_run_plan_secret_paths,
)

if TYPE_CHECKING:
    from stackos.delivery.loop import LoopContext, PrelaunchContext, TicketWork
    from stackos.repositories.run_plan_views import RunPlanStepOut

_log = get_logger("stackos.delivery")


def _handle_cancelled_postlaunch(
    ctx: LoopContext,
    repo: TrackerRepository,
    task: TrackerTaskOut,
    state: dict[str, Any],
    phase: str,
    result: AgentRunResult,
    remote_handoff: Any,
    agent_duration_ms: int,
) -> None:
    checkpoint_fn = resolve_seam(upgrade_checkpoint, "_upgrade_checkpoint", "upgrade_checkpoint")
    save_fn = resolve_seam(save_evidence, "_save_evidence", "save_evidence")
    update_fn = resolve_seam(update_delivery, "_update_delivery", "update_delivery")
    assert ctx.ticket_key is not None

    ctx.evidence[phase]["validated_outcome"] = None
    if checkpoint := checkpoint_fn(cast(TrackerTask, task), ctx.handoff_id):
        ctx.evidence[phase]["upgrade_interruption"] = checkpoint["upgrade_id"]
    else:
        ctx.evidence[phase]["cancelled"] = True
    # A fresh handoff owns current evidence. Retired returns
    # may retain observations only in their original handoff.
    if (task.metadata_json or {}).get("delivery", {}).get("handoff_id") == ctx.handoff_id:
        save_fn(repo, ctx.project_id, ctx.ticket_key, ctx.evidence)
        if remote_handoff and remote_handoff[2].stop_confirmed.is_set():
            assert ctx.local_invocations is not None
            ctx.local_invocations.release(remote_handoff[0], remote_handoff[1])
            update_fn(
                repo,
                ctx.project_id,
                ctx.task_key,
                uncertain_invocation=None,
                needs_attention=False,
            )
    ctx.log_agent_completed(
        task.id,
        state,
        phase,
        ctx.evidence.get("attempt"),
        result.exit_code,
        "cancelled",
        agent_duration_ms,
    )
    _log.warning(
        "delivery.aborted",
        project_id=ctx.project_id,
        task_id=task.id,
        run_id=state.get("controller_run_id"),
        mode=delivery_mode(state),
        outcome="aborted",
        reason_code="upgrade_interruption"
        if checkpoint_fn(cast(TrackerTask, task), ctx.handoff_id)
        else "cancelled",
    )


def _revalidate_locked_outcome(
    ctx: LoopContext,
    target: ExecutionContext | Session,
    repo: TrackerRepository,
    task: TrackerTaskOut,
    work: TicketWork,
    phase: str,
    prelaunch: PrelaunchContext,
    evaluated: EvaluatedPhaseOutcome,
) -> None:
    evidence_only_fn = resolve_seam(
        evidence_only_candidate, "_evidence_only_candidate", "evidence_only_candidate"
    )
    basis_fn = resolve_seam(reporting_basis, "_reporting_basis", "reporting_basis")
    assert ctx.ticket_key is not None
    ticket_key = ctx.ticket_key
    evidence = ctx.evidence
    state = work.state

    if evaluated.valid and evaluated.evidence_only:
        current_brief = repo.brief(project_id=ctx.project_id, ticket_key=ticket_key)
        current_digest = sha256(
            json.dumps(current_brief.ticket.context_json or {}, sort_keys=True).encode()
        ).hexdigest()
        if current_digest != prelaunch.occurrence["context_digests"]["ticket"]:
            evaluated.validation_error = "Evidence-only correction changed during proof"
            evidence[phase]["validation_error"] = evaluated.validation_error
            evidence[phase]["validated_outcome"] = None
            evaluated.valid = evaluated.accepted = evaluated.repair = False
        else:
            try:
                # A dependency can be reopened or superseded during
                # proof without moving HEAD or changing this intent.
                evidence_only_fn(
                    prelaunch.occurrence,
                    evidence,
                    state["project_dir"],
                    current_brief.model_dump(mode="json"),
                )
            except (ValidationError, OSError, ValueError) as error:
                evaluated.validation_error = str(error)
                evidence[phase]["validation_error"] = evaluated.validation_error
                evidence[phase]["validated_outcome"] = None
                evaluated.valid = evaluated.accepted = evaluated.repair = False
    if work.reporting_correction is not None:
        correction_receipt = evidence["reporting_corrections"][-1]
        correction_receipt["status"] = "rejected"
        if (
            basis_fn(
                repo,
                RunPlanRepository(target),
                ctx.project_id,
                ticket_key,
                state,
                work.workflow_step,
            )
            != work.reporting_correction["basis"]
        ):
            evaluated.validation_error = "Reporting correction changed candidate or state"
            evidence[phase]["validation_error"] = evaluated.validation_error
            evidence[phase]["validated_outcome"] = None
            evaluated.valid = evaluated.accepted = evaluated.repair = False
        correction_receipt["corrected_receipt"] = deepcopy(evidence[phase])
    if evaluated.valid and not find_run_plan_secret_paths(evaluated.outputs):
        context = deepcopy(task.context_json or {})
        notes = context.setdefault("followups", [])
        notes.extend(
            {
                "text": note["text"],
                "source_ticket_key": ticket_key,
                "source_attempt": evidence["attempt"],
                "created_at": datetime.now(UTC).isoformat(),
            }
            for note in evaluated.value["followups"]
        )
        repo.update_task(
            project_id=ctx.project_id,
            task_key=ctx.task_key,
            patch_json={"context_json": context},
            actor=ACTOR,
        )


def _compute_outcome_patch(
    ctx: LoopContext,
    work: TicketWork,
    phase: str,
    result: AgentRunResult,
    evaluated: EvaluatedPhaseOutcome,
) -> tuple[dict[str, Any], str]:
    max_repair_passes = resolve_seam(MAX_REPAIR_PASSES, "MAX_REPAIR_PASSES")
    patch: dict[str, Any] = {}
    reason = ""
    if not evaluated.accepted and not evaluated.repair:
        reason = (
            evaluated.validation_error
            or result.error
            or evaluated.value.get("summary")
            or f"{phase} failed"
        )
        if (
            evaluated.valid
            and work.workflow_step is None
            and phase == "review"
            and evaluated.decision == "repair"
        ):
            reason = f"Automatic repair limit reached ({max_repair_passes} passes): {reason}"
        if evaluated.valid and work.workflow_step is None and evaluated.decision == "blocked":
            reason = evaluated.value["summary"].strip() or f"{phase} blocked"
            patch.update(status="in-progress", blocker_reason=reason, outcome=reason)
        else:
            patch.update(status="failed", outcome=reason)
        ctx.failure_code = (
            evaluated.validation_code
            if evaluated.validation_error
            else "native_failure"
            if not result.ok
            else "repair_limit"
            if evaluated.decision == "repair" and work.workflow_step is None and phase == "review"
            else "workflow_changed"
            if evaluated.decision == "repair" and work.workflow_step is not None
            else "agent_blocked"
            if evaluated.decision == "blocked"
            else "agent_failed"
        )
    elif evaluated.accepted and phase == "review":
        patch.update(status="complete", outcome=evaluated.value["summary"])
    return patch, reason


def _handle_superseded_workflow_step(
    ctx: LoopContext,
    repo: TrackerRepository,
    task: TrackerTaskOut,
    work: TicketWork,
    phase: str,
    current_step: RunPlanStepOut,
    result: AgentRunResult,
    remote_handoff: Any,
    prelaunch: PrelaunchContext,
    evaluated: EvaluatedPhaseOutcome,
    agent_duration_ms: int,
) -> Literal["break", "return"]:
    save_fn = resolve_seam(save_evidence, "_save_evidence", "save_evidence")
    update_fn = resolve_seam(update_delivery, "_update_delivery", "update_delivery")
    stop_ctx_fn = resolve_seam(stop_context, "_stop_context", "stop_context")
    assert ctx.ticket_key is not None

    # The agent may have rewound this occurrence through the
    # canonical owner. Its return is evidence, not acceptance
    # of the newly pending occurrence (even for success).
    ctx.evidence[phase]["superseded"] = True
    save_fn(repo, ctx.project_id, ctx.ticket_key, ctx.evidence)
    if remote_handoff is not None and remote_handoff[2].state == "completed":
        update_fn(repo, ctx.project_id, ctx.task_key, uncertain_invocation=None)
        assert ctx.local_invocations is not None
        ctx.local_invocations.release(*remote_handoff[:2])
    # Requeued children may still await activation by their
    # pending parent. Detect persisted progress here; the next
    # selection applies dependency readiness and claims it.
    if (
        evaluated.valid
        and evaluated.decision in {"success", "repair"}
        and current_step.status == RunPlanStepStatus.PENDING
        and any(
            t.key in prelaunch.completed_ticket_keys and t.status == TrackerItemStatus.NOT_STARTED
            for t in repo.get(
                project_id=ctx.project_id,
                task_key=ctx.task_key,
                include_graph=False,
            ).tickets
        )
    ):
        ctx.log_agent_completed(
            task.id,
            work.state,
            phase,
            ctx.evidence.get("attempt"),
            result.exit_code,
            "superseded",
            agent_duration_ms,
        )
        return "break"
    update_fn(
        repo,
        ctx.project_id,
        ctx.task_key,
        status="stopped",
        stop_context=stop_ctx_fn(
            "workflow_changed",
            ticket=work.selected,
            phase=phase,
            evidence=ctx.evidence,
        ),
        reason=evaluated.validation_error
        or result.error
        or (evaluated.value.get("summary") if evaluated.decision in {"blocked", "failed"} else None)
        or "Workflow occurrence changed without valid reopened dependency work",
    )
    ctx.log_agent_completed(
        task.id,
        work.state,
        phase,
        ctx.evidence.get("attempt"),
        result.exit_code,
        "superseded",
        agent_duration_ms,
    )
    _log.warning(
        "delivery.stopped",
        project_id=ctx.project_id,
        task_id=task.id,
        run_id=work.state.get("controller_run_id"),
        mode=delivery_mode(work.state),
        outcome="stopped",
        reason_code="workflow_changed",
    )
    return "return"


def _try_secret_reporting_correction(
    ctx: LoopContext,
    repo: TrackerRepository,
    plans: RunPlanRepository,
    task: TrackerTaskOut,
    work: TicketWork,
    phase: str,
    result: AgentRunResult,
    prelaunch: PrelaunchContext,
    evaluated: EvaluatedPhaseOutcome,
    error: RunPlanSecretValidationError,
    agent_duration_ms: int,
) -> dict[str, Any] | None:
    secret_findings_fn = resolve_seam(
        find_run_plan_secret_findings, "find_run_plan_secret_findings"
    )
    prepare_corr_fn = resolve_seam(
        prepare_report_correction, "_prepare_report_correction", "prepare_report_correction"
    )
    assert work.workflow_step is not None
    assert ctx.ticket_key is not None
    state = work.state
    evidence = ctx.evidence
    sessions = evidence.setdefault("sessions", {})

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
    scan = secret_findings_fn(evaluated.outputs)
    diagnostics = {"paths": scan.paths, **scan.model_dump()}
    if (
        evaluated.accepted
        and work.reporting_correction is None
        and not state.get("connection_id")
        and scan.classification_complete
        and scan.findings
        and all(item.kind == "key_name" for item in scan.findings)
        and error.data.get("rule") == "raw_secret"
        and all(error.data.get(key) == item for key, item in diagnostics.items())
        and sessions.get(phase, {}).get("thread_id") == result.thread_id
        and result.thread_id
    ):
        # Secret rejection occurs before schema, dependencies and
        # outstanding actions are checked by record_step. Missing
        # proof or an unknown action outcome cannot enter recovery.
        raw_plan = plans._fetch_plan(state["run_plan_id"])
        raw_step = plans._fetch_step(state["run_plan_id"], work.workflow_step.step_id)
        plans._ensure_no_running_step_actions(raw_plan, raw_step)
        plans._ensure_dependencies_complete(state["run_plan_id"], raw_step)
        validate_step_expected_outputs(raw_step, evaluated.outputs)
        evidence[phase]["validation_context"].update(diagnostics)
        # Persist allowance and safe original identity before any
        # continuation. Rehandoff/restart cannot mint a retry.
        correction = prepare_corr_fn(
            repo,
            plans,
            ctx.project_id,
            ctx.ticket_key,
            state,
            work.workflow_step,
            evidence,
            phase,
            diagnostics,
            evaluated.outputs,
            evaluated.value,
            setup_context=prelaunch.setup_context,
        )
        ctx.log_agent_completed(
            task.id,
            state,
            phase,
            evidence.get("attempt"),
            result.exit_code,
            "correction_requested",
            agent_duration_ms,
        )
        return correction
    return None


def _try_structure_reporting_correction(
    ctx: LoopContext,
    repo: TrackerRepository,
    plans: RunPlanRepository,
    task: TrackerTaskOut,
    work: TicketWork,
    phase: str,
    result: AgentRunResult,
    prelaunch: PrelaunchContext,
    evaluated: EvaluatedPhaseOutcome,
    error: SchemaValidationError,
    agent_duration_ms: int,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    diag_fn = resolve_seam(
        report_structure_diagnostics,
        "_report_structure_diagnostics",
        "report_structure_diagnostics",
    )
    secret_findings_fn = resolve_seam(
        find_run_plan_secret_findings, "find_run_plan_secret_findings"
    )
    prepare_corr_fn = resolve_seam(
        prepare_report_correction, "_prepare_report_correction", "prepare_report_correction"
    )
    assert work.workflow_step is not None
    assert ctx.ticket_key is not None
    state = work.state
    evidence = ctx.evidence
    sessions = evidence.setdefault("sessions", {})

    structure_diagnostics = diag_fn(error)
    scan = secret_findings_fn(evaluated.outputs)
    if (
        prelaunch.setup_context is not None
        and work.workflow_step.step_id == "prepare"
        and evaluated.accepted
        and work.reporting_correction is None
        and structure_diagnostics is not None
        and scan.classification_complete
        and not scan.findings
        and sessions.get(phase, {}).get("thread_id") == result.thread_id
        and result.thread_id
    ):
        raw_plan = plans._fetch_plan(state["run_plan_id"])
        raw_step = plans._fetch_step(state["run_plan_id"], work.workflow_step.step_id)
        plans._ensure_no_running_step_actions(raw_plan, raw_step)
        plans._ensure_dependencies_complete(state["run_plan_id"], raw_step)
        validate_step_expected_outputs(raw_step, evaluated.outputs)
        evidence[phase]["validation_error"] = "Setup report digest representation is invalid"
        evidence[phase]["validation_context"] = structure_diagnostics
        correction = prepare_corr_fn(
            repo,
            plans,
            ctx.project_id,
            ctx.ticket_key,
            state,
            work.workflow_step,
            evidence,
            phase,
            structure_diagnostics,
            evaluated.outputs,
            evaluated.value,
            setup_context=prelaunch.setup_context,
        )
        ctx.log_agent_completed(
            task.id,
            state,
            phase,
            evidence.get("attempt"),
            result.exit_code,
            "correction_requested",
            agent_duration_ms,
        )
        return correction, structure_diagnostics
    return None, structure_diagnostics


def _commit_workflow_step(
    ctx: LoopContext,
    session: Session,
    target: ExecutionContext | Session,
    repo: TrackerRepository,
    task: TrackerTaskOut,
    work: TicketWork,
    phase: str,
    result: AgentRunResult,
    remote_handoff: Any,
    prelaunch: PrelaunchContext,
    evaluated: EvaluatedPhaseOutcome,
    agent_duration_ms: int,
) -> Literal["recorded", "correction", "break", "return"]:
    save_fn = resolve_seam(save_evidence, "_save_evidence", "save_evidence")
    assert work.workflow_step is not None
    assert ctx.ticket_key is not None
    state = work.state
    evidence = ctx.evidence
    plans = RunPlanRepository(target)
    current_step = plans.get_step(
        state["run_plan_id"], work.workflow_step.step_id, project_id=ctx.project_id
    )
    if current_step.status != RunPlanStepStatus.RUNNING:
        return _handle_superseded_workflow_step(
            ctx,
            repo,
            task,
            work,
            phase,
            current_step,
            result,
            remote_handoff,
            prelaunch,
            evaluated,
            agent_duration_ms,
        )
    # Only the run-plan owner can validate outputs and advance mirrors.
    # Preserve invocation identity before canonical validation,
    # without persisting an as-yet-unvalidated native payload.
    pending_evidence = deepcopy(evidence)
    pending_evidence[phase].pop("result", None)
    save_fn(
        repo,
        ctx.project_id,
        ctx.ticket_key,
        pending_evidence,
        _commit=prelaunch.setup_context is None,
    )
    status = (
        RunPlanStepStatus.SUCCESS
        if evaluated.accepted
        else RunPlanStepStatus.BLOCKED
        if evaluated.decision in {"repair", "blocked"}
        else RunPlanStepStatus.FAILED
    )
    try:
        if (
            prelaunch.setup_context is not None
            and evaluated.valid
            and evaluated.decision in {"success", "blocked"}
        ):
            from stackos.project_setup_execution import bind_verification
            from stackos.project_setup_workflow import accept_result
            from stackos.repositories.run_plans import _ensure_no_secrets

            # Preserve the canonical output boundary before a domain
            # failure can reach the retained failure-receipt writer.
            _ensure_no_secrets(evaluated.outputs, label="run plan step result")
            evidence[phase]["validated_outcome"] = evaluated.decision
            save_fn(repo, ctx.project_id, ctx.ticket_key, evidence, _commit=False)
            setup_attempt = accept_result(
                session,
                project_id=ctx.project_id,
                request_id=prelaunch.setup_context["request_id"],
                run_plan_id=state["run_plan_id"],
                task_id=task.id,
                ticket_id=work.selected.id,
                attempt=evidence["attempt"],
                phase="review" if phase == "review" else "delivery",
                invocation_id=evidence[phase]["execution"]["invocation_id"],
                handoff_id=ctx.handoff_id,
                expected_revision=prelaunch.setup_context["expected_revision"],
            )
            if (
                evaluated.accepted
                and work.workflow_step.step_id == "prepare"
                and setup_attempt.requested_scope == "ready_to_use"
            ):
                bind_verification(session, ctx.project_id, task, setup_attempt)
        plans.record_step(
            run_plan_id=state["run_plan_id"],
            run_id=state["controller_run_id"],
            project_id=ctx.project_id,
            step_id=work.workflow_step.step_id,
            status=status,
            result_json=None
            if work.reporting_correction is not None and not evaluated.valid
            else evaluated.outputs,
            error=None
            if evaluated.accepted
            else (evaluated.validation_error or result.error or evaluated.value.get("summary")),
            _commit=prelaunch.setup_context is None,
        )
    except RunPlanSecretValidationError as error:
        if prelaunch.setup_context is not None:
            session.rollback()
        correction = _try_secret_reporting_correction(
            ctx,
            repo,
            plans,
            task,
            work,
            phase,
            result,
            prelaunch,
            evaluated,
            error,
            agent_duration_ms,
        )
        if correction is not None:
            work.reporting_correction = correction
            return "correction"
        ctx.failure_code = "output_validation"
        raise
    except SchemaValidationError as error:
        if prelaunch.setup_context is not None:
            session.rollback()
            evidence[phase]["validated_outcome"] = None
        correction, structure_diagnostics = _try_structure_reporting_correction(
            ctx,
            repo,
            plans,
            task,
            work,
            phase,
            result,
            prelaunch,
            evaluated,
            error,
            agent_duration_ms,
        )
        if correction is not None:
            work.reporting_correction = correction
            return "correction"
        ctx.failure_code = "output_validation"
        if structure_diagnostics is not None:
            raise ValidationError(
                "Setup report digest representation is invalid; "
                "report-only correction unavailable or exhausted",
                data=structure_diagnostics,
            ) from error
        raise
    except Exception:
        if prelaunch.setup_context is not None:
            session.rollback()
            evidence[phase]["validated_outcome"] = None
        raise
    if evaluated.valid:
        evidence[phase]["validated_outcome"] = evaluated.decision
    if work.reporting_correction is not None:
        correction_receipt = evidence["reporting_corrections"][-1]
        correction_receipt["status"] = "accepted" if evaluated.accepted else "rejected"
        correction_receipt["corrected_receipt"] = deepcopy(evidence[phase])
    save_fn(
        repo,
        ctx.project_id,
        ctx.ticket_key,
        evidence,
        accepted=evaluated.accepted,
        _commit=prelaunch.setup_context is None,
    )
    if prelaunch.setup_context is not None:
        session.commit()
    return "recorded"


def commit_phase_outcome(
    ctx: LoopContext,
    work: TicketWork,
    phase: str,
    result: AgentRunResult,
    remote_handoff: Any,
    prelaunch: PrelaunchContext,
    evaluated: EvaluatedPhaseOutcome,
    agent_duration_ms: int,
) -> Literal["continue_phase", "correction", "break", "return"]:
    """Persist one evaluated invocation under ``managed_launch_lock`` and settle its outcome."""
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    task_fn = resolve_seam(get_task, "_task", "get_task")
    active_fn = resolve_seam(delivery_active, "_delivery_active", "delivery_active")
    scope_fn = resolve_seam(workflow_scope, "_workflow_scope", "workflow_scope")
    save_fn = resolve_seam(save_evidence, "_save_evidence", "save_evidence")
    update_fn = resolve_seam(update_delivery, "_update_delivery", "update_delivery")
    stop_ctx_fn = resolve_seam(stop_context, "_stop_context", "stop_context")

    assert ctx.ticket_key is not None
    state = work.state
    evidence = ctx.evidence

    with lock, ctx.session_factory() as session:
        target = ctx.bind_from_session(session)
        repo = TrackerRepository(target)
        task = task_fn(repo, ctx.project_id, ctx.task_key)
        if ctx.invocation_cancelled() or not active_fn(task, ctx.handoff_id):
            _handle_cancelled_postlaunch(
                ctx, repo, task, state, phase, result, remote_handoff, agent_duration_ms
            )
            return "return"
        scope_fn(repo, ctx.project_id, task, state.get("run_plan_id"), state.get("step_id"))
        _revalidate_locked_outcome(ctx, target, repo, task, work, phase, prelaunch, evaluated)
        patch, reason = _compute_outcome_patch(ctx, work, phase, result, evaluated)
        if work.workflow_step is not None:
            step_outcome = _commit_workflow_step(
                ctx,
                session,
                target,
                repo,
                task,
                work,
                phase,
                result,
                remote_handoff,
                prelaunch,
                evaluated,
                agent_duration_ms,
            )
            if step_outcome != "recorded":
                return step_outcome
        else:
            save_fn(
                repo,
                ctx.project_id,
                ctx.ticket_key,
                evidence,
                accepted=evaluated.accepted,
                **patch,
            )
        agent_outcome = (
            "success"
            if evaluated.accepted
            else "repair"
            if evaluated.repair
            else evaluated.decision
            if evaluated.valid and isinstance(evaluated.decision, str)
            else ctx.failure_code
        )
        ctx.log_agent_completed(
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
            update_fn(repo, ctx.project_id, ctx.task_key, uncertain_invocation=None)
            assert ctx.local_invocations is not None
            ctx.local_invocations.release(*remote_handoff[:2])
        if evaluated.accepted and phase == "review" and state.get("connection_id"):
            update_fn(
                repo,
                ctx.project_id,
                ctx.task_key,
                base_commit_sha=evidence["candidate"].get("commit_sha"),
            )
        if not evaluated.accepted and not evaluated.repair:
            update_fn(
                repo,
                ctx.project_id,
                ctx.task_key,
                status="stopped",
                reason=reason,
                stop_context=stop_ctx_fn(
                    ctx.failure_code, ticket=work.selected, phase=phase, evidence=evidence
                ),
            )
            if ctx.failure_code == "agent_blocked":
                _log.warning(
                    "delivery.stopped",
                    project_id=ctx.project_id,
                    task_id=task.id,
                    run_id=state.get("controller_run_id"),
                    mode=delivery_mode(state),
                    outcome="blocked",
                    reason_code=ctx.failure_code,
                )
            else:
                _log.error(
                    "delivery.failed",
                    project_id=ctx.project_id,
                    task_id=task.id,
                    run_id=state.get("controller_run_id"),
                    mode=delivery_mode(state),
                    outcome="failed",
                    reason_code=ctx.failure_code,
                )
            return "return"
    return "continue_phase"


def handle_delivery_exception(ctx: LoopContext, error: Exception) -> None:
    """Persist structured failure/interruption state when the delivery loop raises."""
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    task_fn = resolve_seam(get_task, "_task", "get_task")
    active_fn = resolve_seam(delivery_active, "_delivery_active", "delivery_active")
    checkpoint_fn = resolve_seam(upgrade_checkpoint, "_upgrade_checkpoint", "upgrade_checkpoint")
    step_fn = resolve_seam(workflow_step, "_workflow_step", "workflow_step")
    save_fn = resolve_seam(save_evidence, "_save_evidence", "save_evidence")
    update_fn = resolve_seam(update_delivery, "_update_delivery", "update_delivery")
    stop_ctx_fn = resolve_seam(stop_context, "_stop_context", "stop_context")

    ctx.evidence.pop("review_replacement_active", None)
    with lock, ctx.session_factory() as session:
        target = ctx.bind_from_session(session)
        repo = TrackerRepository(target)
        task = task_fn(repo, ctx.project_id, ctx.task_key)
        raw_meta = task.metadata_json if isinstance(task.metadata_json, Mapping) else {}
        raw_delivery = raw_meta.get("delivery")
        err_state: Mapping[str, Any] = (
            raw_delivery
            if isinstance(raw_delivery, Mapping)
            else (ctx.last_state if isinstance(ctx.last_state, Mapping) else {})
        )
        if ctx.invocation_cancelled() or not active_fn(task, ctx.handoff_id):
            if (
                ctx.ticket_key is not None
                and isinstance(raw_delivery, Mapping)
                and raw_delivery.get("handoff_id") == ctx.handoff_id
            ):
                if checkpoint := checkpoint_fn(cast(TrackerTask, task), ctx.handoff_id):
                    ctx.evidence["upgrade_interruption"] = {
                        "upgrade_id": checkpoint["upgrade_id"],
                        "error": str(error),
                    }
                else:
                    ctx.evidence["cancellation"] = {"status": "aborted", "error": str(error)}
                save_fn(repo, ctx.project_id, ctx.ticket_key, ctx.evidence)
            _log.warning(
                "delivery.aborted",
                project_id=ctx.project_id,
                task_id=task.id,
                run_id=err_state.get("controller_run_id"),
                mode=delivery_mode(err_state),
                outcome="aborted",
                error_type=type(error).__name__,
            )
            return
        ticket: TrackerTicketOut | None = None
        if ctx.ticket_key is not None:
            if isinstance(error, ValidationError) and (error.data or {}).get("code") == (
                "invalid_agent_assignment"
            ):
                ctx.evidence["assignment_error"] = deepcopy(error.data)
            if isinstance(error, ValidationError) and (error.data or {}).get("code") == (
                "execution_requirement_mismatch"
            ):
                ctx.evidence["execution_requirement_mismatch"] = deepcopy(error.data)
            plans = RunPlanRepository(target)
            ticket = repo.brief(project_id=ctx.project_id, ticket_key=ctx.ticket_key).ticket
            step = step_fn(plans, ctx.last_state, ticket)
            if step:
                save_fn(repo, ctx.project_id, ctx.ticket_key, ctx.evidence)
            else:
                save_fn(
                    repo,
                    ctx.project_id,
                    ctx.ticket_key,
                    ctx.evidence,
                    status="failed",
                    outcome=str(error),
                )
            if step and step.status == RunPlanStepStatus.RUNNING:
                plans.record_step(
                    run_plan_id=ctx.last_state["run_plan_id"],
                    run_id=ctx.last_state["controller_run_id"],
                    project_id=ctx.project_id,
                    step_id=step.step_id,
                    status=RunPlanStepStatus.BLOCKED,
                    error=str(error),
                )
        if isinstance(error, ValidationError) and (error.data or {}).get("code") == (
            "invalid_agent_assignment"
        ):
            ctx.failure_code = "workflow_changed"
        elif (
            isinstance(error, ValidationError)
            and (error.data or {}).get("code") == "execution_requirement_mismatch"
        ):
            ctx.failure_code = "execution_requirement"
        elif (
            isinstance(error, ValidationError)
            and (error.data or {}).get("code") == "step_output_validation"
        ):
            ctx.failure_code = "output_validation"
        update_fn(
            repo,
            ctx.project_id,
            ctx.task_key,
            status="stopped",
            reason=str(error),
            stop_context=stop_ctx_fn(
                ctx.failure_code,
                ticket=ticket if ctx.ticket_key else None,
                phase=ctx.phase,
                evidence=ctx.evidence,
            ),
        )
        _log.error(
            "delivery.failed",
            project_id=ctx.project_id,
            task_id=task.id,
            run_id=err_state.get("controller_run_id"),
            mode=delivery_mode(err_state),
            outcome="failed",
            reason_code=ctx.failure_code,
            error_type=type(error).__name__,
        )


__all__ = [
    "commit_phase_outcome",
    "handle_delivery_exception",
]
