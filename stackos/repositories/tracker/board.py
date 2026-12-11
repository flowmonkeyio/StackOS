"""Board membership is a projection of existing placement and execution facts."""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy import JSON, String, case, func, literal
from sqlalchemy import column as sa_column
from sqlalchemy.sql.elements import ColumnElement
from sqlmodel import Session, col, select

from stackos.db.json_expressions import (
    json_document,
    json_kind,
    json_object_members,
    json_value,
    text_regexp_fullmatch,
)
from stackos.db.models import ProjectEvent, TrackerReceiptProjection, TrackerTask, TrackerTicket
from stackos.repositories.tracker.schema import (
    AGENT_ROLE_PATTERN,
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


def nonempty_json_text(column: Any, path: str) -> ColumnElement[bool]:
    """SQL counterpart of canonical string.strip validation, without returning text."""
    whitespace = (
        " \t\n\v\f\r\x1c\x1d\x1e\x1f\x85\xa0\u1680\u2000\u2001\u2002\u2003"
        "\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000"
    )
    keys = path.removeprefix("$.").split(".")
    return (json_kind(column, *keys) == "text") & (
        func.trim(json_value(column, *keys).as_string(), whitespace) != ""
    )


def valid_delivery_json(column: Any, prefix: str = "$.delivery") -> ColumnElement[Any]:
    """Scalar SQL adapter of TaskDeliveryStateOut.from_metadata, including legacy rows."""
    doc = column if isinstance(getattr(column, "type", None), JSON) else json_document(column)
    prefix_keys = tuple(prefix.removeprefix("$.").split("."))
    agents_keys = (*prefix_keys, "agents")
    agents_type = json_kind(doc, *agents_keys)
    # Object values can be bare strings or scalars: guard both levels before JSON
    # paths inspect them, so malformed stored values remain invalid rather than erroring.
    agents = json_object_members(json_value(doc, *agents_keys)).table_valued(
        sa_column("key", String), sa_column("value", JSON), sa_column("type", String)
    )
    agent = case((agents.c.type == "object", agents.c.value), else_=literal({}, JSON))
    valid_agent = (
        text_regexp_fullmatch(agents.c.key, AGENT_ROLE_PATTERN)
        & nonempty_json_text(agent, "$.name")
        & nonempty_json_text(agent, "$.instructions")
    )
    canonical = (
        (agents_type == "object")
        & select(1).select_from(agents).exists()
        & ~select(1).select_from(agents).where(~func.coalesce(valid_agent, False)).exists()
    )
    legacy = nonempty_json_text(doc, f"{prefix}.delivery_agent.name")
    for path in ("delivery_agent.instructions", "review_agent.name", "review_agent.instructions"):
        legacy = legacy & nonempty_json_text(doc, f"{prefix}.{path}")
    status_keys = (*prefix_keys, "status")
    return func.coalesce(
        nonempty_json_text(doc, f"{prefix}.job_ref")
        & (json_kind(doc, *status_keys) == "text")
        & json_value(doc, *status_keys)
        .as_string()
        .in_(("queued", "running", "stopped", "complete"))
        & case((agents_type.is_(None), legacy), else_=canonical),
        False,
    )


def task_column(
    task: TrackerTask | TrackerTaskOut | TrackerTaskSummaryOut, *, has_execution: bool = False
) -> BoardColumn:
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
        if delivery.status == "running":
            return "in-progress"
    if task.status == "in-progress":
        return "in-progress"
    return "backlog" if task.lane_key == "backlog" else "todo"


def task_columns(
    session: Session,
    tasks: Sequence[TrackerTask | TrackerTaskSummaryOut],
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
                select(json_value(ProjectEvent.metadata_json, "task_key").as_string())
                .where(
                    ProjectEvent.project_id == project_id,
                    ProjectEvent.event_type == "tracker.execution.changed",
                    ProjectEvent.source_type == "tracker_ticket",
                    json_kind(ProjectEvent.metadata_json, "active") == "true",
                    json_value(ProjectEvent.metadata_json, "task_key").as_string().in_(keys),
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
            receipt = json_document(TrackerReceiptProjection.receipt_json)
            has_execution = (json_kind(receipt, "execution") == "object") & (
                json_value(receipt, "execution").as_string() != "{}"
            )
            fields = ("agent", "host_key", "model", "started_at", "invocation_id", "ticket_key")
            rows = session.execute(
                select(
                    TrackerTicket.task_id,
                    TrackerTicket.key,
                    *[
                        case(
                            (has_execution, json_value(receipt, "execution", field).as_string()),
                            else_=json_value(receipt, "launch", field).as_string(),
                        )
                        for field in fields
                    ],
                )
                .join(
                    TrackerReceiptProjection,
                    col(TrackerReceiptProjection.ticket_id) == col(TrackerTicket.id),
                )
                .where(
                    col(TrackerTicket.task_id).in_(missing),
                    TrackerReceiptProjection.inventory == "usage",
                    has_execution
                    | (json_kind(receipt, "exit_code") == "integer")
                    | nonempty_json_text(receipt, "$.thread_id")
                    | (json_kind(receipt, "result") == "object"),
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
