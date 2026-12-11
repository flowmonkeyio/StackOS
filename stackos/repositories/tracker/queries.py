# mypy: disable-error-code=attr-defined
"""Tracker read/query helpers and response shaping."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date
from typing import (
    Any,
    Literal,
    overload,
)

from sqlalchemy import and_, false, or_, true
from sqlalchemy import select as sa_select
from sqlmodel import (
    col,
    select,
)

from stackos.db.json_expressions import json_is_object
from stackos.db.models import (
    Project,
    RunPlan,
    RunPlanStatus,
    RunPlanStep,
    RunPlanStepStatus,
    TaskTracker,
    TaskTrackerLane,
    TaskTrackerPriority,
    TrackerItemStatus,
    TrackerRevision,
    TrackerSourceKind,
    TrackerTask,
    TrackerTicket,
    TrackerTicketDependency,
    TrackerTicketKind,
    TrackerTicketLink,
    TrackerTicketReference,
)
from stackos.host_mcp.service import active_execution
from stackos.repositories.base import (
    NotFoundError,
    Page,
    ValidationError,
    cursor_paginate,
)
from stackos.repositories.tracker.agent_stats import (
    ReceiptProjection,
    query_agent_stats,
    query_task_agent_stats,
    query_ticket_agent_stats,
)
from stackos.repositories.tracker.board import task_columns
from stackos.repositories.tracker.counts import query_ticket_counts
from stackos.repositories.tracker.schema import (
    ActiveExecutionOut,
    ActiveTaskOut,
    ActiveTaskProjectOut,
    ActiveTasksOut,
    TaskDeliveryStateOut,
    TrackerAgentStatsOut,
    TrackerBriefOut,
    TrackerChangedOut,
    TrackerHistoryOut,
    TrackerLaneOut,
    TrackerLinkOut,
    TrackerMetricDemand,
    TrackerNextOut,
    TrackerNotificationChangesOut,
    TrackerPriorityOut,
    TrackerReferenceOut,
    TrackerSearchOut,
    TrackerSnapshotOut,
    TrackerStatusOut,
    TrackerSummaryOut,
    TrackerTaskOut,
    TrackerTaskTicketSummaryOut,
    TrackerTicketCountsOut,
    TrackerTicketOut,
    TrackerTicketSummaryOut,
    TrackerUsageDemand,
    TrackerVerifyOut,
    TrackerWorkflowHandoffOut,
    WorkDurationOut,
)
from stackos.repositories.tracker.utils import (
    ACTIVATES_DEPENDENCY_TYPE,
    DEFAULT_TRACKER_KEY,
    TERMINAL_TRACKER_STATUSES,
    _is_closed_tracker_scope,
    _is_dependency_satisfied,
    _is_terminal_tracker_status,
    _required_id,
    _utcnow,
)
from stackos.repositories.tracker.workflow import workflow_step_ticket_key
from stackos.repositories.tracker.workflow_graph_analysis import (
    bypassing_workflow_gate_children,
    dependency_path_exists,
    is_workflow_gate_child,
    terminal_workflow_children,
)


def _execution_out(
    project_id: int, task_key: str, ticket_key: str | None = None
) -> ActiveExecutionOut | None:
    execution = active_execution(project_id, task_key, ticket_key)
    return ActiveExecutionOut.model_validate(execution) if execution else None


class TrackerQueryMixin:
    """Tracker read/query helpers and response shaping."""

    def active_tasks(
        self, *, project_id: int | None = None, limit: int = 100, after_id: int | None = None
    ) -> ActiveTasksOut:
        """Bounded Home membership with the same batched facts as the task index."""
        from stackos.repositories.project_access import project_owner_filter
        from stackos.repositories.projects import ProjectRepository
        from stackos.repositories.tracker.agent_stats import usage_read_token

        if project_id is not None:
            ProjectRepository(self._target).require_available(project_id)
        owner_filter = project_owner_filter(self._target)
        read_token = usage_read_token(self._target, project_id)
        rows = list(
            self._s.exec(
                select(TrackerTask, Project)
                .join(TaskTracker, col(TaskTracker.id) == col(TrackerTask.tracker_id))
                .join(Project, col(Project.id) == col(TrackerTask.project_id))
                .where(
                    col(TaskTracker.key) == DEFAULT_TRACKER_KEY,
                    col(TrackerTask.status) == TrackerItemStatus.IN_PROGRESS,
                    col(TrackerTask.id) > after_id if after_id is not None else true(),
                    col(Project.id) == project_id
                    if project_id is not None
                    else col(Project.is_active).is_(True),
                    owner_filter if owner_filter is not True else true(),
                    col(Project.cleanup_json).is_(None)
                    | ~json_is_object(self._s, Project.cleanup_json),
                )
                .order_by(col(TrackerTask.id))
                .limit(limit + 1)
            ).all()
        )
        more = len(rows) > limit
        rows = rows[:limit]
        facts = self._task_out_many(
            None, [task for task, _project in rows], include_ticket_summary=True
        )
        items = [
            ActiveTaskOut.model_validate(
                {
                    **task.model_dump(),
                    "project": ActiveTaskProjectOut.model_validate(project),
                    "delivery": TaskDeliveryStateOut.from_metadata(task.metadata_json),
                }
            )
            for task, (_row, project) in zip(facts, rows, strict=True)
        ]
        return ActiveTasksOut(
            read_token=read_token,
            scope="project" if project_id is not None else "global",
            project_id=project_id,
            as_of=_utcnow(),
            items=items,
            next_cursor=items[-1].id if more else None,
        )

    def agent_stats(
        self,
        *,
        project_id: int,
        group_by: Literal["agent", "model", "agent_model"] = "agent_model",
        start_date: date | None = None,
        end_date: date | None = None,
        timezone: str = "UTC",
    ) -> TrackerAgentStatsOut:
        self._require_project(project_id)
        return query_agent_stats(
            self._target,
            project_id=project_id,
            group_by=group_by,
            start_date=start_date,
            end_date=end_date,
            timezone=timezone,
        )

    def agent_stats_all(
        self,
        *,
        is_active: bool | None = True,
        group_by: Literal["agent", "model", "agent_model"] = "agent_model",
        start_date: date | None = None,
        end_date: date | None = None,
        timezone: str = "UTC",
    ) -> TrackerAgentStatsOut:
        return query_agent_stats(
            self._target,
            is_active=is_active,
            group_by=group_by,
            start_date=start_date,
            end_date=end_date,
            timezone=timezone,
        )

    def ticket_counts(self, *, project_id: int) -> TrackerTicketCountsOut:
        self._tracker_or_none(project_id=project_id)
        return query_ticket_counts(self._target, project_id=project_id)

    def ticket_counts_all(self, *, is_active: bool | None = True) -> TrackerTicketCountsOut:
        return query_ticket_counts(self._target, is_active=is_active)

    def status(self, *, project_id: int) -> TrackerStatusOut:
        tracker = self._tracker_or_none(project_id=project_id)
        if tracker is None:
            return TrackerStatusOut(
                tracker=self._empty_tracker_out(project_id=project_id),
                task_counts=self._count_statuses([]),
                ticket_counts=self._count_statuses([]),
                blocked_ticket_count=0,
                ready_ticket_count=0,
                in_progress_ticket_count=0,
                rev=0,
            )
        tasks = self._task_rows(tracker.id)
        tickets = self._ticket_rows(tracker.id)
        blocked_ticket_ids, ready_ticket_ids = self._ticket_activity_sets(tasks, tickets)
        return TrackerStatusOut(
            tracker=self._tracker_out(tracker),
            task_counts=self._count_statuses([task.status for task in tasks]),
            ticket_counts=self._count_statuses([ticket.status for ticket in tickets]),
            blocked_ticket_count=len(blocked_ticket_ids),
            ready_ticket_count=len(ready_ticket_ids),
            in_progress_ticket_count=sum(
                1 for ticket in tickets if ticket.status == TrackerItemStatus.IN_PROGRESS
            ),
            rev=tracker.rev,
        )

    def get(
        self,
        *,
        project_id: int,
        statuses: list[TrackerItemStatus] | None = None,
        task_statuses: list[TrackerItemStatus] | None = None,
        task_key: str | None = None,
        ticket_keys: list[str] | None = None,
        ticket_ids: list[int] | None = None,
        block_state: Literal["blocked", "open"] | None = None,
        dependency_ticket_key: str | None = None,
        workflow_key: str | None = None,
        run_plan_id: int | None = None,
        assignee: str | None = None,
        include_graph: bool = True,
        task_index_only: bool = False,
        projection: Literal["full", "ui"] = "full",
        metric_demand: TrackerMetricDemand | None = None,
    ) -> TrackerSnapshotOut:
        if projection == "ui":
            from stackos.repositories.tracker.ui_projection import ui_snapshot

            if any(
                (
                    statuses,
                    ticket_keys,
                    ticket_ids,
                    block_state,
                    dependency_ticket_key,
                    run_plan_id,
                    assignee,
                )
            ):
                raise ValidationError(
                    "UI discovery uses task scope; filter its complete lightweight facts"
                )
            if task_index_only and include_graph:
                raise ValidationError("task_index_only requires include_graph=false")
            return ui_snapshot(
                self,
                project_id=project_id,
                task_key=task_key,
                task_statuses=task_statuses,
                workflow_key=workflow_key,
                include_graph=include_graph,
                task_index_only=task_index_only,
                demand=metric_demand or TrackerMetricDemand(),
            )
        if projection != "full" or metric_demand is not None:
            raise ValidationError("metric_demand requires projection=ui")
        if task_index_only:
            if include_graph:
                raise ValidationError("task_index_only requires include_graph=false")
            ticket_filters = {
                "statuses": statuses,
                "ticket_keys": ticket_keys,
                "ticket_ids": ticket_ids,
                "block_state": block_state,
                "dependency_ticket_key": dependency_ticket_key,
                "run_plan_id": run_plan_id,
                "assignee": assignee,
            }
            unsupported = [key for key, value in ticket_filters.items() if value]
            if unsupported:
                raise ValidationError(
                    "task_index_only does not support ticket-scoped filters",
                    data={"unsupported_filters": unsupported},
                )
        tracker = self._tracker_or_none(project_id=project_id)
        if tracker is None:
            return TrackerSnapshotOut(
                tracker=self._empty_tracker_out(project_id=project_id),
                lanes=self._default_lane_out(),
                priorities=self._default_priority_out(),
                tasks=[],
                tickets=[],
                dependencies=[],
                links=[],
                graph=self._graph_out([], [], [], []) if include_graph else None,
            )
        task_status_set = set(task_statuses or [])
        if task_key is not None:
            task = self._task_by_key(tracker.id, task_key)
            tasks = [task] if not task_status_set or task.status in task_status_set else []
        else:
            tasks = self._task_rows(tracker.id, statuses=task_status_set)
        if workflow_key is not None:
            tasks = [
                task
                for task in tasks
                if (task.source_json or {}).get("template_key") == workflow_key
                or (task.source_json or {}).get("run_plan_key") == workflow_key
            ]
        if task_index_only:
            task_out = self._task_out_many(tracker.id, tasks, include_ticket_summary=True)
            return TrackerSnapshotOut(
                tracker=self._tracker_out(tracker),
                lanes=self._lane_out(tracker.id),
                priorities=self._priority_out(tracker.id),
                tasks=task_out,
                tickets=[],
                dependencies=[],
                links=[],
                graph=None,
            )

        related_ids: set[int | None] = set()
        if dependency_ticket_key is not None:
            focus = self._ticket_by_key(tracker.id, dependency_ticket_key)
            related_ids.add(focus.id)
            related_ids.update(
                dep.depends_on_ticket_id for dep in self._dependency_rows_for_ticket(focus.id)
            )
            related_ids.update(dep.ticket_id for dep in self._dependent_rows_for_ticket(focus.id))

        if task_key is not None:
            tickets = self._ticket_rows_for_task_ids(
                tracker.id,
                {task.id for task in tasks if task.id is not None},
            )
        elif dependency_ticket_key is not None:
            tickets = self._ticket_rows_filtered(
                tracker.id,
                ticket_ids={ticket_id for ticket_id in related_ids if ticket_id is not None},
            )
        else:
            tickets = self._ticket_rows_filtered(
                tracker.id,
                statuses=set(statuses or []),
                ticket_keys={str(key) for key in ticket_keys or []},
                ticket_ids=set(ticket_ids or []),
                run_plan_id=run_plan_id,
                assignee=assignee,
            )
        if ticket_keys:
            key_set = {str(key) for key in ticket_keys}
            tickets = [ticket for ticket in tickets if ticket.key in key_set]
            task_ids = {ticket.task_id for ticket in tickets}
            tasks = [task for task in tasks if task.id in task_ids]
        if ticket_ids:
            id_set = set(ticket_ids)
            tickets = [ticket for ticket in tickets if ticket.id in id_set]
            task_ids = {ticket.task_id for ticket in tickets}
            tasks = [task for task in tasks if task.id in task_ids]
        if dependency_ticket_key is not None:
            tickets = [ticket for ticket in tickets if ticket.id in related_ids]
            task_ids = {ticket.task_id for ticket in tickets}
            tasks = [task for task in tasks if task.id in task_ids]
        if statuses:
            status_set = set(statuses)
            tickets = [ticket for ticket in tickets if ticket.status in status_set]
            task_ids = {ticket.task_id for ticket in tickets}
            tasks = [task for task in tasks if task.id in task_ids or task.status in status_set]
        if block_state:
            want_blocked = block_state == "blocked"
            blocked_ticket_ids, _ready_ticket_ids = self._ticket_activity_sets(
                self._task_rows(tracker.id),
                tickets,
            )
            tickets = [
                ticket for ticket in tickets if ((ticket.id in blocked_ticket_ids) == want_blocked)
            ]
            task_ids = {ticket.task_id for ticket in tickets}
            tasks = [task for task in tasks if task.id in task_ids]
        if workflow_key is not None:
            task_ids = {task.id for task in tasks if task.id is not None}
            tickets = [ticket for ticket in tickets if ticket.task_id in task_ids]
        if run_plan_id is not None:
            tickets = [ticket for ticket in tickets if ticket.run_plan_id == run_plan_id]
            task_ids = {ticket.task_id for ticket in tickets}
            tasks = [task for task in tasks if task.id in task_ids]
        if assignee is not None:
            tickets = [ticket for ticket in tickets if ticket.assignee == assignee]
            task_ids = {ticket.task_id for ticket in tickets}
            tasks = [task for task in tasks if task.id in task_ids]

        receipt_projection = ReceiptProjection(self._s)
        task_out = self._task_out_many(tracker.id, tasks, projection=receipt_projection)
        ticket_out = self._ticket_out_many(tickets, projection=receipt_projection)
        dependencies = self._dependency_out_for_tickets(tickets)
        links = self._link_out_for_scope(
            tracker.id,
            {task.id for task in tasks},
            {ticket.id for ticket in tickets},
        )
        graph = (
            self._graph_out(task_out, ticket_out, dependencies, links) if include_graph else None
        )
        return TrackerSnapshotOut(
            tracker=self._tracker_out(tracker),
            lanes=self._lane_out(tracker.id),
            priorities=self._priority_out(tracker.id),
            tasks=task_out,
            tickets=ticket_out,
            dependencies=dependencies,
            links=links,
            graph=graph,
        )

    def next(
        self,
        *,
        project_id: int,
        limit: int = 5,
        assignee: str | None = None,
        include_blocked: bool = True,
        task_key: str | None = None,
        pending_only: bool = False,
        parent_ticket_key: str | None = None,
    ) -> TrackerNextOut:
        tracker = self._tracker_or_none(project_id=project_id)
        if tracker is None:
            return TrackerNextOut(
                tickets=[],
                blocked=[],
                explanation="No tracker work exists for this project yet.",
            )
        tickets = self._ticket_rows(tracker.id)
        if task_key is not None:
            task = self._task_by_key(tracker.id, task_key)
            tickets = [ticket for ticket in tickets if ticket.task_id == task.id]
        if pending_only:
            tickets = [
                ticket for ticket in tickets if ticket.status == TrackerItemStatus.NOT_STARTED
            ]
        if parent_ticket_key is not None:
            parent = self._ticket_by_key(tracker.id, parent_ticket_key)
            tickets = [
                ticket
                for ticket in tickets
                if ticket.parent_ticket_id == parent.id and ticket.kind != TrackerTicketKind.GROUP
            ]
        if assignee is not None:
            tickets = [ticket for ticket in tickets if ticket.assignee in {None, assignee}]
        ready = self._ready_ticket_rows(tracker.id, tickets=tickets)
        ready = sorted(
            ready,
            key=lambda ticket: (
                self._priority_rank(tracker.id, ticket.priority_key),
                ticket.order_index,
                ticket.id or 0,
            ),
        )[: max(1, min(limit, 50))]
        blocked = []
        if include_blocked:
            blocked = [
                ticket
                for ticket in tickets
                if ticket.status not in TERMINAL_TRACKER_STATUSES
                and ticket.key not in {item.key for item in ready}
                and self._ticket_blocks_active_work(tracker.id, ticket)
            ][: max(1, min(limit, 50))]
        return TrackerNextOut(
            tickets=self._ticket_out_many(ready),
            blocked=self._ticket_out_many(blocked),
            explanation=(
                "Ready tickets are non-terminal tickets without incomplete dependencies, "
                "ranked by priority then tracker order."
            ),
        )

    def blockers(self, *, project_id: int) -> TrackerNextOut:
        tracker = self._tracker_or_none(project_id=project_id)
        if tracker is None:
            return TrackerNextOut(
                tickets=[],
                blocked=[],
                explanation="No tracker work exists for this project yet.",
            )
        tickets = [
            ticket
            for ticket in self._ticket_rows(tracker.id)
            if self._ticket_blocks_active_work(tracker.id, ticket)
        ]
        return TrackerNextOut(
            tickets=[],
            blocked=self._ticket_out_many(tickets),
            explanation=(
                "Blocked tickets have an explicit blocker_reason or incomplete dependencies."
            ),
        )

    def brief(self, *, project_id: int, ticket_key: str) -> TrackerBriefOut:
        tracker = self._tracker_or_none(project_id=project_id)
        if tracker is None:
            raise NotFoundError("tracker ticket not found", data={"ticket_key": ticket_key})
        ticket = self._ticket_by_key(tracker.id, ticket_key)
        task = self._s.get(TrackerTask, ticket.task_id)
        if task is None:
            raise NotFoundError("ticket task not found", data={"ticket_key": ticket.key})
        dependencies = [
            self._s.get(TrackerTicket, dep.depends_on_ticket_id)
            for dep in self._dependency_rows_for_ticket(ticket.id)
        ]
        dependents = [
            self._s.get(TrackerTicket, dep.ticket_id)
            for dep in self._dependent_rows_for_ticket(ticket.id)
        ]
        return TrackerBriefOut(
            ticket=self._ticket_out(ticket),
            task=self._task_out(task),
            dependencies=self._ticket_out_many([item for item in dependencies if item is not None]),
            dependents=self._ticket_out_many([item for item in dependents if item is not None]),
            references=[
                TrackerReferenceOut.model_validate(row)
                for row in self._reference_rows_for_ticket(ticket.id)
            ],
            links=[
                TrackerLinkOut.model_validate(row) for row in self._link_rows_for_ticket(ticket.id)
            ],
            workflow_handoff=self._workflow_handoff(ticket),
            suggested_next_actions=self._suggest_next_actions(ticket),
        )

    def verify(self, *, project_id: int, ticket_key: str) -> TrackerVerifyOut:
        brief = self.brief(project_id=project_id, ticket_key=ticket_key)
        ticket = brief.ticket
        ticket_row = self._ticket_by_key(ticket.tracker_id, ticket.key)
        checks: list[dict[str, Any]] = []
        if (
            ticket.status in TERMINAL_TRACKER_STATUSES
            and ticket.status != TrackerItemStatus.COMPLETE
        ):
            checks.append(
                {
                    "key": "ticket-open-or-complete",
                    "passed": False,
                    "detail": self._terminal_reopen_detail(ticket),
                }
            )
        checks.append(
            {
                "key": "dependencies-complete",
                "passed": not self._blocked_by_incomplete(ticket_row.tracker_id, ticket_row),
                "detail": "All blocking dependencies are complete and activation edges are active.",
            }
        )
        checks.append(
            {
                "key": "definition-of-done-present",
                "passed": bool(ticket.definition_of_done_json),
                "detail": "Ticket has definition_of_done_json for verification.",
            }
        )
        checks.append(
            {
                "key": "no-open-blocker",
                "passed": ticket.blocker_reason is None,
                "detail": "Ticket has no explicit blocker_reason.",
            }
        )
        checks.extend(self._workflow_graph_checks(ticket_row))
        return TrackerVerifyOut(
            ticket=ticket,
            ready=all(item["passed"] for item in checks),
            checks=checks,
            suggested_next_actions=self._suggest_next_actions_raw(ticket, checks),
        )

    def _workflow_graph_checks(self, ticket: TrackerTicket) -> list[dict[str, Any]]:
        if ticket.run_plan_id is None or ticket.run_plan_step_id is None:
            return []
        checks: list[dict[str, Any]] = []
        parent = (
            self._s.get(TrackerTicket, ticket.parent_ticket_id)
            if ticket.parent_ticket_id is not None
            else None
        )
        if (
            parent is not None
            and parent.run_plan_id == ticket.run_plan_id
            and parent.run_plan_step_id == ticket.run_plan_step_id
        ):
            siblings = self._workflow_child_rows(parent)
            if not _is_closed_tracker_scope(parent.status, [child.status for child in siblings]):
                directly_bridged = [
                    child.key
                    for child in siblings
                    if self._ticket_depends_on(
                        child,
                        parent,
                        dependency_type=ACTIVATES_DEPENDENCY_TYPE,
                    )
                ]
                checks.append(
                    {
                        "key": "workflow-step-child-bridge",
                        "passed": bool(directly_bridged),
                        "detail": (
                            "Workflow-backed child tickets need an execution dependency bridge: "
                            f"the first executable child under {parent.key} must depend on "
                            f"{parent.key}. Passing run_plan_id and step_id is "
                            "attachment/provenance only; update child ticket status and "
                            "evidence with tracker.updateTicket."
                        ),
                    }
                )
                scope_ids = {item.id for item in siblings if item.id is not None}
                if parent.id is not None:
                    scope_ids.add(parent.id)
                checks.append(
                    {
                        "key": "workflow-child-reachable-from-step",
                        "passed": self._dependency_path_exists(
                            source_ticket=parent,
                            target_ticket=ticket,
                            scope_ids=scope_ids,
                        ),
                        "detail": (
                            f"Attached workflow child {ticket.key} must be reachable from "
                            f"workflow step ticket {parent.key} through dependency edges; "
                            "otherwise it can become ready outside the workflow spine."
                        ),
                    }
                )
                declared_lanes = self._workflow_gate_lane_keys(siblings)
                bypassing_gate_children = self._workflow_bypassing_gate_child_keys(
                    siblings, declared_lanes=declared_lanes
                )
                declared_lane = declared_lanes.get(
                    _required_id(ticket.id, "ticket"), ticket.lane_key
                )
                ticket_is_gate_child = is_workflow_gate_child(
                    lane_key=declared_lane,
                )
                if ticket_is_gate_child or ticket.key in bypassing_gate_children:
                    checks.append(
                        {
                            "key": "workflow-child-gate-contained",
                            "passed": ticket.key not in bypassing_gate_children,
                            "detail": (
                                f"Workflow child {ticket.key} declares gate lane "
                                f"{declared_lane}. "
                                "It must be downstream of every sibling "
                                f"delivery child under {parent.key}, not ready beside it."
                            ),
                        }
                    )
        if ticket.parent_ticket_id is None:
            children = self._workflow_child_rows(ticket)
            if children:
                open_children = [
                    child.key for child in children if not _is_terminal_tracker_status(child.status)
                ]
                if not _is_closed_tracker_scope(
                    ticket.status,
                    [child.status for child in children],
                ):
                    directly_bridged = [
                        child.key
                        for child in children
                        if self._ticket_depends_on(
                            child,
                            ticket,
                            dependency_type=ACTIVATES_DEPENDENCY_TYPE,
                        )
                    ]
                    checks.append(
                        {
                            "key": "workflow-step-child-bridge",
                            "passed": bool(directly_bridged),
                            "detail": (
                                "Workflow-backed child tickets need an execution dependency "
                                "bridge: "
                                f"the first executable child under {ticket.key} must depend on "
                                f"{ticket.key}. Passing run_plan_id and step_id is "
                                "attachment/provenance only; update child ticket status and "
                                "evidence with tracker.updateTicket."
                            ),
                        }
                    )
                    scope_ids = {item.id for item in children if item.id is not None}
                    if ticket.id is not None:
                        scope_ids.add(ticket.id)
                    unreachable_children = [
                        child.key
                        for child in children
                        if not self._dependency_path_exists(
                            source_ticket=ticket,
                            target_ticket=child,
                            scope_ids=scope_ids,
                        )
                    ]
                    checks.append(
                        {
                            "key": "workflow-step-children-reachable",
                            "passed": not unreachable_children,
                            "detail": (
                                f"Workflow step ticket {ticket.key} has child ticket(s) outside "
                                f"the dependency spine: {', '.join(unreachable_children)}."
                            ),
                        }
                    )
                    checks.append(
                        {
                            "key": "workflow-step-open-children",
                            "passed": not open_children,
                            "detail": (
                                f"Workflow step ticket {ticket.key} is not ready for closeout "
                                "while attached child tickets remain open: "
                                f"{', '.join(open_children)}."
                            ),
                        }
                    )
                    bypassing_gate_children = self._workflow_bypassing_gate_child_keys(children)
                    checks.append(
                        {
                            "key": "workflow-step-gate-children-contained",
                            "passed": not bypassing_gate_children,
                            "detail": (
                                f"Workflow step ticket {ticket.key} has verification/docs/signoff/"
                                "release child ticket(s) that can bypass delivery work: "
                                f"{', '.join(bypassing_gate_children)}."
                            ),
                        }
                    )
            dependency_ids = {
                dep.depends_on_ticket_id for dep in self._dependency_rows_for_ticket(ticket.id)
            }
            if not _is_terminal_tracker_status(ticket.status):
                for prior_step in self._workflow_step_dependencies(ticket):
                    terminal_children = self._terminal_workflow_child_rows(prior_step)
                    if not terminal_children:
                        continue
                    missing = [
                        child.key for child in terminal_children if child.id not in dependency_ids
                    ]
                    checks.append(
                        {
                            "key": "workflow-next-step-terminal-children",
                            "passed": not missing,
                            "detail": (
                                f"Workflow step ticket {ticket.key} must depend on terminal child "
                                f"ticket(s) from prior step {prior_step.key}: {', '.join(missing)}."
                            ),
                        }
                    )
        return checks

    def _workflow_child_rows(self, step_ticket: TrackerTicket) -> list[TrackerTicket]:
        if step_ticket.id is None:
            return []
        return list(
            self._s.exec(
                select(TrackerTicket)
                .where(
                    TrackerTicket.tracker_id == step_ticket.tracker_id,
                    TrackerTicket.parent_ticket_id == step_ticket.id,
                )
                .order_by(col(TrackerTicket.order_index).asc(), col(TrackerTicket.id).asc())
            )
        )

    def _terminal_workflow_child_rows(self, step_ticket: TrackerTicket) -> list[TrackerTicket]:
        children = self._workflow_child_rows(step_ticket)
        child_ids = [child.id for child in children if child.id is not None]
        dependency_edges = self._workflow_dependency_edges(set(child_ids))
        terminal_child_ids = set(terminal_workflow_children(child_ids, dependency_edges))
        return [child for child in children if child.id in terminal_child_ids]

    def _workflow_step_dependencies(self, ticket: TrackerTicket) -> list[TrackerTicket]:
        rows: list[TrackerTicket] = []
        for dep in self._dependency_rows_for_ticket(ticket.id):
            dependency = self._s.get(TrackerTicket, dep.depends_on_ticket_id)
            if (
                dependency is not None
                and dependency.run_plan_id == ticket.run_plan_id
                and dependency.run_plan_step_id is not None
                and dependency.parent_ticket_id is None
            ):
                rows.append(dependency)
        return rows

    def _workflow_gate_lane_keys(
        self, tickets: Sequence[TrackerTicket | TrackerTicketOut]
    ) -> dict[int, str]:
        """Recover declarations hidden by the terminal/requeued display lane.

        Revisions are the existing provenance owner. Read only lane values for
        the requested tickets, in one query, rather than copying role state into
        metadata or loading completion evidence from historical snapshots.
        """
        lanes = {ticket.id: ticket.lane_key for ticket in tickets if ticket.id is not None}
        unresolved = {ticket_id for ticket_id, lane in lanes.items() if lane == "done"}
        if not unresolved:
            return lanes
        revisions = self._s.execute(
            sa_select(
                col(TrackerRevision.entity_id),
                col(TrackerRevision.change_kind),
                col(TrackerRevision.patch_json)["lane_key"].as_string(),
                col(TrackerRevision.after_json)["lane_key"].as_string(),
                col(TrackerRevision.before_json)["lane_key"].as_string(),
            )
            .where(
                col(TrackerRevision.entity_kind) == "ticket",
                col(TrackerRevision.entity_id).in_(unresolved),
                col(TrackerRevision.project_id).in_({ticket.project_id for ticket in tickets}),
            )
            .order_by(col(TrackerRevision.id).desc())
        )
        for ticket_id, change_kind, patch_lane, after_lane, before_lane in revisions:
            if ticket_id not in unresolved:
                continue
            for lane in (patch_lane, after_lane, before_lane):
                if isinstance(lane, str) and lane and lane != "done":
                    lanes[ticket_id] = lane
                    unresolved.remove(ticket_id)
                    break
            if change_kind in {"create", "list-create"}:
                # A legacy creation may have lost its declaration. Do not reach
                # past this entity's birth into an older reused numeric ID.
                unresolved.discard(ticket_id)
            if not unresolved:
                break
        return lanes

    def _workflow_bypassing_gate_child_keys(
        self,
        children: list[TrackerTicket],
        *,
        declared_lanes: dict[int, str] | None = None,
    ) -> list[str]:
        if declared_lanes is None:
            declared_lanes = self._workflow_gate_lane_keys(children)
        children_by_id = {child.id: child for child in children if child.id is not None}
        child_ids = list(children_by_id)
        gate_child_ids = {
            child_id
            for child_id, child in children_by_id.items()
            if is_workflow_gate_child(
                lane_key=declared_lanes.get(child_id, child.lane_key),
            )
        }
        bypassing_ids = bypassing_workflow_gate_children(
            child_ids,
            gate_child_ids,
            self._workflow_dependency_edges(set(child_ids)),
            unknown_child_nodes={
                child_id for child_id in child_ids if declared_lanes.get(child_id) == "done"
            },
        )
        return [children_by_id[child_id].key for child_id in bypassing_ids]

    def _ticket_depends_on(
        self,
        ticket: TrackerTicket,
        dependency_ticket: TrackerTicket,
        *,
        dependency_type: str | None = None,
    ) -> bool:
        return any(
            dep.depends_on_ticket_id == dependency_ticket.id
            and (dependency_type is None or dep.dependency_type == dependency_type)
            for dep in self._dependency_rows_for_ticket(ticket.id)
        )

    def _dependency_path_exists(
        self,
        *,
        source_ticket: TrackerTicket,
        target_ticket: TrackerTicket,
        scope_ids: set[int],
    ) -> bool:
        if source_ticket.id is None or target_ticket.id is None:
            return False
        return dependency_path_exists(
            source_ticket.id,
            target_ticket.id,
            self._workflow_dependency_edges(scope_ids),
        )

    def _workflow_dependency_edges(self, scope_ids: set[int]) -> set[tuple[int, int]]:
        if not scope_ids:
            return set()
        rows = self._s.exec(
            select(TrackerTicketDependency).where(
                col(TrackerTicketDependency.depends_on_ticket_id).in_(scope_ids),
                col(TrackerTicketDependency.ticket_id).in_(scope_ids),
            )
        )
        return {
            (row.depends_on_ticket_id, row.ticket_id)
            for row in rows
            if row.depends_on_ticket_id is not None and row.ticket_id is not None
        }

    def history(
        self,
        *,
        project_id: int,
        limit: int | None = None,
        after_id: int | None = None,
    ) -> Page[TrackerHistoryOut]:
        tracker = self._tracker_or_none(project_id=project_id)
        if tracker is None:
            return Page(items=[], next_cursor=None, total_estimate=0)
        stmt = select(TrackerRevision).where(TrackerRevision.tracker_id == tracker.id)
        return cursor_paginate(
            self._s,
            stmt,
            id_col=TrackerRevision.id,
            limit=limit,
            after_id=after_id,
            converter=TrackerHistoryOut.model_validate,
        )

    def changed(
        self,
        *,
        project_id: int,
        since_rev: int | None = None,
        limit: int = 50,
        projection: Literal["full", "notifications"] = "full",
    ) -> TrackerChangedOut | TrackerNotificationChangesOut:
        tracker = self._tracker_or_none(project_id=project_id)
        if projection == "notifications":
            from stackos.repositories.tracker.notification_changes import notification_changes

            return notification_changes(
                self._s,
                tracker,
                project_id=project_id,
                since_rev=since_rev,
                limit=limit,
            )
        if tracker is None:
            return TrackerChangedOut(since_rev=since_rev, current_rev=0, changes=[])
        stmt = select(TrackerRevision).where(TrackerRevision.tracker_id == tracker.id)
        if since_rev is not None:
            stmt = stmt.where(TrackerRevision.rev > since_rev)
        stmt = stmt.order_by(col(TrackerRevision.rev).asc()).limit(max(1, min(limit, 200)))
        rows = list(self._s.exec(stmt))
        return TrackerChangedOut(
            since_rev=since_rev,
            current_rev=tracker.rev,
            changes=[TrackerHistoryOut.model_validate(row) for row in rows],
        )

    def search(
        self,
        *,
        project_id: int,
        query: str,
        limit: int = 20,
    ) -> TrackerSearchOut:
        needle = f"%{query.strip()}%"
        if not query.strip():
            raise ValidationError("query is required")
        tracker = self._tracker_or_none(project_id=project_id)
        if tracker is None:
            return TrackerSearchOut(
                project_id=project_id,
                query=query.strip(),
                tasks=[],
                tickets=[],
                task_count=0,
                ticket_count=0,
            )
        tasks = list(
            self._s.exec(
                select(TrackerTask)
                .where(
                    TrackerTask.tracker_id == tracker.id,
                    or_(
                        col(TrackerTask.key).like(needle),
                        col(TrackerTask.title).like(needle),
                        col(TrackerTask.goal).like(needle),
                        col(TrackerTask.description).like(needle),
                    ),
                )
                .limit(max(1, min(limit, 100)))
            )
        )
        tickets = list(
            self._s.exec(
                select(TrackerTicket)
                .where(
                    TrackerTicket.tracker_id == tracker.id,
                    or_(
                        col(TrackerTicket.key).like(needle),
                        col(TrackerTicket.title).like(needle),
                        col(TrackerTicket.goal).like(needle),
                        col(TrackerTicket.outcome).like(needle),
                    ),
                )
                .limit(max(1, min(limit, 100)))
            )
        )
        projection = ReceiptProjection(self._s)
        task_out = self._task_out_many(tracker.id, tasks, projection=projection)
        ticket_out = self._ticket_out_many(tickets, projection=projection)
        return TrackerSearchOut(
            project_id=project_id,
            query=query.strip(),
            tasks=task_out,
            tickets=ticket_out,
            task_count=len(task_out),
            ticket_count=len(ticket_out),
        )

    def _tracker_out(self, row: TaskTracker) -> TrackerSummaryOut:
        return TrackerSummaryOut.model_validate(row)

    def _lane_out(self, tracker_id: int | None) -> list[TrackerLaneOut]:
        tracker_id = _required_id(tracker_id, "tracker")
        return [
            TrackerLaneOut.model_validate(row)
            for row in self._s.exec(
                select(TaskTrackerLane)
                .where(TaskTrackerLane.tracker_id == tracker_id)
                .order_by(col(TaskTrackerLane.position).asc())
            )
        ]

    def _priority_out(self, tracker_id: int | None) -> list[TrackerPriorityOut]:
        tracker_id = _required_id(tracker_id, "tracker")
        return [
            TrackerPriorityOut.model_validate(row)
            for row in self._s.exec(
                select(TaskTrackerPriority)
                .where(TaskTrackerPriority.tracker_id == tracker_id)
                .order_by(col(TaskTrackerPriority.position).asc())
            )
        ]

    def _task_out(self, row: TrackerTask) -> TrackerTaskOut:
        return self._task_out_many(row.tracker_id, [row])[0]

    def _task_out_many(
        self,
        tracker_id: int | None,
        rows: list[TrackerTask],
        *,
        include_ticket_summary: bool = False,
        projection: ReceiptProjection | None = None,
    ) -> list[TrackerTaskOut]:
        summaries = self._task_ticket_summaries(tracker_id, rows) if include_ticket_summary else {}
        projection = projection or ReceiptProjection(self._s)
        projection.load(
            task_ids={row.id for row in rows if row.id is not None},
            tracker_id=tracker_id,
        )
        columns = task_columns(self._s, rows, projection=projection)
        durations: dict[int, WorkDurationOut] = {}
        metrics = query_task_agent_stats(
            self._s,
            tracker_id=tracker_id,
            task_ids={row.id for row in rows if row.id is not None},
            work_durations=durations,
            task_keys={row.id: row.key for row in rows if row.id is not None},
            projection=projection,
        )
        return [
            TrackerTaskOut.model_validate(row).model_copy(
                update={
                    "board_column": columns[row.id],
                    "ticket_summary": summaries.get(row.id),
                    "agent_stats": metrics.get(_required_id(row.id, "task")),
                    "work_duration": durations.get(_required_id(row.id, "task")),
                    "active_execution": _execution_out(row.project_id, row.key),
                }
            )
            for row in rows
        ]

    def _task_ticket_summaries(
        self,
        tracker_id: int | None,
        tasks: list[TrackerTask],
    ) -> dict[int | None, TrackerTaskTicketSummaryOut]:
        task_ids = {task.id for task in tasks if task.id is not None}
        if not task_ids:
            return {}

        rows = list(
            self._s.exec(
                # SQLAlchemy's select stubs stop at six explicit columns.
                sa_select(  # type: ignore[call-overload]
                    TrackerTicket.id,
                    TrackerTicket.task_id,
                    TrackerTicket.status,
                    TrackerTicket.blocker_reason,
                    TrackerTicket.assignee,
                    TrackerTicket.key,
                    TrackerTicket.title,
                ).where(
                    TrackerTicket.tracker_id == tracker_id if tracker_id is not None else true(),
                    col(TrackerTicket.task_id).in_(task_ids),
                )
            )
        )
        status_by_ticket_id = {row.id: row.status for row in rows if row.id is not None}
        title_by_ticket_id = {row.id: row.title for row in rows if row.id is not None}
        open_ticket_ids = {
            row.id
            for row in rows
            if row.id is not None and row.status not in TERMINAL_TRACKER_STATUSES
        }
        incomplete_dependency_ticket_ids: set[int] = set()
        prerequisite_titles: dict[int, set[str]] = {}
        if open_ticket_ids:
            dependencies = list(
                self._s.exec(
                    select(TrackerTicketDependency).where(
                        col(TrackerTicketDependency.ticket_id).in_(open_ticket_ids)
                    )
                )
            )
            missing_dependency_ids = {
                dependency.depends_on_ticket_id
                for dependency in dependencies
                if dependency.depends_on_ticket_id not in status_by_ticket_id
            }
            if missing_dependency_ids:
                dependency_status_rows = list(
                    self._s.exec(
                        select(TrackerTicket.id, TrackerTicket.status, TrackerTicket.title).where(
                            col(TrackerTicket.id).in_(missing_dependency_ids)
                        )
                    )
                )
                status_by_ticket_id.update(
                    {row.id: row.status for row in dependency_status_rows if row.id is not None}
                )
                title_by_ticket_id.update(
                    {row.id: row.title for row in dependency_status_rows if row.id is not None}
                )
            incomplete_dependency_ticket_ids = {
                dependency.ticket_id
                for dependency in dependencies
                if (
                    status_by_ticket_id.get(dependency.depends_on_ticket_id) is not None
                    and not _is_dependency_satisfied(
                        dependency.dependency_type,
                        status_by_ticket_id[dependency.depends_on_ticket_id],
                    )
                )
            }
            for dependency in dependencies:
                prerequisite_id = dependency.depends_on_ticket_id
                if prerequisite_id in status_by_ticket_id and not _is_dependency_satisfied(
                    dependency.dependency_type, status_by_ticket_id[prerequisite_id]
                ):
                    prerequisite_titles.setdefault(dependency.ticket_id, set()).add(
                        title_by_ticket_id[prerequisite_id]
                    )

        rows_by_task: dict[int, list[Any]] = {task_id: [] for task_id in task_ids}
        for row in rows:
            rows_by_task.setdefault(row.task_id, []).append(row)
        task_status_by_id = {task.id: task.status for task in tasks}
        summaries: dict[int | None, TrackerTaskTicketSummaryOut] = {}
        for task_id in task_ids:
            task_tickets = rows_by_task.get(task_id, [])
            status_counts = self._count_statuses([row.status for row in task_tickets])
            terminal_count = sum(
                status_counts.get(status.value, 0) for status in TERMINAL_TRACKER_STATUSES
            )
            task_status = task_status_by_id.get(task_id)
            task_is_terminal = task_status is not None and _is_terminal_tracker_status(task_status)
            open_tickets = [
                row for row in task_tickets if row.status not in TERMINAL_TRACKER_STATUSES
            ]
            waiting_titles = (
                sorted(
                    {
                        title
                        for row in open_tickets
                        for title in prerequisite_titles.get(row.id, set())
                    }
                )
                if not task_is_terminal
                and open_tickets
                and all(row.id in incomplete_dependency_ticket_ids for row in open_tickets)
                else []
            )
            blocked_count = sum(
                1
                for row in task_tickets
                if not task_is_terminal
                and row.status not in TERMINAL_TRACKER_STATUSES
                and bool(
                    row.blocker_reason
                    or (row.id is not None and row.id in incomplete_dependency_ticket_ids)
                )
            )
            assignees = sorted(
                {row.assignee for row in task_tickets if isinstance(row.assignee, str)}
            )
            search_text = " ".join(
                " ".join(value for value in (row.key, row.title, row.assignee or "") if value)
                for row in task_tickets
            )
            summaries[task_id] = TrackerTaskTicketSummaryOut(
                total_count=len(task_tickets),
                terminal_count=terminal_count,
                in_progress_count=status_counts.get(TrackerItemStatus.IN_PROGRESS.value, 0),
                blocked_count=blocked_count,
                blocked_by_titles=waiting_titles,
                status_counts=status_counts,
                assignees=assignees,
                search_text=search_text,
            )
        return summaries

    def _ticket_out(self, row: TrackerTicket) -> TrackerTicketOut:
        task = self._s.get(TrackerTask, row.task_id)
        parent = self._s.get(TrackerTicket, row.parent_ticket_id) if row.parent_ticket_id else None
        dependencies = self._dependency_rows_for_ticket(row.id)
        dependency_keys = [
            item.key
            for item in [
                self._s.get(TrackerTicket, dep.depends_on_ticket_id) for dep in dependencies
            ]
            if item is not None
        ]
        blocked_by = []
        blocked_by_titles = []
        for dependency in dependencies:
            item = self._s.get(TrackerTicket, dependency.depends_on_ticket_id)
            if item is not None and not _is_dependency_satisfied(
                dependency.dependency_type,
                item.status,
            ):
                blocked_by.append(item.key)
                blocked_by_titles.append(item.title)
        base = TrackerTicketOut.model_validate(row).model_dump(
            exclude={
                "task_key",
                "parent_ticket_key",
                "dependency_keys",
                "blocked_by",
                "blocked_by_titles",
                "reference_count",
                "link_count",
                "agent_stats",
                "active_execution",
                "work_duration",
            }
        )
        durations: dict[int, WorkDurationOut] = {}
        metrics = query_ticket_agent_stats(
            self._s, ticket_ids={_required_id(row.id, "ticket")}, work_durations=durations
        )
        return TrackerTicketOut(
            **base,
            work_duration=durations[_required_id(row.id, "ticket")],
            agent_stats=metrics[_required_id(row.id, "ticket")],
            active_execution=_execution_out(row.project_id, task.key, row.key) if task else None,
            task_key=task.key if task is not None else "",
            parent_ticket_key=parent.key if parent is not None else None,
            dependency_keys=dependency_keys,
            blocked_by=blocked_by,
            blocked_by_titles=blocked_by_titles,
            reference_count=len(self._reference_rows_for_ticket(row.id)),
            link_count=len(self._link_rows_for_ticket(row.id)),
        )

    @overload
    def _ticket_out_many(
        self,
        rows: list[TrackerTicket],
        *,
        projection: ReceiptProjection | None = None,
        summary: Literal[False] = False,
        metric_ticket_ids: set[int] | None = None,
    ) -> list[TrackerTicketOut]: ...

    @overload
    def _ticket_out_many(
        self,
        rows: list[TrackerTicket],
        *,
        projection: ReceiptProjection | None = None,
        summary: Literal[True],
        metric_ticket_ids: set[int] | None = None,
    ) -> list[TrackerTicketSummaryOut]: ...

    def _ticket_out_many(
        self,
        rows: list[TrackerTicket],
        *,
        projection: ReceiptProjection | None = None,
        summary: bool = False,
        metric_ticket_ids: set[int] | None = None,
    ) -> list[TrackerTicketOut] | list[TrackerTicketSummaryOut]:
        ticket_ids = {row.id for row in rows if row.id is not None}
        if not ticket_ids:
            return []
        durations: dict[int, WorkDurationOut] = {}
        metrics = query_ticket_agent_stats(
            self._s,
            ticket_ids=ticket_ids if metric_ticket_ids is None else metric_ticket_ids,
            work_durations=durations,
            projection=projection,
        )

        dependencies = list(
            self._s.exec(
                select(TrackerTicketDependency).where(
                    col(TrackerTicketDependency.ticket_id).in_(ticket_ids)
                )
            )
        )
        related_ticket_ids = {
            related_id
            for row in rows
            for related_id in (row.id, row.parent_ticket_id)
            if related_id is not None
        }
        related_ticket_ids.update(dependency.depends_on_ticket_id for dependency in dependencies)
        from sqlalchemy.orm import load_only

        related_query = select(TrackerTicket).where(col(TrackerTicket.id).in_(related_ticket_ids))
        if summary:
            related_query = related_query.options(
                load_only(
                    *[getattr(TrackerTicket, name) for name in ("id", "key", "title", "status")],
                )
            )
        related_tickets = list(self._s.exec(related_query))
        tickets_by_id = {ticket.id: ticket for ticket in related_tickets if ticket.id is not None}
        task_ids = {row.task_id for row in rows}
        tasks_by_id = {
            task.id: task
            for task in self._s.exec(
                select(TrackerTask)
                .where(col(TrackerTask.id).in_(task_ids))
                .options(load_only(*[getattr(TrackerTask, name) for name in ("id", "key")]))
            )
            if task.id is not None
        }
        dependencies_by_ticket_id: dict[int, list[TrackerTicketDependency]] = {}
        for dependency in dependencies:
            dependencies_by_ticket_id.setdefault(dependency.ticket_id, []).append(dependency)

        reference_counts: dict[int, int] = {}
        for reference in self._s.exec(
            select(TrackerTicketReference.ticket_id).where(
                col(TrackerTicketReference.ticket_id).in_(ticket_ids)
            )
        ):
            reference_counts[reference] = reference_counts.get(reference, 0) + 1
        link_counts: dict[int, int] = {}
        for link_ticket_id in self._s.exec(
            select(TrackerTicketLink.ticket_id).where(
                col(TrackerTicketLink.ticket_id).in_(ticket_ids)
            )
        ):
            if link_ticket_id is not None:
                link_counts[link_ticket_id] = link_counts.get(link_ticket_id, 0) + 1

        output: list[Any] = []
        for row in rows:
            row_dependencies = dependencies_by_ticket_id.get(row.id or 0, [])
            dependency_tickets = [
                tickets_by_id.get(dependency.depends_on_ticket_id)
                for dependency in row_dependencies
            ]
            task = tasks_by_id.get(row.task_id)
            parent = tickets_by_id.get(row.parent_ticket_id)
            model = TrackerTicketSummaryOut if summary else TrackerTicketOut
            source = (
                {
                    name: getattr(row, name)
                    for name in model.model_fields
                    if name in TrackerTicket.model_fields and not name.endswith("_json")
                }
                if summary
                else row
            )
            base = model.model_validate(source, from_attributes=True).model_dump(
                exclude={
                    "task_key",
                    "parent_ticket_key",
                    "dependency_keys",
                    "blocked_by",
                    "blocked_by_titles",
                    "reference_count",
                    "link_count",
                    "agent_stats",
                    "active_execution",
                    "work_duration",
                }
            )
            output.append(
                model(
                    **base,
                    active_execution=_execution_out(row.project_id, task.key, row.key)
                    if task and (metric_ticket_ids is None or row.id in metric_ticket_ids)
                    else None,
                    agent_stats=metrics.get(_required_id(row.id, "ticket")),
                    work_duration=durations.get(_required_id(row.id, "ticket")),
                    task_key=task.key if task is not None else "",
                    parent_ticket_key=parent.key if parent is not None else None,
                    dependency_keys=[
                        ticket.key for ticket in dependency_tickets if ticket is not None
                    ],
                    blocked_by=[
                        ticket.key
                        for dependency, ticket in zip(
                            row_dependencies,
                            dependency_tickets,
                            strict=True,
                        )
                        if ticket is not None
                        and not _is_dependency_satisfied(
                            dependency.dependency_type,
                            ticket.status,
                        )
                    ],
                    blocked_by_titles=[
                        ticket.title
                        for dependency, ticket in zip(
                            row_dependencies, dependency_tickets, strict=True
                        )
                        if ticket is not None
                        and not _is_dependency_satisfied(dependency.dependency_type, ticket.status)
                    ],
                    reference_count=reference_counts.get(row.id or 0, 0),
                    link_count=link_counts.get(row.id or 0, 0),
                )
            )
        return output

    def _task_rows(
        self,
        tracker_id: int | None,
        *,
        statuses: set[TrackerItemStatus] | None = None,
    ) -> list[TrackerTask]:
        tracker_id = _required_id(tracker_id, "tracker")
        statement = select(TrackerTask).where(TrackerTask.tracker_id == tracker_id)
        if statuses:
            statement = statement.where(col(TrackerTask.status).in_(statuses))
        return list(
            self._s.exec(
                statement.order_by(
                    col(TrackerTask.order_index).asc(),
                    col(TrackerTask.id).asc(),
                )
            )
        )

    def _ticket_rows(self, tracker_id: int | None) -> list[TrackerTicket]:
        return self._ticket_rows_filtered(tracker_id)

    def _ticket_rows_filtered(
        self,
        tracker_id: int | None,
        *,
        statuses: set[TrackerItemStatus] | None = None,
        task_ids: set[int] | None = None,
        ticket_keys: set[str] | None = None,
        ticket_ids: set[int] | None = None,
        run_plan_id: int | None = None,
        assignee: str | None = None,
    ) -> list[TrackerTicket]:
        tracker_id = _required_id(tracker_id, "tracker")
        statement = select(TrackerTicket).where(TrackerTicket.tracker_id == tracker_id)
        if statuses:
            statement = statement.where(col(TrackerTicket.status).in_(statuses))
        if task_ids:
            statement = statement.where(col(TrackerTicket.task_id).in_(task_ids))
        if ticket_keys:
            statement = statement.where(col(TrackerTicket.key).in_(ticket_keys))
        if ticket_ids:
            statement = statement.where(col(TrackerTicket.id).in_(ticket_ids))
        if run_plan_id is not None:
            statement = statement.where(TrackerTicket.run_plan_id == run_plan_id)
        if assignee is not None:
            statement = statement.where(TrackerTicket.assignee == assignee)
        return list(
            self._s.exec(
                statement.order_by(
                    col(TrackerTicket.order_index).asc(),
                    col(TrackerTicket.id).asc(),
                )
            )
        )

    def _ticket_rows_for_task_ids(
        self,
        tracker_id: int | None,
        task_ids: set[int],
    ) -> list[TrackerTicket]:
        tracker_id = _required_id(tracker_id, "tracker")
        if not task_ids:
            return []
        return self._ticket_rows_filtered(tracker_id, task_ids=task_ids)

    def _ticket_rows_for_run_plan(
        self, tracker_id: int | None, run_plan_id: int
    ) -> list[TrackerTicket]:
        tracker_id = _required_id(tracker_id, "tracker")
        return list(
            self._s.exec(
                select(TrackerTicket).where(
                    TrackerTicket.tracker_id == tracker_id,
                    TrackerTicket.run_plan_id == run_plan_id,
                )
            )
        )

    @overload
    def _task_by_key(
        self,
        tracker_id: int | None,
        key: str,
        *,
        missing_ok: Literal[False] = False,
    ) -> TrackerTask: ...

    @overload
    def _task_by_key(
        self,
        tracker_id: int | None,
        key: str,
        *,
        missing_ok: Literal[True],
    ) -> TrackerTask | None: ...

    def _task_by_key(
        self,
        tracker_id: int | None,
        key: str,
        *,
        missing_ok: bool = False,
    ) -> TrackerTask | None:
        tracker_id = _required_id(tracker_id, "tracker")
        row = self._s.exec(
            select(TrackerTask).where(TrackerTask.tracker_id == tracker_id, TrackerTask.key == key)
        ).first()
        if row is None and not missing_ok:
            raise NotFoundError("tracker task not found", data={"task_key": key})
        return row

    @overload
    def _ticket_by_key(
        self,
        tracker_id: int | None,
        key: str | None,
        *,
        missing_ok: Literal[False] = False,
    ) -> TrackerTicket: ...

    @overload
    def _ticket_by_key(
        self,
        tracker_id: int | None,
        key: str | None,
        *,
        missing_ok: Literal[True],
    ) -> TrackerTicket | None: ...

    def _ticket_by_key(
        self,
        tracker_id: int | None,
        key: str | None,
        *,
        missing_ok: bool = False,
    ) -> TrackerTicket | None:
        tracker_id = _required_id(tracker_id, "tracker")
        if key is None:
            if missing_ok:
                return None
            raise ValidationError("ticket_key is required")
        row = self._s.exec(
            select(TrackerTicket).where(
                TrackerTicket.tracker_id == tracker_id,
                TrackerTicket.key == key,
            )
        ).first()
        if row is None and not missing_ok:
            raise NotFoundError("tracker ticket not found", data={"ticket_key": key})
        return row

    def workflow_step_ticket_context(
        self,
        *,
        project_id: int,
        run_plan_id: int,
        step_id: str,
    ) -> dict[str, Any]:
        tracker = self.ensure_tracker(project_id=project_id)
        plan = self._s.get(RunPlan, run_plan_id)
        if plan is None or plan.project_id != project_id:
            raise NotFoundError(
                "run plan not found in project",
                data={"project_id": project_id, "run_plan_id": run_plan_id},
            )
        step = self._s.exec(
            select(RunPlanStep).where(
                RunPlanStep.run_plan_id == run_plan_id,
                RunPlanStep.step_id == step_id,
            )
        ).first()
        if step is None:
            raise NotFoundError(
                "run-plan step not found",
                data={"run_plan_id": run_plan_id, "step_id": step_id},
            )
        task_key = f"workflow-{run_plan_id}"
        task = self._task_by_key(tracker.id, task_key, missing_ok=True)
        if task is None:
            raise NotFoundError(
                "workflow tracker task not found; create the run plan first",
                data={"run_plan_id": run_plan_id, "task_key": task_key},
            )
        ticket = self._ticket_for_step(tracker.id, run_plan_id, step_id)
        if ticket is None:
            raise NotFoundError(
                "workflow step ticket not found; create the run plan first",
                data={"run_plan_id": run_plan_id, "step_id": step_id},
            )
        return {
            "task_key": task.key,
            "parent_ticket_key": ticket.key,
            "run_plan_id": plan.id,
            "run_plan_key": plan.key,
            "run_plan_step_id": step.id,
            "step_id": step.step_id,
            "template_key": plan.template_key,
            "run_plan_status": plan.status,
            "step_status": step.status,
        }

    def _ticket_for_step(
        self,
        tracker_id: int | None,
        run_plan_id: int,
        step_id: str,
    ) -> TrackerTicket | None:
        tracker_id = _required_id(tracker_id, "tracker")
        step = self._s.exec(
            select(RunPlanStep).where(
                RunPlanStep.run_plan_id == run_plan_id,
                RunPlanStep.step_id == step_id,
            )
        ).first()
        if step is None:
            return None
        expected_key = workflow_step_ticket_key(run_plan_id, step.step_id)
        ticket = self._ticket_by_key(tracker_id, expected_key, missing_ok=True)
        if ticket is not None and ticket.run_plan_step_id == step.id:
            return ticket
        return self._s.exec(
            select(TrackerTicket).where(
                TrackerTicket.tracker_id == tracker_id,
                TrackerTicket.run_plan_id == run_plan_id,
                TrackerTicket.run_plan_step_id == step.id,
                col(TrackerTicket.parent_ticket_id).is_(None),
            )
        ).first()

    def _ready_ticket_rows(
        self,
        tracker_id: int | None,
        *,
        tickets: list[TrackerTicket] | None = None,
        include_workflow: bool = False,
    ) -> list[TrackerTicket]:
        rows = tickets if tickets is not None else self._ticket_rows(tracker_id)
        return [
            ticket
            for ticket in rows
            if ticket.status not in TERMINAL_TRACKER_STATUSES
            and (include_workflow or not self._is_workflow_step_mirror_ticket(ticket))
            and not self._ticket_task_is_terminal(ticket)
            and not ticket.blocker_reason
            and not self._blocked_by_incomplete(tracker_id, ticket)
        ]

    def delivery_ready(self, *, project_id: int, task_key: str) -> list[TrackerTicketOut]:
        """Task automation uses the same dependency truth, including workflow mirrors."""
        tracker = self.ensure_tracker(project_id=project_id)
        task = self._task_by_key(tracker.id, task_key)
        rows = [row for row in self._ticket_rows(tracker.id) if row.task_id == task.id]
        ready = self._ready_ticket_rows(tracker.id, tickets=rows, include_workflow=True)
        ready.sort(
            key=lambda row: (
                self._priority_rank(tracker.id, row.priority_key),
                row.order_index,
                row.id or 0,
            )
        )
        return self._ticket_out_many(ready)

    def _is_workflow_step_mirror_ticket(self, ticket: TrackerTicket) -> bool:
        return (
            ticket.source_kind == TrackerSourceKind.WORKFLOW
            and ticket.parent_ticket_id is None
            and ticket.run_plan_id is not None
            and ticket.run_plan_step_id is not None
        )

    def _ticket_activity_sets(
        self,
        tasks: list[TrackerTask],
        tickets: list[TrackerTicket],
    ) -> tuple[set[int], set[int]]:
        """Return blocked and ready ticket ids without per-ticket relation queries."""
        task_status_by_id = {task.id: task.status for task in tasks}
        status_by_ticket_id = {
            ticket.id: ticket.status for ticket in tickets if ticket.id is not None
        }
        active_ticket_ids = {
            ticket.id
            for ticket in tickets
            if ticket.id is not None
            and ticket.status not in TERMINAL_TRACKER_STATUSES
            and not self._is_workflow_step_mirror_ticket(ticket)
            and not _is_terminal_tracker_status(task_status_by_id.get(ticket.task_id, ""))
        }
        if not active_ticket_ids:
            return set(), set()

        dependencies = list(
            self._s.exec(
                select(TrackerTicketDependency).where(
                    col(TrackerTicketDependency.ticket_id).in_(active_ticket_ids)
                )
            )
        )
        missing_dependency_ids = {
            dependency.depends_on_ticket_id
            for dependency in dependencies
            if dependency.depends_on_ticket_id not in status_by_ticket_id
        }
        if missing_dependency_ids:
            dependency_status_rows = self._s.exec(
                select(TrackerTicket.id, TrackerTicket.status).where(
                    col(TrackerTicket.id).in_(missing_dependency_ids)
                )
            )
            status_by_ticket_id.update(
                {row.id: row.status for row in dependency_status_rows if row.id is not None}
            )
        incomplete_dependency_ticket_ids = {
            dependency.ticket_id
            for dependency in dependencies
            if (
                status_by_ticket_id.get(dependency.depends_on_ticket_id) is not None
                and not _is_dependency_satisfied(
                    dependency.dependency_type,
                    status_by_ticket_id[dependency.depends_on_ticket_id],
                )
            )
        }
        ticket_by_id = {ticket.id: ticket for ticket in tickets if ticket.id is not None}
        blocked_ticket_ids = {
            ticket_id
            for ticket_id in active_ticket_ids
            if bool(
                ticket_by_id[ticket_id].blocker_reason
                or ticket_id in incomplete_dependency_ticket_ids
            )
        }
        return blocked_ticket_ids, active_ticket_ids - blocked_ticket_ids

    def _ticket_blocks_active_work(self, tracker_id: int | None, ticket: TrackerTicket) -> bool:
        if self._ticket_task_is_terminal(ticket):
            return False
        return ticket.status not in TERMINAL_TRACKER_STATUSES and bool(
            ticket.blocker_reason or self._blocked_by_incomplete(tracker_id, ticket)
        )

    def _ticket_task_is_terminal(self, ticket: TrackerTicket) -> bool:
        task = self._s.get(TrackerTask, ticket.task_id)
        return task is not None and _is_terminal_tracker_status(task.status)

    def _blocked_by_incomplete(self, tracker_id: int | None, ticket: TrackerTicket) -> list[str]:
        blockers: list[str] = []
        for dep in self._dependency_rows_for_ticket(ticket.id):
            dependency = self._s.get(TrackerTicket, dep.depends_on_ticket_id)
            if dependency is not None and not _is_dependency_satisfied(
                dep.dependency_type,
                dependency.status,
            ):
                blockers.append(dependency.key)
        return blockers

    def _priority_rank(self, tracker_id: int | None, key: str) -> int:
        tracker_id = _required_id(tracker_id, "tracker")
        row = self._s.exec(
            select(TaskTrackerPriority).where(
                TaskTrackerPriority.tracker_id == tracker_id,
                TaskTrackerPriority.key == key,
            )
        ).first()
        return row.rank if row is not None else 100

    def _task_snapshot(self, task: TrackerTask) -> dict[str, Any]:
        # Board membership needs invocation evidence, just like usage. History
        # retains source lifecycle/placement facts, not a projection of a bare row.
        return TrackerTaskOut.model_validate(task).model_dump(
            mode="json",
            exclude={"agent_stats", "active_execution", "work_duration", "board_column"},
        )

    def _ticket_snapshot(self, ticket: TrackerTicket) -> dict[str, Any]:
        return self._ticket_out(ticket).model_dump(
            mode="json", exclude={"agent_stats", "active_execution", "work_duration"}
        )

    def _count_statuses(self, statuses: list[TrackerItemStatus]) -> dict[str, int]:
        counts = {status.value: 0 for status in TrackerItemStatus}
        for status in statuses:
            counts[status.value] = counts.get(status.value, 0) + 1
        return counts

    def _suggest_next_actions(self, ticket: TrackerTicket) -> list[str]:
        checks = []
        if ticket.status == TrackerItemStatus.COMPLETE:
            return ["Review dependent tickets or start the next ready item."]
        if ticket.status in TERMINAL_TRACKER_STATUSES:
            return [self._terminal_reopen_detail(ticket)]
        blockers = self._blocked_by_incomplete(ticket.tracker_id, ticket)
        if blockers:
            checks.append(f"Complete dependencies first: {', '.join(blockers)}.")
        if ticket.blocker_reason:
            checks.append(f"Resolve blocker_reason: {ticket.blocker_reason}.")
        handoff = self._workflow_handoff(ticket)
        if handoff is not None and not checks:
            step_ref = handoff.step_id or str(ticket.run_plan_step_id or ticket.key)
            if "runPlan.claimStep" in handoff.next_operations:
                checks.append(
                    "Workflow ticket: inspect runPlan.get, claim the matching step "
                    f"{step_ref!r}, use the active step's allowed tools, then record "
                    "the step with runPlan.recordStep."
                )
            elif "runPlan.recordStep" in handoff.next_operations:
                checks.append(
                    "Workflow ticket: the matching run-plan step is already running; "
                    "continue with its active grants, then record the step with "
                    "runPlan.recordStep."
                )
            else:
                checks.append("Workflow ticket: inspect the run plan before changing state.")
        if not checks:
            checks.append("Claim or continue the ticket, then update status/outcome when done.")
        return checks

    def _workflow_handoff(self, ticket: TrackerTicket) -> TrackerWorkflowHandoffOut | None:
        source = dict(ticket.source_json or {})
        run_plan_id = ticket.run_plan_id or source.get("run_plan_id")
        if run_plan_id is None:
            return None
        try:
            run_plan_id_int = int(run_plan_id)
        except (TypeError, ValueError):
            return None
        step_id = source.get("step_id")
        if not isinstance(step_id, str) or not step_id:
            step_id = None
        run_plan_key = source.get("run_plan_key")
        if not isinstance(run_plan_key, str) or not run_plan_key:
            run_plan_key = None
        template_key = source.get("template_key")
        if not isinstance(template_key, str) or not template_key:
            template_key = None
        plan = self._s.get(RunPlan, run_plan_id_int)
        step: RunPlanStep | None = None
        if ticket.run_plan_step_id is not None:
            candidate_step = self._s.get(RunPlanStep, ticket.run_plan_step_id)
            if candidate_step is not None and candidate_step.run_plan_id == run_plan_id_int:
                step = candidate_step
        if step is None and step_id is not None:
            step = self._s.exec(
                select(RunPlanStep).where(
                    RunPlanStep.run_plan_id == run_plan_id_int,
                    RunPlanStep.step_id == step_id,
                )
            ).first()
        if step is not None and step_id is None:
            step_id = step.step_id
        if plan is not None:
            if run_plan_key is None:
                run_plan_key = plan.key
            if template_key is None:
                template_key = plan.template_key

        next_operations = ["runPlan.get"]
        notes = [
            "The tracker ticket is a navigation mirror; run-plan grants remain "
            "authoritative for workflow execution.",
        ]
        if plan is not None and plan.status == RunPlanStatus.DRAFT:
            next_operations.append("runPlan.start")
            notes.append("The run plan is still draft; start it before claiming a workflow step.")
        elif plan is not None and plan.status in {
            RunPlanStatus.COMPLETED,
            RunPlanStatus.FAILED,
            RunPlanStatus.ABORTED,
        }:
            next_operations.append("tracker.reopen")
            notes.append(
                f"The run plan is {plan.status.value}; use tracker.reopen for normal "
                "agent follow-up after closeout, or inspect before admin recovery."
            )
        elif ticket.status in TERMINAL_TRACKER_STATUSES:
            notes.append(
                f"The mirrored workflow ticket is {ticket.status.value}; inspect the run "
                "plan before reopening or recovering workflow execution."
            )
        elif step is not None and step.status == RunPlanStepStatus.PENDING:
            next_operations.extend(["runPlan.claimStep", "toolbox.describe", "runPlan.recordStep"])
            notes.append(
                "The run-plan step is pending; claim it to activate the frozen step grants."
            )
        elif step is not None and step.status == RunPlanStepStatus.RUNNING:
            next_operations.extend(["toolbox.describe", "runPlan.recordStep"])
            notes.append(
                "The run-plan step is already running; do not claim it again. Continue "
                "with the active grants and record the step when finished."
            )
        elif step is not None and step.status in {
            RunPlanStepStatus.SUCCESS,
            RunPlanStepStatus.FAILED,
            RunPlanStepStatus.SKIPPED,
            RunPlanStepStatus.BLOCKED,
        }:
            notes.append(
                f"The run-plan step is {step.status.value}; inspect the plan before "
                "choosing the next workflow action."
            )
        else:
            if ticket.run_id is None:
                next_operations.append("runPlan.start")
            next_operations.extend(["runPlan.claimStep", "toolbox.describe", "runPlan.recordStep"])
            notes.append(
                "Use the returned run_id/run_token from runPlan.start and the active "
                "step grants from runPlan.claimStep before calling step-gated tools."
            )
        return TrackerWorkflowHandoffOut(
            run_plan_id=run_plan_id_int,
            run_plan_step_id=ticket.run_plan_step_id,
            run_id=ticket.run_id,
            step_id=step_id,
            run_plan_key=run_plan_key,
            template_key=template_key,
            next_operations=next_operations,
            notes=notes,
        )

    def _suggest_next_actions_raw(
        self,
        ticket: TrackerTicketOut,
        checks: list[dict[str, Any]],
    ) -> list[str]:
        if ticket.status == TrackerItemStatus.COMPLETE:
            return ["Ticket is already complete. Review dependent tickets or audit evidence."]
        if ticket.status in TERMINAL_TRACKER_STATUSES:
            return [
                f"{self._terminal_reopen_detail(ticket)} Do not mark it complete from verification."
            ]
        failed = [item for item in checks if not item["passed"]]
        if not failed:
            return ["Ticket is verification-ready. Mark complete after final human/agent review."]
        return [str(item["detail"]) for item in failed]

    def default_tracker_revisions(self, project_ids: Sequence[int]) -> dict[int, int]:
        """Return default-tracker revision numbers for authorized projects."""
        from stackos.repositories.project_access import project_owner_filter

        if not project_ids:
            return {}
        return dict(
            self._s.exec(
                select(TaskTracker.project_id, TaskTracker.rev)
                .join(Project, col(TaskTracker.project_id) == col(Project.id))
                .where(
                    project_owner_filter(self._target),
                    TaskTracker.key == DEFAULT_TRACKER_KEY,
                    col(TaskTracker.project_id).in_(project_ids),
                )
            ).all()
        )

    def resolve_ui_demand_ids(self, demand: TrackerUsageDemand) -> tuple[set[int], set[int]]:
        """Resolve task and ticket IDs for a validated UI usage demand."""
        from stackos.repositories.project_access import project_owner_filter

        owner_scope = project_owner_filter(self._target)
        task_ids = (
            set(
                self._s.exec(
                    select(TrackerTask.id)
                    .join(TaskTracker, col(TaskTracker.id) == col(TrackerTask.tracker_id))
                    .join(Project, col(TrackerTask.project_id) == col(Project.id))
                    .where(
                        owner_scope,
                        TaskTracker.key == DEFAULT_TRACKER_KEY,
                        or_(
                            false(),
                            *[
                                (col(TrackerTask.project_id) == pid)
                                & col(TrackerTask.key).in_(requested.task_keys)
                                for pid, requested in demand.projects.items()
                            ],
                        ),
                    )
                )
            )
            if any(d.task_keys for d in demand.projects.values())
            else set()
        )
        ticket_ids = (
            set(
                self._s.exec(
                    select(TrackerTicket.id)
                    .join(TaskTracker, col(TaskTracker.id) == col(TrackerTicket.tracker_id))
                    .join(Project, col(TrackerTicket.project_id) == col(Project.id))
                    .where(
                        owner_scope,
                        TaskTracker.key == DEFAULT_TRACKER_KEY,
                        or_(
                            false(),
                            *[
                                (col(TrackerTicket.project_id) == pid)
                                & col(TrackerTicket.key).in_(requested.ticket_keys)
                                for pid, requested in demand.projects.items()
                            ],
                        ),
                    )
                )
            )
            if any(d.ticket_keys for d in demand.projects.values())
            else set()
        )
        return (
            {int(tid) for tid in task_ids if tid is not None},
            {int(tid) for tid in ticket_ids if tid is not None},
        )

    def list_default_tracker_task_ids(
        self, project_id: int, *, task_key: str | None = None
    ) -> dict[str, int]:
        """Return ``{task_key: task_id}`` for one authorized project's default tracker."""
        from stackos.repositories.project_access import require_project

        require_project(self._target, project_id)
        stmt = (
            select(TrackerTask.key, TrackerTask.id)
            .join(TaskTracker, col(TaskTracker.id) == col(TrackerTask.tracker_id))
            .where(
                TrackerTask.project_id == project_id,
                TaskTracker.key == DEFAULT_TRACKER_KEY,
            )
        )
        if task_key is not None:
            stmt = stmt.where(TrackerTask.key == task_key)
        return {str(key): int(tid) for key, tid in self._s.exec(stmt).all() if tid is not None}

    def list_matching_ticket_keys(
        self,
        project_id: int,
        *,
        task_ids: Iterable[int],
        ticket_keys: Iterable[str],
    ) -> set[str]:
        """Return ticket keys belonging to ``task_ids`` within an authorized project."""
        from stackos.repositories.project_access import require_project

        require_project(self._target, project_id)
        keys_list = list(ticket_keys)
        ids_list = list(task_ids)
        if not keys_list or not ids_list:
            return set()
        return set(
            self._s.exec(
                select(TrackerTicket.key).where(
                    TrackerTicket.project_id == project_id,
                    col(TrackerTicket.task_id).in_(ids_list),
                    col(TrackerTicket.key).in_(keys_list),
                )
            )
        )

    def list_peer_delivery_tasks(self, *, exclude_task_id: int) -> list[TrackerTask]:
        """Return tenant-scoped peer tasks carrying delivery metadata."""
        from stackos.repositories.project_access import project_owner_filter

        return list(
            self._s.exec(
                select(TrackerTask)
                .join(Project, col(TrackerTask.project_id) == col(Project.id))
                .where(
                    project_owner_filter(self._target),
                    TrackerTask.id != exclude_task_id,
                    col(TrackerTask.metadata_json).is_not(None),
                )
            ).all()
        )

    def list_active_delivery_directories(
        self,
        *,
        exclude_task_id: int,
        admission_id: str,
    ) -> list[str]:
        """Return active delivery working directories within the caller's tenant scope."""
        from stackos.repositories.project_access import project_owner_filter

        rows = self._s.exec(
            select(col(TrackerTask.metadata_json)["delivery"]["project_dir"].as_string())
            .join(Project, col(TrackerTask.project_id) == col(Project.id))
            .where(
                project_owner_filter(self._target),
                TrackerTask.id != exclude_task_id,
                or_(
                    col(TrackerTask.metadata_json)["delivery"]["status"]
                    .as_string()
                    .in_(("queued", "running")),
                    and_(
                        col(TrackerTask.metadata_json)["delivery"]["slot_reserved"]
                        .as_boolean()
                        .is_(True),
                        or_(
                            col(TrackerTask.metadata_json)["delivery"]["admission_id"].as_string()
                            == admission_id,
                            col(TrackerTask.metadata_json)["delivery"]["continuation_intent"][
                                "status"
                            ].as_string()
                            == "held",
                        ),
                    ),
                ),
            )
        ).all()
        return [path for path in rows if isinstance(path, str) and path]

    def _terminal_reopen_detail(self, ticket: TrackerTicket | TrackerTicketOut) -> str:
        if ticket.run_plan_id is not None:
            return (
                f"Ticket is {ticket.status.value}; use tracker.reopen for normal follow-up. "
                "Use runPlan.get or runPlan.checkConsistency before runPlan.recover only for "
                "system-recoverable workflow state."
            )
        return f"Ticket is {ticket.status.value}; reopen the ticket if work should continue."


__all__ = [
    "TrackerQueryMixin",
]
