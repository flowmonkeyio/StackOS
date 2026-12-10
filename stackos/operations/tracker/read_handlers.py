"""Read operation handlers for the tracker operation surface."""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

from starlette.concurrency import run_in_threadpool

from stackos.mcp.context import MCPContext
from stackos.mcp.streaming import ProgressEmitter
from stackos.operations.tracker.schemas import (
    TrackerActiveTasksAllInput,
    TrackerActiveTasksInput,
    TrackerAgentStatsAllInput,
    TrackerAgentStatsInput,
    TrackerChangedInput,
    TrackerGetInput,
    TrackerHistoryInput,
    TrackerNextInput,
    TrackerProjectInput,
    TrackerSearchInput,
    TrackerTaskActivityInput,
    TrackerTaskResultsInput,
    TrackerTicketCountsAllInput,
    TrackerTicketCountsInput,
    TrackerTicketInput,
)
from stackos.repositories.base import Page
from stackos.repositories.tracker import (
    TrackerBriefOut,
    TrackerChangedOut,
    TrackerHistoryOut,
    TrackerNextOut,
    TrackerNotificationChangesOut,
    TrackerRepository,
    TrackerSearchOut,
    TrackerSnapshotOut,
    TrackerStatusOut,
    TrackerTicketCountsOut,
    TrackerVerifyOut,
)
from stackos.repositories.tracker.inspection_schema import TaskActivityOut, TaskResultsOut
from stackos.repositories.tracker.schema import (
    ActiveTasksOut,
    TrackerAgentStatsOut,
    TrackerDetailPageOut,
)


async def tracker_active_tasks(
    inp: TrackerActiveTasksInput, ctx: MCPContext, _emitter: ProgressEmitter
) -> ActiveTasksOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).active_tasks,
        project_id=inp.project_id,
        limit=inp.limit,
        after_id=inp.after_id,
    )


async def tracker_active_tasks_all(
    inp: TrackerActiveTasksAllInput, ctx: MCPContext, _emitter: ProgressEmitter
) -> ActiveTasksOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).active_tasks,
        limit=inp.limit,
        after_id=inp.after_id,
    )


async def tracker_task_activity(
    inp: TrackerTaskActivityInput, ctx: MCPContext, _emitter: ProgressEmitter
) -> TaskActivityOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).task_activity,
        project_id=inp.project_id,
        task_key=inp.task_key,
        limit=inp.limit,
        cursor=inp.cursor,
    )


async def tracker_task_results(
    inp: TrackerTaskResultsInput, ctx: MCPContext, _emitter: ProgressEmitter
) -> TaskResultsOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).task_results,
        project_id=inp.project_id,
        task_key=inp.task_key,
        source_kind=inp.source_kind,
        limit=inp.limit,
        cursor=inp.cursor,
    )


async def tracker_agent_stats(
    inp: TrackerAgentStatsInput, ctx: MCPContext, _emitter: ProgressEmitter
) -> TrackerAgentStatsOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).agent_stats,
        project_id=inp.project_id,
        group_by=inp.group_by,
        start_date=inp.start_date,
        end_date=inp.end_date,
        timezone=inp.timezone,
    )


async def tracker_agent_stats_all(
    inp: TrackerAgentStatsAllInput, ctx: MCPContext, _emitter: ProgressEmitter
) -> TrackerAgentStatsOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).agent_stats_all,
        is_active=inp.is_active,
        group_by=inp.group_by,
        start_date=inp.start_date,
        end_date=inp.end_date,
        timezone=inp.timezone,
    )


async def tracker_status(
    inp: TrackerProjectInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> TrackerStatusOut:
    repository = TrackerRepository(ctx.session)
    return await run_in_threadpool(repository.status, project_id=inp.project_id)


async def tracker_ticket_counts(
    inp: TrackerTicketCountsInput, ctx: MCPContext, _emitter: ProgressEmitter
) -> TrackerTicketCountsOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).ticket_counts, project_id=inp.project_id
    )


async def tracker_ticket_counts_all(
    inp: TrackerTicketCountsAllInput, ctx: MCPContext, _emitter: ProgressEmitter
) -> TrackerTicketCountsOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).ticket_counts_all, is_active=inp.is_active
    )


async def tracker_get(
    inp: TrackerGetInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> TrackerSnapshotOut | TrackerDetailPageOut:
    repository = TrackerRepository(ctx.session)
    return await run_in_threadpool(
        cast(Callable[..., TrackerSnapshotOut | TrackerDetailPageOut], repository.get),
        project_id=inp.project_id,
        statuses=inp.statuses,
        task_statuses=inp.task_statuses,
        task_key=inp.task_key,
        ticket_keys=inp.ticket_keys,
        ticket_ids=inp.ticket_ids,
        block_state=inp.block_state,
        dependency_ticket_key=inp.dependency_ticket_key,
        workflow_key=inp.workflow_key,
        run_plan_id=inp.run_plan_id,
        assignee=inp.assignee,
        include_graph=inp.include_graph,
        task_index_only=inp.task_index_only,
        projection=inp.projection,
        metric_demand=inp.metric_demand,
        page_size=inp.page_size,
        page_cursor=inp.page_cursor,
        detail_field=inp.detail_field,
        detail_offset_bytes=inp.detail_offset_bytes,
        detail_max_bytes=inp.detail_max_bytes,
        detail_sha256=inp.detail_sha256,
    )


async def tracker_next(
    inp: TrackerNextInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> TrackerNextOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).next,
        project_id=inp.project_id,
        limit=inp.limit,
        assignee=inp.assignee,
        include_blocked=inp.include_blocked,
    )


async def tracker_blockers(
    inp: TrackerProjectInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> TrackerNextOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).blockers,
        project_id=inp.project_id,
    )


async def tracker_brief(
    inp: TrackerTicketInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> TrackerBriefOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).brief,
        project_id=inp.project_id,
        ticket_key=inp.ticket_key,
    )


async def tracker_why(
    inp: TrackerTicketInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> TrackerBriefOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).brief,
        project_id=inp.project_id,
        ticket_key=inp.ticket_key,
    )


async def tracker_execute(
    inp: TrackerTicketInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> TrackerBriefOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).brief,
        project_id=inp.project_id,
        ticket_key=inp.ticket_key,
    )


async def tracker_verify(
    inp: TrackerTicketInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> TrackerVerifyOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).verify,
        project_id=inp.project_id,
        ticket_key=inp.ticket_key,
    )


async def tracker_history(
    inp: TrackerHistoryInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> Page[TrackerHistoryOut]:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).history,
        project_id=inp.project_id,
        limit=inp.limit,
        after_id=inp.after_id,
    )


async def tracker_changed(
    inp: TrackerChangedInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> TrackerChangedOut | TrackerNotificationChangesOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).changed,
        project_id=inp.project_id,
        since_rev=inp.since_rev,
        limit=inp.limit,
        projection=inp.projection,
    )


async def tracker_search(
    inp: TrackerSearchInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> TrackerSearchOut:
    return await run_in_threadpool(
        TrackerRepository(ctx.session).search,
        project_id=inp.project_id,
        query=inp.query,
        limit=inp.limit,
    )


__all__ = [
    "tracker_blockers",
    "tracker_brief",
    "tracker_changed",
    "tracker_execute",
    "tracker_get",
    "tracker_history",
    "tracker_next",
    "tracker_search",
    "tracker_status",
    "tracker_verify",
    "tracker_why",
]
