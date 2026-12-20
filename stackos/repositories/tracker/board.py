"""Board membership is a projection of existing placement and execution facts."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from sqlalchemy import case, func
from sqlmodel import Session, col, select

from stackos.db.models import ProjectEvent, TrackerReceiptProjection, TrackerTask, TrackerTicket
from stackos.repositories.tracker.schema import (
    AGENT_ROLE_PATTERN,
    DELIVERY_STATUSES,
    TaskDeliveryStateOut,
    TrackerTaskSummaryOut,
)

if TYPE_CHECKING:
    from stackos.repositories.tracker.agent_stats import ReceiptProjection
    from stackos.repositories.tracker.schema import TrackerTaskOut

BoardColumn = Literal[
    "backlog", "todo", "in-progress", "stopped", "done", "aborted", "failed", "skipped"
]
TERMINAL_COLUMNS: dict[str, BoardColumn] = {
    "complete": "done",
    "aborted": "aborted",
    "failed": "failed",
    "skipped": "skipped",
    "deferred": "backlog",
}


def nonempty_json_text(column, path: str):
    """SQL counterpart of canonical string.strip validation, without returning text."""
    whitespace = (
        " \t\n\v\f\r\x1c\x1d\x1e\x1f\x85\xa0\u1680\u2000\u2001\u2002\u2003"
        "\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
    )
    return (func.json_type(column, path) == "text") & (
        func.json_quote(func.trim(func.json_extract(column, path), whitespace)) != '""'
    )


def valid_delivery_json(column, prefix: str = "$.delivery"):
    """Scalar SQL adapter of TaskDeliveryStateOut.from_metadata, including legacy rows."""
    agents_path = f"{prefix}.agents"
    agents_type = func.json_type(column, agents_path)
    # json_each values can be bare strings: guard both levels before JSON paths
    # inspect them, so malformed stored values remain invalid rather than erroring.
    agents = func.json_each(
        case(
            (agents_type == "object", func.json_extract(column, agents_path)),
            else_="{}",
        )
    ).table_valued("key", "value", "type")
    agent = case((agents.c.type == "object", agents.c.value), else_="{}")
    valid_agent = (
        agents.c.key.op("REGEXP")(f"(?:{AGENT_ROLE_PATTERN})\\Z")
        & nonempty_json_text(agent, "$.name")
        & nonempty_json_text(agent, "$.instructions")
    )
    canonical = (
        (agents_type == "object")
        & select(1).select_from(agents).exists()
        & ~select(1).select_from(agents).where(~func.coalesce(valid_agent, False)).exists()
    )
    legacy = nonempty_json_text(column, f"{prefix}.delivery_agent.name")
    for path in ("delivery_agent.instructions", "review_agent.name", "review_agent.instructions"):
        legacy = legacy & nonempty_json_text(column, f"{prefix}.{path}")
    return func.coalesce(
        nonempty_json_text(column, f"{prefix}.job_ref")
        & func.json_extract(column, f"{prefix}.status").in_(DELIVERY_STATUSES)
        & case((agents_type.is_(None), legacy), else_=canonical),
        False,
    )


def task_column(task: TrackerTask | TrackerTaskOut, *, has_execution: bool = False) -> BoardColumn:
    if task.status in TERMINAL_COLUMNS:
        return TERMINAL_COLUMNS[task.status]
    delivery = (
        task.delivery
        if isinstance(task, TrackerTaskSummaryOut)
        else TaskDeliveryStateOut.from_metadata(task.metadata_json)
    )
    if delivery is not None:
        if delivery.status == "stopped":
            return "stopped"
        if delivery.status == "queued":
            return "in-progress" if has_execution else "todo"
        if delivery.status in {"running", "pausing", "manual", "paused"}:
            return "in-progress"
    if task.status == "in-progress":
        return "in-progress"
    return "backlog" if task.lane_key == "backlog" else "todo"


def task_columns(
    session: Session,
    tasks: list[TrackerTask],
    *,
    projection: ReceiptProjection | None = None,
    lightweight: bool = False,
) -> dict[int | None, BoardColumn]:
    # Only queued work needs historical evidence. A workflow's started_at is
    # lifecycle state, not proof that a native host call has ever begun.
    queued = [
        task
        for task in tasks
        if (
            task.status in {"not-started", "in-progress"}
            and (
                state := (
                    task.delivery
                    if isinstance(task, TrackerTaskSummaryOut)
                    else TaskDeliveryStateOut.from_metadata(task.metadata_json)
                )
            )
            is not None
            and state.status == "queued"
        )
    ]
    executed: set[int | None] = set()
    if queued:
        from stackos.repositories.tracker.agent_stats import ReceiptProjection, _last_execution

        for project_id in {task.project_id for task in queued}:
            keys = {task.key: task.id for task in queued if task.project_id == project_id}
            event_keys = session.exec(
                select(func.json_extract(ProjectEvent.metadata_json, "$.task_key"))
                .where(
                    ProjectEvent.project_id == project_id,
                    ProjectEvent.event_type == "tracker.execution.changed",
                    ProjectEvent.source_type == "tracker_ticket",
                    func.json_extract(ProjectEvent.metadata_json, "$.active") == 1,
                    func.json_extract(ProjectEvent.metadata_json, "$.task_key").in_(keys),
                )
                .distinct()
            ).all()
            executed.update(keys[key] for key in event_keys)
        # Older actual invocation receipts remain valid after restart or event
        # retention. Launch/session records alone do not establish execution.
        missing = {task.id for task in queued} - executed
        if missing and lightweight:
            # Board membership needs only actual invocation identity. Never load or
            # decode receipt/history payloads merely to discover a queued column.
            receipt = TrackerReceiptProjection.receipt_json
            prefix = case(
                (
                    func.json_type(receipt, "$.execution") == "object",
                    case(
                        (func.json_extract(receipt, "$.execution") != "{}", "$.execution."),
                        else_="$.launch.",
                    ),
                ),
                else_="$.launch.",
            )
            fields = ("agent", "host_key", "model", "started_at", "invocation_id", "ticket_key")
            rows = session.execute(
                select(
                    TrackerTicket.task_id,
                    TrackerTicket.key,
                    *[func.json_extract(receipt, prefix + field) for field in fields],
                )
                .join(
                    TrackerReceiptProjection,
                    col(TrackerReceiptProjection.ticket_id) == col(TrackerTicket.id),
                )
                .where(
                    col(TrackerTicket.task_id).in_(missing),
                    TrackerReceiptProjection.inventory == "usage",
                    (
                        (func.json_type(receipt, "$.execution") == "object")
                        & (func.json_extract(receipt, "$.execution") != "{}")
                    )
                    | (func.json_type(receipt, "$.exit_code") == "integer")
                    | nonempty_json_text(receipt, "$.thread_id")
                    | (func.json_type(receipt, "$.result") == "object"),
                )
            ).all()
            for task_id, key, *values in rows:
                identity = dict(zip(fields, values, strict=True))
                if _last_execution([{"execution": identity, "ticket_key": key}]) is not None:
                    executed.add(task_id)
            missing = set()  # Scalar discovery is complete; never fall through to metrics.
        if missing:
            if projection is None:
                projection = ReceiptProjection(session)
                projection.load(task_ids={tid for tid in missing if tid is not None})
            for ticket in projection.tickets.values():
                if (
                    ticket.task_id in missing
                    and _last_execution([fact.receipt for fact in ticket.durable_receipts])
                    is not None
                ):
                    executed.add(ticket.task_id)
    return {task.id: task_column(task, has_execution=task.id in executed) for task in tasks}
