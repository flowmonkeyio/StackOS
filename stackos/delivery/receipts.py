"""Delivery receipts, attempt archiving, evidence persistence, and native session transitions."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import ExitStack
from copy import deepcopy
from typing import Any, cast

from sqlmodel import Session

from stackos.db.models import TrackerItemStatus, TrackerTask
from stackos.delivery._seam import resolve_seam
from stackos.delivery.abort import detached_delivery_ctx, session_target
from stackos.delivery.managed_upgrade import (
    upgrade_authority_digest,
    upgrade_evidence_digest,
    upgrade_settings_digest,
)
from stackos.delivery.roles import ACTOR
from stackos.delivery.selection import delivery_active, get_task
from stackos.delivery.worktree import baseline, worktree_snapshot
from stackos.execution_context import ExecutionContext, bind_execution_context
from stackos.host_mcp.agent_execution import managed_launch_lock
from stackos.host_mcp.service import ActiveInvocation
from stackos.repositories.base import ValidationError
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.tracker.events import record_execution_change
from stackos.repositories.tracker.schema import TrackerTaskOut
from stackos.repositories.tracker.utils import TERMINAL_TRACKER_STATUSES


def receipt(task_key: str, state: dict[str, Any]) -> dict[str, Any]:
    """Build the caller-facing delivery admission receipt."""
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


def archive_attempt(evidence: dict[str, Any]) -> None:
    """Append the current delivery/review attempt to history and advance ``attempt``."""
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


def runtime_checkpoint(
    session: Session | ExecutionContext,
    task: TrackerTask | TrackerTaskOut,
    state: dict[str, Any],
    evidence: dict[str, Any],
    *,
    phase: str | None,
) -> dict[str, Any] | None:
    """Future handoffs opt in at their existing admission/phase writer only."""
    if state.get("connection_id"):
        # Native process/source identity lives on the connected computer. Keep
        # its existing explicit reconciliation instead of inspecting server Git.
        return None
    settings_digest_fn = resolve_seam(
        upgrade_settings_digest, "_upgrade_settings_digest", "upgrade_settings_digest"
    )
    authority_digest_fn = resolve_seam(
        upgrade_authority_digest, "_upgrade_authority_digest", "upgrade_authority_digest"
    )
    evidence_digest_fn = resolve_seam(
        upgrade_evidence_digest, "_upgrade_evidence_digest", "upgrade_evidence_digest"
    )
    baseline_fn = resolve_seam(baseline, "_baseline", "baseline")
    snapshot_fn = resolve_seam(worktree_snapshot, "_worktree_snapshot", "worktree_snapshot")
    return {
        "schema_version": 1,
        "kind": "runtime",
        "handoff_id": state["handoff_id"],
        "admission_id": state["admission_id"],
        "ticket_key": state.get("ticket_key"),
        "phase": phase,
        "attempt": evidence.get("attempt"),
        "settings_digest": settings_digest_fn(state),
        "authority_digest": authority_digest_fn(session, cast(TrackerTask, task), state),
        "evidence_digest": evidence_digest_fn(evidence),
        "worktree_snapshot": snapshot_fn(state["project_dir"])
        if baseline_fn(state["project_dir"])
        else None,
        "launch_baseline_clean": evidence.get("launch_baseline_clean"),
        "native_never_spawned": phase is None,
    }


def refresh_runtime_evidence(
    repo: TrackerRepository,
    project_id: int,
    task_key: str,
    ticket_key: str,
    evidence: dict[str, Any],
    *,
    accepted: bool = False,
) -> None:
    """Keep the task's runtime continuation digest synchronized with ticket evidence."""
    task_fn = resolve_seam(get_task, "_task", "get_task")
    active_fn = resolve_seam(delivery_active, "_delivery_active", "delivery_active")
    checkpoint_fn = resolve_seam(runtime_checkpoint, "_runtime_checkpoint", "runtime_checkpoint")
    evidence_digest_fn = resolve_seam(
        upgrade_evidence_digest, "_upgrade_evidence_digest", "upgrade_evidence_digest"
    )
    task = task_fn(repo, project_id, task_key)
    metadata = deepcopy(task.metadata_json or {})
    intent = metadata.get("delivery", {}).get("continuation_intent")
    if not accepted and not active_fn(task, metadata.get("delivery", {}).get("handoff_id")):
        return  # Retired callbacks cannot rewrite an explicit stop's task state.
    if intent and intent.get("ticket_key") == ticket_key:
        if accepted and task.status not in TERMINAL_TRACKER_STATUSES:
            # Canonical acceptance advances authority/source state (including
            # completed mirror steps). Capture that cursor, never replay its
            # successful producer after loss between controller calls.
            intent = checkpoint_fn(repo._s, task, metadata["delivery"], evidence, phase=None)
            metadata["delivery"]["continuation_intent"] = intent
        elif accepted:
            intent.update(status="settled", phase=None)
        if intent is not None:
            intent["evidence_digest"] = evidence_digest_fn(evidence)
        repo.update_task(
            project_id=project_id,
            task_key=task_key,
            patch_json={"metadata_json": metadata},
            actor=ACTOR,
            commit=False,
        )


def save_evidence(
    repo: TrackerRepository,
    project_id: int,
    ticket_key: str,
    evidence: dict[str, Any],
    *,
    accepted: bool = False,
    _commit: bool = True,
    **patch: Any,
) -> None:
    """Persist ``automatic_delivery`` ticket evidence and refresh runtime continuation digests."""
    refresh_fn = resolve_seam(
        refresh_runtime_evidence, "_refresh_runtime_evidence", "refresh_runtime_evidence"
    )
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
    refresh_fn(repo, project_id, ticket.task_key, ticket_key, evidence, accepted=accepted)
    if _commit:
        repo._s.commit()
    else:
        repo._s.flush()


def record_native_session(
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
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    task_fn = resolve_seam(get_task, "_task", "get_task")
    active_fn = resolve_seam(delivery_active, "_delivery_active", "delivery_active")
    save_fn = resolve_seam(save_evidence, "_save_evidence", "save_evidence")
    with lock, session_factory() as session, ExitStack() as transition_stack:
        _, target = session_target(session)
        if isinstance(target, ExecutionContext):
            transition_stack.enter_context(
                bind_execution_context(
                    detached_delivery_ctx(target, project_id=call.scope.project_id)
                )
            )
        repo = TrackerRepository(target)
        task = task_fn(repo, call.scope.project_id, task_key)
        ticket = repo.brief(project_id=call.scope.project_id, ticket_key=ticket_key).ticket
        automatic = deepcopy((ticket.completion_evidence_json or {}).get("automatic_delivery", {}))
        receipt_data = automatic.get(phase)
        expected = evidence.get(phase, {})
        if (
            call.finished
            or call.cancelled.is_set()
            or not call.thread_id
            or not active_fn(task, handoff_id)
            or (task.metadata_json or {}).get("delivery", {}).get("ticket_key") != ticket.key
            or ticket.task_key != call.scope.task_key
            or ticket.status != TrackerItemStatus.IN_PROGRESS
            or phase not in {"delivery", "review"}
            or automatic.get("attempt") != call.scope.attempt
            or call.scope.agent != identity["agent"]
            or call.host_key != identity["host_key"]
            or not isinstance(receipt_data, dict)
            or any(key in receipt_data for key in ("exit_code", "result", "finished_at"))
            or receipt_data.get("execution", {}).get("invocation_id") != call.invocation_id
            or receipt_data.get("launch") != expected.get("launch")
            or receipt_data.get("occurrence") != expected.get("occurrence")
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
        save_fn(repo, call.scope.project_id, ticket.key, automatic)
        # Keep the controller's eventual terminal write consistent with the
        # independent committed receipt, including its exception path.
        evidence.setdefault("sessions", {})[phase] = deepcopy(retained)


def retain_account_interruption(automatic: dict[str, Any], call: ActiveInvocation) -> None:
    """Replace only the exact retired predecessor in this same assignment."""
    phase = call.scope.phase
    receipt_data = automatic.get(phase or "")
    native = automatic.get("sessions", {}).get(phase, {})
    if (
        call.restart_of
        and automatic.get("attempt") == call.scope.attempt
        and isinstance(receipt_data, dict)
        and receipt_data.get("execution", {}).get("invocation_id") == call.restart_of
        and receipt_data.get("launch", {}).get("host_key") == call.host_key
        and native.get("thread_id")
        and "finished_at" in receipt_data
        and "exit_code" not in receipt_data
        and "result" not in receipt_data
    ):
        automatic.setdefault("account_interruptions", []).append(
            {"attempt": call.scope.attempt, "phase": phase, "receipt": deepcopy(receipt_data)}
        )
        receipt_data.pop("finished_at", None)
        receipt_data.pop("usage", None)
        receipt_data["launch"] = {
            **receipt_data["launch"],
            "started_at": call.started_at,
            "resume_thread_id": native["thread_id"],
        }
        receipt_data["execution"] = call.projection()


def record_execution_transition(
    session_factory: Callable[[], Session],
    call: ActiveInvocation,
    active: bool,
    *,
    handoff_id: str | None = None,
    process_only: bool = False,
) -> None:
    """Persist native execution start/finish observations into the owning attempt receipt."""
    assert call.scope.ticket_key is not None  # This callback belongs only to task delivery.
    assert call.scope.task_key is not None
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    task_fn = resolve_seam(get_task, "_task", "get_task")
    retain_fn = resolve_seam(
        retain_account_interruption,
        "_retain_account_interruption",
        "retain_account_interruption",
    )
    refresh_fn = resolve_seam(
        refresh_runtime_evidence, "_refresh_runtime_evidence", "refresh_runtime_evidence"
    )
    with lock, session_factory() as session, ExitStack() as transition_stack:
        _, target = session_target(session)
        if isinstance(target, ExecutionContext):
            transition_stack.enter_context(
                bind_execution_context(
                    detached_delivery_ctx(target, project_id=call.scope.project_id)
                )
            )
        if call.scope.phase is not None:
            repo = TrackerRepository(target)
            task = task_fn(repo, call.scope.project_id, call.scope.task_key)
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
                retain_fn(automatic, call)
            receipt_data = automatic.get(call.scope.phase)
            if (
                automatic.get("attempt") == call.scope.attempt
                and isinstance(receipt_data, dict)
                and "exit_code" not in receipt_data
                and "result" not in receipt_data
                and (
                    receipt_data.get("execution", {}).get("invocation_id") == call.invocation_id
                    or (active and "execution" not in receipt_data)
                )
            ):
                # Persist actual identity and bounded observations, never an outcome.
                # Native result and candidate validation continue below unchanged.
                receipt_data["execution"] = call.projection()
                if not active:
                    receipt_data["finished_at"] = call.finished_at
                if call.usage is not None:
                    receipt_data["usage"] = deepcopy(call.usage)
                elif not active:
                    receipt_data.pop("usage", None)
                repo.update_ticket(
                    project_id=call.scope.project_id,
                    ticket_key=call.scope.ticket_key,
                    patch_json={"completion_evidence_json": completion},
                    actor=ACTOR,
                    commit=False,
                )
                refresh_fn(repo, call.scope.project_id, call.scope.task_key, ticket.key, automatic)
            elif process_only:
                raise ValidationError("Native process persistence lost current phase receipt")
        if process_only:
            session.commit()
        else:
            record_execution_change(session, call, active)


__all__ = [
    "archive_attempt",
    "receipt",
    "record_execution_transition",
    "record_native_session",
    "refresh_runtime_evidence",
    "retain_account_interruption",
    "runtime_checkpoint",
    "save_evidence",
]
