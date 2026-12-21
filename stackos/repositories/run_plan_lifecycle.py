"""Shared run-plan lifecycle reconciliation helpers."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy.orm.attributes import flag_modified
from sqlmodel import Session, col, select

from stackos.db.models import (
    APPROVAL_REQUEST_STATUS_TRANSITIONS,
    RUN_PLAN_STATUS_TRANSITIONS,
    RUN_PLAN_STEP_STATUS_TRANSITIONS,
    RUN_STATUS_TRANSITIONS,
    ApprovalRequest,
    ApprovalRequestStatus,
    Run,
    RunPlan,
    RunPlanStatus,
    RunPlanStep,
    RunPlanStepStatus,
    RunStatus,
    TrackerItemStatus,
    TrackerTicket,
)
from stackos.repositories.base import ConflictError, validate_transition
from stackos.repositories.run_plan_dependencies import incomplete_step_dependencies
from stackos.repositories.run_plan_state import (
    PLAN_TO_RUN_TERMINAL_STATUS,
    TERMINAL_PLAN_STATUSES,
    TERMINAL_RUN_STATUSES,
    TERMINAL_STEP_STATUSES,
)
from stackos.repositories.tracker.workflow import is_workflow_step_mirror_ticket

STALE_RUN_ERROR = "daemon-restart-orphan"


def _utcnow() -> datetime:
    return datetime.now(tz=UTC).replace(tzinfo=None)


class RunPlanConsistencyIssueOut(BaseModel):
    code: str
    severity: Literal["warning", "error"]
    message: str
    run_plan_id: int
    run_id: int | None = None
    step_id: str | None = None
    ticket_key: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)


class RunPlanConsistencyOut(BaseModel):
    run_plan_id: int
    project_id: int
    status: RunPlanStatus
    issue_count: int
    repairable: bool
    issues: list[RunPlanConsistencyIssueOut] = Field(default_factory=list)
    next_operations: list[str] = Field(default_factory=list)


class RunPlanLifecycleReconciler:
    """Owns cross-model run/run-plan/tracker lifecycle invariants."""

    def __init__(self, session: Session) -> None:
        self._s = session

    def validate_direct_run_finish(self, run: Run, requested_status: RunStatus) -> None:
        plan = self._plan_for_run(run)
        if plan is None:
            return
        if plan.status not in TERMINAL_PLAN_STATUSES:
            raise ConflictError(
                "run-plan audit runs cannot be finished while the run plan is live; "
                "use runPlan.recordStep or runPlan.abort",
                data={
                    "run_id": run.id,
                    "run_status": run.status.value,
                    "run_plan_id": plan.id,
                    "run_plan_status": plan.status.value,
                    "next_operations": ["runPlan.get", "runPlan.recordStep", "runPlan.abort"],
                },
            )
        expected_status = PLAN_TO_RUN_TERMINAL_STATUS[plan.status]
        if requested_status != expected_status:
            raise ConflictError(
                "run-plan audit run terminal status must match the linked run plan",
                data={
                    "run_id": run.id,
                    "run_plan_id": plan.id,
                    "run_plan_status": plan.status.value,
                    "requested_run_status": requested_status.value,
                    "expected_run_status": expected_status.value,
                },
            )

    def complete_plan(
        self,
        plan: RunPlan,
        *,
        run_status: RunStatus,
        error: str | None = None,
        now: datetime | None = None,
    ) -> bool:
        status_by_run_status = {
            RunStatus.SUCCESS: RunPlanStatus.COMPLETED,
            RunStatus.FAILED: RunPlanStatus.FAILED,
        }
        plan_status = status_by_run_status.get(run_status)
        if plan_status is None:
            raise ValueError("complete_plan supports only success or failed run statuses")
        if plan.status == plan_status:
            return False
        if plan.status in TERMINAL_PLAN_STATUSES:
            return False
        validate_transition(
            plan.status,
            plan_status,
            RUN_PLAN_STATUS_TRANSITIONS,
            label="run_plan.status",
        )
        now = now or _utcnow()
        plan.status = plan_status
        plan.completed_at = now
        plan.updated_at = now
        self._s.add(plan)
        self.finish_linked_run(plan, status=run_status, error=error)
        from stackos.repositories.tracker import TrackerRepository

        TrackerRepository(self._s).mirror_run_plan_status(plan=plan)
        self._s.flush()
        return True

    def abort_plan(
        self,
        plan: RunPlan,
        *,
        reason: str | None = None,
        actor: str | None = None,
        linked_run_error: str | None = None,
        allow_failed: bool = False,
    ) -> bool:
        if plan.id is None:
            return False
        if plan.status == RunPlanStatus.ABORTED:
            return False
        if plan.status == RunPlanStatus.COMPLETED:
            return False
        if plan.status == RunPlanStatus.FAILED and not allow_failed:
            return False

        validate_transition(
            plan.status,
            RunPlanStatus.ABORTED,
            RUN_PLAN_STATUS_TRANSITIONS,
            label="run_plan.status",
        )
        failure = {}
        if plan.status == RunPlanStatus.FAILED:
            # Only the explicit plan operation may retire a failed audit run.
            # Preserve its original error, end time and finished steps.
            run = self._s.get(Run, plan.run_id) if plan.run_id is not None else None
            if run is None or run.project_id != plan.project_id or run.status != RunStatus.FAILED:
                raise ConflictError(
                    "failed plan does not match its linked audit run",
                    data={"run_plan_id": plan.id, "run_id": plan.run_id},
                )
            failure["aborted_from_status"] = plan.status.value
            if plan.completed_at is not None:
                failure["failed_at"] = plan.completed_at.isoformat()
            linked_run_error = run.error
            run.status = RunStatus.ABORTED
            self._s.add(run)
        now = _utcnow()
        for step in self._step_rows(plan.id):
            if step.status in {
                RunPlanStepStatus.PENDING,
                RunPlanStepStatus.BLOCKED,
                RunPlanStepStatus.RUNNING,
            }:
                validate_transition(
                    step.status,
                    RunPlanStepStatus.SKIPPED,
                    RUN_PLAN_STEP_STATUS_TRANSITIONS,
                    label="run_plan_step.status",
                )
                was_running = step.status == RunPlanStepStatus.RUNNING
                step.status = RunPlanStepStatus.SKIPPED
                step.result_json = {
                    "summary": (
                        "Run plan aborted while this step was running."
                        if was_running
                        else "Run plan aborted before this step executed."
                    ),
                    **({"reason": reason} if reason else {}),
                }
                step.error = None
                step.completed_at = now
                step.updated_at = now
                self._s.add(step)

        for approval in self._approval_rows(plan.id):
            if approval.status != ApprovalRequestStatus.PENDING:
                continue
            validate_transition(
                approval.status,
                ApprovalRequestStatus.CANCELLED,
                APPROVAL_REQUEST_STATUS_TRANSITIONS,
                label="approval_request.status",
            )
            approval.status = ApprovalRequestStatus.CANCELLED
            approval.decided_at = now
            approval.decided_by = actor
            approval.decision_json = {
                "summary": "Run plan aborted before this approval was decided.",
                **({"reason": reason} if reason else {}),
            }
            approval.updated_at = now
            self._s.add(approval)

        plan.status = RunPlanStatus.ABORTED
        plan.completed_at = now
        plan.updated_at = now
        plan.metadata_json = {
            **self._json_dict(plan.metadata_json),
            **failure,
            "aborted_at": now.isoformat(),
            **({"aborted_by": actor} if actor else {}),
            **({"abort_reason": reason} if reason else {}),
            **({"linked_run_error": linked_run_error} if linked_run_error else {}),
        }
        flag_modified(plan, "metadata_json")
        self._s.add(plan)
        self.finish_linked_run(plan, status=RunStatus.ABORTED, error=linked_run_error)
        from stackos.repositories.tracker import TrackerRepository

        TrackerRepository(self._s).mirror_run_plan_aborted(
            plan=plan,
            reason=reason,
            actor=actor,
        )
        self._s.flush()
        return True

    def reconcile_aborted_run_plan(
        self,
        run: Run,
        *,
        reason: str = STALE_RUN_ERROR,
        actor: str | None = "system",
    ) -> bool:
        plan = self._plan_for_run(run)
        if plan is None:
            return False
        return self.abort_plan(
            plan,
            reason=reason,
            actor=actor,
            linked_run_error=run.error or reason,
        )

    def reconcile_orphaned_run_plans(
        self,
        *,
        project_id: int | None = None,
        reason: str = STALE_RUN_ERROR,
        actor: str | None = "system",
    ) -> int:
        stmt = select(Run).where(
            Run.status == RunStatus.ABORTED,
            Run.error == reason,
        )
        if project_id is not None:
            stmt = stmt.where(Run.project_id == project_id)
        count = 0
        for run in self._s.exec(stmt).all():
            if self.reconcile_aborted_run_plan(run, reason=reason, actor=actor):
                count += 1
            if run.id is not None:
                count += self.cascade_aborted_children(
                    run.id,
                    reason="parent-aborted",
                    actor=actor,
                )
        return count

    def recover_plan(
        self,
        plan: RunPlan,
        *,
        step: RunPlanStep,
        step_status: RunPlanStepStatus,
        result_json: dict[str, Any] | None = None,
        error: str | None = None,
        reason: str | None = None,
        actor: str | None = "system",
    ) -> bool:
        """Restore a system-recoverable plan or step to started state.

        This is intentionally narrower than a generic "unfail" primitive. It
        exists for daemon/controller lifecycle failures and safe live-step
        cleanup where the workflow is still the canonical work record and the
        agent should continue in-place instead of creating a duplicate
        replacement run plan.
        """
        if plan.id is None:
            return False
        # Recovery reactivates the retained run instead of calling Run.start.
        # It therefore owns the same atomic project admission reservation.
        from stackos.repositories.projects import ProjectRepository

        ProjectRepository(self._s).require_available(plan.project_id, reserve=True)
        if plan.status == RunPlanStatus.COMPLETED:
            raise ConflictError(
                "completed run plans cannot be recovered",
                data={"run_plan_id": plan.id, "status": plan.status.value},
            )
        terminal_plan_recovery = plan.status in {RunPlanStatus.ABORTED, RunPlanStatus.FAILED}
        live_step_recovery = plan.status == RunPlanStatus.STARTED
        if not terminal_plan_recovery and not live_step_recovery:
            raise ConflictError(
                "only failed, aborted, or safely recoverable started run plans can be recovered",
                data={"run_plan_id": plan.id, "status": plan.status.value},
            )
        if step.run_plan_id != plan.id:
            raise ConflictError(
                "recovery step does not belong to the run plan",
                data={"run_plan_id": plan.id, "step_id": step.step_id},
            )
        if step_status not in {RunPlanStepStatus.BLOCKED, RunPlanStepStatus.PENDING}:
            raise ConflictError(
                "recovery step status must be blocked or pending",
                data={
                    "run_plan_id": plan.id,
                    "step_id": step.step_id,
                    "requested_status": step_status.value,
                },
            )
        run = self._s.get(Run, plan.run_id) if plan.run_id is not None else None
        recoverable = (
            self._is_recoverable_terminal_state(plan, run, step, reason=reason)
            if terminal_plan_recovery
            else self._is_recoverable_live_step_state(
                plan,
                step,
                requested_status=step_status,
                reason=reason,
            )
        )
        if not recoverable:
            raise ConflictError(
                "run plan state is not marked as system-recoverable",
                data={
                    "run_plan_id": plan.id,
                    "status": plan.status.value,
                    "run_id": plan.run_id,
                    "run_status": run.status.value if run is not None else None,
                    "run_error": run.error if run is not None else None,
                    "step_id": step.step_id,
                    "step_status": step.status.value,
                    "next_operations": ["runPlan.checkConsistency"],
                },
            )

        now = _utcnow()
        previous_plan_status = plan.status.value
        previous_run_status = run.status.value if run is not None else None
        skipped_restore_reason = self._skipped_restore_reason(plan.metadata_json, reason)
        plan.status = RunPlanStatus.STARTED
        plan.completed_at = None
        plan.updated_at = now
        plan.metadata_json = self._recovered_plan_metadata(
            plan.metadata_json,
            actor=actor,
            reason=reason,
            recovered_at=now,
            previous_plan_status=previous_plan_status,
            previous_run_status=previous_run_status,
            step_id=step.step_id,
            step_status=step_status,
        )
        flag_modified(plan, "metadata_json")
        self._s.add(plan)

        if run is not None:
            run.status = RunStatus.RUNNING
            run.error = None
            run.ended_at = None
            run.heartbeat_at = now
            run.last_step = step.step_id
            run.last_step_at = now
            run.metadata_json = {
                **self._json_dict(run.metadata_json),
                "run_plan_id": plan.id,
                "stackos_type": "run-plan",
                "recovered_at": now.isoformat(),
                **({"recovered_by": actor} if actor else {}),
                **({"recovery_reason": reason} if reason else {}),
            }
            flag_modified(run, "metadata_json")
            self._s.add(run)

        for item in self._step_rows(plan.id):
            if item.id == step.id:
                item.status = step_status
                item.result_json = result_json
                item.error = error
                item.completed_at = None
                if step_status == RunPlanStepStatus.PENDING:
                    item.claimed_by = None
                    item.claimed_at = None
                    item.started_at = None
                else:
                    item.claimed_by = actor or item.claimed_by
                    item.claimed_at = item.claimed_at or now
                    item.started_at = item.started_at or now
                item.updated_at = now
                self._s.add(item)
                continue
            if (
                item.position > step.position
                and item.status == RunPlanStepStatus.SKIPPED
                and self._step_was_skipped_by_reason(item, skipped_restore_reason)
            ):
                item.status = RunPlanStepStatus.PENDING
                item.result_json = None
                item.error = None
                item.claimed_by = None
                item.claimed_at = None
                item.started_at = None
                item.completed_at = None
                item.updated_at = now
                self._s.add(item)

        for approval in self._approval_rows(plan.id):
            if str(approval.status) != ApprovalRequestStatus.CANCELLED.value:
                continue
            if not self._approval_cancelled_by_reason(approval, skipped_restore_reason):
                continue
            approval.status = ApprovalRequestStatus.PENDING
            approval.decided_at = None
            approval.decided_by = None
            approval.decision_json = None
            approval.updated_at = now
            self._s.add(approval)

        from stackos.repositories.tracker import TrackerRepository

        TrackerRepository(self._s).mirror_run_plan_recovered(
            plan=plan,
            steps=self._step_rows(plan.id),
            actor=actor,
            reason=reason,
        )
        self._s.flush()
        return True

    def cascade_aborted_children(
        self,
        root_run_id: int,
        *,
        reason: str = "parent-aborted",
        actor: str | None = "system",
    ) -> int:
        count = 0
        frontier = [root_run_id]
        while frontier:
            current = frontier.pop()
            children = self._s.exec(
                select(Run).where(
                    col(Run.parent_run_id) == current,
                    col(Run.status) == RunStatus.RUNNING,
                )
            ).all()
            for child in children:
                child.status = RunStatus.ABORTED
                child.error = child.error or reason
                child.ended_at = _utcnow()
                self._s.add(child)
                if self.reconcile_aborted_run_plan(child, reason=child.error, actor=actor):
                    count += 1
                if child.id is not None:
                    frontier.append(child.id)
        return count

    def should_preserve_live_run_plan(self, run: Run) -> bool:
        plan = self._plan_for_run(run)
        return plan is not None and plan.id is not None and plan.status == RunPlanStatus.STARTED

    def _is_recoverable_terminal_state(
        self,
        plan: RunPlan,
        run: Run | None,
        step: RunPlanStep,
        *,
        reason: str | None,
    ) -> bool:
        if plan.status == RunPlanStatus.ABORTED:
            metadata = self._json_dict(plan.metadata_json)
            values = {
                str(metadata.get("abort_reason") or ""),
                str(metadata.get("linked_run_error") or ""),
                str(run.error or "") if run is not None else "",
                str(reason or ""),
            }
            return STALE_RUN_ERROR in values
        if plan.status == RunPlanStatus.FAILED and step.status == RunPlanStepStatus.FAILED:
            text = " ".join(
                (
                    str(reason or ""),
                    str(step.error or ""),
                    str(step.result_json or ""),
                )
            ).lower()
            return any(
                marker in text
                for marker in (
                    "blocked",
                    "blocking",
                    "recoverable",
                    "daemon rejects blocked",
                    "tracker graph",
                )
            )
        return False

    def _is_recoverable_live_step_state(
        self,
        plan: RunPlan,
        step: RunPlanStep,
        *,
        requested_status: RunPlanStepStatus,
        reason: str | None,
    ) -> bool:
        if plan.id is None or plan.status != RunPlanStatus.STARTED:
            return False
        if (
            step.status == RunPlanStepStatus.BLOCKED
            and requested_status == RunPlanStepStatus.PENDING
            and self._blocked_step_has_no_child_progress(plan, step)
        ):
            return True
        if (
            step.status == RunPlanStepStatus.BLOCKED
            and requested_status == RunPlanStepStatus.PENDING
            and incomplete_step_dependencies(self._step_rows(plan.id), step)
        ):
            return True
        if step.status in {RunPlanStepStatus.BLOCKED, RunPlanStepStatus.PENDING}:
            restore_reason = self._skipped_restore_reason(plan.metadata_json, reason)
            return any(
                item.position > step.position
                and item.status == RunPlanStepStatus.SKIPPED
                and self._step_was_skipped_by_reason(item, restore_reason)
                for item in self._step_rows(plan.id)
            )
        return False

    def _blocked_step_has_no_child_progress(self, plan: RunPlan, step: RunPlanStep) -> bool:
        if plan.id is None or step.id is None:
            return False
        child = self._s.exec(
            select(TrackerTicket).where(
                TrackerTicket.run_plan_id == plan.id,
                TrackerTicket.run_plan_step_id == step.id,
                col(TrackerTicket.parent_ticket_id).is_not(None),
                TrackerTicket.status != TrackerItemStatus.NOT_STARTED,
            )
        ).first()
        return child is None

    @staticmethod
    def _recovered_plan_metadata(
        metadata_json: dict[str, Any] | None,
        *,
        actor: str | None,
        reason: str | None,
        recovered_at: datetime,
        previous_plan_status: str,
        previous_run_status: str | None,
        step_id: str,
        step_status: RunPlanStepStatus,
    ) -> dict[str, Any]:
        metadata = RunPlanLifecycleReconciler._json_dict(metadata_json)
        previous_abort = {
            key: metadata.pop(key)
            for key in ("aborted_at", "aborted_by", "abort_reason", "linked_run_error")
            if key in metadata
        }
        events = list(metadata.get("recovery_events") or [])
        events.append(
            {
                "recovered_at": recovered_at.isoformat(),
                "step_id": step_id,
                "step_status": step_status.value,
                "previous_plan_status": previous_plan_status,
                "previous_run_status": previous_run_status,
                **({"actor": actor} if actor else {}),
                **({"reason": reason} if reason else {}),
                **({"previous_abort": previous_abort} if previous_abort else {}),
            }
        )
        metadata["recovery_events"] = events
        metadata["last_recovered_at"] = recovered_at.isoformat()
        metadata["last_recovery_step_id"] = step_id
        return metadata

    @staticmethod
    def _skipped_restore_reason(metadata_json: dict[str, Any] | None, reason: str | None) -> str:
        metadata = RunPlanLifecycleReconciler._json_dict(metadata_json)
        for key in ("abort_reason", "linked_run_error"):
            value = metadata.get(key)
            if value:
                return str(value)
        events = metadata.get("recovery_events")
        if isinstance(events, list):
            for event in reversed(events):
                if not isinstance(event, dict):
                    continue
                previous_abort = event.get("previous_abort")
                if not isinstance(previous_abort, dict):
                    continue
                for key in ("abort_reason", "linked_run_error"):
                    value = previous_abort.get(key)
                    if value:
                        return str(value)
        return reason or STALE_RUN_ERROR

    @staticmethod
    def _step_was_skipped_by_reason(step: RunPlanStep, reason: str) -> bool:
        data = RunPlanLifecycleReconciler._json_dict(step.result_json)
        return str(data.get("reason") or "") == reason

    @staticmethod
    def _approval_cancelled_by_reason(approval: ApprovalRequest, reason: str) -> bool:
        data = RunPlanLifecycleReconciler._json_dict(approval.decision_json)
        return str(data.get("reason") or "") == reason

    @staticmethod
    def _json_dict(value: Any) -> dict[str, Any]:
        if isinstance(value, dict):
            return value
        if isinstance(value, str):
            try:
                loaded = json.loads(value)
            except json.JSONDecodeError:
                return {}
            return loaded if isinstance(loaded, dict) else {}
        return {}

    def check_plan(self, plan: RunPlan) -> RunPlanConsistencyOut:
        issues = self.consistency_issues(plan)
        return RunPlanConsistencyOut(
            run_plan_id=int(plan.id or 0),
            project_id=plan.project_id,
            status=plan.status,
            issue_count=len(issues),
            repairable=any(issue.data.get("repairable") is True for issue in issues),
            issues=issues,
            next_operations=["runPlan.checkConsistency"] if issues else [],
        )

    def consistency_issues(self, plan: RunPlan) -> list[RunPlanConsistencyIssueOut]:
        if plan.id is None:
            return []
        issues: list[RunPlanConsistencyIssueOut] = []
        run = self._s.get(Run, plan.run_id) if plan.run_id is not None else None
        if run is not None and run.status in TERMINAL_RUN_STATUSES:
            if plan.status not in TERMINAL_PLAN_STATUSES:
                issues.append(
                    RunPlanConsistencyIssueOut(
                        code="terminal-run-live-plan",
                        severity="error",
                        message="Linked audit run is terminal while run plan is still live.",
                        run_plan_id=plan.id,
                        run_id=run.id,
                        data={
                            "run_status": run.status.value,
                            "run_error": run.error,
                            "run_plan_status": plan.status.value,
                            "repairable": run.status == RunStatus.ABORTED,
                            "next_operations": ["runPlan.checkConsistency"],
                        },
                    )
                )
            elif plan.status == RunPlanStatus.COMPLETED and run.status != RunStatus.SUCCESS:
                issues.append(
                    RunPlanConsistencyIssueOut(
                        code="terminal-run-terminal-plan-mismatch",
                        severity="error",
                        message="Run plan completed but linked audit run is not successful.",
                        run_plan_id=plan.id,
                        run_id=run.id,
                        data={
                            "run_status": run.status.value,
                            "run_error": run.error,
                            "run_plan_status": plan.status.value,
                        },
                    )
                )

        steps = self._step_rows(plan.id)
        if (
            plan.status == RunPlanStatus.STARTED
            and steps
            and all(step.status == RunPlanStepStatus.PENDING for step in steps)
            and self._has_tracker_progress(plan)
        ):
            issues.append(
                RunPlanConsistencyIssueOut(
                    code="tracker-progress-while-steps-pending",
                    severity="error",
                    message="Tracker shows workflow progress while all run-plan steps are pending.",
                    run_plan_id=plan.id,
                    run_id=plan.run_id,
                )
            )
        issues.extend(self._step_dependency_issues(plan, steps))
        issues.extend(self._tracker_step_issues(plan, steps))
        return issues

    def finish_linked_run(
        self,
        plan: RunPlan,
        *,
        status: RunStatus,
        error: str | None = None,
    ) -> None:
        if plan.run_id is None:
            return
        run = self._s.get(Run, plan.run_id)
        if run is None:
            return
        if run.status == RunStatus.RUNNING:
            validate_transition(
                run.status,
                status,
                RUN_STATUS_TRANSITIONS,
                label="run.status",
            )
            run.status = status
            run.ended_at = _utcnow()
        if error is not None and not run.error:
            run.error = error
        metadata = self._json_dict(run.metadata_json)
        metadata.update({"run_plan_id": plan.id, "stackos_type": "run-plan"})
        run.metadata_json = metadata
        flag_modified(run, "metadata_json")
        self._s.add(run)

    def _plan_for_run(self, run: Run) -> RunPlan | None:
        if run.id is not None:
            plan = self._s.exec(select(RunPlan).where(RunPlan.run_id == run.id)).first()
            if plan is not None:
                return plan
        metadata = self._json_dict(run.metadata_json)
        run_plan_id = metadata.get("run_plan_id")
        if isinstance(run_plan_id, int):
            plan = self._s.get(RunPlan, run_plan_id)
            if plan is None:
                return None
            if plan.run_id is None or plan.run_id == run.id:
                return plan
        return None

    def plan_for_run(self, run: Run) -> RunPlan | None:
        return self._plan_for_run(run)

    def _step_rows(self, run_plan_id: int) -> list[RunPlanStep]:
        return list(
            self._s.exec(
                select(RunPlanStep)
                .where(col(RunPlanStep.run_plan_id) == run_plan_id)
                .order_by(col(RunPlanStep.position).asc())
            ).all()
        )

    def _pending_approvals(self, run_plan_id: int) -> list[ApprovalRequest]:
        return list(
            self._s.exec(
                select(ApprovalRequest).where(
                    ApprovalRequest.run_plan_id == run_plan_id,
                    ApprovalRequest.status == ApprovalRequestStatus.PENDING,
                )
            ).all()
        )

    def _approval_rows(self, run_plan_id: int) -> list[ApprovalRequest]:
        return list(
            self._s.exec(
                select(ApprovalRequest).where(ApprovalRequest.run_plan_id == run_plan_id)
            ).all()
        )

    def _has_tracker_progress(self, plan: RunPlan) -> bool:
        if plan.id is None:
            return False
        return (
            self._s.exec(
                select(TrackerTicket).where(
                    TrackerTicket.run_plan_id == plan.id,
                    TrackerTicket.status.in_(  # type: ignore[attr-defined]
                        [TrackerItemStatus.IN_PROGRESS, TrackerItemStatus.COMPLETE]
                    ),
                )
            ).first()
            is not None
        )

    def _tracker_step_issues(
        self,
        plan: RunPlan,
        steps: list[RunPlanStep],
    ) -> list[RunPlanConsistencyIssueOut]:
        if plan.id is None:
            return []
        by_id = {step.id: step for step in steps if step.id is not None}
        issues: list[RunPlanConsistencyIssueOut] = []
        tickets = self._s.exec(
            select(TrackerTicket).where(TrackerTicket.run_plan_id == plan.id)
        ).all()
        for ticket in tickets:
            if ticket.run_plan_step_id is None:
                continue
            step = by_id.get(ticket.run_plan_step_id)
            if step is None:
                continue
            if not is_workflow_step_mirror_ticket(ticket, step):
                continue
            if (
                ticket.status == TrackerItemStatus.COMPLETE
                and step.status not in TERMINAL_STEP_STATUSES
            ):
                issues.append(
                    RunPlanConsistencyIssueOut(
                        code="tracker-complete-step-not-terminal",
                        severity="error",
                        message=(
                            "Tracker ticket is complete while its canonical run-plan step "
                            "is not terminal."
                        ),
                        run_plan_id=plan.id,
                        run_id=plan.run_id,
                        step_id=step.step_id,
                        ticket_key=ticket.key,
                        data={
                            "ticket_status": ticket.status.value,
                            "step_status": step.status.value,
                        },
                    )
                )
            if (
                ticket.status == TrackerItemStatus.IN_PROGRESS
                and plan.status in TERMINAL_PLAN_STATUSES
            ):
                issues.append(
                    RunPlanConsistencyIssueOut(
                        code="tracker-active-terminal-plan",
                        severity="error",
                        message="Tracker ticket is active while its run plan is terminal.",
                        run_plan_id=plan.id,
                        run_id=plan.run_id,
                        step_id=step.step_id,
                        ticket_key=ticket.key,
                        data={
                            "ticket_status": ticket.status.value,
                            "run_plan_status": plan.status.value,
                        },
                    )
                )
        return issues

    def _step_dependency_issues(
        self,
        plan: RunPlan,
        steps: list[RunPlanStep],
    ) -> list[RunPlanConsistencyIssueOut]:
        if plan.id is None:
            return []
        issues: list[RunPlanConsistencyIssueOut] = []
        for step in steps:
            if step.status == RunPlanStepStatus.PENDING:
                continue
            # Abort skips outstanding work even when an earlier dependency failed.
            if (
                plan.status == RunPlanStatus.ABORTED
                and step.status == RunPlanStepStatus.SKIPPED
                and step.completed_at == plan.completed_at
            ):
                continue
            missing = incomplete_step_dependencies(steps, step)
            if not missing:
                continue
            issues.append(
                RunPlanConsistencyIssueOut(
                    code="step-progress-incomplete-dependencies",
                    severity="error",
                    message=(
                        "Run-plan step has progress while a transitive dependency is not complete."
                    ),
                    run_plan_id=plan.id,
                    run_id=plan.run_id,
                    step_id=step.step_id,
                    data={
                        "step_status": step.status.value,
                        "missing_dependencies": missing,
                        "repairable": step.status == RunPlanStepStatus.BLOCKED,
                        "next_operations": ["runPlan.recover", "runPlan.checkConsistency"],
                    },
                )
            )
        return issues


__all__ = [
    "STALE_RUN_ERROR",
    "RunPlanConsistencyIssueOut",
    "RunPlanConsistencyOut",
    "RunPlanLifecycleReconciler",
]
