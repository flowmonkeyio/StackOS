"""Explicit bounded selections for the canonical tracker.get repository read."""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any, Literal

from sqlalchemy import func, or_
from sqlmodel import col, select

from stackos.db.models import TaskTracker, TrackerTask, TrackerTicket
from stackos.repositories.base import ValidationError
from stackos.repositories.tracker.schema import (
    TrackerDetailPageOut,
    TrackerReadPageOut,
    TrackerSnapshotOut,
)


def validate_bounded_scope(args: dict[str, Any]) -> None:
    page = args.get("page_size") is not None
    detail = args.get("detail_field") is not None
    if args.get("page_cursor") is not None and not page:
        raise ValidationError("page_cursor requires page_size")
    if not detail and (
        args.get("detail_offset_bytes")
        or args.get("detail_sha256")
        or args.get("detail_max_bytes", 8192) != 8192
    ):
        raise ValidationError("detail options require detail_field")
    if not page and not detail:
        return
    if (
        args.get("projection", "full") != "full"
        or args.get("include_graph", True)
        or args.get("metric_demand") is not None
    ):
        raise ValidationError(
            "Bounded reads require projection=full and include_graph=false; "
            "UI/graph reads remain complete"
        )
    if page and detail:
        raise ValidationError("Use either page_size or detail_field")
    if args.get("block_state") or args.get("dependency_ticket_key"):
        raise ValidationError(
            "Bounded inventory does not filter by derived blocking/dependency state; "
            "inspect scoped tracker.brief or the selected task graph"
        )
    if args.get("task_index_only"):
        if any(
            args.get(key)
            for key in ("statuses", "ticket_keys", "ticket_ids", "run_plan_id", "assignee")
        ):
            raise ValidationError("task_index_only does not support ticket-scoped filters")
    elif not args.get("task_key"):
        raise ValidationError("Ticket pages/detail require one exact task_key")
    if detail:
        if not args.get("task_key") or (
            not args.get("task_index_only") and len(args.get("ticket_keys") or []) != 1
        ):
            raise ValidationError(
                "detail_field requires task_key and task_index_only=true, "
                "or exactly one ticket_keys entry"
            )
        if not 4 <= args.get("detail_max_bytes", 8192) <= 16384:
            raise ValidationError("detail_max_bytes must be between 4 and 16384")
        if args.get("detail_offset_bytes", 0) < 0:
            raise ValidationError("detail_offset_bytes cannot be negative")
        if args.get("detail_offset_bytes") and not args.get("detail_sha256"):
            raise ValidationError("Detail continuation requires detail_sha256")
    elif not 1 <= args["page_size"] <= 50:
        raise ValidationError("page_size must be between 1 and 50")


def _fingerprint(args: dict[str, Any]) -> str:
    query = {
        key: value for key, value in args.items() if key not in {"page_cursor", "response_mode"}
    }
    return hashlib.sha256(json.dumps(query, sort_keys=True, default=str).encode()).hexdigest()


def _revision(repo: Any, tracker_id: int) -> int:
    # A scalar SELECT bypasses a stale ORM identity-map value.
    return repo._s.exec(select(TaskTracker.rev).where(TaskTracker.id == tracker_id)).one()


def _stale(read_revision: int, current: int) -> None:
    if current != read_revision:
        raise ValidationError(
            "Tracker revision changed; restart the first page",
            data={
                "reason": "tracker_page_stale",
                "read_revision": read_revision,
                "current_revision": current,
                "repair": "Omit page_cursor and restart; do not combine revisions",
            },
        )


def bounded_get(repo: Any, args: dict[str, Any]) -> TrackerSnapshotOut | TrackerDetailPageOut:
    validate_bounded_scope(args)
    tracker = repo._tracker_or_none(project_id=args["project_id"])
    if args.get("detail_field") is not None:
        return _detail(repo, tracker, args)
    size = args["page_size"]
    kind: Literal["tasks", "tickets"] = "tasks" if args.get("task_index_only") else "tickets"
    revision = _revision(repo, tracker.id) if tracker is not None else 0
    fingerprint = _fingerprint({**args, "tracker_id": tracker.id if tracker else None})
    after_id = 0
    if args.get("page_cursor") is not None:
        try:
            cursor = json.loads(base64.urlsafe_b64decode(args["page_cursor"]).decode())
            if (
                not isinstance(cursor, dict)
                or cursor.get("v") != 1
                or cursor.get("scope") != fingerprint
            ):
                raise ValueError
            after_id = cursor["after_id"]
            read_revision = cursor["revision"]
            if type(after_id) is not int or after_id < 1 or type(read_revision) is not int:
                raise ValueError
        except (ValueError, KeyError, TypeError, UnicodeError):
            raise ValidationError(
                "Invalid tracker page cursor or changed query",
                data={"reason": "tracker_page_scope_mismatch"},
            ) from None
        _stale(read_revision, revision)
    if tracker is None:
        snapshot = repo.get(
            project_id=args["project_id"], include_graph=False, task_index_only=True
        )
        snapshot.page = TrackerReadPageOut(
            entity_kind=kind,
            page_size=size,
            returned_count=0,
            total_matching=0,
            read_revision=0,
            has_more=False,
        )
        return snapshot
    repo._s.refresh(tracker)
    task_filters = [TrackerTask.tracker_id == tracker.id]
    if args.get("task_key"):
        task = repo._task_by_key(tracker.id, args["task_key"])
        # Ticket rows do not refresh the joined parent in the identity map.
        # Keep its primary fields inside the same revision fence as the page.
        repo._s.refresh(task)
        task_filters.append(TrackerTask.id == task.id)
    if args.get("task_statuses"):
        task_filters.append(col(TrackerTask.status).in_(args["task_statuses"]))
    if args.get("workflow_key"):
        task_filters.append(
            or_(
                col(TrackerTask.source_json)["template_key"].as_string() == args["workflow_key"],
                col(TrackerTask.source_json)["run_plan_key"].as_string() == args["workflow_key"],
            )
        )
    statement: Any
    rows: list[Any]
    if kind == "tasks":
        statement = (
            select(TrackerTask).where(*task_filters).execution_options(populate_existing=True)
        )
        total = repo._s.exec(select(func.count()).select_from(statement.subquery())).one()
        rows = list(
            repo._s.exec(
                statement.where(col(TrackerTask.id) > after_id)
                .order_by(col(TrackerTask.id))
                .limit(size + 1)
            ).all()
        )
        tasks = rows[:size]
        tickets = []
    else:
        statement = (
            select(TrackerTicket)
            .join(TrackerTask, col(TrackerTask.id) == col(TrackerTicket.task_id))
            .where(*task_filters, TrackerTicket.tracker_id == tracker.id)
            .execution_options(populate_existing=True)
        )
        for key, field in (
            ("statuses", TrackerTicket.status),
            ("ticket_keys", TrackerTicket.key),
            ("ticket_ids", TrackerTicket.id),
        ):
            if args.get(key):
                statement = statement.where(col(field).in_(args[key]))
        for key, field in (
            ("run_plan_id", TrackerTicket.run_plan_id),
            ("assignee", TrackerTicket.assignee),
        ):
            if args.get(key) is not None:
                statement = statement.where(field == args[key])
        total = repo._s.exec(select(func.count()).select_from(statement.subquery())).one()
        rows = list(
            repo._s.exec(
                statement.where(col(TrackerTicket.id) > after_id)
                .order_by(col(TrackerTicket.id))
                .limit(size + 1)
            ).all()
        )
        tickets = rows[:size]
        tasks = [task] if tickets else []
    more = len(rows) > size
    cursor_out = (
        base64.urlsafe_b64encode(
            json.dumps(
                {"v": 1, "scope": fingerprint, "revision": revision, "after_id": rows[size - 1].id}
            ).encode()
        ).decode()
        if more
        else None
    )
    snapshot = TrackerSnapshotOut(
        tracker=repo._tracker_out(tracker),
        lanes=repo._lane_out(tracker.id),
        priorities=repo._priority_out(tracker.id),
        tasks=repo._task_out_many(tracker.id, tasks, include_ticket_summary=True),
        tickets=repo._ticket_out_many(tickets),
        dependencies=repo._dependency_out_for_tickets(tickets),
        links=repo._link_out_for_scope(tracker.id, set(), {ticket.id for ticket in tickets})
        if tickets
        else [],
        scope_complete=after_id == 0 and not more,
        page=TrackerReadPageOut(
            entity_kind=kind,
            page_size=size,
            returned_count=min(size, len(rows)),
            total_matching=total,
            read_revision=revision,
            has_more=more,
            next_cursor=cursor_out,
            relation_scope="returned_tickets" if kind == "tickets" else "none",
        ),
    )
    _stale(revision, _revision(repo, tracker.id))
    return snapshot


def _detail(repo: Any, tracker: Any, args: dict[str, Any]) -> TrackerDetailPageOut:
    if tracker is None:
        raise ValidationError("No tracker record matches detail selection")
    repo._s.refresh(tracker)
    repo._s.exec(
        select(TrackerTask)
        .where(TrackerTask.tracker_id == tracker.id, TrackerTask.key == args["task_key"])
        .execution_options(populate_existing=True)
    ).all()
    if not args["task_index_only"]:
        repo._s.exec(
            select(TrackerTicket)
            .where(
                TrackerTicket.tracker_id == tracker.id, TrackerTicket.key == args["ticket_keys"][0]
            )
            .execution_options(populate_existing=True)
        ).all()
    snapshot = repo.get(
        **{
            key: value
            for key, value in args.items()
            if not key.startswith("detail_") and not key.startswith("page_")
        }
    )
    records = snapshot.tasks if args["task_index_only"] else snapshot.tickets
    if len(records) != 1:
        raise ValidationError("Detail selection must match exactly one record")
    record = records[0].model_dump(mode="json")
    field = args["detail_field"]
    if field not in record:
        raise ValidationError("detail_field must name one existing top-level record field")
    raw = json.dumps(
        record[field], ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    if args.get("detail_sha256") and args["detail_sha256"] != digest:
        raise ValidationError(
            "Selected detail changed; restart at offset zero",
            data={"reason": "tracker_detail_changed", "current_sha256": digest},
        )
    offset = args.get("detail_offset_bytes", 0)
    if offset >= len(raw) or (offset and raw[offset] & 0xC0 == 0x80):
        raise ValidationError("detail_offset_bytes is outside the value or not a UTF-8 boundary")
    end = min(offset + args.get("detail_max_bytes", 8192), len(raw))
    while end < len(raw) and raw[end] & 0xC0 == 0x80:
        end -= 1
    return TrackerDetailPageOut(
        project_id=args["project_id"],
        tracker_id=tracker.id,
        task_key=args["task_key"],
        ticket_key=None if args["task_index_only"] else args["ticket_keys"][0],
        read_revision=snapshot.tracker.rev,
        field=field,
        content_part=raw[offset:end].decode("utf-8"),
        offset_bytes=offset,
        returned_bytes=end - offset,
        total_bytes=len(raw),
        sha256=digest,
        next_offset_bytes=end if end < len(raw) else None,
        has_more=end < len(raw),
        value_complete=offset == 0 and end == len(raw),
    )
