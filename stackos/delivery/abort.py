"""Run-plan abort, audit-run cascade abort, and manual task rejection cancellation."""

from __future__ import annotations

from collections.abc import Mapping
from contextlib import suppress
from copy import deepcopy
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.base import BaseScheduler
from sqlmodel import Session, select

from stackos.db.models import RunPlan, RunPlanStatus, TrackerTask
from stackos.delivery._seam import resolve_seam
from stackos.delivery.capacity import (
    bound_session_factory,
    release_delivery_slot,
    request_delivery_drain,
)
from stackos.delivery.selection import get_task, update_delivery
from stackos.execution_context import ExecutionContext, resolve_session_and_context
from stackos.host_mcp.agent_execution import managed_launch_lock
from stackos.host_mcp.service import (
    ActiveInvocation,
    cancel_task_invocations,
    retire_invocation,
)
from stackos.logging import get_logger
from stackos.repositories.base import ConflictError, ValidationError
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.tracker import TrackerRepository

if TYPE_CHECKING:
    from stackos.repositories.base import Envelope
    from stackos.repositories.run_plan_views import RunPlanOut
    from stackos.repositories.runs import RunOut

_log = get_logger("stackos.delivery")


def delivery_mode(state: Mapping[str, Any]) -> str:
    """Return ``'connected'`` when delivery targets a connected computer, else ``'local'``."""
    return "connected" if state.get("connection_id") else "local"


def session_target(
    session_or_ctx: Session | ExecutionContext,
) -> tuple[Session, ExecutionContext | Session]:
    """Return the underlying SQLModel ``Session`` and preferred repository target."""
    session, ctx = resolve_session_and_context(session_or_ctx)
    return session, ctx if ctx is not None else session


def detached_delivery_ctx(ctx: ExecutionContext, *, project_id: int) -> ExecutionContext:
    """Detach ``ctx`` from a request session and re-scope it to ``project_id``."""
    return replace(
        ctx.without_session(),
        project_id=project_id,
        run_id=None,
    )


def _has_unconfirmed_launch(
    repo: TrackerRepository,
    project_id: int,
    task: TrackerTask,
    state: Mapping[str, Any],
) -> bool:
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
    return expected or bool(
        state.get("needs_attention")
        and state.get("cancellation", {}).get("status") == "stop_unconfirmed"
    )


def retire_cancelled_invocations(
    calls: list[ActiveInvocation], expected: bool
) -> tuple[dict[str, Any], bool]:
    """Retire cancelled invocations outside locks and return cancellation summary."""
    retire_fn = resolve_seam(retire_invocation, "retire_invocation")
    outcomes = [retire_fn(call) for call in calls]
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


def abort_run_plan(
    session: Session | ExecutionContext,
    *,
    run_plan_id: int,
    project_id: int | None = None,
    reason: str | None = None,
    actor: str | None = None,
    scheduler: BaseScheduler | None = None,
) -> tuple[Envelope[RunPlanOut], dict[str, Any]]:
    """Coordinate the existing lifecycle owner and exact registered native launches."""
    from stackos.repositories.project_access import user_principal

    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    update_fn = resolve_seam(update_delivery, "_update_delivery", "update_delivery")
    task_fn = resolve_seam(get_task, "_task", "get_task")
    cancel_fn = resolve_seam(cancel_task_invocations, "cancel_task_invocations")
    retire_fn = resolve_seam(
        retire_cancelled_invocations,
        "_retire_cancelled_invocations",
        "retire_cancelled_invocations",
    )
    bound_factory_fn = resolve_seam(
        bound_session_factory, "_bound_session_factory", "bound_session_factory"
    )
    release_slot_fn = resolve_seam(
        release_delivery_slot, "_release_delivery_slot", "release_delivery_slot"
    )
    drain_requester = resolve_seam(
        request_delivery_drain, "_request_delivery_drain", "request_delivery_drain"
    )

    session, target = session_target(session)
    ctx = target if isinstance(target, ExecutionContext) else None
    principal = user_principal(target)
    server_environment_id = session.info.get("server_environment_id")
    if principal is not None:
        actor = f"server-user:{principal.environment_id}:{principal.user_id}"
    with lock:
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
        expected = (
            _has_unconfirmed_launch(repo, project_id, task, state) if task and state else False
        )
        env = plans.abort(
            run_plan_id=run_plan_id, project_id=project_id, reason=reason, actor=actor
        )
        calls = cancel_fn(project_id, task.key) if task else []
        if state and task is not None:
            update_fn(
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
                mode=delivery_mode(state),
                outcome="aborted",
                reason_code="run_aborted",
            )
    cancellation, unconfirmed = retire_fn(calls, expected)
    if task is not None and state and state.get("connection_id"):
        with lock:
            session.expire_all()
            current = (task_fn(repo, project_id, task.key).metadata_json or {}).get("delivery", {})
            if current.get("handoff_id") == state.get("handoff_id"):
                update_fn(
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
    bound_factory = bound_factory_fn(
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
        release_slot_fn(
            session_factory=bound_factory,
            project_id=project_id,
            task_key=task.key,
            handoff_id=state["handoff_id"],
        )
    if scheduler is not None:
        drain_requester(bound_factory, scheduler)
    return env, cancellation


def abort_audit_run(
    session: Session | ExecutionContext,
    run_id: int,
    *,
    cascade: bool = False,
    project_id: int | None = None,
    scheduler: BaseScheduler | None = None,
) -> Envelope[RunOut]:
    """Keep legacy explicit audit abort adapters on the same workflow stop boundary."""
    from stackos.repositories.runs import RunRepository

    abort_plan_fn = resolve_seam(abort_run_plan, "abort_run_plan")
    session, target = session_target(session)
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
        if (
            plan
            and plan.id is not None
            and plan.status
            in {
                RunPlanStatus.DRAFT,
                RunPlanStatus.STARTED,
                RunPlanStatus.ABORTED,
            }
        ):
            abort_plan_fn(
                target,
                run_plan_id=plan.id,
                project_id=root.project_id,
                reason="run-aborted",
                scheduler=scheduler,
            )
    return runs.abort(run_id, cascade=cascade, project_id=project_id)


def begin_manual_task_rejection(
    session: Session | ExecutionContext,
    *,
    project_id: int,
    task_key: str,
    reason: str,
    actor: str | None = None,
) -> tuple[Any, dict[str, Any], list[ActiveInvocation], bool]:
    """Reject a manual task and fence any active managed invocations on the caller session."""
    from stackos.repositories.project_access import user_principal

    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    update_fn = resolve_seam(update_delivery, "_update_delivery", "update_delivery")
    cancel_fn = resolve_seam(cancel_task_invocations, "cancel_task_invocations")

    session, target = session_target(session)
    principal = user_principal(target)
    if principal is not None:
        actor = f"server-user:{principal.environment_id}:{principal.user_id}"
    with lock:
        repo = TrackerRepository(target)
        task = session.exec(
            select(TrackerTask).where(
                TrackerTask.project_id == project_id, TrackerTask.key == task_key
            )
        ).first()
        state = deepcopy((task.metadata_json or {}).get("delivery", {})) if task else {}
        expected = (
            _has_unconfirmed_launch(repo, project_id, task, state) if task and state else False
        )
        env = repo.reject_task(
            project_id=project_id,
            task_key=task_key,
            run_plan_id=None,
            reason=reason,
            actor=actor,
            allow_workflow_reject=False,
        )
        calls = cancel_fn(project_id, task_key)
        if state and (state.get("status") in {"queued", "running"} or calls or expected):
            update_fn(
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
                mode=delivery_mode(state),
                outcome="aborted",
                reason_code="task_rejected",
            )
    return env, state, calls, expected


def finish_manual_task_rejection(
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

    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    update_fn = resolve_seam(update_delivery, "_update_delivery", "update_delivery")
    task_fn = resolve_seam(get_task, "_task", "get_task")
    bound_factory_fn = resolve_seam(
        bound_session_factory, "_bound_session_factory", "bound_session_factory"
    )
    drain_requester = resolve_seam(
        request_delivery_drain, "_request_delivery_drain", "request_delivery_drain"
    )

    session, target = session_target(session)
    ctx = target if isinstance(target, ExecutionContext) else None
    principal = user_principal(target)
    server_environment_id = session.info.get("server_environment_id")
    repo = TrackerRepository(target)
    if state and state.get("connection_id"):
        with lock:
            session.expire_all()
            current = (task_fn(repo, project_id, task_key).metadata_json or {}).get("delivery", {})
            if current.get("handoff_id") == state.get("handoff_id"):
                update_fn(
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
        with lock:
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
                update_fn(repo, project_id, task_key, slot_reserved=False)
    if scheduler is not None and (calls or state.get("slot_reserved") or state.get("job_ref")):
        bound_factory = bound_factory_fn(
            lambda: Session(session.get_bind()),
            principal,
            server_environment_id,
            trace_id=ctx.trace_id if ctx is not None else None,
            project_id=project_id,
        )
        drain_requester(bound_factory, scheduler)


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
    begin_fn = resolve_seam(
        begin_manual_task_rejection,
        "_begin_manual_task_rejection",
        "begin_manual_task_rejection",
    )
    retire_fn = resolve_seam(
        retire_cancelled_invocations,
        "_retire_cancelled_invocations",
        "retire_cancelled_invocations",
    )
    finish_fn = resolve_seam(
        finish_manual_task_rejection,
        "_finish_manual_task_rejection",
        "finish_manual_task_rejection",
    )
    _, target = session_target(session)
    env, state, calls, expected = begin_fn(
        target,
        project_id=project_id,
        task_key=task_key,
        reason=reason,
        actor=actor,
    )
    cancellation, unconfirmed = retire_fn(calls, expected)
    finish_fn(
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


__all__ = [
    "abort_audit_run",
    "abort_run_plan",
    "begin_manual_task_rejection",
    "delivery_mode",
    "detached_delivery_ctx",
    "finish_manual_task_rejection",
    "reject_manual_task_delivery",
    "retire_cancelled_invocations",
    "session_target",
]
