"""Managed upgrade checkpoints, quiescence preparation, validation, and continuation."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from time import monotonic, sleep
from typing import Any
from uuid import uuid4

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.base import BaseScheduler
from sqlmodel import Session, col, select

from stackos.db.models import (
    ApprovalRequest,
    ManagedUpgrade,
    Project,
    RunPlan,
    RunPlanStepStatus,
    TrackerItemStatus,
    TrackerTask,
)
from stackos.delivery._seam import facade_module, resolve_seam
from stackos.delivery.capacity import (
    admission_id,
    lock_delivery_admission,
    release_delivery_slot,
    request_delivery_drain,
)
from stackos.delivery.worktree import (
    baseline,
    candidate_commit,
    owned_work_receipt,
    require_delivery_directory,
    snapshot_integrity,
    worktree_snapshot,
)
from stackos.execution_context import ExecutionContext, resolve_session_and_context
from stackos.host_mcp.agent_execution import managed_launch_lock
from stackos.host_mcp.service import (
    ActiveInvocation,
    managed_execution_error,
    quiesce_task_invocations,
    retire_invocation,
    uncheckpointed_invocations,
)
from stackos.host_mcp.toml_config import read_mcp_config_ref
from stackos.logging import get_logger
from stackos.repositories.base import ConflictError, NotFoundError, ValidationError
from stackos.repositories.managed_upgrades import ManagedUpgradeRepository
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.tracker.utils import TERMINAL_TRACKER_STATUSES
from stackos.task_candidates import archive_candidate

_log = get_logger("stackos.delivery.upgrade")


def upgrade_checkpoint(task: TrackerTask, handoff_id: str | None) -> dict[str, Any] | None:
    """Return the task's upgrade checkpoint matching ``handoff_id``, if any."""
    checkpoint = (task.metadata_json or {}).get("delivery", {}).get("upgrade_checkpoint")
    if isinstance(checkpoint, dict) and checkpoint.get("handoff_id") == handoff_id:
        return checkpoint
    return None


def _session_target(
    session_or_ctx: Session | ExecutionContext,
) -> tuple[Session, ExecutionContext | Session]:
    session, ctx = resolve_session_and_context(session_or_ctx)
    return session, ctx if ctx is not None else session


def checkpoint_task(
    session: Session | ExecutionContext, task: TrackerTask, checkpoint: dict[str, Any]
) -> None:
    """Use tracker revisions, in the caller's transaction, without lifecycle changes."""
    _, target = _session_target(session)
    metadata = deepcopy(task.metadata_json or {})
    previous = metadata["delivery"].get("upgrade_checkpoint")
    if previous and previous["upgrade_id"] != checkpoint["upgrade_id"]:
        if previous["status"] not in {"consumed", "settled"}:
            raise ConflictError("A prior upgrade checkpoint remains unresolved")
        metadata["delivery"].setdefault("upgrade_checkpoint_history", []).append(previous)
    metadata["delivery"]["upgrade_checkpoint"] = checkpoint
    TrackerRepository(target).update_task(
        project_id=task.project_id,
        task_key=task.key,
        patch_json={"metadata_json": metadata},
        actor="maintenance.managed-upgrade",
        commit=False,
    )


def upgrade_settings_digest(state: dict[str, Any]) -> str:
    """Compute a deterministic digest of frozen delivery settings for checkpoint validation."""
    fields = (
        "project_dir",
        "mcp_config_ref",
        "host_key",
        "agents",
        "delivery_agent",
        "review_agent",
        "agent_assignments",
        "run_plan_id",
        "controller_run_id",
        "step_id",
        "handoff_id",
        "admission_id",
    )
    value = {key: state.get(key) for key in fields}
    # Keep historical checkpoints byte-compatible when no verified native route
    # was admitted. New task routes become part of their existing settings hash.
    if state.get("mcp_route_identities"):
        value["mcp_route_identities"] = state["mcp_route_identities"]
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def upgrade_authority_digest(
    session: Session | ExecutionContext, task: TrackerTask, state: dict[str, Any]
) -> str:
    """Current project/workflow authority, separate from frozen native settings."""
    session, target = _session_target(session)
    value: dict[str, Any] = {
        "task_context": task.context_json,
        "task_contract": task.definition_of_done_json,
    }
    if state.get("run_plan_id"):
        plans = RunPlanRepository(target)
        plans.validate_delivery_controller(
            run_plan_id=state["run_plan_id"],
            project_id=task.project_id,
            run_id=state["controller_run_id"],
        )
        plan = session.get(RunPlan, state["run_plan_id"])
        if plan is None or plan.id is None:
            raise ValidationError("Checkpoint workflow run plan is unavailable")
        value["grants"] = plan.grant_snapshot_json
        value["entry_status"] = plans.get_step(
            plan.id, state["step_id"], project_id=task.project_id
        ).status
        value["approvals"] = [
            row.model_dump(mode="json")
            for row in session.exec(
                select(ApprovalRequest)
                .where(ApprovalRequest.run_plan_id == plan.id)
                .order_by(col(ApprovalRequest.id))
            ).all()
        ]
    if state.get("ticket_key"):
        ticket = (
            TrackerRepository(target)
            .brief(project_id=task.project_id, ticket_key=state["ticket_key"])
            .ticket
        )
        value["ticket_context"] = ticket.context_json
        value["ticket_contract"] = ticket.definition_of_done_json
        if ticket.run_plan_step_id is not None and ticket.run_plan_id is not None:
            plan_out = RunPlanRepository(target).get(ticket.run_plan_id, project_id=task.project_id)
            step = next(s for s in plan_out.steps if s.id == ticket.run_plan_step_id)
            if (
                ticket.status != TrackerItemStatus.COMPLETE
                and step.status != RunPlanStepStatus.RUNNING
            ):
                raise ValidationError("Checkpoint attachment step is no longer running")
            value["step"] = {
                key: getattr(step, key)
                for key in (
                    "status",
                    "instructions_json",
                    "expected_outputs_json",
                    "approval_refs_json",
                    "action_refs_json",
                    "resource_refs_json",
                    "depends_on_json",
                )
            }
    return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def upgrade_evidence(
    session: Session | ExecutionContext, task: TrackerTask, checkpoint: dict[str, Any]
) -> dict[str, Any]:
    """Read the ticket's stored ``automatic_delivery`` evidence for a checkpoint."""
    _, target = _session_target(session)
    if not checkpoint.get("ticket_key"):
        return {}
    ticket = (
        TrackerRepository(target)
        .brief(project_id=task.project_id, ticket_key=checkpoint["ticket_key"])
        .ticket
    )
    return deepcopy((ticket.completion_evidence_json or {}).get("automatic_delivery", {}))


def upgrade_evidence_digest(evidence: dict[str, Any]) -> str:
    """Compute a deterministic SHA-256 digest of ticket delivery evidence."""
    return sha256(json.dumps(evidence, sort_keys=True).encode()).hexdigest()


def ticket_agents(state: dict[str, Any], evidence: dict[str, Any]) -> dict[str, Any]:
    """Return effective role bindings including any accepted review replacement."""
    agents: dict[str, Any] = state.get("agents", state)
    if evidence.get("review_replacements"):
        return {**agents, "review_agent": evidence["review_replacements"][-1]["replacement_agent"]}
    return agents


def retained_lifetime_error(
    state: dict[str, Any], phase: str | None, execution: dict[str, Any]
) -> str | None:
    """Check whether either recorded or configured host rejects managed execution."""
    agents = state.get("agents", state)
    agent = agents.get(f"{phase}_agent", {}) if phase else {}
    for host in (execution.get("host_key"), agent.get("host_key")):
        if host and (error := managed_execution_error(host)):
            return error
    return None


def prepare_managed_upgrade(
    *,
    session_factory: Callable[[], Session],
    scheduler: BaseScheduler,
    upgrade_id: str,
    source_identity: str,
    target_identity: str,
    expected_revision: int,
) -> dict[str, Any]:
    """Fence atomically, then retire exact native and scheduler owners outside SQL.

    This boundary never changes task, ticket or workflow lifecycle. A crash or
    missing native handle leaves a durable hold, never inferred quiescence.
    """
    from stackos.repositories.agent_requests import AgentRequestRepository
    from stackos.repositories.project_setup import ProjectSetupRepository

    td = facade_module()
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    checkpoint_writer = resolve_seam(checkpoint_task, "_checkpoint_task", "checkpoint_task")
    lock_admission = resolve_seam(
        lock_delivery_admission, "_lock_delivery_admission", "lock_delivery_admission"
    )
    admission_id_fn = resolve_seam(admission_id, "_admission_id", "admission_id")
    settings_digest_fn = resolve_seam(
        upgrade_settings_digest, "_upgrade_settings_digest", "upgrade_settings_digest"
    )
    checkpoint_reader = resolve_seam(
        upgrade_checkpoint, "_upgrade_checkpoint", "upgrade_checkpoint"
    )
    release_slot_fn = resolve_seam(
        release_delivery_slot, "_release_delivery_slot", "release_delivery_slot"
    )
    retire_fn = resolve_seam(retire_invocation, "retire_invocation")
    snapshot_fn = resolve_seam(worktree_snapshot, "_worktree_snapshot", "worktree_snapshot")
    baseline_fn = resolve_seam(baseline, "_baseline", "baseline")
    authority_digest_fn = resolve_seam(
        upgrade_authority_digest, "_upgrade_authority_digest", "upgrade_authority_digest"
    )
    evidence_digest_fn = resolve_seam(
        upgrade_evidence_digest, "_upgrade_evidence_digest", "upgrade_evidence_digest"
    )
    evidence_fn = resolve_seam(upgrade_evidence, "_upgrade_evidence", "upgrade_evidence")

    calls: dict[int, list[ActiveInvocation]] = {}
    with lock, session_factory() as session:
        session, target = _session_target(session)
        lock_admission(session)
        upgrades = ManagedUpgradeRepository(target)
        row = session.get(ManagedUpgrade, upgrade_id)
        if row is not None:
            if (row.source_identity, row.target_identity) != (source_identity, target_identity):
                raise ConflictError(
                    "Upgrade identity differs from its durable preparation",
                    data={
                        **upgrades.status(upgrade_id),
                        "code": "upgrade_identity_changed",
                        "next_operations": ["maintenance.upgradeStatus"],
                    },
                )
            if row.status == "quiesced":
                return upgrades.status(upgrade_id)
            if row.active != 1 or row.revision != expected_revision:
                raise ConflictError("Upgrade revision changed", data=upgrades.status(upgrade_id))
        else:
            upgrades.require_unfenced()
            if expected_revision != 0:
                raise ConflictError(
                    "New preparation requires expected_revision=0",
                    data={
                        "code": "upgrade_revision_changed",
                        "revision": 0,
                        "upgrade_id": upgrade_id,
                        "next_operations": ["maintenance.upgradeStatus"],
                    },
                )
            # This ticket checkpoints deliveries only. An active setup has its
            # own request continuation owner and cannot be silently interrupted.
            if ProjectSetupRepository(target).managed_admissions():
                raise ConflictError(
                    "Managed setup must retire before upgrade preparation",
                    data={"code": "managed_setup_active", "next_action": "inspect_setup"},
                )
            AgentRequestRepository(target).require_native_quiescence()
            tasks = session.exec(
                select(TrackerTask).where(
                    col(TrackerTask.metadata_json)["delivery"]["status"]
                    .as_string()
                    .in_(("queued", "running")),
                    col(TrackerTask.status).notin_(TERMINAL_TRACKER_STATUSES),
                )
            ).all()
            if unknown := uncheckpointed_invocations(
                {(task.project_id, task.key) for task in tasks}
            ):
                raise ConflictError(
                    "Native owners outside eligible delivery must retire first",
                    data={"code": "uncheckpointed_native_owner", "invocations": unknown},
                )
            row = ManagedUpgrade(
                upgrade_id=upgrade_id,
                source_identity=source_identity,
                target_identity=target_identity,
            )
            refs: list[dict[str, Any]] = []
            for task in tasks:
                state = (task.metadata_json or {})["delivery"]
                project = session.get(Project, task.project_id)
                if (
                    project is None
                    or project.cleanup_json is not None
                    or state.get("admission_id") != admission_id_fn(scheduler)
                    or not all(state.get(key) for key in ("handoff_id", "job_ref", "project_dir"))
                ):
                    raise ConflictError(
                        "Active delivery ownership is not checkpointable",
                        data={"project_id": task.project_id, "task_key": task.key},
                    )
                td._workflow_scope(
                    TrackerRepository(target),
                    task.project_id,
                    task,
                    state.get("run_plan_id"),
                    state.get("step_id"),
                )
                ref = {
                    "project_id": task.project_id,
                    "task_id": task.id,
                    "task_key": task.key,
                    "handoff_id": state["handoff_id"],
                }
                refs.append(ref)
                checkpoint: dict[str, Any] = {
                    "schema_version": 1,
                    "upgrade_id": upgrade_id,
                    "handoff_id": state["handoff_id"],
                    "admission_id": state["admission_id"],
                    "job_ref": state["job_ref"],
                    "prior_status": state["status"],
                    "run_plan_id": state.get("run_plan_id"),
                    "controller_run_id": state.get("controller_run_id"),
                    "step_id": state.get("step_id"),
                    "ticket_key": state.get("ticket_key"),
                    "phase": None,
                    "attempt": None,
                    "status": "preparing",
                    "issues": [],
                    "settings_digest": settings_digest_fn(state),
                    "capture_issues": [],
                }
                checkpoint_writer(session, task, checkpoint)
            row.checkpoint_refs_json = refs
            session.add(row)
        # Every reference is captured in the same commit as the installation
        # fence. No process has been interrupted yet.
        session.commit()
        refs = deepcopy(row.checkpoint_refs_json)
        revision = row.revision
        for ref in refs:
            task_row = session.get(TrackerTask, ref["task_id"])
            stored_cp = (
                checkpoint_reader(task_row, ref["handoff_id"]) if task_row is not None else None
            )
            if task_row is None or stored_cp is None or stored_cp["upgrade_id"] != upgrade_id:
                raise ConflictError(
                    "Checkpoint identity changed; fence remains active",
                    data=upgrades.status(upgrade_id),
                )
            checkpoint = deepcopy(stored_cp)
            owned = quiesce_task_invocations(ref["project_id"], ref["task_key"])
            calls[ref["task_id"]] = owned
            if "invocations" not in checkpoint:
                checkpoint["invocations"] = [
                    {
                        "invocation_id": call.invocation_id,
                        "ticket_key": call.scope.ticket_key,
                        "attempt": call.scope.attempt,
                        "phase": call.scope.phase,
                    }
                    for call in owned
                ]
                if owned:
                    checkpoint.update(
                        phase=owned[0].scope.phase,
                        attempt=owned[0].scope.attempt,
                        ticket_key=owned[0].scope.ticket_key,
                    )
                    if len(owned) != 1 or owned[0].finished:
                        checkpoint["capture_issues"].append("unsettled_native_outcome")
                elif checkpoint.get("ticket_key"):
                    ticket = (
                        TrackerRepository(target)
                        .brief(project_id=task_row.project_id, ticket_key=checkpoint["ticket_key"])
                        .ticket
                    )
                    evidence = (ticket.completion_evidence_json or {}).get("automatic_delivery", {})
                    if any(
                        isinstance(evidence.get(phase), dict)
                        and evidence[phase].get("launch")
                        and not evidence[phase].get("validated_outcome")
                        for phase in ("delivery", "review")
                    ):
                        checkpoint["capture_issues"].append("unknown_native_owner")
                if checkpoint.get("ticket_key"):
                    ticket = (
                        TrackerRepository(target)
                        .brief(project_id=task_row.project_id, ticket_key=checkpoint["ticket_key"])
                        .ticket
                    )
                    evidence = (ticket.completion_evidence_json or {}).get("automatic_delivery", {})
                    checkpoint["candidate"] = deepcopy(evidence.get("candidate", {}))
                    checkpoint["launch_baseline_clean"] = evidence.get("launch_baseline_clean")
                    checkpoint["evidence_ref"] = {
                        "ticket_id": ticket.id,
                        "ticket_key": ticket.key,
                        "attempt": checkpoint["attempt"],
                        "phase": checkpoint["phase"],
                    }
                checkpoint["issues"] = list(checkpoint["capture_issues"])
                checkpoint_writer(session, task_row, checkpoint)
        session.commit()

    # Scheduler removal can race delayed registration or an already-dequeued
    # callback. The durable checkpoint fences both; its slot is the retirement
    # acknowledgment, not native process exit alone.
    for ref in refs:
        with lock, session_factory() as session:
            task_row = session.get(TrackerTask, ref["task_id"])
            stored_cp = (
                checkpoint_reader(task_row, ref["handoff_id"]) if task_row is not None else None
            )
            if task_row is not None and stored_cp is not None:
                try:
                    scheduler.remove_job(stored_cp["job_ref"], jobstore="memory")
                except JobLookupError:
                    pass
                else:
                    release_slot_fn(
                        session_factory=session_factory,
                        project_id=task_row.project_id,
                        task_key=task_row.key,
                        handoff_id=ref["handoff_id"],
                    )
        for call in calls[ref["task_id"]]:
            stop_error: str | None = None
            try:
                outcome = retire_fn(call)
            except Exception as error:
                outcome, stop_error = "unconfirmed", type(error).__name__
            retired_ok = call.retired.wait(2)
            with lock, session_factory() as session:
                task_row = session.get(TrackerTask, ref["task_id"])
                stored_cp = (
                    checkpoint_reader(task_row, ref["handoff_id"]) if task_row is not None else None
                )
                if task_row is not None and stored_cp is not None:
                    checkpoint = deepcopy(stored_cp)
                    checkpoint.setdefault("retirement", {})[call.invocation_id] = {
                        "outcome": outcome,
                        "retired": retired_ok,
                        **({"error_type": stop_error} if stop_error else {}),
                    }
                    checkpoint_writer(session, task_row, checkpoint)
                    session.commit()
    deadline = monotonic() + 2
    while True:
        with session_factory() as session:
            pending = any(
                (
                    (loaded := session.get(TrackerTask, ref["task_id"])) is not None
                    and (loaded.metadata_json or {}).get("delivery", {}).get("slot_reserved")
                )
                for ref in refs
            )
        if not pending or monotonic() >= deadline:
            break
        sleep(0.02)  # Bounded observation of the existing callback retirement acknowledgment.

    with lock, session_factory() as session:
        session, target = _session_target(session)
        lock_admission(session)
        row = session.get(ManagedUpgrade, upgrade_id)
        if row is None or row.revision != revision or row.active != 1:
            raise ConflictError(
                "Upgrade revision changed during retirement",
                data=ManagedUpgradeRepository(target).status(upgrade_id),
            )
        held = False
        for ref in refs:
            task_row = session.get(TrackerTask, ref["task_id"])
            stored_cp = (
                checkpoint_reader(task_row, ref["handoff_id"]) if task_row is not None else None
            )
            if task_row is None or stored_cp is None:
                held = True
                continue
            delivery_meta = (task_row.metadata_json or {})["delivery"]
            checkpoint = deepcopy(stored_cp)
            issues = list(checkpoint["capture_issues"])
            if settings_digest_fn(delivery_meta) != checkpoint["settings_digest"]:
                issues.append("frozen_settings_changed")
            if delivery_meta.get("slot_reserved"):
                issues.append("callback_retirement_unconfirmed")
            for invocation in checkpoint.get("invocations", []):
                retired = checkpoint.get("retirement", {}).get(invocation["invocation_id"], {})
                if retired.get("outcome") not in {"stopped", "prevented"} or not retired.get(
                    "retired"
                ):
                    issues.append("native_retirement_unconfirmed")
            if checkpoint.get("phase"):
                ticket = (
                    TrackerRepository(target)
                    .brief(project_id=task_row.project_id, ticket_key=checkpoint["ticket_key"])
                    .ticket
                )
                evidence = (ticket.completion_evidence_json or {}).get("automatic_delivery", {})
                phase = checkpoint["phase"]
                never_spawned = bool(checkpoint.get("invocations")) and all(
                    checkpoint.get("retirement", {}).get(item["invocation_id"], {}).get("outcome")
                    == "prevented"
                    for item in checkpoint["invocations"]
                )
                checkpoint["native_never_spawned"] = never_spawned
                first_launch_prevented = (
                    never_spawned
                    and not evidence.get(phase, {}).get("launch", {}).get("resume_thread_id")
                    and not any(phase in attempt for attempt in evidence.get("attempts", []))
                )
                if evidence.get("attempt") != checkpoint["attempt"] or (
                    not evidence.get("sessions", {}).get(phase, {}).get("thread_id")
                    and not first_launch_prevented
                ):
                    issues.append("native_session_unconfirmed")
            if not issues:
                try:
                    directory = delivery_meta["project_dir"]
                    checkpoint["worktree_snapshot"] = (
                        snapshot_fn(directory) if baseline_fn(directory) else None
                    )
                    checkpoint["authority_digest"] = authority_digest_fn(
                        session, task_row, delivery_meta
                    )
                    checkpoint["evidence_digest"] = evidence_digest_fn(
                        evidence_fn(session, task_row, checkpoint)
                    )
                except (ValidationError, OSError) as error:
                    issues.append(f"source_checkpoint_unavailable: {error}")
            checkpoint["issues"] = sorted(set(issues))
            checkpoint["status"] = (
                "held"
                if issues
                else (
                    "settled"
                    if task_row.status in TERMINAL_TRACKER_STATUSES
                    or delivery_meta.get("status") not in {"queued", "running"}
                    else "quiesced"
                )
            )
            held |= bool(issues)
            checkpoint_writer(session, task_row, checkpoint)
        row.status = "held" if held else "quiesced"
        row.revision += 1
        row.updated_at = datetime.now(UTC).replace(tzinfo=None)
        session.add(row)
        session.commit()
        project_ids = sorted({ref["project_id"] for ref in refs})
        project_id_val = project_ids[0] if len(project_ids) == 1 else None
        if held:
            _log.warning(
                "managed_upgrade.prepared",
                upgrade_id=upgrade_id,
                project_id=project_id_val,
                checkpoint_count=len(refs),
                outcome="held",
            )
        else:
            _log.info(
                "managed_upgrade.prepared",
                upgrade_id=upgrade_id,
                project_id=project_id_val,
                checkpoint_count=len(refs),
                outcome="quiesced",
            )
        result = ManagedUpgradeRepository(target).status(upgrade_id)
        if held:
            checkpoint_issues: list[dict[str, Any]] = []
            for ref in refs:
                loaded_task = session.get(TrackerTask, ref["task_id"])
                loaded_cp = (
                    checkpoint_reader(loaded_task, ref["handoff_id"])
                    if loaded_task is not None
                    else None
                )
                checkpoint_issues.append(
                    {
                        **ref,
                        "issues": loaded_cp["issues"] if loaded_cp is not None else [],
                    }
                )
            raise ConflictError(
                "Upgrade quiescence is unconfirmed; replacement remains unsafe",
                data={
                    **result,
                    "next_operations": ["maintenance.upgradeStatus"],
                    "checkpoint_issues": checkpoint_issues,
                },
            )
        return result


def validate_upgrade_checkpoint(
    session: Session | ExecutionContext,
    task: TrackerTask,
    state: dict[str, Any],
    checkpoint: dict[str, Any],
    *,
    consumed: bool = False,
    interrupted: bool = False,
) -> tuple[str | None, dict[str, Any]]:
    """Validate a retained cursor without re-resolving or replacing its agents."""
    from stackos.repositories.projects import ProjectRepository
    from stackos.repositories.workspaces import WorkspaceRepository

    session, target = _session_target(session)

    td = facade_module()
    settings_digest_fn = resolve_seam(
        upgrade_settings_digest, "_upgrade_settings_digest", "upgrade_settings_digest"
    )
    lifetime_error_fn = resolve_seam(
        retained_lifetime_error, "_retained_lifetime_error", "retained_lifetime_error"
    )
    authority_digest_fn = resolve_seam(
        upgrade_authority_digest, "_upgrade_authority_digest", "upgrade_authority_digest"
    )
    evidence_fn = resolve_seam(upgrade_evidence, "_upgrade_evidence", "upgrade_evidence")
    evidence_digest_fn = resolve_seam(
        upgrade_evidence_digest, "_upgrade_evidence_digest", "upgrade_evidence_digest"
    )
    snapshot_fn = resolve_seam(worktree_snapshot, "_worktree_snapshot", "worktree_snapshot")
    baseline_fn = resolve_seam(baseline, "_baseline", "baseline")
    integrity_fn = resolve_seam(snapshot_integrity, "_snapshot_integrity", "snapshot_integrity")
    ticket_agents_fn = resolve_seam(ticket_agents, "_ticket_agents", "ticket_agents")
    candidate_commit_fn = resolve_seam(candidate_commit, "_candidate_commit", "candidate_commit")
    archive_candidate_fn = resolve_seam(archive_candidate, "archive_candidate")
    phase_agent_fn = resolve_seam(td._phase_agent, "_phase_agent", "phase_agent")
    validate_exec_fn = resolve_seam(
        td._validate_execution_requirements,
        "_validate_execution_requirements",
        "validate_execution_requirements",
    )
    owned_work_fn = resolve_seam(owned_work_receipt, "_owned_work_receipt", "owned_work_receipt")
    require_dir_fn = resolve_seam(
        require_delivery_directory, "_require_delivery_directory", "require_delivery_directory"
    )
    ProjectRepository(target).require_available(task.project_id)
    if checkpoint.get("schema_version") != 1 or checkpoint.get("capture_issues"):
        raise ValidationError("Checkpoint capture is incomplete")
    if state.get("status") not in {"queued", "running"} or (
        state.get("slot_reserved") and not consumed
    ):
        raise ValidationError("Original delivery authority or callback retirement changed")
    settings_key = "continuation_settings_digest" if consumed else "settings_digest"
    if settings_digest_fn(state) != checkpoint.get(settings_key):
        raise ValidationError("Frozen settings changed")
    for invocation in checkpoint.get("invocations", []):
        if error := lifetime_error_fn(state, checkpoint.get("phase"), invocation):
            raise ValidationError(error)
        retired = checkpoint.get("retirement", {}).get(invocation["invocation_id"], {})
        if retired.get("outcome") not in {"stopped", "prevented"} or not retired.get("retired"):
            raise ValidationError("Native retirement remains unconfirmed")
    directory = Path(state["project_dir"]).resolve(strict=True)
    if not directory.is_dir():
        raise ValidationError("Checkpoint directory is unavailable")
    agents = state.get("agents", state)
    if state.get("mcp_route_identities") or any(
        agent.get("source_ref") for agent in agents.values() if isinstance(agent, dict)
    ):
        matching = {
            b.project_id
            for b in WorkspaceRepository(target).list_bindings()
            if b.last_known_root and Path(b.last_known_root).resolve() == directory
        }
        if matching != {task.project_id}:
            raise ValidationError("Checkpoint workspace project binding changed")
    if state.get("mcp_config_ref"):
        try:
            read_mcp_config_ref(state["mcp_config_ref"])
        except ValueError as error:
            raise ValidationError(str(error)) from None
    for role, expected_route in state.get("mcp_route_identities", {}).items():
        from stackos.host_mcp.service import task_mcp_route

        try:
            actual_route = task_mcp_route(
                agents[role]["host_key"],
                directory,
                state.get("mcp_config_ref"),
                profile=agents[role].get("profile"),
            )
            if actual_route != expected_route:
                raise ValueError("Checkpoint frozen native MCP route changed")
        except ValueError as error:
            raise ValidationError(str(error)) from None
    td._workflow_scope(
        TrackerRepository(target),
        task.project_id,
        task,
        state.get("run_plan_id"),
        state.get("step_id"),
    )
    if authority_digest_fn(target, task, state) != checkpoint.get("authority_digest"):
        raise ValidationError("Current authorization, grants, approvals or contract changed")
    evidence = evidence_fn(target, task, checkpoint)
    evidence_key = "continuation_evidence_digest" if consumed else "evidence_digest"
    if evidence_digest_fn(evidence) != checkpoint.get(evidence_key):
        raise ValidationError("Checkpoint candidate, session or attempt evidence changed")
    snapshot = snapshot_fn(str(directory)) if baseline_fn(str(directory)) else None
    original = checkpoint.get("worktree_snapshot")
    source_changed = (snapshot is None) != (original is None) or (
        snapshot is not None and integrity_fn(snapshot) != integrity_fn(original)
    )
    if source_changed and not (
        interrupted
        and checkpoint.get("phase") == "delivery"
        and checkpoint.get("launch_baseline_clean") is True
        and snapshot is not None
        and original is not None
        and snapshot["head_commit_sha"] == original["head_commit_sha"]
        and evidence.get("sessions", {}).get("delivery", {}).get("thread_id")
    ):
        raise ValidationError("Checkpoint source fingerprint changed")
    phase: str | None = checkpoint.get("phase")
    ticket = (
        TrackerRepository(target)
        .brief(project_id=task.project_id, ticket_key=checkpoint["ticket_key"])
        .ticket
        if checkpoint.get("ticket_key")
        else None
    )
    completed_between_calls = (
        phase is None and ticket is not None and ticket.status == TrackerItemStatus.COMPLETE
    )
    # A callback can retire between accepted delivery and review. Resolve its
    # persisted cursor rather than replaying the successful delivery.
    if (
        not completed_between_calls
        and phase is None
        and evidence.get("delivery", {}).get("validated_outcome") == "success"
    ):
        phase = "review"
    if phase:
        agents = ticket_agents_fn(state, evidence)
        native = evidence.get("sessions", {}).get(phase)
        historical_phase = (
            checkpoint.get("phase") == phase
            or evidence.get(phase)
            or any(phase in attempt for attempt in evidence.get("attempts", []))
        )
        if not native and historical_phase and not checkpoint.get("native_never_spawned"):
            raise ValidationError("Original native session is missing")
        if (
            checkpoint.get("attempt") is not None
            and evidence.get("attempt") != checkpoint["attempt"]
        ):
            raise ValidationError("Original native attempt changed")
        if phase == "review" and evidence.get("candidate", {}).get("commit_sha"):
            candidate_commit_fn(
                str(directory),
                evidence["candidate"]["commit_sha"],
                evidence["candidate"].get("base_commit_sha"),
            )
        if phase == "review" and evidence.get("candidate", {}).get("kind") == "archives":
            archive_candidate_fn(str(directory), evidence["candidate"])
        role = state.get("agent_assignments", {}).get(checkpoint["ticket_key"], "delivery_agent")
        if ticket is None or ticket.status != TrackerItemStatus.IN_PROGRESS or ticket.blocked_by:
            raise ValidationError("Checkpoint ticket prerequisites or lifecycle changed")
        mirror = td._workflow_step(RunPlanRepository(target), state, ticket) is not None
        selected_role = role if mirror or phase == "delivery" else "review_agent"
        agent = phase_agent_fn(agents[selected_role], native)
        validate_exec_fn(selected_role, agent, phase=phase, native_session=native)
        if native:
            expected = {
                "agent": agent["name"],
                "host_key": agent.get("host_key") or state["host_key"],
                "project_dir": state["project_dir"],
                **{
                    key: agent[key]
                    for key in ("model", "model_reasoning_effort", "provider", "profile")
                    if agent.get(key) is not None
                },
                **(
                    {key: agent[key] for key in ("source_ref", "source_digest", "native_settings")}
                    if agent.get("source_ref")
                    else {}
                ),
                **(
                    {"mcp_config_ref": state["mcp_config_ref"]}
                    if state.get("mcp_config_ref")
                    else {}
                ),
                **(
                    {"mcp_route_identity": state["mcp_route_identities"][selected_role]}
                    if selected_role in state.get("mcp_route_identities", {})
                    else {}
                ),
            }
            if {
                k: v for k, v in native.items() if k not in {"thread_id", "agent_snapshot"}
            } != expected:
                raise ValidationError("Original native session settings or route changed")
    if snapshot and snapshot["path_digests"]:
        if phase != "delivery" or checkpoint.get("launch_baseline_clean") is not True:
            raise ValidationError("Dirty checkpoint has no attributable delivery baseline")
        receipt = owned_work_fn(
            str(directory), checkpoint["ticket_key"], evidence, baseline_clean=True
        )
        if not receipt:
            raise ValidationError("Dirty checkpoint has no original delivery session")
        receipt["source"] = (
            "runtime_continuation" if checkpoint.get("kind") == "runtime" else "upgrade_checkpoint"
        )
        evidence["owned_work"] = receipt
    require_dir_fn(session, task, directory, state["admission_id"])
    return phase, evidence


def finish_managed_upgrade(
    *,
    session_factory: Callable[[], Session],
    scheduler: BaseScheduler,
    upgrade_id: str,
    target_identity: str,
    expected_revision: int,
    postflight: dict[str, Any],
) -> dict[str, Any]:
    """Consume safe checkpoints atomically, then ask the existing queue to drain.

    The local-admin adapter owns target/doctor observations. This owner also pins
    them to the new daemon generation; startup itself grants no continuation.
    """
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    checkpoint_writer = resolve_seam(checkpoint_task, "_checkpoint_task", "checkpoint_task")
    admission_id_fn = resolve_seam(admission_id, "_admission_id", "admission_id")
    lock_admission = resolve_seam(
        lock_delivery_admission, "_lock_delivery_admission", "lock_delivery_admission"
    )
    validate_cp_fn = resolve_seam(
        validate_upgrade_checkpoint,
        "_validate_upgrade_checkpoint",
        "validate_upgrade_checkpoint",
    )
    settings_digest_fn = resolve_seam(
        upgrade_settings_digest, "_upgrade_settings_digest", "upgrade_settings_digest"
    )
    evidence_digest_fn = resolve_seam(
        upgrade_evidence_digest, "_upgrade_evidence_digest", "upgrade_evidence_digest"
    )

    identity = admission_id_fn(scheduler)
    if (
        postflight.get("target_identity") != target_identity
        or postflight.get("daemon_generation") != identity
        or postflight.get("health_ok") is not True
        or type(postflight.get("doctor_exit_code")) is not int
        or postflight["doctor_exit_code"] != 0
        or not postflight.get("doctor_evidence_ref")
    ):
        raise ConflictError(
            "Target postflight failed; checkpoints remain fenced",
            data={
                "code": "upgrade_postflight_failed",
                "upgrade_id": upgrade_id,
                "next_operations": ["maintenance.upgradeStatus"],
            },
        )
    with lock, session_factory() as session:
        session, target = _session_target(session)
        lock_admission(session)
        upgrades = ManagedUpgradeRepository(target)
        row = session.get(ManagedUpgrade, upgrade_id)
        if row is None:
            raise NotFoundError("Managed upgrade not found", data={"upgrade_id": upgrade_id})
        if row.target_identity != target_identity:
            raise ConflictError("Upgrade target identity changed", data=upgrades.status(upgrade_id))
        current = upgrades.status(upgrade_id, daemon_generation=identity)
        if row.status != "continued" or current["recovery_required"]:
            if row.revision != expected_revision or row.status not in {
                "quiesced",
                "partial",
                "continued",
            }:
                raise ConflictError(
                    "Upgrade is not ready to continue", data=upgrades.status(upgrade_id)
                )
            held = False
            for ref in row.checkpoint_refs_json:
                task = session.get(TrackerTask, ref["task_id"])
                state = (task.metadata_json or {}).get("delivery", {}) if task else {}
                checkpoint = deepcopy(state.get("upgrade_checkpoint", {}))
                if (
                    task is None
                    or task.project_id != ref["project_id"]
                    or task.key != ref["task_key"]
                    or not isinstance(checkpoint, dict)
                    or checkpoint.get("upgrade_id") != upgrade_id
                    or checkpoint.get("handoff_id") != ref["handoff_id"]
                ):
                    # Foreign state is never repaired by this transaction.
                    held = True
                    continue
                consumed = checkpoint.get("status") == "consumed"
                if consumed:
                    observed = upgrades._checkpoint(ref, upgrade_id)
                    if observed["continuation_state"] == "settled":
                        continue
                    if checkpoint.get("continuation_dispatch_started") is True:
                        if observed["continuation_state"] == "unconfirmed":
                            checkpoint["issues"] = observed["issues"]
                            checkpoint_writer(session, task, checkpoint)
                            held = True
                        elif observed["continuation_generation"] != identity:
                            checkpoint["issues"] = [
                                "Continuation dispatch already began in a prior daemon generation; "
                                "reconcile the original delivery owner before explicit rehandoff"
                            ]
                            checkpoint_writer(session, task, checkpoint)
                            held = True
                        continue
                if checkpoint.get("status") == "settled":
                    continue
                if not consumed and state.get("handoff_id") != ref["handoff_id"]:
                    checkpoint.update(status="held", issues=["Original delivery handoff changed"])
                    checkpoint_writer(session, task, checkpoint)
                    held = True
                    continue
                if not consumed and task.status in TERMINAL_TRACKER_STATUSES:
                    checkpoint.update(status="settled", issues=[])
                    checkpoint_writer(session, task, checkpoint)
                    continue
                try:
                    cursor: dict[str, Any] = {}
                    if consumed:
                        cursor = state.get("upgrade_continuation") or {}
                        if (
                            checkpoint.get("continuation_dispatch_started") is not False
                            or state.get("status") != "queued"
                            or state.get("slot_reserved")
                            or state.get("handoff_id") != checkpoint.get("continuation_handoff_id")
                            or cursor.get("upgrade_id") != upgrade_id
                            or cursor.get("handoff_id") != state.get("handoff_id")
                            or cursor.get("ticket_key") != checkpoint.get("ticket_key")
                        ):
                            raise ValidationError(
                                "Exact never-dispatched continuation is unconfirmed or changed"
                            )
                    elif (
                        not checkpoint.get("admission_id") or checkpoint["admission_id"] == identity
                    ):
                        raise ValidationError("Continuation requires the target daemon generation")
                    phase, evidence = validate_cp_fn(
                        session, task, state, checkpoint, consumed=consumed
                    )
                    if consumed and cursor.get("phase") != phase:
                        raise ValidationError("Original continuation phase changed")
                except (ValidationError, NotFoundError, ConflictError, OSError) as error:
                    checkpoint.update(
                        status="consumed" if consumed else "held", issues=[str(error)]
                    )
                    held = True
                else:
                    handoff = uuid4().hex
                    checkpoint.update(
                        status="consumed",
                        issues=[],
                        continuation_handoff_id=handoff,
                        continuation_dispatch_started=False,
                        postflight=deepcopy(postflight),
                    )
                    metadata = deepcopy(task.metadata_json or {})
                    metadata["delivery"].pop("stop_context", None)
                    metadata["delivery"].update(
                        status="queued",
                        slot_reserved=False,
                        admission_id=identity,
                        handoff_id=handoff,
                        job_ref=f"task-delivery:{task.project_id}:{task.id}:{handoff}",
                        upgrade_continuation={
                            "upgrade_id": upgrade_id,
                            "handoff_id": handoff,
                            "ticket_key": checkpoint.get("ticket_key"),
                            "phase": phase,
                        },
                    )
                    metadata["delivery"]["upgrade_checkpoint"] = checkpoint
                    checkpoint["continuation_settings_digest"] = settings_digest_fn(
                        metadata["delivery"]
                    )
                    checkpoint["continuation_evidence_digest"] = evidence_digest_fn(evidence)
                    TrackerRepository(target).update_task(
                        project_id=task.project_id,
                        task_key=task.key,
                        patch_json={"metadata_json": metadata},
                        actor="maintenance.managed-upgrade",
                        commit=False,
                    )
                    if evidence.get("owned_work"):
                        ticket = (
                            TrackerRepository(target)
                            .brief(project_id=task.project_id, ticket_key=checkpoint["ticket_key"])
                            .ticket
                        )
                        completion = deepcopy(ticket.completion_evidence_json or {})
                        completion["automatic_delivery"] = evidence
                        TrackerRepository(target).update_ticket(
                            project_id=task.project_id,
                            ticket_key=ticket.key,
                            patch_json={"completion_evidence_json": completion},
                            actor="maintenance.managed-upgrade",
                            commit=False,
                        )
                    continue
                checkpoint_writer(session, task, checkpoint)
            row.status = "partial" if held else "continued"
            row.postflight_json = deepcopy(postflight)
            row.active = None  # Only held checkpoints stay fenced; unrelated admission can proceed.
            row.revision += 1
            row.updated_at = datetime.now(UTC).replace(tzinfo=None)
            session.add(row)
            session.commit()
            refs_list = (
                row.checkpoint_refs_json if isinstance(row.checkpoint_refs_json, list) else []
            )
            project_ids = sorted(
                {
                    ref["project_id"]
                    for ref in refs_list
                    if isinstance(ref, Mapping) and isinstance(ref.get("project_id"), int)
                }
            )
            project_id_val = project_ids[0] if len(project_ids) == 1 else None
            _log.info(
                "managed_upgrade.finished",
                upgrade_id=upgrade_id,
                project_id=project_id_val,
                checkpoint_count=len(refs_list),
                outcome=row.status,
            )
    drain_requester = resolve_seam(
        request_delivery_drain, "_request_delivery_drain", "request_delivery_drain"
    )
    drain_requester(session_factory, scheduler)
    with session_factory() as session:
        _, target = _session_target(session)
        return ManagedUpgradeRepository(target).status(upgrade_id, daemon_generation=identity)


__all__ = [
    "checkpoint_task",
    "finish_managed_upgrade",
    "prepare_managed_upgrade",
    "retained_lifetime_error",
    "ticket_agents",
    "upgrade_authority_digest",
    "upgrade_checkpoint",
    "upgrade_evidence",
    "upgrade_evidence_digest",
    "upgrade_settings_digest",
    "validate_upgrade_checkpoint",
]
