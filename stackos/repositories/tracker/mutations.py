# mypy: disable-error-code=attr-defined
"""Tracker task/ticket mutation helpers."""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from typing import Any

from pydantic import TypeAdapter
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import update
from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel import col, select

from stackos.artifacts import redact_secrets
from stackos.db.models import (
    TRACKER_ITEM_STATUS_TRANSITIONS,
    IdempotencyKey,
    Run,
    RunPlan,
    RunPlanStatus,
    RunPlanStep,
    TaskTracker,
    TrackerItemStatus,
    TrackerRevision,
    TrackerSourceKind,
    TrackerTask,
    TrackerTicket,
    TrackerTicketKind,
)
from stackos.repositories.base import (
    ConflictError,
    Envelope,
    NotFoundError,
    ValidationError,
    json_equal,
    validate_transition,
)
from stackos.repositories.run_plan_state import TERMINAL_PLAN_STATUSES, TERMINAL_RUN_STATUSES
from stackos.repositories.tracker.acceptance import (
    accepted,
    requires_review,
    review_step_child,
    reviewed_child,
)
from stackos.repositories.tracker.board import BoardColumn, task_columns
from stackos.repositories.tracker.events import TrackerTaskChange, _tracker_task_path
from stackos.repositories.tracker.ordering import next_task_position, task_column_rows
from stackos.repositories.tracker.schema import (
    TrackerCorrectionIntent,
    TrackerDeliveryScopeExclusion,
    TrackerDependencyPreviewOut,
    TrackerListItemResultOut,
    TrackerMutationOut,
    TrackerReopenOut,
    TrackerTaskBoardOut,
    TrackerTaskContentOut,
    TrackerTaskInputOut,
)
from stackos.repositories.tracker.ticket_list_specs import ticket_reference_ref
from stackos.repositories.tracker.utils import (
    TERMINAL_TRACKER_STATUSES,
    _clean_text,
    _jsonable,
    _required_id,
    _slug,
    _status_value,
    _utcnow,
)
from stackos.repositories.tracker.workflow import (
    is_workflow_step_mirror_ticket,
    workflow_step_ticket_key,
)

_TASK_PATCH_FIELDS = frozenset(
    {
        "status",
        "title",
        "goal",
        "description",
        "owner",
        "task_type",
        "priority_key",
        "lane_key",
        "source_json",
        "definition_of_done_json",
        "constraints_json",
        "expected_outcomes_json",
        "completion_evidence_json",
        "context_json",
        "metadata_json",
    }
)
_TICKET_PATCH_FIELDS = frozenset(
    {
        "status",
        "title",
        "goal",
        "assignee",
        "priority_key",
        "lane_key",
        "blocker_reason",
        "outcome",
        "effort",
        "kind",
        "parent_ticket_key",
        "source_json",
        "definition_of_done_json",
        "constraints_json",
        "expected_changes_json",
        "allowed_paths_json",
        "completion_evidence_json",
        "context_json",
        "metadata_json",
        "dependency_keys",
        "add_dependency_keys",
        "remove_dependency_keys",
        "references_json",
    }
)
_WORKFLOW_MIRROR_OWNED_TICKET_FIELDS = frozenset(
    {
        "title",
        "goal",
        "assignee",
        "lane_key",
        "blocker_reason",
        "kind",
        "parent_ticket_key",
        "source_json",
    }
)
_TICKET_TEXT_PATCH_FIELDS = (
    "title",
    "goal",
    "assignee",
    "priority_key",
    "lane_key",
    "blocker_reason",
    "outcome",
    "effort",
)
_TICKET_JSON_PATCH_FIELDS = (
    "source_json",
    "definition_of_done_json",
    "constraints_json",
    "expected_changes_json",
    "allowed_paths_json",
    "completion_evidence_json",
    "context_json",
    "metadata_json",
)


class TrackerMutationMixin:
    """Tracker task/ticket mutation helpers."""

    @classmethod
    def _check_delivery_edit(cls, task: TrackerTask, *, taking_work: bool = False) -> None:
        # The runner writes its own receipts. A caller-supplied actor or assignee
        # never makes a direct edit a runner write. Keep assigned planning and
        # correction edits available during automated work.
        delivery = (task.metadata_json or {}).get("delivery")
        if not isinstance(delivery, dict) or not delivery.get("handoff_id"):
            return
        status = cls.terminal_delivery(task, delivery, retiring=True).get("status")
        if status in {"pausing", "paused"} or (taking_work and status in {"queued", "running"}):
            raise ConflictError(
                "Take over delivery before editing this work.",
                data={
                    "task_key": task.key,
                    "status": status,
                    "next_operations": ["tracker.get", "tracker.takeOverDelivery"],
                },
            )

    @staticmethod
    def _check_delivery_metadata(metadata, previous=None) -> None:
        before = (previous or {}).get("delivery")
        after = metadata.get("delivery") if isinstance(metadata, dict) else None
        if before != after and any(
            isinstance(item, dict)
            and (
                any(
                    key in item
                    for key in (
                        "handoff_id",
                        "slot_reserved",
                        "admission_id",
                        "continuation_intent",
                    )
                )
                or item.get("status") in ("paused", "pausing", "manual")
            )
            for item in (before, after)
        ):
            raise ConflictError(
                "Use delivery controls for a handoff. Preserve metadata_json.delivery."
            )

    def create_task(
        self,
        *,
        project_id: int,
        key: str,
        title: str,
        goal: str = "",
        description: str = "",
        status: TrackerItemStatus = TrackerItemStatus.NOT_STARTED,
        priority_key: str = "p2",
        lane_key: str = "implementation",
        owner: str | None = None,
        task_type: str = "task",
        source_kind: TrackerSourceKind = TrackerSourceKind.MANUAL,
        source_json: dict[str, Any] | None = None,
        definition_of_done_json: list[str] | None = None,
        constraints_json: list[str] | None = None,
        expected_outcomes_json: list[str] | None = None,
        completion_evidence_json: dict[str, Any] | None = None,
        context_json: dict[str, Any] | None = None,
        metadata_json: dict[str, Any] | None = None,
        created_by: str | None = None,
        create_default_ticket: bool = False,
        commit: bool = True,
    ) -> Envelope[TrackerMutationOut]:
        tracker = self.ensure_tracker(project_id=project_id)
        if self._direct_write:
            self._check_delivery_metadata(metadata_json)
        key = _slug(key, fallback="task", max_length=180)
        if self._task_by_key(tracker.id, key, missing_ok=True) is not None:
            raise ConflictError("tracker task key already exists", data={"task_key": key})
        now = _utcnow()
        row = TrackerTask(
            tracker_id=tracker.id,
            project_id=project_id,
            key=key,
            title=_clean_text(title) or key,
            goal=_clean_text(goal),
            description=_clean_text(description),
            status=status,
            priority_key=priority_key,
            lane_key=lane_key,
            owner=owner,
            task_type=task_type,
            order_index=0,
            source_kind=source_kind,
            source_json=redact_secrets(source_json) if source_json is not None else None,
            definition_of_done_json=definition_of_done_json or [],
            constraints_json=constraints_json or [],
            expected_outcomes_json=expected_outcomes_json or [],
            completion_evidence_json=(
                redact_secrets(completion_evidence_json)
                if completion_evidence_json is not None
                else None
            ),
            context_json=redact_secrets(context_json) if context_json is not None else None,
            metadata_json=redact_secrets(metadata_json) if metadata_json is not None else None,
            created_by=created_by,
            created_at=now,
            updated_at=now,
            started_at=now if status == TrackerItemStatus.IN_PROGRESS else None,
            completed_at=now if status in TERMINAL_TRACKER_STATUSES else None,
        )
        if status in TERMINAL_TRACKER_STATUSES:
            row.lane_key = "done"
            # Creation has no prior status event. An imported legacy snapshot
            # must obey the same closure rule before its first board placement.
            metadata = row.metadata_json or {}
            delivery = metadata.get("delivery")
            if isinstance(delivery, dict):
                row.metadata_json = {
                    **metadata,
                    "delivery": self.terminal_delivery(row, delivery, now=now),
                }
        initial_column = task_columns(self._s, [row])[row.id]
        row.order_index = next_task_position(
            self._s, tracker.id, status, board_column=initial_column
        )
        self._s.add(row)
        self._s.flush()
        assert row.id is not None
        created_tickets: list[TrackerTicket] = []
        if create_default_ticket:
            created_tickets.append(
                self._create_ticket_row(
                    tracker=tracker,
                    task=row,
                    key=f"{key}-work",
                    title=title,
                    goal=goal,
                    status=status,
                    priority_key=priority_key,
                    lane_key=lane_key,
                    assignee=owner,
                    source_kind=source_kind,
                    source_json=source_json,
                    definition_of_done_json=definition_of_done_json,
                    constraints_json=constraints_json,
                    expected_changes_json=expected_outcomes_json,
                    completion_evidence_json=completion_evidence_json,
                    created_by=created_by,
                    now=now,
                )
            )
        final_column = task_columns(self._s, [row])[row.id]
        if final_column != initial_column:
            row.order_index = next_task_position(
                self._s, tracker.id, row.status, exclude_task_id=row.id, board_column=final_column
            )
            self._s.add(row)
        self._record_revision(
            tracker,
            actor=created_by,
            change_kind="create",
            entity_kind="task",
            entity_id=row.id,
            entity_key=row.key,
            summary=f"Created task {row.key}.",
            after_json=self._task_snapshot(row),
            commit=False,
        )
        if commit:
            self._s.commit()
            self._s.refresh(row)
        else:
            self._s.flush()
        return Envelope(
            data=TrackerMutationOut(
                tracker=self._tracker_out(tracker),
                task=self._task_out(row),
                tickets=self._ticket_out_many(created_tickets),
                rev=tracker.rev,
            ),
            project_id=project_id,
        )

    def create_ticket(
        self,
        *,
        project_id: int,
        task_key: str,
        key: str,
        title: str,
        goal: str = "",
        status: TrackerItemStatus = TrackerItemStatus.NOT_STARTED,
        kind: TrackerTicketKind = TrackerTicketKind.TICKET,
        assignee: str | None = None,
        priority_key: str = "p2",
        lane_key: str = "implementation",
        parent_ticket_key: str | None = None,
        dependency_keys: list[str] | None = None,
        blocker_reason: str | None = None,
        outcome: str | None = None,
        effort: str | None = None,
        source_kind: TrackerSourceKind = TrackerSourceKind.MANUAL,
        source_json: dict[str, Any] | None = None,
        definition_of_done_json: list[str] | None = None,
        constraints_json: list[str] | None = None,
        expected_changes_json: list[str] | None = None,
        allowed_paths_json: list[str] | None = None,
        references_json: list[dict[str, Any]] | None = None,
        completion_evidence_json: dict[str, Any] | None = None,
        context_json: dict[str, Any] | None = None,
        metadata_json: dict[str, Any] | None = None,
        run_plan_id: int | None = None,
        run_plan_step_id: int | None = None,
        created_by: str | None = None,
        commit: bool = True,
    ) -> Envelope[TrackerMutationOut]:
        if not commit:
            # SQLite legacy transaction control does not BEGIN for SAVEPOINT.
            # Without an outer transaction, RELEASE would commit this caller's work.
            connection = self._s.connection()
            if (
                connection.dialect.name == "sqlite"
                and not connection.connection.driver_connection.in_transaction
            ):
                connection.exec_driver_sql("BEGIN")
        with self._s.begin_nested():
            tracker = self.ensure_tracker(project_id=project_id)
            task = self._task_by_key(tracker.id, task_key)
            old_column = task_columns(self._s, [task])[task.id]
            key = _slug(key, fallback="ticket", max_length=180)
            if self._ticket_by_key(tracker.id, key, missing_ok=True) is not None:
                raise ConflictError("tracker ticket key already exists", data={"ticket_key": key})
            parent_id: int | None = None
            if parent_ticket_key:
                parent = self._ticket_by_key(tracker.id, parent_ticket_key)
                parent_id = parent.id
            now = _utcnow()
            ticket = self._create_ticket_row(
                tracker=tracker,
                task=task,
                key=key,
                title=title,
                goal=goal,
                status=status,
                kind=kind,
                assignee=assignee,
                priority_key=priority_key,
                lane_key=lane_key,
                parent_ticket_id=parent_id,
                blocker_reason=blocker_reason,
                outcome=outcome,
                effort=effort,
                source_kind=source_kind,
                source_json=source_json,
                definition_of_done_json=definition_of_done_json,
                constraints_json=constraints_json,
                expected_changes_json=expected_changes_json,
                allowed_paths_json=allowed_paths_json,
                completion_evidence_json=completion_evidence_json,
                context_json=context_json,
                metadata_json=metadata_json,
                run_plan_id=run_plan_id,
                run_plan_step_id=run_plan_step_id,
                created_by=created_by,
                now=now,
            )
            self._validate_delivery_scope(
                tracker,
                task.id,
                ticket.metadata_json,
                ticket.status,
                parent_ticket_key,
                ticket_key=ticket.key,
            )
            for dependency_key in dependency_keys or []:
                dependency = self._ticket_by_key(tracker.id, dependency_key)
                self._add_dependency(tracker, ticket, dependency)
            for reference in references_json or []:
                self._add_reference(tracker, ticket, reference)
            self._sync_task_status(task, now=now, old_column=old_column)
            self._record_revision(
                tracker,
                actor=created_by,
                change_kind="create",
                entity_kind="ticket",
                entity_id=ticket.id,
                entity_key=ticket.key,
                summary=f"Created ticket {ticket.key}.",
                after_json=self._ticket_snapshot(ticket),
                patch_json={"lane_key": lane_key} if status in TERMINAL_TRACKER_STATUSES else None,
                commit=False,
            )
        if commit:
            self._s.commit()
            self._s.refresh(ticket)
        else:
            self._s.flush()
        return Envelope(
            data=TrackerMutationOut(
                tracker=self._tracker_out(tracker),
                task=self._task_out(task),
                ticket=self._ticket_out(ticket),
                rev=tracker.rev,
            ),
            project_id=project_id,
        )

    def update_task(
        self,
        *,
        project_id: int,
        task_key: str,
        patch_json: dict[str, Any],
        actor: str | None = None,
        commit: bool = True,
    ) -> Envelope[TrackerMutationOut]:
        tracker = self.ensure_tracker(project_id=project_id)
        task = self._task_by_key(tracker.id, task_key)
        before = self._task_snapshot(task)
        old_status = task.status
        old_column = task_columns(self._s, [task])[task.id]
        self._apply_task_patch(task, patch_json)
        self._record_tracker_task_status_event(
            task,
            old_status,
            task.status,
            actor=actor,
            reason="tracker.update_task",
            old_column=old_column,
        )
        self._record_revision(
            tracker,
            actor=actor,
            change_kind="update",
            entity_kind="task",
            entity_id=task.id,
            entity_key=task.key,
            summary=f"Updated task {task.key}.",
            before_json=before,
            after_json=self._task_snapshot(task),
            patch_json=patch_json,
            commit=False,
        )
        if commit:
            self._s.commit()
            self._s.refresh(task)
        else:
            self._s.flush()
        return Envelope(
            data=TrackerMutationOut(
                tracker=self._tracker_out(tracker),
                task=self._task_out(task),
                rev=tracker.rev,
            ),
            project_id=project_id,
        )

    def update_task_board(
        self,
        *,
        project_id: int,
        task_key: str,
        expected_status: TrackerItemStatus,
        expected_updated_at: datetime,
        idempotency_key: str,
        priority_key: str | None = None,
        board_column: BoardColumn | None = None,
        anchor_task_key: str | None = None,
        placement: str | None = None,
        actor: str | None = None,
    ) -> Envelope[TrackerTaskBoardOut]:
        """Save one explicit priority or same-column neighbor intent atomically."""
        priority_edit = priority_key is not None
        column_edit = board_column is not None
        if column_edit:
            if board_column not in {"backlog", "todo"} or any(
                value is not None for value in (priority_key, anchor_task_key, placement)
            ):
                raise ValidationError("placement accepts only Backlog or Todo")
        elif priority_edit:
            if (
                priority_key not in {"p0", "p1", "p2", "p3"}
                or anchor_task_key is not None
                or placement is not None
            ):
                raise ValidationError("priority save accepts only p0, p1, p2 or p3")
        elif not anchor_task_key or placement not in {"before", "after"}:
            raise ValidationError("reorder requires an anchor task and before/after placement")
        if not idempotency_key or self._s.new or self._s.dirty or self._s.deleted:
            raise ValidationError(
                "Board save requires an intent key and clean repository transaction"
            )
        expected = (
            expected_updated_at.astimezone(UTC).replace(tzinfo=None)
            if expected_updated_at.tzinfo
            else expected_updated_at
        )
        intent = {
            "project_id": project_id,
            "task_key": task_key,
            "expected_status": _status_value(expected_status),
            "expected_updated_at": expected.isoformat(),
            "priority_key": priority_key,
            "anchor_task_key": anchor_task_key,
            "placement": placement,
            **({"board_column": board_column} if column_edit else {}),
        }
        fingerprint = hashlib.sha256(json.dumps(intent, sort_keys=True).encode()).hexdigest()
        operation = (
            "tracker.placeTask"
            if column_edit
            else "tracker.updateTaskPriority"
            if priority_edit
            else "tracker.reorderTask"
        )
        try:
            # Reserve the SQLite writer before reading status, anchors or retry receipts.
            self._s.connection().exec_driver_sql("BEGIN IMMEDIATE")
            self._s.expire_all()
            tracker = self._tracker_or_none(project_id=project_id)
            if tracker is None:
                raise NotFoundError("tracker task not found", data={"task_key": task_key})
            task = self._task_by_key(tracker.id, task_key)
            prior = self._s.exec(
                select(IdempotencyKey).where(
                    IdempotencyKey.project_id == project_id,
                    IdempotencyKey.tool_name == operation,
                    IdempotencyKey.idempotency_key == idempotency_key,
                )
            ).first()
            if prior is not None:
                saved = prior.response_json or {}
                if saved.get("data", {}).get("request_sha256") != fingerprint:
                    raise ConflictError(
                        "idempotency key belongs to a different Board intent",
                        data={"task_key": task_key, "next_operations": ["tracker.get"]},
                    )
                replay = Envelope[TrackerTaskBoardOut].model_validate(saved)
                replay.data.replayed = True
                self._s.commit()
                return replay
            if task.status != expected_status or task.updated_at != expected:
                raise ConflictError(
                    "task changed; refresh before saving again",
                    data={
                        "task_key": task.key,
                        "current_status": _status_value(task.status),
                        "current_updated_at": task.updated_at.isoformat(),
                        "next_operations": ["tracker.get"],
                    },
                )
            changed_rows: list[TrackerTask] = []
            rank_changes: set[int | None] = set()
            before: dict[str, Any]
            after: dict[str, Any]
            if column_edit:
                from stackos.repositories.tracker.schema import TaskDeliveryStateOut

                handoff = TaskDeliveryStateOut.from_metadata(task.metadata_json)
                if task.status != TrackerItemStatus.NOT_STARTED or (
                    handoff is not None and handoff.status != "complete"
                ):
                    raise ValidationError(
                        "placement requires nonstarted work without an open delivery handoff; "
                        "resume deferred work explicitly"
                    )
                current_column = task_columns(self._s, [task])[task.id]
                before = {"lane_key": task.lane_key, "board_column": current_column}
                if current_column != board_column:
                    self.ensure_tracker(project_id=project_id)
                    task.lane_key = "backlog" if board_column == "backlog" else "implementation"
                    task.order_index = next_task_position(
                        self._s,
                        task.tracker_id,
                        task.status,
                        exclude_task_id=task.id,
                        board_column=board_column,
                    )
                    changed_rows = [task]
                after = {"lane_key": task.lane_key, "board_column": board_column}
            elif priority_edit:
                before = {"priority_key": task.priority_key}
                if task.priority_key != priority_key:
                    task.priority_key = priority_key
                    changed_rows = [task]
                after = {"priority_key": task.priority_key}
            else:
                # Same comparator as the Board projection: integer rank, newest
                # creation first for ties, then descending stable numeric ID.
                column = task_column_rows(
                    self._s,
                    _required_id(tracker.id, "tracker"),
                    project_id,
                    task_columns(self._s, [task])[task.id],
                )
                anchor = next((row for row in column if row.key == anchor_task_key), None)
                if anchor is None:
                    raise ConflictError(
                        "anchor changed; refresh the column before moving again",
                        data={
                            "task_key": task.key,
                            "anchor_task_key": anchor_task_key,
                            "next_operations": ["tracker.get"],
                        },
                    )
                reordered = list(column)
                if anchor.id != task.id:
                    reordered.remove(task)
                    reordered.insert(reordered.index(anchor) + (placement == "after"), task)
                before = {
                    "order": [
                        {"task_key": row.key, "order_index": row.order_index} for row in column
                    ]
                }
                if [row.id for row in reordered] != [row.id for row in column]:
                    for index, row in enumerate(reordered):
                        if row.order_index != index:
                            row.order_index = index
                            changed_rows.append(row)
                            rank_changes.add(row.id)
                    # Moving within tied ranks can retain the moved task's
                    # integer while changing its relative position. Invalidate
                    # its snapshot and selected-task stream as well.
                    if task not in changed_rows:
                        changed_rows.append(task)
                after = {
                    "order": [
                        {"task_key": row.key, "order_index": row.order_index} for row in reordered
                    ]
                }
            for row in changed_rows:
                row.updated_at = max(_utcnow(), row.updated_at + timedelta(microseconds=1))
                self._s.add(row)
            if changed_rows:
                self._record_revision(
                    tracker,
                    actor=actor,
                    change_kind="board",
                    entity_kind="task",
                    entity_id=task.id,
                    entity_key=task.key,
                    summary=f"Updated task Board state {task.key}.",
                    before_json=before,
                    after_json=after,
                    patch_json=intent,
                    metadata_json={"operation": operation, "idempotency_key": idempotency_key},
                )
                if priority_edit or column_edit:
                    fields = (
                        ["lane_key", "board_column", "order_index"]
                        if column_edit
                        else ["priority_key"]
                    )
                    self._record_tracker_task_change_event(task, fields, actor=actor)
                else:
                    self._record_tracker_tasks_change_event(
                        project_id=project_id,
                        tracker_id=_required_id(tracker.id, "tracker"),
                        rev=tracker.rev,
                        changes=[
                            TrackerTaskChange(
                                task_id=_required_id(row.id, "task"),
                                task_key=row.key,
                                changed_fields=[
                                    "order_index" if row.id in rank_changes else "order"
                                ],
                                url_path=_tracker_task_path(row),
                            )
                            for row in changed_rows
                        ],
                        actor=actor,
                    )
            result = Envelope(
                data=TrackerTaskBoardOut(
                    task=self._task_out(task),
                    affected_task_keys=[row.key for row in changed_rows],
                    changed=bool(changed_rows),
                    rev=tracker.rev,
                    idempotency_key=idempotency_key,
                    request_sha256=fingerprint,
                ),
                project_id=project_id,
            )
            self._s.add(
                IdempotencyKey(
                    project_id=project_id,
                    tool_name=operation,
                    idempotency_key=idempotency_key,
                    response_json=result.model_dump(mode="json"),
                )
            )
            self._s.commit()
            return result
        except Exception:
            self._s.rollback()
            raise

    def update_task_content(
        self,
        *,
        project_id: int,
        task_key: str,
        expected_updated_at: datetime,
        idempotency_key: str,
        description: str | None = None,
        additional_input: str | None = None,
    ) -> Envelope[TrackerTaskContentOut]:
        """Atomically save human content and its intent-bound retry receipt.

        This entry point owns its transaction. It deliberately avoids the broad
        task patcher, whose terminal-state normalization can also change lanes.
        """
        if description is None and additional_input is None:
            raise ValidationError("description or additional_input is required")
        for value in (description, additional_input):
            if value is not None and (not isinstance(value, str) or len(value) > 20_000):
                raise ValidationError("task content must be a string of at most 20000 characters")
        if additional_input is not None and not additional_input.strip():
            raise ValidationError("additional_input must contain text")
        if self._s.new or self._s.dirty or self._s.deleted:
            raise ValidationError("task content save requires a clean repository transaction")
        expected = (
            expected_updated_at.astimezone(UTC).replace(tzinfo=None)
            if expected_updated_at.tzinfo is not None
            else expected_updated_at
        )
        fingerprint = hashlib.sha256(
            json.dumps(
                {
                    "project_id": project_id,
                    "task_key": task_key,
                    "expected_updated_at": expected.isoformat(),
                    "description": description,
                    "additional_input": additional_input,
                },
                sort_keys=True,
                ensure_ascii=False,
            ).encode()
        ).hexdigest()
        operation = "tracker.updateTaskContent"
        try:
            # Reserve the SQLite writer before reading the task, revision or
            # receipt. Concurrent callers cannot append from the same snapshot.
            self._s.connection().exec_driver_sql("BEGIN IMMEDIATE")
            self._s.expire_all()
            tracker = self._tracker_or_none(project_id=project_id)
            if tracker is None:
                raise NotFoundError("tracker task not found", data={"task_key": task_key})
            task = self._task_by_key(tracker.id, task_key)
            prior = self._s.exec(
                select(IdempotencyKey).where(
                    IdempotencyKey.project_id == project_id,
                    IdempotencyKey.tool_name == operation,
                    IdempotencyKey.idempotency_key == idempotency_key,
                )
            ).first()
            if prior is not None:
                saved = prior.response_json or {}
                receipt = saved.get("data", {})
                if receipt.get("request_sha256") != fingerprint:
                    raise ConflictError(
                        "idempotency key belongs to a different task content submission",
                        data={"task_key": task_key, "idempotency_key": idempotency_key},
                    )
                replay = Envelope[TrackerTaskContentOut].model_validate(saved)
                replay.data.replayed = True
                self._s.commit()
                return replay
            if task.updated_at != expected:
                raise ConflictError(
                    "task changed; refresh its details before saving again",
                    data={
                        "task_key": task.key,
                        "expected_updated_at": expected.isoformat(),
                        "current_updated_at": task.updated_at.isoformat(),
                        "next_operations": ["tracker.get"],
                    },
                )
            before = self._task_snapshot(task)
            now = max(_utcnow(), task.updated_at + timedelta(microseconds=1))
            appended = None
            patch: dict[str, Any] = {}
            if additional_input is not None:
                context = deepcopy(task.context_json or {})
                existing = context.get("operator_inputs", [])
                try:
                    if not isinstance(existing, list):
                        raise ValueError("operator_inputs is not a list")
                    for item in existing:
                        TrackerTaskInputOut.model_validate(item)
                except (ValueError, PydanticValidationError) as exc:
                    raise ValidationError(
                        "task operator inputs need repair before another input can be added",
                        data={"task_key": task.key, "field": "context_json.operator_inputs"},
                    ) from exc
                if any(item["id"] == idempotency_key for item in existing):
                    raise ConflictError("input id already exists; refresh before retrying")
                appended = TrackerTaskInputOut(
                    id=idempotency_key,
                    text=_clean_text(additional_input),
                    created_at=now,
                    actor="local-user:operator",
                )
                context["operator_inputs"] = [*existing, appended.model_dump(mode="json")]
                task.context_json = context
                patch["additional_input"] = appended.model_dump(mode="json")
            if description is not None:
                task.description = _clean_text(description)
                patch["description"] = task.description
            task.updated_at = now
            self._s.add(task)
            self._record_revision(
                tracker,
                actor="local-user:operator",
                change_kind="content",
                entity_kind="task",
                entity_id=task.id,
                entity_key=task.key,
                summary=f"Updated task content {task.key}.",
                before_json=before,
                after_json=self._task_snapshot(task),
                patch_json=patch,
                metadata_json={"operation": operation, "idempotency_key": idempotency_key},
            )
            result = Envelope(
                data=TrackerTaskContentOut(
                    task=self._task_out(task),
                    rev=tracker.rev,
                    input=appended,
                    idempotency_key=idempotency_key,
                    request_sha256=fingerprint,
                ),
                project_id=project_id,
            )
            self._s.add(
                IdempotencyKey(
                    project_id=project_id,
                    tool_name=operation,
                    idempotency_key=idempotency_key,
                    response_json=result.model_dump(mode="json"),
                )
            )
            self._s.commit()
            return result
        except Exception:
            self._s.rollback()
            raise

    def reopen_task(
        self,
        *,
        project_id: int,
        task_key: str,
        reason: str,
        actor: str | None = None,
        commit: bool = True,
    ) -> Envelope[TrackerReopenOut]:
        tracker = self.ensure_tracker(project_id=project_id)
        task = self._task_by_key(tracker.id, task_key)
        if self._direct_write:
            self._check_delivery_edit(task, taking_work=True)
        workflow_run_plan_id = self._workflow_task_run_plan_id(task)
        if workflow_run_plan_id is not None:
            raise ValidationError(
                "workflow task reopen is controlled by runPlan.reopen",
                data={
                    "task_key": task.key,
                    "run_plan_id": workflow_run_plan_id,
                    "next_operations": ["tracker.reopen", "runPlan.reopen"],
                },
            )
        reason = _clean_text(reason)
        if not reason:
            raise ValidationError("reason is required to reopen a task")
        before = self._task_snapshot(task)
        old_status = task.status
        now = _utcnow()
        task.status = TrackerItemStatus.IN_PROGRESS
        task.started_at = task.started_at or now
        task.completed_at = None
        if task.lane_key == "done":
            task.lane_key = "implementation"
        metadata = dict(task.metadata_json or {})
        history = metadata.get("reopen_history")
        if not isinstance(history, list):
            history = []
        history.append(
            {
                "reopened_at": now.isoformat(),
                "reason": reason,
                "actor": actor,
                "previous_status": before.get("status"),
            }
        )
        metadata.update(
            {
                "reopen_history": history[-25:],
                "last_reopened_at": now.isoformat(),
                "last_reopen_reason": reason,
                "last_reopened_by": actor,
            }
        )
        task.metadata_json = redact_secrets(metadata)
        task.updated_at = now
        self._s.add(task)
        self._record_tracker_task_status_event(
            task,
            old_status,
            task.status,
            actor=actor,
            reason="tracker.reopen_task",
        )
        self._record_revision(
            tracker,
            actor=actor,
            change_kind="reopen",
            entity_kind="task",
            entity_id=task.id,
            entity_key=task.key,
            summary=f"Reopened task {task.key}.",
            before_json=before,
            after_json=self._task_snapshot(task),
            patch_json={"reason": reason},
            commit=False,
        )
        if commit:
            self._s.commit()
            self._s.refresh(task)
        else:
            self._s.flush()
        return Envelope(
            data=TrackerReopenOut(
                tracker=self._tracker_out(tracker),
                task=self._task_out(task),
                rev=tracker.rev,
                next_operations=[
                    "tracker.createTicket",
                    "tracker.updateTicket",
                    "tracker.get",
                ],
            ),
            project_id=project_id,
        )

    def reject_task(
        self,
        *,
        project_id: int,
        task_key: str | None = None,
        run_plan_id: int | None = None,
        reason: str,
        actor: str | None = None,
        allow_workflow_reject: bool = False,
        commit: bool = True,
    ) -> Envelope[TrackerMutationOut]:
        tracker = self.ensure_tracker(project_id=project_id)
        if (
            task_key is not None
            and run_plan_id is not None
            and task_key != f"workflow-{run_plan_id}"
        ):
            raise ValidationError(
                "task_key must match workflow-{run_plan_id} when both rejection "
                "targets are provided",
                data={"task_key": task_key, "run_plan_id": run_plan_id},
            )
        resolved_task_key = task_key or (
            f"workflow-{run_plan_id}" if run_plan_id is not None else None
        )
        if not resolved_task_key:
            raise ValidationError("task_key or run_plan_id is required to reject a task")
        reason = _clean_text(reason)
        if not reason:
            raise ValidationError("reason is required to reject a task")
        task = self._task_by_key(tracker.id, resolved_task_key)
        workflow_run_plan_id = self._workflow_task_run_plan_id(task)
        if workflow_run_plan_id is not None:
            plan = self._s.get(RunPlan, workflow_run_plan_id)
            if plan is not None and plan.status in {
                RunPlanStatus.COMPLETED,
                RunPlanStatus.FAILED,
            }:
                raise ConflictError(
                    "completed or failed workflow run plans cannot be rejected through "
                    "tracker state",
                    data={
                        "task_key": task.key,
                        "run_plan_id": workflow_run_plan_id,
                        "run_plan_status": plan.status.value,
                        "next_operations": ["runPlan.get", "runPlan.checkConsistency"],
                    },
                )
            if not allow_workflow_reject:
                raise ValidationError(
                    "workflow task rejection is controlled by runPlan.*",
                    data={
                        "task_key": task.key,
                        "run_plan_id": workflow_run_plan_id,
                        "next_operations": [
                            "runPlan.get",
                            "runPlan.abort",
                            "tracker.rejectTask",
                        ],
                    },
                )
            if plan is not None and plan.status in {RunPlanStatus.DRAFT, RunPlanStatus.STARTED}:
                raise ValidationError(
                    "workflow run plan must be aborted before its tracker mirror is rejected",
                    data={
                        "task_key": task.key,
                        "run_plan_id": workflow_run_plan_id,
                        "run_plan_status": plan.status.value,
                        "next_operations": ["runPlan.abort", "tracker.rejectTask"],
                    },
                )
        before = self._task_snapshot(task)
        old_status = task.status
        now = _utcnow()
        rejection = {
            "decision": "rejected",
            "reason": reason,
            "rejected_at": now.isoformat(),
            **({"rejected_by": actor} if actor else {}),
            **({"run_plan_id": run_plan_id} if run_plan_id is not None else {}),
        }
        task.status = TrackerItemStatus.ABORTED
        task.lane_key = "done"
        task.completed_at = now
        task.updated_at = now
        task.completion_evidence_json = {
            **(task.completion_evidence_json or {}),
            **rejection,
        }
        task.metadata_json = {
            **(task.metadata_json or {}),
            "rejected": True,
            "rejection_reason": reason,
            "rejected_at": now.isoformat(),
            **({"rejected_by": actor} if actor else {}),
        }
        self._s.add(task)

        changed_tickets: list[TrackerTicket] = []
        previous_ticket_statuses: dict[str, str] = {}
        for ticket in self._ticket_rows_for_task(task.id):
            old_ticket_status = ticket.status
            previous_ticket_statuses[ticket.key] = old_ticket_status.value
            # Task rejection is an operator terminal override; every child closes
            # as aborted so the parent cannot look partially deliverable later.
            ticket.metadata_json = {
                **(ticket.metadata_json or {}),
                "parent_task_rejected": True,
                "rejection_reason": reason,
                "rejected_at": now.isoformat(),
                **({"rejected_by": actor} if actor else {}),
            }
            ticket.status = TrackerItemStatus.ABORTED
            ticket.lane_key = "done"
            ticket.blocker_reason = None
            ticket.completed_at = now
            ticket.outcome = f"Rejected before completion. Reason: {reason}"
            ticket.updated_at = now
            self._s.add(ticket)
            self._record_tracker_ticket_status_event(
                ticket,
                old_ticket_status,
                ticket.status,
                task=task,
                actor=actor,
                reason="tracker.reject_task",
            )
            changed_tickets.append(ticket)

        self._record_tracker_task_status_event(
            task,
            old_status,
            task.status,
            actor=actor,
            reason="tracker.reject_task",
            delivery_reason=reason,
        )

        self._record_revision(
            tracker,
            actor=actor,
            change_kind="reject",
            entity_kind="task",
            entity_id=task.id,
            entity_key=task.key,
            summary=f"Rejected task {task.key}.",
            before_json=before,
            after_json=self._task_snapshot(task),
            patch_json={
                "task_key": task.key,
                "run_plan_id": run_plan_id,
                "reason": reason,
                "closed_ticket_count": sum(
                    1 for ticket in changed_tickets if ticket.status == TrackerItemStatus.ABORTED
                ),
            },
            metadata_json={
                "previous_ticket_statuses": previous_ticket_statuses,
            },
            commit=False,
        )
        if commit:
            self._s.commit()
            self._s.refresh(task)
            for ticket in changed_tickets:
                self._s.refresh(ticket)
        else:
            self._s.flush()
        return Envelope(
            data=TrackerMutationOut(
                tracker=self._tracker_out(tracker),
                task=self._task_out(task),
                tickets=self._ticket_out_many(changed_tickets),
                results=[
                    TrackerListItemResultOut(
                        index=index,
                        action="rejected",
                        key=ticket.key,
                        id=ticket.id,
                        changed_fields=[
                            "status",
                            "lane_key",
                            "blocker_reason",
                            "outcome",
                            "metadata_json",
                        ],
                        ticket=self._ticket_out(ticket),
                    )
                    for index, ticket in enumerate(changed_tickets)
                ],
                rev=tracker.rev,
            ),
            project_id=project_id,
        )

    def update_ticket(
        self,
        *,
        project_id: int,
        ticket_key: str,
        patch_json: dict[str, Any],
        actor: str | None = None,
        commit: bool = True,
        dry_run: bool = False,
        _runner_accepted: bool = False,
    ) -> Envelope[TrackerMutationOut]:
        tracker = self._tracker_or_none(project_id=project_id)
        if tracker is None:
            raise NotFoundError("tracker ticket not found", data={"ticket_key": ticket_key})
        ticket = self._ticket_by_key(tracker.id, ticket_key)
        task = self._s.get(TrackerTask, ticket.task_id)
        if task is None:
            raise NotFoundError("ticket task not found", data={"ticket_key": ticket_key})
        if dry_run:
            dependency_preview = self._validate_ticket_patch(tracker, ticket, patch_json)
            warnings = dependency_preview.warnings if dependency_preview is not None else []
            return Envelope(
                data=TrackerMutationOut(
                    tracker=self._tracker_out(tracker),
                    task=self._task_out(task),
                    ticket=self._ticket_out(ticket),
                    dependency_preview=dependency_preview,
                    results=[
                        TrackerListItemResultOut(
                            index=0,
                            action="validated",
                            key=ticket.key,
                            id=ticket.id,
                            changed_fields=list(patch_json.keys()),
                            dependency_preview=dependency_preview,
                            ticket=self._ticket_out(ticket),
                        )
                    ],
                    warnings=warnings,
                    dry_run=True,
                    rev=tracker.rev,
                ),
                project_id=project_id,
            )
        old_task_column = task_columns(self._s, [task])[task.id]
        before = self._ticket_snapshot(ticket)
        old_status = ticket.status
        self._apply_ticket_patch(tracker, ticket, patch_json, runner_accepted=_runner_accepted)
        if "completion_evidence_json" in patch_json:
            self._record_tracker_usage_event(ticket, task, before.get("completion_evidence_json"))
        self._record_tracker_ticket_status_event(
            ticket,
            old_status,
            ticket.status,
            task=task,
            actor=actor,
            reason="tracker.update_ticket",
        )
        self._sync_task_status(
            task,
            now=_utcnow(),
            old_column=old_task_column,
            lifecycle_changed=old_status != ticket.status,
        )
        self._record_revision(
            tracker,
            actor=actor,
            change_kind="update",
            entity_kind="ticket",
            entity_id=ticket.id,
            entity_key=ticket.key,
            summary=f"Updated ticket {ticket.key}.",
            before_json=before,
            after_json=self._ticket_snapshot(ticket),
            patch_json=patch_json,
            commit=False,
        )
        if commit:
            self._s.commit()
            self._s.refresh(ticket)
        else:
            self._s.flush()
        return Envelope(
            data=TrackerMutationOut(
                tracker=self._tracker_out(tracker),
                task=self._task_out(task),
                ticket=self._ticket_out(ticket),
                rev=tracker.rev,
            ),
            project_id=project_id,
        )

    def patch(
        self,
        *,
        project_id: int,
        patch_json: dict[str, Any],
        actor: str | None = None,
    ) -> Envelope[TrackerMutationOut]:
        tracker = self.ensure_tracker(project_id=project_id)
        changed_tickets: list[TrackerTicket] = []
        changed_task: TrackerTask | None = None
        tasks_patch = patch_json.get("tasks")
        tickets_patch = patch_json.get("tickets")
        if "tasks" not in patch_json and "tickets" not in patch_json:
            raise ValidationError("patch_json must include tasks or tickets")
        if tasks_patch is not None and not isinstance(tasks_patch, dict):
            raise ValidationError("patch_json.tasks must be an object keyed by task key")
        if tickets_patch is not None and not isinstance(tickets_patch, dict):
            raise ValidationError("patch_json.tickets must be an object keyed by ticket key")
        if isinstance(tasks_patch, dict):
            for task_key, task_patch in tasks_patch.items():
                if not isinstance(task_patch, dict):
                    raise ValidationError("task patch entries must be objects")
                task = self._task_by_key(tracker.id, str(task_key))
                before = self._task_snapshot(task)
                old_status = task.status
                old_column = task_columns(self._s, [task])[task.id]
                self._apply_task_patch(task, task_patch)
                self._record_tracker_task_status_event(
                    task,
                    old_status,
                    task.status,
                    actor=actor,
                    reason="tracker.patch_task",
                    old_column=old_column,
                )
                changed_task = task
                self._record_revision(
                    tracker,
                    actor=actor,
                    change_kind="update",
                    entity_kind="task",
                    entity_id=task.id,
                    entity_key=task.key,
                    summary=f"Patched task {task.key}.",
                    before_json=before,
                    after_json=self._task_snapshot(task),
                    patch_json=task_patch,
                    commit=False,
                )
        if isinstance(tickets_patch, dict):
            for ticket_key, ticket_patch in tickets_patch.items():
                if not isinstance(ticket_patch, dict):
                    raise ValidationError("ticket patch entries must be objects")
                ticket = self._ticket_by_key(tracker.id, str(ticket_key))
                ticket_task = self._s.get(TrackerTask, ticket.task_id)
                if ticket_task is None:
                    raise NotFoundError("ticket task not found", data={"ticket_key": ticket.key})
                before = self._ticket_snapshot(ticket)
                old_task_column = task_columns(self._s, [ticket_task])[ticket_task.id]
                old_status = ticket.status
                self._apply_ticket_patch(tracker, ticket, ticket_patch)
                self._record_tracker_ticket_status_event(
                    ticket,
                    old_status,
                    ticket.status,
                    task=ticket_task,
                    actor=actor,
                    reason="tracker.patch_ticket",
                )
                self._sync_task_status(
                    ticket_task,
                    now=_utcnow(),
                    old_column=old_task_column,
                    lifecycle_changed=old_status != ticket.status,
                )
                changed_task = ticket_task
                changed_tickets.append(ticket)
                self._record_revision(
                    tracker,
                    actor=actor,
                    change_kind="update",
                    entity_kind="ticket",
                    entity_id=ticket.id,
                    entity_key=ticket.key,
                    summary=f"Patched ticket {ticket.key}.",
                    before_json=before,
                    after_json=self._ticket_snapshot(ticket),
                    patch_json=ticket_patch,
                    commit=False,
                )
        self._s.commit()
        return Envelope(
            data=TrackerMutationOut(
                tracker=self._tracker_out(tracker),
                task=self._task_out(changed_task) if changed_task is not None else None,
                tickets=self._ticket_out_many(changed_tickets),
                rev=tracker.rev,
            ),
            project_id=project_id,
        )

    def pick(
        self,
        *,
        project_id: int,
        ticket_key: str | None = None,
        assignee: str,
    ) -> Envelope[TrackerMutationOut]:
        if not assignee.strip():
            raise ValidationError("assignee is required")
        tracker = self.ensure_tracker(project_id=project_id)
        ticket = (
            self._ticket_by_key(tracker.id, ticket_key)
            if ticket_key is not None
            else next(iter(self._ready_ticket_rows(tracker.id)), None)
        )
        if ticket is None:
            raise NotFoundError("no ready tracker ticket found")
        patch = {"status": TrackerItemStatus.IN_PROGRESS.value, "assignee": assignee}
        return self.update_ticket(
            project_id=project_id,
            ticket_key=ticket.key,
            patch_json=patch,
            actor=assignee,
        )

    def release(
        self,
        *,
        project_id: int,
        ticket_key: str,
        actor: str | None = None,
    ) -> Envelope[TrackerMutationOut]:
        return self.update_ticket(
            project_id=project_id,
            ticket_key=ticket_key,
            patch_json={"assignee": None},
            actor=actor,
        )

    def _create_ticket_row(
        self,
        *,
        tracker: TaskTracker,
        task: TrackerTask,
        key: str,
        title: str,
        goal: str = "",
        status: TrackerItemStatus = TrackerItemStatus.NOT_STARTED,
        kind: TrackerTicketKind = TrackerTicketKind.TICKET,
        assignee: str | None = None,
        priority_key: str = "p2",
        lane_key: str = "implementation",
        parent_ticket_id: int | None = None,
        blocker_reason: str | None = None,
        outcome: str | None = None,
        effort: str | None = None,
        source_kind: TrackerSourceKind = TrackerSourceKind.MANUAL,
        source_json: dict[str, Any] | None = None,
        definition_of_done_json: list[str] | None = None,
        constraints_json: list[str] | None = None,
        expected_changes_json: list[str] | None = None,
        allowed_paths_json: list[str] | None = None,
        completion_evidence_json: dict[str, Any] | None = None,
        context_json: dict[str, Any] | None = None,
        metadata_json: dict[str, Any] | None = None,
        run_plan_id: int | None = None,
        run_plan_step_id: int | None = None,
        run_id: int | None = None,
        agent_request_id: int | None = None,
        created_by: str | None = None,
        now: datetime | None = None,
        order_index: int | None = None,
        allow_workflow_status_from_run_plan: bool = False,
    ) -> TrackerTicket:
        now = now or _utcnow()
        if self._direct_write:
            self._check_delivery_edit(task, taking_work=status != TrackerItemStatus.NOT_STARTED)
        self._validate_correction_intent(context_json)
        self._validate_workflow_task_ticket_binding(
            task=task,
            key=key,
            run_plan_id=run_plan_id,
            run_plan_step_id=run_plan_step_id,
        )
        self._validate_workflow_ticket_initial_status(
            key=key,
            status=status,
            blocker_reason=blocker_reason,
            run_plan_id=run_plan_id,
            run_plan_step_id=run_plan_step_id,
            allow_workflow_status_from_run_plan=allow_workflow_status_from_run_plan,
        )
        row = TrackerTicket(
            tracker_id=_required_id(tracker.id, "tracker"),
            project_id=tracker.project_id,
            task_id=_required_id(task.id, "task"),
            parent_ticket_id=parent_ticket_id,
            run_plan_id=run_plan_id,
            run_plan_step_id=run_plan_step_id,
            run_id=run_id,
            agent_request_id=agent_request_id,
            key=key,
            title=_clean_text(title) or key,
            goal=_clean_text(goal),
            status=status,
            kind=kind,
            assignee=assignee,
            priority_key=priority_key,
            lane_key=lane_key,
            order_index=(
                order_index if order_index is not None else self._next_ticket_position(task.id)
            ),
            blocker_reason=_clean_text(blocker_reason) if blocker_reason else None,
            outcome=_clean_text(outcome) if outcome else None,
            effort=effort,
            source_kind=source_kind,
            source_json=redact_secrets(source_json) if source_json is not None else None,
            definition_of_done_json=definition_of_done_json or [],
            constraints_json=constraints_json or [],
            expected_changes_json=expected_changes_json or [],
            allowed_paths_json=allowed_paths_json or [],
            completion_evidence_json=(
                redact_secrets(completion_evidence_json)
                if completion_evidence_json is not None
                else None
            ),
            context_json=redact_secrets(context_json) if context_json is not None else None,
            metadata_json=redact_secrets(metadata_json) if metadata_json is not None else None,
            created_by=created_by,
            claimed_at=now if assignee and status == TrackerItemStatus.IN_PROGRESS else None,
            created_at=now,
            updated_at=now,
            started_at=now if status == TrackerItemStatus.IN_PROGRESS else None,
            completed_at=now if status in TERMINAL_TRACKER_STATUSES else None,
        )
        if status in TERMINAL_TRACKER_STATUSES:
            row.lane_key = "done"
        self._s.add(row)
        self._s.flush()
        return row

    def _validate_workflow_task_ticket_binding(
        self,
        *,
        task: TrackerTask,
        key: str,
        run_plan_id: int | None,
        run_plan_step_id: int | None,
    ) -> None:
        if task.source_kind != TrackerSourceKind.WORKFLOW:
            return
        expected_run_plan_id: int | None = None
        if isinstance(task.source_json, dict) and isinstance(
            task.source_json.get("run_plan_id"),
            int,
        ):
            expected_run_plan_id = task.source_json["run_plan_id"]
        if run_plan_id is None or run_plan_step_id is None:
            raise ValidationError(
                "workflow-backed tracker tickets must be created under a run-plan step",
                data={
                    "task_key": task.key,
                    "ticket_key": key,
                    "required_fields": ["run_plan_id", "step_id"],
                    "reason": (
                        "the workflow step mirror is the execution spine; child tickets "
                        "must attach to one step at creation time"
                    ),
                    "next_operations": ["runPlan.get", "tracker.createTicket"],
                },
            )
        if expected_run_plan_id is not None and run_plan_id != expected_run_plan_id:
            raise ValidationError(
                "workflow-backed tracker ticket run_plan_id must match the workflow task",
                data={
                    "task_key": task.key,
                    "ticket_key": key,
                    "expected_run_plan_id": expected_run_plan_id,
                    "run_plan_id": run_plan_id,
                    "next_operations": ["runPlan.get", "tracker.createTicket"],
                },
            )
        binding = self._workflow_ticket_binding(
            ticket_key=key,
            run_plan_id=run_plan_id,
            run_plan_step_id=run_plan_step_id,
            action="be created",
        )
        if binding is None:
            return
        plan, _step = binding
        if plan.project_id != task.project_id:
            raise ValidationError(
                "workflow-backed tracker ticket run plan must belong to the workflow task project",
                data={
                    "task_key": task.key,
                    "ticket_key": key,
                    "project_id": task.project_id,
                    "run_plan_project_id": plan.project_id,
                    "next_operations": ["runPlan.get", "tracker.createTicket"],
                },
            )

    def _redact_task_metadata(self, task: TrackerTask, metadata: Any) -> Any:
        """Preserve verified ticket-to-role selectors, not arbitrary metadata."""
        from stackos.operations.tracker.schemas import AgentRole

        safe = redact_secrets(metadata)
        delivery = metadata.get("delivery") if isinstance(metadata, dict) else None
        if not isinstance(delivery, dict):
            return safe
        assignments = delivery.get("agent_assignments")
        agents = safe["delivery"].get("agents")
        if not isinstance(assignments, dict) or not isinstance(agents, dict):
            return safe
        ticket_keys = set(
            self._s.exec(
                select(TrackerTicket.key).where(
                    TrackerTicket.task_id == task.id,
                    TrackerTicket.tracker_id == task.tracker_id,
                )
            )
        )
        for key, role in assignments.items():
            try:
                TypeAdapter(AgentRole).validate_python(role)
            except PydanticValidationError:
                continue
            if key in ticket_keys and isinstance(agents.get(role), dict):
                # Admission already checks these selectors. Recheck their actual
                # owners here before restoring the reference after generic
                # key-based redaction. Agent contents and all other metadata
                # retain normal redaction, including nested secret-like keys.
                safe["delivery"]["agent_assignments"][key] = role
        return safe

    def _apply_task_patch(self, task: TrackerTask, patch_json: dict[str, Any]) -> None:
        self._validate_task_patch_fields(patch_json)
        self._validate_workflow_task_patch(task, patch_json)
        if self._direct_write:
            self._check_delivery_edit(task, taking_work="status" in patch_json)
            if "metadata_json" in patch_json:
                self._check_delivery_metadata(patch_json["metadata_json"], task.metadata_json)
        old_priority = task.priority_key
        old_status = task.status
        old_column = task_columns(self._s, [task])[task.id]
        now = _utcnow()
        if "status" in patch_json:
            new_status = _status_value(str(patch_json["status"]))
            if task.status != new_status:
                validate_transition(
                    task.status,
                    new_status,
                    TRACKER_ITEM_STATUS_TRANSITIONS,
                    label="tracker_task.status",
                )
                task.status = new_status
                if new_status == TrackerItemStatus.IN_PROGRESS:
                    task.started_at = task.started_at or now
                    task.completed_at = None
                elif new_status in TERMINAL_TRACKER_STATUSES:
                    task.completed_at = now
                    task.lane_key = "done"
                else:
                    task.completed_at = None
        for field in (
            "title",
            "goal",
            "description",
            "owner",
            "task_type",
            "priority_key",
            "lane_key",
        ):
            if field in patch_json:
                value = patch_json[field]
                setattr(task, field, _clean_text(value) if isinstance(value, str) else value)
        for field in (
            "source_json",
            "definition_of_done_json",
            "constraints_json",
            "expected_outcomes_json",
            "completion_evidence_json",
            "context_json",
            "metadata_json",
        ):
            if field in patch_json:
                value = _jsonable(patch_json[field])
                setattr(
                    task,
                    field,
                    self._redact_task_metadata(task, value)
                    if field == "metadata_json"
                    else redact_secrets(value),
                )
        if task.status in TERMINAL_TRACKER_STATUSES:
            task.lane_key = "done"
        if task.priority_key != old_priority:
            self._record_tracker_task_change_event(task, ["priority_key"])
        task.updated_at = now
        self._s.add(task)
        if old_status == task.status:
            self._record_task_board_entry(task, old_column)

    def _validate_workflow_task_patch(
        self,
        task: TrackerTask,
        patch_json: dict[str, Any],
    ) -> None:
        run_plan_id = self._workflow_task_run_plan_id(task)
        if run_plan_id is None or "status" not in patch_json:
            return
        raise ValidationError(
            "workflow task status is controlled by runPlan.*",
            data={
                "task_key": task.key,
                "run_plan_id": run_plan_id,
                "requested_status": str(patch_json["status"]),
                "next_operations": ["runPlan.get", "runPlan.claimStep", "runPlan.recordStep"],
            },
        )

    def _apply_ticket_patch(
        self,
        tracker: TaskTracker,
        ticket: TrackerTicket,
        patch_json: dict[str, Any],
        *,
        runner_accepted: bool = False,
    ) -> None:
        dependency_preview = self._validate_ticket_patch(
            tracker, ticket, patch_json, runner_accepted=runner_accepted
        )
        now = self._project_ticket_patch(
            tracker, ticket, patch_json, runner_accepted=runner_accepted
        )
        if dependency_preview is not None:
            final_keys = dependency_preview.final_dependency_keys
            for dep in self._dependency_rows_for_ticket(ticket.id):
                dependency = self._s.get(TrackerTicket, dep.depends_on_ticket_id)
                if dependency is not None and dependency.key not in final_keys:
                    self._s.delete(dep)
            self._s.flush()
            for dependency_key in final_keys:
                dependency = self._ticket_by_key(tracker.id, dependency_key)
                self._add_dependency(tracker, ticket, dependency)
        if "references_json" in patch_json:
            for reference in patch_json["references_json"]:
                self._add_reference(tracker, ticket, reference)
        if ticket.status in TERMINAL_TRACKER_STATUSES:
            ticket.lane_key = "done"
        ticket.updated_at = now
        self._s.add(ticket)

    def _project_ticket_patch(
        self,
        tracker: TaskTracker,
        ticket: TrackerTicket,
        patch_json: dict[str, Any],
        *,
        runner_accepted: bool = False,
    ) -> datetime:
        """Apply row fields to either a preview copy or the actual ticket."""
        metadata = self._ticket_metadata_after_patch(ticket, patch_json)
        now = _utcnow()
        previous_status = ticket.status
        previous_review = (ticket.completion_evidence_json or {}).get("independent_review")
        # Older plans can supply the same receipt voluntarily. The runner
        # recognizes it, so those receipts have the same retirement rules.
        reviewed = reviewed_child(self._s, ticket) or (
            previous_review is not None and accepted(ticket, ticket.completion_evidence_json)
        )
        retire_review = (
            reviewed
            and previous_review is not None
            and self._review_scope_changed(ticket, patch_json)
            and (
                "completion_evidence_json" not in patch_json
                or json_equal(
                    (_jsonable(patch_json["completion_evidence_json"]) or {}).get(
                        "independent_review"
                    ),
                    previous_review,
                )
            )
        )
        if "status" in patch_json:
            new_status = _status_value(str(patch_json["status"]))
            if ticket.status != new_status:
                if reviewed and ticket.status == TrackerItemStatus.COMPLETE:
                    retire_review = True
                    ticket.outcome = None
                if reviewed and new_status == TrackerItemStatus.COMPLETE:
                    retire_review = runner_accepted
                ticket.status = new_status
                if new_status == TrackerItemStatus.IN_PROGRESS:
                    ticket.started_at = ticket.started_at or now
                    ticket.completed_at = None
                    ticket.claimed_at = (
                        ticket.claimed_at or now if ticket.assignee else ticket.claimed_at
                    )
                elif new_status in TERMINAL_TRACKER_STATUSES:
                    ticket.completed_at = now
                    ticket.lane_key = "done"
                else:
                    ticket.completed_at = None
        for field in _TICKET_TEXT_PATCH_FIELDS:
            if field in patch_json:
                value = patch_json[field]
                setattr(ticket, field, _clean_text(value) if isinstance(value, str) else value)
                if field == "assignee" and value:
                    ticket.claimed_at = ticket.claimed_at or now
        if "kind" in patch_json:
            ticket.kind = TrackerTicketKind(str(patch_json["kind"]))
        if "parent_ticket_key" in patch_json:
            parent_key = patch_json["parent_ticket_key"]
            parent = self._ticket_by_key(tracker.id, str(parent_key)) if parent_key else None
            ticket.parent_ticket_id = parent.id if parent is not None else None
        for field in _TICKET_JSON_PATCH_FIELDS:
            if field in patch_json:
                setattr(ticket, field, redact_secrets(_jsonable(patch_json[field])))
        # Retire after JSON replacement, including a caller's read/merge/write
        # of the full evidence object. Revision history retains the old receipt.
        if retire_review and ticket.completion_evidence_json:
            evidence = dict(ticket.completion_evidence_json)
            evidence.pop("independent_review", None)
            ticket.completion_evidence_json = evidence
        if (
            ticket.status == TrackerItemStatus.COMPLETE
            and previous_status != ticket.status
            and "outcome" not in patch_json
            and "independent_review" in (ticket.completion_evidence_json or {})
            and accepted(ticket, ticket.completion_evidence_json)
        ):
            # Do not carry a rejection into the accepted manual outcome.
            ticket.outcome = None
        ticket.metadata_json = metadata
        return now

    def _validate_ticket_patch(
        self,
        tracker: TaskTracker,
        ticket: TrackerTicket,
        patch_json: dict[str, Any],
        *,
        runner_accepted: bool = False,
        dependency_overrides: dict[int, dict[int, str]] | None = None,
        projected_tickets: dict[int, TrackerTicket] | None = None,
    ) -> TrackerDependencyPreviewOut | None:
        """Validate without changing rows, timestamps, revisions or emitting events."""
        self._validate_ticket_patch_fields(patch_json)
        self._validate_workflow_mirror_ticket_patch_fields(ticket, patch_json)
        for field in _TICKET_TEXT_PATCH_FIELDS + _TICKET_JSON_PATCH_FIELDS:
            if field not in patch_json:
                continue
            value = patch_json[field]
            try:
                if field in _TICKET_JSON_PATCH_FIELDS:
                    value = redact_secrets(_jsonable(value))
                elif isinstance(value, str):
                    value = _clean_text(value)
                TypeAdapter(TrackerTicket.model_fields[field].rebuild_annotation()).validate_python(
                    value, strict=True
                )
                if field in _TICKET_JSON_PATCH_FIELDS:
                    json.dumps(value)
            except PydanticValidationError as exc:
                raise ValidationError(
                    "invalid tracker ticket patch value",
                    data={
                        "field": field,
                        "errors": exc.errors(include_input=False, include_url=False),
                    },
                ) from exc
            except (TypeError, ValueError) as exc:
                raise ValidationError(
                    "invalid tracker ticket patch value",
                    data={
                        "field": field,
                        "errors": [{"type": "json_type", "msg": "Value must be JSON serializable"}],
                    },
                ) from exc
            if field == "context_json":
                self._validate_correction_intent(value)
        if self._direct_write:
            task = self._s.get(TrackerTask, ticket.task_id)
            if task is None:
                raise NotFoundError("ticket task not found")
            # Assigned corrections reopen an accepted child in two operations.
            # Preserve that route without granting a fresh claim or acceptance.
            correcting = (ticket.status, patch_json.get("status")) in (
                (TrackerItemStatus.COMPLETE, "in-progress"),
                (TrackerItemStatus.IN_PROGRESS, "not-started"),
            )
            delivery = (task.metadata_json or {}).get("delivery")
            # Feedback and requeue on a sibling remain available to an assigned
            # verifier. Only the current worker owns its in-flight assignment.
            active_child = (
                isinstance(delivery, dict)
                and delivery.get("ticket_key") == ticket.key
                and reviewed_child(self._s, ticket)
            )
            self._check_delivery_edit(
                task,
                taking_work="assignee" in patch_json
                or ("status" in patch_json and (not correcting or active_child))
                or (active_child and self._review_scope_changed(ticket, patch_json)),
            )
            if (
                isinstance(delivery, dict)
                and delivery.get("handoff_id")
                and "completion_evidence_json" in patch_json
            ):
                evidence = redact_secrets(_jsonable(patch_json["completion_evidence_json"]))
                proposed = (
                    evidence.get("automatic_delivery") if isinstance(evidence, dict) else None
                )
                if not json_equal(
                    proposed, (ticket.completion_evidence_json or {}).get("automatic_delivery")
                ):
                    raise ConflictError(
                        "Preserve the ticket's automatic_delivery evidence when updating it."
                    )
        new_status = ticket.status
        if "status" in patch_json:
            try:
                new_status = _status_value(str(patch_json["status"]))
            except ValueError as exc:
                raise ValidationError(
                    "invalid tracker ticket status",
                    data={
                        "field": "status",
                        "allowed": [status.value for status in TrackerItemStatus],
                    },
                ) from exc
            if ticket.status != new_status:
                self._validate_workflow_ticket_status_change(ticket, new_status)
                validate_transition(
                    ticket.status,
                    new_status,
                    TRACKER_ITEM_STATUS_TRANSITIONS,
                    label="tracker_ticket.status",
                )
        if new_status == TrackerItemStatus.COMPLETE:
            self._validate_ticket_completion(
                tracker,
                ticket,
                patch_json,
                runner_accepted=runner_accepted,
                projected_tickets=projected_tickets,
                dependency_overrides=dependency_overrides,
            )
        if "kind" in patch_json:
            try:
                kind = TrackerTicketKind(str(patch_json["kind"]))
            except ValueError as exc:
                raise ValidationError(
                    "invalid tracker ticket kind",
                    data={"field": "kind", "allowed": [kind.value for kind in TrackerTicketKind]},
                ) from exc
            if ticket.kind != kind and review_step_child(self._s, ticket):
                raise ValidationError("Cannot change the kind of a review step child")
        if patch_json.get("parent_ticket_key"):
            self._ticket_by_key(tracker.id, str(patch_json["parent_ticket_key"]))
        if {"status", "parent_ticket_key", "metadata_json"} & patch_json.keys():
            parent = (
                self._s.get(TrackerTicket, ticket.parent_ticket_id)
                if ticket.parent_ticket_id is not None
                else None
            )
            parent_key = patch_json.get("parent_ticket_key", parent.key if parent else None)
            self._validate_delivery_scope(
                tracker,
                ticket.task_id,
                self._ticket_metadata_after_patch(ticket, patch_json),
                str(patch_json.get("status", ticket.status)),
                parent_key,
                ticket_key=ticket.key,
            )
        dependency_preview = self._preview_dependency_patch(
            tracker, ticket, patch_json, dependency_overrides=dependency_overrides
        )
        if "references_json" in patch_json:
            if not isinstance(patch_json["references_json"], list):
                raise ValidationError("references_json must be a list")
            for reference in patch_json["references_json"]:
                if not isinstance(reference, dict):
                    raise ValidationError("references_json entries must be objects")
                ticket_reference_ref(reference)
        return dependency_preview

    def _review_scope_changed(self, ticket: TrackerTicket, patch: dict[str, Any]) -> bool:
        # A terminal display lane masks the declaration used to enforce gate order.
        lane = _clean_text(patch.get("lane_key"))
        if (
            lane
            and lane != "done"
            and lane != self._workflow_gate_lane_keys([ticket]).get(ticket.id)
        ):
            return True
        if {
            "parent_ticket_key",
            "dependency_keys",
            "add_dependency_keys",
            "remove_dependency_keys",
        } & patch.keys():
            return True
        if "context_json" in patch:
            context = ticket.context_json or {}
            proposed = redact_secrets(_jsonable(patch["context_json"])) or {}
            if any(
                not json_equal(proposed.get(key), context.get(key))
                for key in ("review_basis", "contract_revision")
            ):
                return True
        return any(
            field in patch
            and not json_equal(
                redact_secrets(_jsonable(patch[field]))
                if field in _TICKET_JSON_PATCH_FIELDS
                else _clean_text(patch[field]),
                getattr(ticket, field),
            )
            for field in (
                "title",
                "goal",
                "source_json",
                "definition_of_done_json",
                "constraints_json",
                "expected_changes_json",
                "allowed_paths_json",
            )
        )

    def _validate_ticket_completion(
        self,
        tracker: TaskTracker,
        ticket: TrackerTicket,
        patch_json: dict[str, Any],
        *,
        runner_accepted: bool,
        projected_tickets: dict[int, TrackerTicket] | None,
        dependency_overrides: dict[int, dict[int, str]] | None,
    ) -> None:
        """Keep verified work and its proof consistent across every ticket writer."""
        if patch_json.get("blocker_reason") is not None or (
            ticket.status != TrackerItemStatus.COMPLETE and ticket.blocker_reason is not None
        ):
            raise ValidationError("Resolve the ticket blocker before completion")
        if not reviewed_child(self._s, ticket):
            return
        evidence = (
            redact_secrets(_jsonable(patch_json["completion_evidence_json"]))
            if "completion_evidence_json" in patch_json
            else ticket.completion_evidence_json
        )
        if ticket.status == TrackerItemStatus.COMPLETE:
            previous = ticket.completion_evidence_json or {}
            if (
                self._review_scope_changed(ticket, patch_json)
                or not json_equal(
                    (evidence or {}).get("independent_review"), previous.get("independent_review")
                )
                or (
                    self._direct_write
                    and not json_equal(
                        (evidence or {}).get("automatic_delivery"),
                        previous.get("automatic_delivery"),
                    )
                )
            ):
                raise ValidationError(
                    "To change accepted work or evidence, reopen the ticket first"
                )
            return
        if set(patch_json) - {
            "status",
            "outcome",
            "completion_evidence_json",
            "blocker_reason",
        }:
            raise ValidationError("Update ticket scope separately before completion")
        if not accepted(ticket, evidence, runner_accepted=runner_accepted):
            raise ValidationError("Current independent review evidence is required")
        if self._blocked_by_incomplete(
            tracker.id,
            ticket,
            projected_tickets=projected_tickets,
            dependency_overrides=dependency_overrides,
        ) or any(
            not check["passed"]
            for check in self._workflow_graph_checks(
                ticket,
                projected_tickets=projected_tickets,
                dependency_overrides=dependency_overrides,
            )
        ):
            raise ValidationError("Resolve workflow dependencies before completion")

    def _ticket_metadata_after_patch(
        self, ticket: TrackerTicket, patch_json: dict[str, Any]
    ) -> dict[str, Any] | None:
        metadata = redact_secrets(_jsonable(patch_json.get("metadata_json", ticket.metadata_json)))
        if "metadata_json" not in patch_json and metadata and "delivery_scope" in metadata:
            parent = (
                self._s.get(TrackerTicket, ticket.parent_ticket_id)
                if ticket.parent_ticket_id is not None
                else None
            )
            parent_key = parent.key if parent else None
            reparented = (
                "parent_ticket_key" in patch_json and patch_json["parent_ticket_key"] != parent_key
            )
            reactivated = "status" in patch_json and str(patch_json["status"]) not in {
                "skipped",
                "aborted",
                "deferred",
            }
            if reparented or reactivated:
                metadata = {
                    key: value for key, value in metadata.items() if key != "delivery_scope"
                }
        return metadata

    def _validate_delivery_scope(
        self,
        tracker: TaskTracker,
        task_id: int | None,
        metadata: dict[str, Any] | None,
        status: str,
        parent_key: str | None,
        *,
        new_parent_keys: set[str] | None = None,
        ticket_key: str | None = None,
    ) -> None:
        try:
            scope = TrackerDeliveryScopeExclusion.from_metadata(
                metadata, status=status, parent_ticket_key=parent_key
            )
            if scope is None:
                return
            if parent_key == ticket_key:
                raise ValueError("delivery_scope requires a distinct parent ticket")
            if parent_key not in (new_parent_keys or set()):
                parent = self._ticket_by_key(tracker.id, str(parent_key), missing_ok=True)
                if parent is None or parent.task_id != task_id:
                    raise ValueError("delivery_scope parent must belong to the same task")
        except ValueError as exc:
            raise ValidationError(
                "invalid metadata_json.delivery_scope",
                data={"field": "metadata_json.delivery_scope", "reason": str(exc)},
            ) from exc

    def _validate_workflow_mirror_ticket_patch_fields(
        self,
        ticket: TrackerTicket,
        patch_json: dict[str, Any],
    ) -> None:
        blocked = sorted(set(patch_json) & _WORKFLOW_MIRROR_OWNED_TICKET_FIELDS)
        if not blocked:
            return
        binding = self._workflow_ticket_binding(
            ticket_key=ticket.key,
            run_plan_id=ticket.run_plan_id,
            run_plan_step_id=ticket.run_plan_step_id,
            action="patch run-plan-owned fields",
        )
        if binding is None:
            return
        plan, step = binding
        if not is_workflow_step_mirror_ticket(ticket, step):
            return
        raise ValidationError(
            "workflow step mirror ticket fields are controlled by runPlan.*",
            data={
                "ticket_key": ticket.key,
                "run_plan_id": plan.id,
                "step_id": step.step_id,
                "run_plan_step_id": step.id,
                "fields": blocked,
                "next_operations": ["runPlan.get", "runPlan.claimStep", "runPlan.recordStep"],
            },
        )

    def _validate_workflow_ticket_initial_status(
        self,
        *,
        key: str,
        status: TrackerItemStatus,
        blocker_reason: str | None,
        run_plan_id: int | None,
        run_plan_step_id: int | None,
        allow_workflow_status_from_run_plan: bool,
    ) -> None:
        if status == TrackerItemStatus.COMPLETE and blocker_reason is not None:
            raise ValidationError("Resolve the ticket blocker before completion")
        binding = self._workflow_ticket_binding(
            ticket_key=key,
            run_plan_id=run_plan_id,
            run_plan_step_id=run_plan_step_id,
            action="created",
        )
        if binding is None:
            return
        plan, step = binding
        if allow_workflow_status_from_run_plan:
            return
        self._validate_workflow_ticket_can_be_created(key=key, plan=plan, step=step)
        if status == TrackerItemStatus.COMPLETE and requires_review(step):
            raise ValidationError("Create a delivery child before recording its independent review")
        plan_id = plan.id if plan.id is not None else run_plan_id
        assert plan_id is not None
        self._validate_workflow_ticket_status_authority(
            ticket_key=key,
            requested_status=status,
            plan=plan,
            step=step,
            is_mirror=key == workflow_step_ticket_key(plan_id, step.step_id),
            action="created",
        )

    def _validate_workflow_ticket_status_change(
        self,
        ticket: TrackerTicket,
        new_status: TrackerItemStatus,
    ) -> None:
        binding = self._workflow_ticket_binding(
            ticket_key=ticket.key,
            run_plan_id=ticket.run_plan_id,
            run_plan_step_id=ticket.run_plan_step_id,
            action="change status",
        )
        if binding is None:
            return
        plan, step = binding
        self._validate_workflow_ticket_status_authority(
            ticket_key=ticket.key,
            requested_status=new_status,
            plan=plan,
            step=step,
            is_mirror=is_workflow_step_mirror_ticket(ticket, step),
            action="change status",
        )

    def _workflow_ticket_binding(
        self,
        *,
        ticket_key: str,
        run_plan_id: int | None,
        run_plan_step_id: int | None,
        action: str,
    ) -> tuple[RunPlan, RunPlanStep] | None:
        if run_plan_id is None or run_plan_step_id is None:
            return None
        plan = self._s.get(RunPlan, run_plan_id)
        step = self._s.get(RunPlanStep, run_plan_step_id)
        if plan is None or step is None:
            raise ValidationError(
                f"workflow-backed tracker ticket cannot {action} because its run-plan state "
                "is missing",
                data={
                    "ticket_key": ticket_key,
                    "run_plan_id": run_plan_id,
                    "run_plan_step_id": run_plan_step_id,
                    "next_operations": ["runPlan.checkConsistency"],
                },
            )
        if step.run_plan_id != plan.id:
            raise ValidationError(
                f"workflow-backed tracker ticket cannot {action} because its run-plan step "
                "belongs to a different run plan",
                data={
                    "ticket_key": ticket_key,
                    "run_plan_id": run_plan_id,
                    "run_plan_step_id": run_plan_step_id,
                    "step_run_plan_id": step.run_plan_id,
                    "next_operations": ["runPlan.get", "runPlan.checkConsistency"],
                },
            )
        return plan, step

    def _validate_workflow_ticket_can_be_created(
        self,
        *,
        key: str,
        plan: RunPlan,
        step: RunPlanStep,
    ) -> None:
        run = self._s.get(Run, plan.run_id) if plan.run_id is not None else None
        if plan.status not in TERMINAL_PLAN_STATUSES and (
            run is None or run.status not in TERMINAL_RUN_STATUSES
        ):
            return
        raise ValidationError(
            "workflow-backed tracker ticket cannot be created after its run plan is terminal",
            data={
                "ticket_key": key,
                "run_plan_id": plan.id,
                "run_id": plan.run_id,
                "run_plan_status": plan.status.value,
                "run_status": run.status.value if run is not None else None,
                "step_id": step.step_id,
                "run_plan_step_id": step.id,
                "next_operations": ["runPlan.get", "runPlan.checkConsistency"],
            },
        )

    def _validate_workflow_ticket_status_authority(
        self,
        *,
        ticket_key: str,
        requested_status: TrackerItemStatus,
        plan: RunPlan,
        step: RunPlanStep,
        is_mirror: bool,
        action: str,
    ) -> None:
        plan_id = int(plan.id or 0)
        if is_mirror:
            raise ValidationError(
                "workflow step mirror ticket status is controlled by runPlan.*",
                data={
                    "ticket_key": ticket_key,
                    "run_plan_id": plan_id,
                    "step_id": step.step_id,
                    "run_plan_step_id": step.id,
                    "requested_status": requested_status.value,
                    "next_operations": ["runPlan.claimStep", "runPlan.recordStep"],
                },
            )
        return

    @staticmethod
    def _workflow_task_run_plan_id(task: TrackerTask) -> int | None:
        source_json = task.source_json if isinstance(task.source_json, dict) else {}
        raw = source_json.get("run_plan_id")
        if isinstance(raw, int):
            return raw
        if task.source_kind == TrackerSourceKind.WORKFLOW and task.key.startswith("workflow-"):
            try:
                return int(task.key.removeprefix("workflow-"))
            except ValueError:
                return None
        return None

    def _validate_task_patch_fields(self, patch_json: dict[str, Any]) -> None:
        self._validate_patch_fields(patch_json, allowed=_TASK_PATCH_FIELDS, entity_kind="task")

    def _validate_ticket_patch_fields(self, patch_json: dict[str, Any]) -> None:
        self._validate_patch_fields(patch_json, allowed=_TICKET_PATCH_FIELDS, entity_kind="ticket")

    @staticmethod
    def _validate_correction_intent(context: dict[str, Any] | None) -> None:
        try:
            TrackerCorrectionIntent.from_context(context)
        except PydanticValidationError as error:
            raise ValidationError(
                "Invalid context_json.correction candidate intent", data={"errors": str(error)}
            ) from error

    def _validate_patch_fields(
        self,
        patch_json: dict[str, Any],
        *,
        allowed: frozenset[str],
        entity_kind: str,
    ) -> None:
        unknown = sorted(set(patch_json) - allowed)
        if unknown:
            raise ValidationError(
                f"unsupported tracker {entity_kind} patch fields: {', '.join(unknown)}",
                data={"fields": unknown, "entity_kind": entity_kind},
            )

    def _sync_task_status(
        self,
        task: TrackerTask,
        *,
        now: datetime,
        old_column: BoardColumn | None = None,
        lifecycle_changed: bool = True,
    ) -> None:
        # Late process observations can change board placement but must not
        # undo an explicit terminal decision or a subsequent reopen.
        if not lifecycle_changed:
            if old_column is not None:
                self._record_task_board_entry(task, old_column)
            return
        tickets = list(self._s.exec(select(TrackerTicket).where(TrackerTicket.task_id == task.id)))
        if not tickets:
            return
        if self._sync_workflow_task_status(task, now=now, old_column=old_column):
            return
        # Ticket aggregation is also a task lifecycle producer. Preserve its
        # before/after state in the existing revision feed, in this transaction.
        # A shallow row copy avoids serializing prompts on unchanged updates.
        previous = task.model_copy()
        old = task.status
        if (
            task.metadata_json
            and task.metadata_json.get("rejected") is True
            and all(ticket.status in TERMINAL_TRACKER_STATUSES for ticket in tickets)
        ):
            task.status = TrackerItemStatus.ABORTED
            task.completed_at = task.completed_at if old == task.status else now
            task.lane_key = "done"
        elif all(ticket.status == TrackerItemStatus.COMPLETE for ticket in tickets):
            task.status = TrackerItemStatus.COMPLETE
            task.completed_at = task.completed_at if old == task.status else now
            task.lane_key = "done"
        elif all(ticket.status == TrackerItemStatus.ABORTED for ticket in tickets):
            task.status = TrackerItemStatus.ABORTED
            task.completed_at = task.completed_at if old == task.status else now
            task.lane_key = "done"
        elif all(ticket.status == TrackerItemStatus.FAILED for ticket in tickets):
            task.status = TrackerItemStatus.FAILED
            task.completed_at = task.completed_at if old == task.status else now
            task.lane_key = "done"
        elif all(ticket.status == TrackerItemStatus.SKIPPED for ticket in tickets):
            task.status = TrackerItemStatus.SKIPPED
            task.completed_at = task.completed_at if old == task.status else now
            task.lane_key = "done"
        elif all(ticket.status == TrackerItemStatus.DEFERRED for ticket in tickets):
            task.status = TrackerItemStatus.DEFERRED
            task.completed_at = task.completed_at if old == task.status else now
            task.lane_key = "done"
        elif all(ticket.status in TERMINAL_TRACKER_STATUSES for ticket in tickets):
            if any(ticket.status == TrackerItemStatus.ABORTED for ticket in tickets):
                task.status = TrackerItemStatus.ABORTED
            elif any(ticket.status == TrackerItemStatus.FAILED for ticket in tickets):
                task.status = TrackerItemStatus.FAILED
            elif any(ticket.status == TrackerItemStatus.DEFERRED for ticket in tickets):
                task.status = TrackerItemStatus.DEFERRED
            elif any(ticket.status == TrackerItemStatus.SKIPPED for ticket in tickets):
                task.status = TrackerItemStatus.SKIPPED
            else:
                task.status = TrackerItemStatus.COMPLETE
            task.completed_at = task.completed_at if old == task.status else now
            task.lane_key = "done"
        elif any(
            ticket.status in (TrackerItemStatus.IN_PROGRESS, *TERMINAL_TRACKER_STATUSES)
            for ticket in tickets
        ):
            task.status = TrackerItemStatus.IN_PROGRESS
            task.started_at = task.started_at or now
            task.completed_at = None
        else:
            task.status = TrackerItemStatus.NOT_STARTED
            task.completed_at = None
        if task.status != old:
            task.updated_at = now
            self._s.add(task)
            self._record_tracker_task_status_event(
                task,
                old,
                task.status,
                reason="tracker.sync_task_status",
                old_column=old_column,
            )
            tracker = self._s.get(TaskTracker, task.tracker_id)
            if tracker is None:
                raise NotFoundError("tracker not found")
            self._record_revision(
                tracker,
                actor="system",
                change_kind="update",
                entity_kind="task",
                entity_id=task.id,
                entity_key=task.key,
                summary=f"Aggregated task {task.key} status.",
                before_json=self._task_snapshot(previous),
                after_json=self._task_snapshot(task),
                commit=False,
            )
        elif old_column is not None:
            self._record_task_board_entry(task, old_column)

    def _sync_workflow_task_status(
        self, task: TrackerTask, *, now: datetime, old_column: BoardColumn | None = None
    ) -> bool:
        run_plan_id = self._workflow_task_run_plan_id(task)
        if run_plan_id is None:
            return False
        plan = self._s.get(RunPlan, run_plan_id)
        if plan is None:
            return False

        old = task.status
        if plan.status == RunPlanStatus.DRAFT:
            task.status = TrackerItemStatus.NOT_STARTED
            task.completed_at = None
        elif plan.status == RunPlanStatus.STARTED:
            task.status = TrackerItemStatus.IN_PROGRESS
            task.started_at = task.started_at or now
            task.completed_at = None
        elif plan.status == RunPlanStatus.COMPLETED:
            task.status = TrackerItemStatus.COMPLETE
            task.completed_at = task.completed_at if old == task.status else now
            task.lane_key = "done"
        elif plan.status == RunPlanStatus.FAILED:
            task.status = TrackerItemStatus.FAILED
            task.completed_at = task.completed_at if old == task.status else now
            task.lane_key = "done"
        elif plan.status == RunPlanStatus.ABORTED:
            task.status = TrackerItemStatus.ABORTED
            task.completed_at = task.completed_at if old == task.status else now
            task.lane_key = "done"
        else:
            task.status = TrackerItemStatus.NOT_STARTED
            task.completed_at = None

        if task.status != old:
            task.updated_at = now
            self._s.add(task)
            self._record_tracker_task_status_event(
                task,
                old,
                task.status,
                reason="tracker.sync_workflow_task_status",
                old_column=old_column,
            )
        elif old_column is not None:
            self._record_task_board_entry(task, old_column)
        return True

    def _next_task_position(
        self, tracker_id: int | None, status: TrackerItemStatus = TrackerItemStatus.NOT_STARTED
    ) -> int:
        return next_task_position(self._s, _required_id(tracker_id, "tracker"), status)

    def _next_ticket_position(self, task_id: int | None) -> int:
        task_id = _required_id(task_id, "task")
        rows = list(self._s.exec(select(TrackerTicket).where(TrackerTicket.task_id == task_id)))
        return max((row.order_index for row in rows), default=-1) + 1

    def _ticket_rows_for_task(self, task_id: int | None) -> list[TrackerTicket]:
        task_id = _required_id(task_id, "task")
        return list(
            self._s.exec(
                select(TrackerTicket)
                .where(TrackerTicket.task_id == task_id)
                .order_by(col(TrackerTicket.order_index))
            )
        )

    def _record_revision(
        self,
        tracker: TaskTracker,
        *,
        actor: str | None,
        change_kind: str,
        entity_kind: str,
        entity_id: int | None,
        entity_key: str | None,
        summary: str,
        before_json: dict[str, Any] | None = None,
        after_json: dict[str, Any] | None = None,
        patch_json: dict[str, Any] | None = None,
        metadata_json: dict[str, Any] | None = None,
        commit: bool = False,
    ) -> None:
        now = _utcnow()
        # Parallel task jobs can hold the same old ORM revision. Allocate from
        # the database row, in the entity mutation's transaction, rather than
        # incrementing either session's stale value. Flush other tracker fields
        # first and mark the returned fields clean so a later flush cannot undo it.
        self._s.flush()
        revision = self._s.execute(
            update(TaskTracker)
            .where(col(TaskTracker.id) == _required_id(tracker.id, "tracker"))
            .values(rev=col(TaskTracker.rev) + 1, updated_at=now)
            .returning(col(TaskTracker.rev))
            .execution_options(synchronize_session=False)
        ).scalar_one()
        set_committed_value(tracker, "rev", revision)
        set_committed_value(tracker, "updated_at", now)
        self._s.add(
            TrackerRevision(
                tracker_id=_required_id(tracker.id, "tracker"),
                project_id=tracker.project_id,
                rev=tracker.rev,
                actor=actor,
                change_kind=change_kind,
                entity_kind=entity_kind,
                entity_id=entity_id,
                entity_key=entity_key,
                summary=summary,
                before_json=redact_secrets(before_json) if before_json is not None else None,
                after_json=redact_secrets(after_json) if after_json is not None else None,
                patch_json=redact_secrets(_jsonable(patch_json))
                if patch_json is not None
                else None,
                metadata_json=redact_secrets(metadata_json) if metadata_json is not None else None,
                created_at=now,
            )
        )
        if commit:
            self._s.commit()
        else:
            self._s.flush()


__all__ = [
    "TrackerMutationMixin",
]
