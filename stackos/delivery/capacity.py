"""Project delivery capacity reads, admission locking, slot queueing, and drain."""

from __future__ import annotations

import functools
import hashlib
import inspect
from collections.abc import Callable
from contextlib import ExitStack, suppress
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from typing import Any
from uuid import uuid4

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.base import STATE_STOPPED, BaseScheduler
from sqlalchemy import and_, case, func, or_, text
from sqlmodel import Session, col, select

from stackos.db.models import Project, TaskDeliveryCapacity, TrackerItemStatus, TrackerTask
from stackos.delivery._seam import facade_module, resolve_seam
from stackos.delivery.worktree import (
    baseline,
    require_delivery_directory,
    retain_directory,
    retain_mcp_config,
    worktree_snapshot,
)
from stackos.execution_context import (
    ExecutionContext,
    bind_execution_context,
    current_execution_context,
    resolve_session_and_context,
)
from stackos.host_mcp.agent_execution import ManagedProcessControl, managed_launch_lock
from stackos.logging import get_logger, request_id_var
from stackos.repositories.base import ConflictError, NotFoundError, ValidationError
from stackos.repositories.managed_upgrades import ManagedUpgradeRepository
from stackos.repositories.project_access import (
    project_owner_filter,
    require_project,
    server_environment_id,
    system_environment_id,
    user_principal,
)
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.tracker.utils import TERMINAL_TRACKER_STATUSES
from stackos.task_capacity import DEFAULT_TASK_CAPACITY, MAX_TASK_CAPACITY

_log = get_logger("stackos.delivery")


def bound_session_factory(
    base_factory: Callable[[], Session],
    principal: Any,
    server_environment_id: str | None,
    *,
    trace_id: str | None = None,
    project_id: int | None = None,
) -> Callable[[], Session]:
    """Wrap ``base_factory`` so background worker sessions carry verified owner/trace scope."""
    active_ctx = current_execution_context()
    captured_trace_id = (
        trace_id
        or (active_ctx.trace_id if active_ctx is not None else None)
        or request_id_var.get()
    )

    def factory() -> Session:
        from sqlalchemy.exc import UnboundExecutionError

        from stackos.db.connection import engine_server_environment_id

        bound = base_factory()
        if principal is not None:
            env_id = server_environment_id or principal.environment_id
            ExecutionContext.for_verified_user(
                user_id=principal.user_id,
                environment_id=env_id,
                trace_id=captured_trace_id,
                surface="worker",
                project_id=project_id,
            ).with_session(bound)
        elif server_environment_id is not None:
            bound.info["server_environment_id"] = server_environment_id
        else:
            try:
                bind = bound.get_bind()
            except UnboundExecutionError:
                bind = None
            if engine_server_environment_id(bind) is None and not bound.info.get(
                "server_environment_id"
            ):
                ExecutionContext.for_standalone(
                    trace_id=captured_trace_id,
                    surface="worker",
                    project_id=project_id,
                ).with_session(bound)
        return bound

    return factory


def admission_id(scheduler: BaseScheduler) -> str:
    """Return the process/scheduler generation ownership fence for task delivery."""
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    with lock:
        identity: str | None = getattr(scheduler, "task_delivery_admission_id", None)
        if identity is None:
            identity = uuid4().hex
            scheduler.task_delivery_admission_id = identity
        return identity


_DELIVERY_ADMISSION_LOCK_NAMESPACE = 0x53544B44  # "STKD"


def _tenant_delivery_admission_lock_key(
    *,
    environment_id: str | None,
    owner_user_id: str | None,
) -> int:
    if environment_id and owner_user_id:
        scope = f"delivery-admission:{environment_id}:{owner_user_id}"
    else:
        scope = "delivery-admission:standalone"
    return int.from_bytes(
        hashlib.blake2b(scope.encode("utf-8"), digest_size=4).digest(),
        "big",
        signed=True,
    )


def _delivery_admission_lock_key(session_or_ctx: Session | ExecutionContext) -> int:
    principal = user_principal(session_or_ctx)
    if principal is not None:
        return _tenant_delivery_admission_lock_key(
            environment_id=principal.environment_id,
            owner_user_id=principal.user_id,
        )
    env_id = server_environment_id(session_or_ctx)
    if env_id is not None:
        scope = f"delivery-admission:env:{env_id}"
        return int.from_bytes(
            hashlib.blake2b(scope.encode("utf-8"), digest_size=4).digest(),
            "big",
            signed=True,
        )
    return _tenant_delivery_admission_lock_key(environment_id=None, owner_user_id=None)


def lock_tenant_delivery_admission(
    session: Session,
    *,
    environment_id: str | None,
    owner_user_id: str | None,
) -> None:
    """Acquire the per-tenant PostgreSQL advisory xact lock for delivery admission."""
    connection = session.connection()
    if connection.dialect.name != "postgresql":
        return
    lock_key = _tenant_delivery_admission_lock_key(
        environment_id=environment_id,
        owner_user_id=owner_user_id,
    )
    connection.execute(
        text("SELECT pg_advisory_xact_lock(CAST(:ns AS integer), CAST(:key AS integer))"),
        {"ns": _DELIVERY_ADMISSION_LOCK_NAMESPACE, "key": lock_key},
    )


def lock_delivery_admission(session: Session | ExecutionContext) -> None:
    """Serialize task admission per tenant scope on PostgreSQL or via BEGIN IMMEDIATE on SQLite."""
    raw_session, _ctx = resolve_session_and_context(session)
    connection = raw_session.connection()
    if connection.dialect.name == "postgresql":
        principal = user_principal(session)
        env_id = server_environment_id(session)
        if principal is not None:
            lock_tenant_delivery_admission(
                raw_session,
                environment_id=principal.environment_id,
                owner_user_id=principal.user_id,
            )
        elif env_id is not None:
            # Server system_worker acquires per-owner STKD locks per candidate
            # instead of one environment-wide lock across all tenants.
            return
        else:
            lock_tenant_delivery_admission(
                raw_session,
                environment_id=None,
                owner_user_id=None,
            )
    else:
        connection.exec_driver_sql("BEGIN IMMEDIATE")


def retain_reservation(previous: dict[str, Any], admission_id_value: str) -> None:
    """Refuse re-admission while a prior callback's capacity reservation is still active."""
    td = facade_module()
    lifetime_error_fn = resolve_seam(
        td._retained_lifetime_error, "_retained_lifetime_error", "retained_lifetime_error"
    )
    process_control_cls = resolve_seam(ManagedProcessControl, "ManagedProcessControl")
    held = (previous.get("continuation_intent") or {}).get("status") == "held"
    if (
        held
        and not lifetime_error_fn(
            previous, previous["continuation_intent"].get("phase"), previous["continuation_intent"]
        )
        and process_control_cls.observe_identity(
            previous["continuation_intent"].get("process_identity")
        )
        == "stopped"
    ):
        return  # Explicit rehandoff may reconcile an exact, now-retired owner.
    if previous.get("slot_reserved") and (
        previous.get("admission_id") == admission_id_value or held
    ):
        raise ValidationError(
            "The previous delivery callback is still retiring; "
            "retry after its capacity is released.",
            data={
                "code": "delivery-handoff-retiring",
                "handoff_id": previous.get("handoff_id"),
                "job_ref": previous.get("job_ref"),
                "next_operations": ["tracker.get"],
            },
        )


def queue_delivery(
    session_or_ctx: Session | ExecutionContext,
    repo: TrackerRepository,
    project_id: int,
    task_key: str,
    **changes: Any,
) -> tuple[dict[str, Any], bool]:
    """Reserve a directory in the existing snapshot before scheduling its task job."""
    from stackos.repositories.projects import ProjectRepository

    session, ctx = resolve_session_and_context(session_or_ctx)
    target: Session | ExecutionContext = ctx if ctx is not None else session
    td = facade_module()
    if session.new or session.dirty or session.deleted:
        raise ValidationError("Task delivery handoff requires a clean repository transaction")
    try:
        # Serialize only admission, never execution. Lock hierarchy is fixed:
        # STKD(owner) -> STKT(project_id) to prevent deadlocks with tracker writes.
        resolve_seam(
            lock_delivery_admission, "_lock_delivery_admission", "lock_delivery_admission"
        )(target)
        if (
            user_principal(target) is None
            and server_environment_id(target) is not None
            and session.connection().dialect.name == "postgresql"
        ):
            owner_project = session.get(Project, project_id)
            if (
                owner_project is not None
                and owner_project.environment_id
                and owner_project.owner_user_id
            ):
                lock_tenant_delivery_admission(
                    session,
                    environment_id=owner_project.environment_id,
                    owner_user_id=owner_project.owner_user_id,
                )
        ManagedUpgradeRepository(target).require_unfenced()
        ProjectRepository(target).require_available(project_id)
        repo._lock_project_write(project_id, upgrade_sqlite_tx=False)
        session.expire_all()
        task = td._task(repo, project_id, task_key)
        if task.id is not None:
            fresh_task = session.get(TrackerTask, task.id, populate_existing=True)
            if fresh_task is not None:
                task = fresh_task
        previous = (task.metadata_json or {}).get("delivery", {})
        replacement = changes.pop("replace_review", None)
        reconciliation = changes.pop("reconcile_candidate", None)
        if reconciliation is not None:
            replay = td._candidate_reconciliation_replay(previous, reconciliation)
            if replay:
                session.rollback()
                return previous, False
            if previous.get("status") != "stopped":
                raise ValidationError("Candidate reconciliation requires a stopped task")
        if replacement is not None:
            replay = td._review_replacement_replay(previous, replacement)
            if replay:
                session.rollback()
                return previous, False
            if previous.get("status") != "stopped":
                raise td._replacement_error(
                    "not_stopped", "Review replacement requires a stopped task"
                )
        remote = changes.get("connection_id")
        directory = Path(changes["project_dir"]) if not remote else None
        if remote:
            if previous and previous.get("connection_id") != remote:
                raise ValidationError("Task delivery must retain its connected computer")
            assert task.id is not None
            others = repo.list_peer_delivery_tasks(exclude_task_id=task.id)
            for other in others:
                other_state = (other.metadata_json or {}).get("delivery", {})
                if other_state.get("connection_id") == remote and (
                    other_state.get("status") in {"queued", "running"}
                    or other_state.get("uncertain_invocation")
                    or other_state.get("needs_attention")
                ):
                    raise ConflictError(
                        "Computer has active or uncertain work; reconcile before admission"
                    )
        else:
            assert directory is not None
            resolve_seam(retain_directory, "_retain_directory", "retain_directory")(
                previous, directory
            )
            resolve_seam(retain_mcp_config, "_retain_mcp_config", "retain_mcp_config")(
                previous, changes.get("mcp_config_ref")
            )
        if previous.get("status") in {"queued", "running"}:
            if (previous.get("run_plan_id"), previous.get("step_id")) != (
                changes.get("run_plan_id"),
                changes.get("step_id"),
            ):
                raise ValidationError("Task already has automatic delivery for a different scope")
            session.rollback()
            return previous, False
        resolve_seam(retain_reservation, "_retain_reservation", "retain_reservation")(
            previous, changes["admission_id"]
        )
        td._workflow_scope(
            repo,
            project_id,
            task,
            changes.get("run_plan_id"),
            changes.get("step_id"),
            starting=True,
        )
        if replacement is None and reconciliation is None:
            td._validate_start_placement(task, workflow=changes.get("run_plan_id") is not None)
        # Directory ownership spans this daemon's task jobs. Git metadata is
        # deliberately absent from this identity; non-Git directories work too.
        if directory is not None:
            resolve_seam(
                require_delivery_directory,
                "_require_delivery_directory",
                "require_delivery_directory",
            )(session, task, directory, changes["admission_id"])
        if replacement is not None:
            changes.update(
                td._prepare_review_replacement(
                    session, repo, project_id, task, previous, replacement
                )
            )
        if reconciliation is not None:
            changes.update(
                td._prepare_candidate_reconciliation(
                    session, repo, project_id, task, previous, reconciliation
                )
            )
        handoff_id = uuid4().hex
        changes.update(
            handoff_id=handoff_id,
            job_ref=f"task-delivery:{project_id}:{task.id}:{handoff_id}",
        )
        changes["continuation_intent"] = td._runtime_checkpoint(
            session, task, {**previous, **changes}, {}, phase=None
        )
        updated: dict[str, Any] = td._update_delivery(
            repo,
            project_id,
            task_key,
            **changes,
        )
        _log.info(
            "delivery.queued",
            project_id=project_id,
            task_id=task.id,
            mode="connected" if remote else "local",
            **({"connection_id": remote} if remote else {}),
        )
        return updated, True
    except Exception:
        session.rollback()
        raise


def continue_delivery_task(
    session_or_ctx: Session | ExecutionContext,
    task: TrackerTask,
    scheduler: BaseScheduler,
    *,
    event: str,
) -> None:
    """Rebind one explicitly admitted cursor, using the existing checkpoint rules."""
    session, ctx = resolve_session_and_context(session_or_ctx)
    target: Session | ExecutionContext = ctx if ctx is not None else session
    td = facade_module()
    repo = TrackerRepository(target)
    metadata_root = task.metadata_json or {}
    state = deepcopy(metadata_root["delivery"])
    intent = deepcopy(state.get("continuation_intent"))
    if (
        not intent
        or intent.get("schema_version") != 1
        or state.get("status") not in {"queued", "running"}
        or task.status in TERMINAL_TRACKER_STATUSES
        or (state.get("upgrade_checkpoint") or {}).get("handoff_id") == state.get("handoff_id")
        or state.get("upgrade_continuation")
    ):
        return  # Legacy, terminal and managed-upgrade ownership is untouched.
    generation = resolve_seam(admission_id, "_admission_id", "admission_id")(scheduler)
    uncertain_owner = False
    upgrade_evidence_fn = resolve_seam(
        td._upgrade_evidence, "_upgrade_evidence", "upgrade_evidence"
    )
    lifetime_error_fn = resolve_seam(
        td._retained_lifetime_error, "_retained_lifetime_error", "retained_lifetime_error"
    )
    validate_cp_fn = resolve_seam(
        td._validate_upgrade_checkpoint,
        "_validate_upgrade_checkpoint",
        "validate_upgrade_checkpoint",
    )
    settings_digest_fn = resolve_seam(
        td._upgrade_settings_digest, "_upgrade_settings_digest", "upgrade_settings_digest"
    )
    evidence_digest_fn = resolve_seam(
        td._upgrade_evidence_digest, "_upgrade_evidence_digest", "upgrade_evidence_digest"
    )
    process_control_cls = resolve_seam(ManagedProcessControl, "ManagedProcessControl")
    evidence = upgrade_evidence_fn(session, task, intent)
    phase = intent.get("phase")
    max_repair_passes = resolve_seam(td.MAX_REPAIR_PASSES, "MAX_REPAIR_PASSES")
    try:
        if intent.get("handoff_id") != state.get("handoff_id"):
            raise ValidationError("Continuation handoff changed")
        if phase:
            receipt = evidence.get(phase, {})
            execution = receipt.get("execution", {})
            intent["process_identity"] = execution.get("process_identity")
            intent["host_key"] = execution.get("host_key") or state.get("agents", state).get(
                f"{phase}_agent", {}
            ).get("host_key")
            if not execution.get("invocation_id"):
                uncertain_owner = True
                raise ValidationError("unknown_native_owner")
            lifetime_error = lifetime_error_fn(state, phase, execution)
            if lifetime_error:
                uncertain_owner = True
                raise ValidationError(lifetime_error)
            observed = process_control_cls.observe_identity(execution.get("process_identity"))
            uncertain_owner = observed != "stopped"
            if uncertain_owner:
                raise ValidationError(observed)
            if any(
                receipt.get(key) for key in ("cancelled", "error", "validation_error")
            ) or execution.get("cancelled"):
                raise ValidationError("Interrupted native result requires explicit reconciliation")
            if any(key in receipt for key in ("result", "exit_code")):
                if receipt.get("validated_outcome") != "success":
                    raise ValidationError("Unresolved native failure cannot continue automatically")
                if (
                    phase == "review"
                    and repo.brief(
                        project_id=task.project_id, ticket_key=intent["ticket_key"]
                    ).ticket.status
                    != TrackerItemStatus.COMPLETE
                ):
                    raise ValidationError("Review acceptance is unconfirmed")
                phase = None  # Advance from the accepted cursor, never replay its producer.
            elif execution.get("finished"):
                raise ValidationError("Interrupted native result requires explicit reconciliation")
            if (
                evidence.get("repair_count", int(bool(evidence.get("repair_pass_used"))))
                >= max_repair_passes
            ):
                raise ValidationError("Automatic repair allowance exhausted")
        elif state.get("status") == "running" and not intent.get("ticket_key"):
            uncertain_owner = True
            raise ValidationError("unknown_native_owner")
        intent["phase"] = phase
        phase, evidence = validate_cp_fn(
            session, task, {**state, "slot_reserved": False}, intent, interrupted=True
        )
    except (ValidationError, NotFoundError, ConflictError, OSError) as error:
        intent.update(status="held", issues=[str(error)])
        td._update_delivery(
            repo,
            task.project_id,
            task.key,
            status="stopped",
            admission_id=generation,
            slot_reserved=uncertain_owner,
            reason=f"Automatic continuation held: {error}",
            continuation_intent=intent,
            runtime_continuation_event=event,
            handoff_id=uuid4().hex,
        )
        _log.warning(
            "delivery.stopped",
            project_id=task.project_id,
            task_id=task.id,
            run_id=state.get("controller_run_id"),
            mode="connected" if state.get("connection_id") else "local",
            outcome="stopped",
            reason_code="continuation_held",
            error_type=type(error).__name__,
        )
        return
    handoff = uuid4().hex
    state.update(
        status="queued",
        reason=None,
        slot_reserved=False,
        admission_id=generation,
        handoff_id=handoff,
        job_ref=f"task-delivery:{task.project_id}:{task.id}:{handoff}",
        runtime_continuation_event=event,
        runtime_continuation={
            "handoff_id": handoff,
            "ticket_key": intent.get("ticket_key"),
            "phase": phase,
        },
    )
    snapshot_fn = resolve_seam(worktree_snapshot, "_worktree_snapshot", "worktree_snapshot")
    baseline_fn = resolve_seam(baseline, "_baseline", "baseline")
    intent.update(
        handoff_id=handoff,
        admission_id=generation,
        status="admitted",
        issues=[],
        settings_digest=settings_digest_fn(state),
        continuation_settings_digest=settings_digest_fn(state),
        evidence_digest=evidence_digest_fn(evidence),
        continuation_evidence_digest=evidence_digest_fn(evidence),
        worktree_snapshot=snapshot_fn(state["project_dir"])
        if baseline_fn(state["project_dir"])
        else None,
    )
    state["continuation_intent"] = intent
    state.pop("stop_context", None)
    repo.update_task(
        project_id=task.project_id,
        task_key=task.key,
        patch_json={"metadata_json": {**metadata_root, "delivery": state}},
        actor=td.ACTOR,
        commit=False,
    )
    if evidence.get("owned_work"):
        save_evidence = resolve_seam(td._save_evidence, "_save_evidence")
        save_evidence(repo, task.project_id, intent["ticket_key"], evidence)
    session.commit()
    _log.info(
        "delivery.continued",
        project_id=task.project_id,
        task_id=task.id,
        run_id=state.get("controller_run_id"),
        continuation_event=event,
    )


def continue_delivery(*, session_factory: Callable[[], Session], scheduler: BaseScheduler) -> None:
    """One startup scan; no timer, liveness polling, or historical failure retry."""
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    lock_admission = resolve_seam(
        lock_delivery_admission, "_lock_delivery_admission", "lock_delivery_admission"
    )
    admission_id_fn = resolve_seam(admission_id, "_admission_id", "admission_id")
    continue_task_fn = resolve_seam(
        continue_delivery_task, "_continue_delivery_task", "continue_delivery_task"
    )
    with lock:
        with session_factory() as session, ExitStack() as stack:
            _, sess_ctx = resolve_session_and_context(session)
            target: Session | ExecutionContext = sess_ctx if sess_ctx is not None else session
            if sess_ctx is not None:
                stack.enter_context(bind_execution_context(sess_ctx))
            lock_admission(target)
            if ManagedUpgradeRepository(target).active():
                return
            generation = admission_id_fn(scheduler)
            principal = user_principal(target)
            sys_env = system_environment_id(target)
            is_pg = session.connection().dialect.name == "postgresql"
            query = (
                select(TrackerTask)
                .where(
                    col(TrackerTask.metadata_json)["delivery"]["admission_id"].as_string()
                    != generation,
                    col(TrackerTask.metadata_json)["delivery"]["continuation_intent"][
                        "schema_version"
                    ].as_integer()
                    == 1,
                    col(TrackerTask.metadata_json)["delivery"]["status"]
                    .as_string()
                    .in_(("queued", "running")),
                )
                .order_by(col(TrackerTask.id))
            )
            if principal is not None or sys_env is not None:
                query = query.join(Project, col(Project.id) == col(TrackerTask.project_id)).where(
                    project_owner_filter(target)
                )
            candidate_specs = [
                (t.id, t.project_id) for t in session.exec(query).all() if t.id is not None
            ]
            if not (is_pg and principal is None):
                repo = TrackerRepository(target)
                for task_id, task_project_id in candidate_specs:
                    if is_pg and principal is not None:
                        lock_tenant_delivery_admission(
                            session,
                            environment_id=principal.environment_id,
                            owner_user_id=principal.user_id,
                        )
                    try:
                        repo._lock_project_write(task_project_id, upgrade_sqlite_tx=False)
                    except NotFoundError:
                        continue
                    fresh_task = session.get(TrackerTask, task_id, populate_existing=True)
                    if fresh_task is None:
                        continue
                    delivery_state = (fresh_task.metadata_json or {}).get("delivery") or {}
                    if (
                        delivery_state.get("admission_id") == generation
                        or (delivery_state.get("continuation_intent") or {}).get("schema_version")
                        != 1
                        or delivery_state.get("status") not in {"queued", "running"}
                    ):
                        continue
                    continue_task_fn(target, fresh_task, scheduler, event="daemon_start")
                    if is_pg:
                        lock_admission(target)
                candidate_specs = []
        for task_id, task_project_id in candidate_specs:
            with session_factory() as cand_session, ExitStack() as cand_stack:
                _, cand_ctx = resolve_session_and_context(cand_session)
                cand_target: Session | ExecutionContext = (
                    cand_ctx if cand_ctx is not None else cand_session
                )
                if cand_ctx is not None:
                    cand_stack.enter_context(bind_execution_context(cand_ctx))
                cand_sys_env = system_environment_id(cand_target)
                if cand_sys_env is not None:
                    candidate_project = cand_session.get(Project, task_project_id)
                    if (
                        candidate_project is None
                        or not candidate_project.environment_id
                        or not candidate_project.owner_user_id
                    ):
                        continue
                    lock_tenant_delivery_admission(
                        cand_session,
                        environment_id=candidate_project.environment_id,
                        owner_user_id=candidate_project.owner_user_id,
                    )
                else:
                    lock_tenant_delivery_admission(
                        cand_session,
                        environment_id=None,
                        owner_user_id=None,
                    )
                if ManagedUpgradeRepository(cand_target).active():
                    return
                cand_repo = TrackerRepository(cand_target)
                try:
                    cand_repo._lock_project_write(task_project_id, upgrade_sqlite_tx=False)
                except NotFoundError:
                    continue
                fresh_task = cand_session.get(TrackerTask, task_id, populate_existing=True)
                if fresh_task is None:
                    continue
                delivery_state = (fresh_task.metadata_json or {}).get("delivery") or {}
                if (
                    delivery_state.get("admission_id") == generation
                    or (delivery_state.get("continuation_intent") or {}).get("schema_version") != 1
                    or delivery_state.get("status") not in {"queued", "running"}
                ):
                    continue
                continue_task_fn(cand_target, fresh_task, scheduler, event="daemon_start")
    drain_requester = resolve_seam(
        request_delivery_drain, "_request_delivery_drain", "request_delivery_drain"
    )
    drain_requester(session_factory, scheduler)


def delivery_capacity(
    session_or_ctx: Session | ExecutionContext,
    scheduler: BaseScheduler,
    project_id: int | None = None,
) -> dict[str, Any]:
    """One consolidated scalar read for all projects, or the selected project."""
    from stackos.repositories.project_setup import ProjectSetupRepository

    session, ctx = resolve_session_and_context(session_or_ctx)
    target: Session | ExecutionContext = ctx if ctx is not None else session
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    admission_id_fn = resolve_seam(admission_id, "_admission_id", "admission_id")
    with lock:
        identity = admission_id_fn(scheduler)
        principal = user_principal(target)
        sys_env = system_environment_id(target)
        scoped = principal is not None or sys_env is not None
        if scoped and project_id is not None:
            require_project(target, project_id)
        query = (
            select(
                Project.id,
                Project.name,
                Project.slug,
                func.coalesce(TaskDeliveryCapacity.concurrent_tasks, DEFAULT_TASK_CAPACITY),
            )
            .outerjoin(
                TaskDeliveryCapacity, col(TaskDeliveryCapacity.project_id) == col(Project.id)
            )
            .order_by(col(Project.id))
        )
        if scoped:
            query = query.where(project_owner_filter(target))
        if project_id is not None:
            query = query.where(Project.id == project_id)
        projects = session.execute(query).all()
        if project_id is not None and not projects:
            raise NotFoundError("Project not found", data={"project_id": project_id})
        owned_project_ids = [int(owner) for owner, *_ in projects if owner is not None]
        owned_project_id_set = set(owned_project_ids)
        reserved = func.coalesce(
            col(TrackerTask.metadata_json)["delivery"]["slot_reserved"].as_boolean(), False
        ).is_(True)
        queued = col(TrackerTask.metadata_json)["delivery"]["status"].as_string() == "queued"
        counts: dict[int, list[int]] = {}
        if not scoped or owned_project_ids:
            counts_query = (
                select(
                    TrackerTask.project_id,
                    func.sum(case((reserved, 1), else_=0)),
                    func.sum(case((and_(queued, ~reserved), 1), else_=0)),
                )
                .where(
                    or_(
                        col(TrackerTask.metadata_json)["delivery"]["admission_id"].as_string()
                        == identity,
                        and_(
                            reserved,
                            col(TrackerTask.metadata_json)["delivery"]["continuation_intent"][
                                "status"
                            ].as_string()
                            == "held",
                        ),
                    )
                )
                .group_by(col(TrackerTask.project_id))
            )
            if project_id is not None:
                counts_query = counts_query.where(TrackerTask.project_id == project_id)
            elif scoped:
                counts_query = counts_query.where(
                    col(TrackerTask.project_id).in_(owned_project_ids)
                )
            counts = {
                owner: [running, waiting]
                for owner, running, waiting in session.exec(counts_query).all()
            }
        # The existing setup owner validates only live ownership scalars, once.
        # Reserved callbacks from a previous daemon remain fenced until retired.
        for state in ProjectSetupRepository(target).managed_admissions(project_id=project_id):
            if scoped and state.project_id not in owned_project_id_set:
                continue
            totals = counts.setdefault(state.project_id, [0, 0])
            totals[0] += state.slot_reserved
            totals[1] += (
                state.status == "queued"
                and not state.slot_reserved
                and state.admission_id == identity
            )
        return {
            "scope": "project",
            "projects": [
                {
                    "project_id": owner,
                    "project_name": name,
                    "project_slug": slug,
                    "configured_limit": limit,
                    "running_count": counts.get(owner, [0, 0])[0],
                    "queued_count": counts.get(owner, [0, 0])[1],
                }
                for owner, name, slug, limit in projects
            ],
            "supported_min": 1,
            "supported_max": MAX_TASK_CAPACITY,
        }


def reserve_delivery(
    session_factory: Callable[[], Session], scheduler: BaseScheduler
) -> tuple[int, str, dict[str, Any], Any] | None:
    """Reserve one slot under the existing launch lock, before job registration."""
    from stackos.auth import UserPrincipal
    from stackos.repositories.projects import ProjectRepository

    td = facade_module()
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    lock_admission = resolve_seam(
        lock_delivery_admission, "_lock_delivery_admission", "lock_delivery_admission"
    )
    admission_id_fn = resolve_seam(admission_id, "_admission_id", "admission_id")
    capacity_fn = resolve_seam(delivery_capacity, "delivery_capacity")
    with lock:
        with session_factory() as session, ExitStack() as stack:
            _, sess_ctx = resolve_session_and_context(session)
            target: Session | ExecutionContext = sess_ctx if sess_ctx is not None else session
            if sess_ctx is not None:
                stack.enter_context(bind_execution_context(sess_ctx))
            lock_admission(target)
            if ManagedUpgradeRepository(target).active():
                return None
            identity = admission_id_fn(scheduler)
            capacities = {
                row["project_id"]: row for row in capacity_fn(target, scheduler)["projects"]
            }
            principal = user_principal(target)
            sys_env = system_environment_id(target)
            is_pg = session.connection().dialect.name == "postgresql"
            query = (
                select(TrackerTask)
                .where(
                    col(TrackerTask.metadata_json)["delivery"]["admission_id"].as_string()
                    == identity,
                    col(TrackerTask.metadata_json)["delivery"]["status"].as_string() == "queued",
                )
                .order_by(col(TrackerTask.id))
            )
            if principal is not None or sys_env is not None:
                query = query.join(Project, col(Project.id) == col(TrackerTask.project_id)).where(
                    project_owner_filter(target)
                )
            prefiltered_specs: list[tuple[int, int]] = []
            for task in session.exec(query).all():
                if task.id is None:
                    continue
                capacity = capacities[task.project_id]
                if capacity["running_count"] >= capacity["configured_limit"]:
                    continue
                state = (task.metadata_json or {})["delivery"]
                if not td._delivery_active(task, state.get("handoff_id")):
                    continue
                checkpoint = state.get("upgrade_checkpoint") or {}
                if (
                    checkpoint.get("status") == "consumed"
                    and checkpoint.get("issues")
                    and (state.get("upgrade_continuation") or {}).get("upgrade_id")
                    == checkpoint.get("upgrade_id")
                ):
                    continue  # Explicit finish must revalidate and clear this retained hold.
                if state.get("slot_reserved"):
                    continue
                prefiltered_specs.append((task.id, task.project_id))

            if not (is_pg and principal is None):
                repo = TrackerRepository(target)
                for task_id, task_project_id in prefiltered_specs:
                    try:
                        repo._lock_project_write(task_project_id, upgrade_sqlite_tx=False)
                    except NotFoundError:
                        continue
                    fresh_task = session.get(TrackerTask, task_id, populate_existing=True)
                    if fresh_task is None:
                        continue
                    state = (fresh_task.metadata_json or {}).get("delivery") or {}
                    if (
                        state.get("admission_id") != identity
                        or state.get("status") != "queued"
                        or not td._delivery_active(fresh_task, state.get("handoff_id"))
                        or state.get("slot_reserved")
                    ):
                        continue
                    checkpoint = state.get("upgrade_checkpoint") or {}
                    if (
                        checkpoint.get("status") == "consumed"
                        and checkpoint.get("issues")
                        and (state.get("upgrade_continuation") or {}).get("upgrade_id")
                        == checkpoint.get("upgrade_id")
                    ):
                        continue
                    try:
                        project = ProjectRepository(target).require_available(
                            task_project_id, reserve=True
                        )
                    except (NotFoundError, ConflictError):
                        td._update_delivery(
                            repo,
                            task_project_id,
                            fresh_task.key,
                            status="stopped",
                            reason="Project unavailable.",
                        )
                        if is_pg:
                            lock_admission(target)
                        continue
                    owner_principal: UserPrincipal | None = None
                    if principal is None and state.get("connection_id"):
                        if not project.owner_user_id or not project.environment_id:
                            td._update_delivery(
                                repo,
                                task_project_id,
                                fresh_task.key,
                                status="stopped",
                                reason="Project unavailable.",
                            )
                            if is_pg:
                                lock_admission(target)
                            continue
                        owner_principal = UserPrincipal(
                            project.owner_user_id, project.environment_id
                        )
                    changes: dict[str, Any] = {"slot_reserved": True}
                    checkpoint = state.get("upgrade_checkpoint") or {}
                    if checkpoint.get("status") == "consumed" and checkpoint.get(
                        "continuation_handoff_id"
                    ) == state.get("handoff_id"):
                        changes["upgrade_checkpoint"] = {
                            **checkpoint,
                            "continuation_dispatch_started": True,
                        }
                    td._update_delivery(repo, task_project_id, fresh_task.key, **changes)
                    return task_project_id, fresh_task.key, state, owner_principal
                return None

        for task_id, task_project_id in prefiltered_specs:
            with session_factory() as cand_session, ExitStack() as cand_stack:
                _, cand_ctx = resolve_session_and_context(cand_session)
                cand_target: Session | ExecutionContext = (
                    cand_ctx if cand_ctx is not None else cand_session
                )
                if cand_ctx is not None:
                    cand_stack.enter_context(bind_execution_context(cand_ctx))
                candidate_project = cand_session.get(Project, task_project_id)
                if (
                    candidate_project is not None
                    and candidate_project.environment_id
                    and candidate_project.owner_user_id
                ):
                    lock_tenant_delivery_admission(
                        cand_session,
                        environment_id=candidate_project.environment_id,
                        owner_user_id=candidate_project.owner_user_id,
                    )
                else:
                    lock_tenant_delivery_admission(
                        cand_session,
                        environment_id=None,
                        owner_user_id=None,
                    )
                if ManagedUpgradeRepository(cand_target).active():
                    return None
                cand_repo = TrackerRepository(cand_target)
                try:
                    cand_repo._lock_project_write(task_project_id, upgrade_sqlite_tx=False)
                except NotFoundError:
                    continue
                fresh_task = cand_session.get(TrackerTask, task_id, populate_existing=True)
                if fresh_task is None:
                    continue
                state = (fresh_task.metadata_json or {}).get("delivery") or {}
                if (
                    state.get("admission_id") != identity
                    or state.get("status") != "queued"
                    or not td._delivery_active(fresh_task, state.get("handoff_id"))
                    or state.get("slot_reserved")
                ):
                    continue
                checkpoint = state.get("upgrade_checkpoint") or {}
                if (
                    checkpoint.get("status") == "consumed"
                    and checkpoint.get("issues")
                    and (state.get("upgrade_continuation") or {}).get("upgrade_id")
                    == checkpoint.get("upgrade_id")
                ):
                    continue
                try:
                    refreshed_rows = capacity_fn(
                        cand_target, scheduler, project_id=task_project_id
                    )["projects"]
                except NotFoundError:
                    continue
                if not refreshed_rows:
                    continue
                refreshed_capacity = refreshed_rows[0]
                capacities[task_project_id] = refreshed_capacity
                if refreshed_capacity["running_count"] >= refreshed_capacity["configured_limit"]:
                    continue
                try:
                    project = ProjectRepository(cand_target).require_available(
                        task_project_id, reserve=True
                    )
                except (NotFoundError, ConflictError):
                    td._update_delivery(
                        cand_repo,
                        task_project_id,
                        fresh_task.key,
                        status="stopped",
                        reason="Project unavailable.",
                    )
                    continue
                owner_principal = None
                if state.get("connection_id"):
                    if not project.owner_user_id or not project.environment_id:
                        td._update_delivery(
                            cand_repo,
                            task_project_id,
                            fresh_task.key,
                            status="stopped",
                            reason="Project unavailable.",
                        )
                        continue
                    owner_principal = UserPrincipal(project.owner_user_id, project.environment_id)
                changes = {"slot_reserved": True}
                checkpoint = state.get("upgrade_checkpoint") or {}
                if checkpoint.get("status") == "consumed" and checkpoint.get(
                    "continuation_handoff_id"
                ) == state.get("handoff_id"):
                    changes["upgrade_checkpoint"] = {
                        **checkpoint,
                        "continuation_dispatch_started": True,
                    }
                td._update_delivery(cand_repo, task_project_id, fresh_task.key, **changes)
                return task_project_id, fresh_task.key, state, owner_principal
        return None


def _wrap_delivery_job(
    fn: Callable[..., Any],
    ctx: ExecutionContext | None,
) -> Callable[..., Any]:
    if ctx is None:
        return fn

    @functools.wraps(fn)
    def _bound_run_delivery(*args: Any, **kwargs: Any) -> Any:
        with bind_execution_context(ctx):
            return fn(*args, **kwargs)

    return _bound_run_delivery


def drain_delivery(*, session_factory: Callable[[], Session], scheduler: BaseScheduler) -> None:
    """Drain the existing metadata queue; no priority policy or second queue."""
    from stackos.jobs.scheduler import task_executor

    td = facade_module()
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    reserve_fn = resolve_seam(reserve_delivery, "_reserve_delivery", "reserve_delivery")
    bound_factory_fn = resolve_seam(
        bound_session_factory, "_bound_session_factory", "bound_session_factory"
    )
    if getattr(scheduler, "state", None) == STATE_STOPPED and getattr(
        scheduler, "task_delivery_started", False
    ):
        return
    while reserved := reserve_fn(session_factory, scheduler):
        project_id, task_key, state, owner_principal = reserved
        with ExitStack() as drain_stack:
            active_ctx = current_execution_context()
            if owner_principal is not None:
                drain_stack.enter_context(
                    bind_execution_context(
                        ExecutionContext.for_verified_user(
                            user_id=owner_principal.user_id,
                            environment_id=owner_principal.environment_id,
                            surface="worker",
                            project_id=project_id,
                        )
                    )
                )
            elif (
                state.get("connection_id")
                and active_ctx is not None
                and (
                    active_ctx.actor.kind == "verified_user"
                    or active_ctx.project_id != project_id
                    or active_ctx.session is not None
                    or active_ctx.run_id is not None
                )
            ):
                drain_stack.enter_context(
                    bind_execution_context(
                        replace(
                            active_ctx.without_session(),
                            project_id=project_id,
                            run_id=None,
                        )
                    )
                )
            elif not state.get("connection_id"):
                if active_ctx is not None and active_ctx.actor.kind == "standalone_admin":
                    drain_ctx = replace(
                        active_ctx.without_session(),
                        project_id=project_id,
                        run_id=None,
                    )
                else:
                    drain_ctx = ExecutionContext.for_standalone(
                        surface="worker",
                        project_id=project_id,
                    )
                drain_stack.enter_context(bind_execution_context(drain_ctx))
            job_session_factory = (
                bound_factory_fn(
                    session_factory,
                    owner_principal,
                    owner_principal.environment_id,
                )
                if owner_principal is not None
                else session_factory
            )
            run_delivery_fn = resolve_seam(td.run_delivery, "run_delivery")
            captured_job_ctx = current_execution_context()
            if captured_job_ctx is not None:
                captured_job_ctx = captured_job_ctx.without_session()
            accepts_exec_ctx = False
            with suppress(TypeError, ValueError):
                accepts_exec_ctx = (
                    "execution_context" in inspect.signature(run_delivery_fn).parameters
                )
            job_kwargs: dict[str, Any] = {
                "session_factory": job_session_factory,
                "project_id": project_id,
                "task_key": task_key,
                "handoff_id": state["handoff_id"],
                "scheduler": scheduler,
                **(
                    {"local_invocations": scheduler.local_invocations}
                    if state.get("connection_id")
                    else {}
                ),
            }
            if accepts_exec_ctx:
                scheduled_run_delivery = run_delivery_fn
                if captured_job_ctx is not None:
                    job_kwargs["execution_context"] = captured_job_ctx
            else:
                scheduled_run_delivery = _wrap_delivery_job(run_delivery_fn, captured_job_ctx)
            # Keep registration outside managed_launch_lock. Abort must be able to
            # fence a callback even while scheduler registration is blocked.
            try:
                scheduler.add_job(
                    scheduled_run_delivery,
                    trigger="date",
                    id=state["job_ref"],
                    jobstore="memory",
                    executor=task_executor(scheduler, project_id),
                    kwargs=job_kwargs,
                )
            except Exception as error:
                with lock, session_factory() as session:
                    _, err_ctx = resolve_session_and_context(session)
                    repo = TrackerRepository(err_ctx if err_ctx is not None else session)
                    task = td._task(repo, project_id, task_key)
                    if td._delivery_active(task, state["handoff_id"]):
                        current = (task.metadata_json or {})["delivery"]
                        td._update_delivery(
                            repo,
                            project_id,
                            task_key,
                            # An executor may have dequeued and started the callback
                            # before add_job raised. It owns its slot until finally.
                            slot_reserved=current.get("status") == "running",
                            status="stopped",
                            reason=str(error),
                        )
                        _log.error(
                            "delivery.failed",
                            project_id=project_id,
                            task_id=task.id,
                            run_id=state.get("controller_run_id"),
                            mode="connected" if state.get("connection_id") else "local",
                            outcome="failed",
                            reason_code="scheduler_registration_failed",
                            error_type=type(error).__name__,
                        )
                    with suppress(JobLookupError):
                        scheduler.remove_job(state["job_ref"], jobstore="memory")
                raise
            with lock, session_factory() as session:
                _, post_ctx = resolve_session_and_context(session)
                repo = TrackerRepository(post_ctx if post_ctx is not None else session)
                task = td._task(repo, project_id, task_key)
                if not td._delivery_active(task, state["handoff_id"]):
                    try:
                        scheduler.remove_job(state["job_ref"], jobstore="memory")
                    except JobLookupError:
                        pass  # Dequeued callbacks retain their slot until retirement.
                    else:
                        current = (task.metadata_json or {}).get("delivery", {})
                        if current.get("handoff_id") == state["handoff_id"] and current.get(
                            "slot_reserved"
                        ):
                            td._update_delivery(repo, project_id, task_key, slot_reserved=False)


def release_delivery_slot(
    *,
    session_factory: Callable[[], Session],
    project_id: int,
    task_key: str,
    handoff_id: str,
) -> None:
    """Release one handoff's capacity reservation without draining."""
    td = facade_module()
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    with lock, session_factory() as session, ExitStack() as stack:
        _, sess_ctx = resolve_session_and_context(session)
        target: Session | ExecutionContext = sess_ctx if sess_ctx is not None else session
        if sess_ctx is not None:
            stack.enter_context(
                bind_execution_context(
                    replace(sess_ctx.without_session(), project_id=project_id, run_id=None)
                )
            )
        repo = TrackerRepository(target)
        task = session.exec(
            select(TrackerTask).where(
                TrackerTask.project_id == project_id, TrackerTask.key == task_key
            )
        ).first()
        state = (task.metadata_json or {}).get("delivery", {}) if task else {}
        if state.get("handoff_id") == handoff_id and state.get("slot_reserved"):
            td._update_delivery(repo, project_id, task_key, slot_reserved=False)


def release_delivery(
    *,
    session_factory: Callable[[], Session],
    scheduler: BaseScheduler,
    project_id: int,
    task_key: str,
    handoff_id: str,
) -> None:
    """Release one handoff's capacity reservation and request a queue drain."""
    release_slot_fn = resolve_seam(
        release_delivery_slot, "_release_delivery_slot", "release_delivery_slot"
    )
    release_slot_fn(
        session_factory=session_factory,
        project_id=project_id,
        task_key=task_key,
        handoff_id=handoff_id,
    )
    drain_requester = resolve_seam(
        request_delivery_drain, "_request_delivery_drain", "request_delivery_drain"
    )
    drain_requester(session_factory, scheduler)


def request_delivery_drain(
    session_factory: Callable[[], Session], scheduler: BaseScheduler
) -> None:
    """Ask the scheduler loop to drain waiting tasks, or drain synchronously when absent."""
    try:
        request = getattr(scheduler, "task_delivery_drain", None)
        if request is not None:
            # Daemon callbacks return before its event loop performs registration.
            # shutdown(wait=True) holds scheduler locks while waiting for workers.
            request()
        else:
            drainer = resolve_seam(drain_delivery, "drain_delivery")
            drainer(session_factory=session_factory, scheduler=scheduler)
    except Exception as exc:
        # Registration failure is already persisted on the waiting task. It
        # cannot invalidate the caller's completed retirement/cancellation.
        get_logger("stackos.delivery").error(
            "delivery.drain.registration_failed",
            error_type=type(exc).__name__,
        )


def missed_delivery_job(
    event: Any, *, session_factory: Callable[[], Session], scheduler: BaseScheduler
) -> None:
    """A callback rejected as late never enters run_delivery's finally block."""
    td = facade_module()
    if not event.job_id.startswith("task-delivery:"):
        return
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    admission_id_fn = resolve_seam(admission_id, "_admission_id", "admission_id")
    continue_task_fn = resolve_seam(
        continue_delivery_task, "_continue_delivery_task", "continue_delivery_task"
    )
    with lock, session_factory() as session, ExitStack() as stack:
        _, sess_ctx = resolve_session_and_context(session)
        target: Session | ExecutionContext = sess_ctx if sess_ctx is not None else session
        if sess_ctx is not None:
            stack.enter_context(bind_execution_context(sess_ctx.without_session()))
        task = session.exec(
            select(TrackerTask).where(
                col(TrackerTask.metadata_json)["delivery"]["job_ref"].as_string() == event.job_id,
                col(TrackerTask.metadata_json)["delivery"]["admission_id"].as_string()
                == admission_id_fn(scheduler),
                col(TrackerTask.metadata_json)["delivery"]["status"].as_string() == "queued",
            )
        ).first()
        if task:
            if sess_ctx is not None:
                stack.enter_context(
                    bind_execution_context(
                        replace(
                            sess_ctx.without_session(),
                            project_id=task.project_id,
                            run_id=None,
                        )
                    )
                )
            if (task.metadata_json or {})["delivery"].get("continuation_intent"):
                continue_task_fn(target, task, scheduler, event="missed_launch")
            else:
                delivery_state = (task.metadata_json or {}).get("delivery", {})
                td._update_delivery(
                    TrackerRepository(target),
                    task.project_id,
                    task.key,
                    slot_reserved=False,
                    status="stopped",
                    reason="Task job missed its launch window.",
                )
                _log.warning(
                    "delivery.stopped",
                    project_id=task.project_id,
                    task_id=task.id,
                    run_id=delivery_state.get("controller_run_id"),
                    mode="connected" if delivery_state.get("connection_id") else "local",
                    outcome="stopped",
                    reason_code="missed_launch",
                )
    drain_requester = resolve_seam(
        request_delivery_drain, "_request_delivery_drain", "request_delivery_drain"
    )
    drain_requester(session_factory, scheduler)


__all__ = [
    "admission_id",
    "bound_session_factory",
    "continue_delivery",
    "continue_delivery_task",
    "delivery_capacity",
    "drain_delivery",
    "lock_delivery_admission",
    "lock_tenant_delivery_admission",
    "missed_delivery_job",
    "queue_delivery",
    "release_delivery",
    "release_delivery_slot",
    "request_delivery_drain",
    "reserve_delivery",
    "retain_reservation",
]
