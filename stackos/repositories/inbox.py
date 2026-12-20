"""One-way project messages. Only the receiving project owns the stored content."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from typing import Literal, get_args
from uuid import uuid4

from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, or_
from sqlalchemy.orm import load_only
from sqlmodel import Session, col, select

from stackos.artifacts import redact_secret_text
from stackos.db.model_base import _utcnow
from stackos.db.models import InboxMessage, Project
from stackos.events import StackOSEvent, StackOSEventSource
from stackos.repositories.base import ConflictError, NotFoundError, ValidationError
from stackos.repositories.project_events import StackOSEventEmitter
from stackos.repositories.projects import ProjectRepository
from stackos.secret_refs import SECRET_REF_KEY, SECRET_REF_SENTINEL, is_opaque_secret_ref

InboxKind = Literal["failure", "feature_request", "feedback", "message"]
InboxFolder = Literal["inbox", "unread", "archived"]
MAX_BODY_BYTES = 16 * 1024
MAX_SUBJECT_LENGTH = 160
MAX_PAGE_SIZE = 100
MAX_KEY_LENGTH = 200
_MAX_ID = 2**63 - 1


class InboxDestination(BaseModel):
    id: int
    name: str


class InboxDestinations(BaseModel):
    items: list[InboxDestination]
    next_cursor: int | None


class InboxReceipt(BaseModel):
    model_config = ConfigDict(frozen=True)

    message_id: str
    from_project_id: int
    to_project_id: int
    created_at: datetime


class InboxSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    message_id: str
    from_project_id: int
    from_project_name: str
    kind: InboxKind
    subject: str
    created_at: datetime
    read_at: datetime | None
    archived_at: datetime | None


class InboxDetail(InboxSummary):
    body: str


class InboxPage(BaseModel):
    items: list[InboxSummary]
    unread_count: int
    next_cursor: str | None


def _sensitive(value: str) -> bool:
    return (
        SECRET_REF_KEY in value
        or SECRET_REF_SENTINEL in value
        or redact_secret_text(value) != value
        or any(is_opaque_secret_ref(ref) for ref in re.findall(r"secret_[A-Za-z0-9_-]+", value))
    )


def _project_name(name: str) -> str:
    return "[redacted]" if _sensitive(name) else name


def _validate_text(value: str, maximum: int, *, multiline: bool = False) -> None:
    try:
        size = len(value.encode("utf-8"))
    except UnicodeEncodeError:
        raise ValidationError("Inbox text must be valid UTF-8") from None
    if (
        not value.strip()
        or "\0" in value
        or (size if multiline else len(value)) > maximum
        or (not multiline and value.splitlines() != [value])
        or _sensitive(value)
    ):
        raise ValidationError("Invalid or sensitive Inbox text")


def _limit(limit: int) -> None:
    if not 1 <= limit <= MAX_PAGE_SIZE:
        raise ValidationError(f"limit must be between 1 and {MAX_PAGE_SIZE}")


class InboxRepository:
    def __init__(self, session: Session, project_id: int, *, run_id: int | None = None):
        self._s = session
        self._projects = ProjectRepository(session)
        self._project_id = project_id
        self._run_id = run_id

    @contextmanager
    def _write(self) -> Iterator[Project]:
        # Acquire the SQLite writer reservation before reading keys or triage state.
        # Cleanup, concurrent retries and the event append share this transaction.
        try:
            yield self._projects.require_available(self._project_id, reserve=True)
            self._s.commit()
        except Exception:
            self._s.rollback()
            raise

    def _event(self, row: InboxMessage, event_type: str, *, received: bool = False) -> None:
        StackOSEventEmitter(self._s).emit(
            StackOSEvent(
                project_id=row.project_id if received else self._project_id,
                run_id=None if received else self._run_id,
                source=StackOSEventSource(type="inbox", ref=f"inbox:{row.message_id}"),
                event_type=event_type,
                metadata={"from_project_id": row.from_project_id, "to_project_id": row.project_id},
            )
        )

    def destinations(
        self, *, query: str | None = None, limit: int = 25, cursor: int | None = None
    ) -> InboxDestinations:
        _limit(limit)
        self._projects.require_available(self._project_id)
        cleanup = func.json_type(Project.cleanup_json)
        stmt = select(Project.id, Project.name).where(or_(cleanup.is_(None), cleanup == "null"))
        if query:
            _validate_text(query, 200)
            stmt = stmt.where(col(Project.name).contains(query, autoescape=True))
        if cursor is not None:
            if not 1 <= cursor <= _MAX_ID:
                raise ValidationError("Invalid destination cursor")
            stmt = stmt.where(col(Project.id) > cursor)
        rows = self._s.exec(stmt.order_by(col(Project.id)).limit(limit + 1)).all()
        items = [
            InboxDestination(id=project_id, name=_project_name(name))
            for project_id, name in rows[:limit]
            if project_id is not None
        ]
        return InboxDestinations(
            items=items, next_cursor=items[-1].id if len(rows) > limit else None
        )

    def send(
        self,
        *,
        to_project_id: int,
        kind: InboxKind,
        subject: str,
        body: str,
        idempotency_key: str,
    ) -> InboxReceipt:
        if kind not in get_args(InboxKind):
            raise ValidationError("Invalid Inbox kind")
        _validate_text(subject, MAX_SUBJECT_LENGTH)
        _validate_text(body, MAX_BODY_BYTES, multiline=True)
        _validate_text(idempotency_key, MAX_KEY_LENGTH)
        if not 1 <= to_project_id <= _MAX_ID:
            raise NotFoundError("Destination project unavailable")
        key_digest = hashlib.sha256(idempotency_key.encode()).hexdigest()
        payload = json.dumps([to_project_id, kind, subject, body], separators=(",", ":"))
        request_digest = hashlib.sha256(payload.encode()).hexdigest()
        with self._write() as sender:
            if to_project_id != self._project_id:
                try:
                    self._projects.require_available(to_project_id, reserve=True)
                except (ConflictError, NotFoundError):
                    raise NotFoundError("Destination project unavailable") from None
            existing = self._s.exec(
                select(
                    InboxMessage.request_digest, InboxMessage.message_id, InboxMessage.created_at
                ).where(
                    InboxMessage.from_project_id == self._project_id,
                    InboxMessage.key_digest == key_digest,
                )
            ).one_or_none()
            if existing is not None:
                previous_digest, message_id, created_at = existing
                if previous_digest != request_digest:
                    raise ConflictError(
                        "Inbox idempotency key already used for a different message"
                    )
            else:
                row = InboxMessage(
                    message_id=uuid4().hex,
                    project_id=to_project_id,
                    from_project_id=self._project_id,
                    from_project_name=_project_name(sender.name),
                    key_digest=key_digest,
                    request_digest=request_digest,
                    kind=kind,
                    subject=subject,
                    body=body,
                )
                self._s.add(row)
                self._event(row, "inbox.send")
                if to_project_id != self._project_id:
                    self._event(row, "inbox.received", received=True)
                message_id, created_at = row.message_id, row.created_at
            return InboxReceipt(
                message_id=message_id,
                from_project_id=self._project_id,
                to_project_id=to_project_id,
                created_at=created_at,
            )

    def unread_count(self) -> int:
        """Return the recipient's total without loading message rows or sender details."""
        self._projects.require_available(self._project_id)
        return self._unread_count()

    def _unread_count(self) -> int:
        return self._s.exec(
            select(func.count())
            .select_from(InboxMessage)
            .where(
                InboxMessage.project_id == self._project_id,
                col(InboxMessage.read_at).is_(None),
                col(InboxMessage.archived_at).is_(None),
            )
        ).one()

    @contextmanager
    def _page_snapshot(self) -> Iterator[None]:
        # SQLite's legacy driver does not start transactions for SELECT. Keep
        # count, cursor and rows on one WAL snapshot without reserving a writer.
        connection = self._s.connection()
        driver = connection.connection.driver_connection
        assert driver is not None
        if connection.dialect.name != "sqlite" or driver.in_transaction:
            yield
            return
        with self._s.no_autoflush:
            connection.exec_driver_sql("BEGIN")
            try:
                yield
            finally:
                connection.exec_driver_sql("ROLLBACK")

    def list(
        self,
        *,
        folder: InboxFolder = "inbox",
        kind: InboxKind | None = None,
        from_project_id: int | None = None,
        sender_query: str | None = None,
        count_only: bool = False,
        limit: int = 25,
        cursor: str | None = None,
    ) -> InboxPage:
        _limit(limit)
        if folder not in get_args(InboxFolder) or (
            kind is not None and kind not in get_args(InboxKind)
        ):
            raise ValidationError("Invalid Inbox filter")
        if from_project_id is not None and not 1 <= from_project_id <= _MAX_ID:
            raise ValidationError("Invalid sender project ID")
        if sender_query is not None:
            _validate_text(sender_query, 200)
        if count_only and cursor is not None:
            raise ValidationError("Omit cursor for count-only Inbox requests")
        if count_only:
            return InboxPage(items=[], next_cursor=None, unread_count=self.unread_count())

        self._projects.require_available(self._project_id)
        owned = InboxMessage.project_id == self._project_id
        unread = col(InboxMessage.read_at).is_(None)
        archived = col(InboxMessage.archived_at).is_not(None)
        stmt = (
            select(InboxMessage)
            .where(owned, archived if folder == "archived" else ~archived)
            .options(
                load_only(
                    *(getattr(InboxMessage, field) for field in InboxSummary.model_fields),
                    raiseload=True,
                )
            )
            .execution_options(populate_existing=True)
        )
        if folder == "unread":
            stmt = stmt.where(unread)
        if kind is not None:
            stmt = stmt.where(InboxMessage.kind == kind)
        if from_project_id is not None:
            stmt = stmt.where(InboxMessage.from_project_id == from_project_id)
        if sender_query is not None:
            stmt = stmt.where(
                col(InboxMessage.from_project_name).contains(sender_query, autoescape=True)
            )
        with self._page_snapshot():
            count = self._unread_count()
            if cursor is not None:
                # A message remains a valid boundary even after it leaves this folder.
                anchor = self._s.exec(
                    select(InboxMessage.id).where(owned, InboxMessage.message_id == cursor)
                ).one_or_none()
                if anchor is None:
                    raise ValidationError("Invalid Inbox cursor")
                stmt = stmt.where(col(InboxMessage.id) < anchor)
            rows = self._s.exec(stmt.order_by(col(InboxMessage.id).desc()).limit(limit + 1)).all()
        return InboxPage(
            items=[InboxSummary.model_validate(row) for row in rows[:limit]],
            next_cursor=rows[limit - 1].message_id if len(rows) > limit else None,
            unread_count=count,
        )

    def _find(self, message_id: str) -> InboxMessage:
        row = self._s.exec(
            select(InboxMessage)
            .where(
                InboxMessage.project_id == self._project_id, InboxMessage.message_id == message_id
            )
            .execution_options(populate_existing=True)
        ).one_or_none()
        if row is None:
            raise NotFoundError("Inbox message not found")
        return row

    def get(self, message_id: str) -> InboxDetail:
        self._projects.require_available(self._project_id)
        return InboxDetail.model_validate(self._find(message_id))

    def mark_read(self, message_id: str) -> InboxSummary:
        return self._triage(message_id, archive=False)

    def archive(self, message_id: str) -> InboxSummary:
        return self._triage(message_id, archive=True)

    def _triage(self, message_id: str, *, archive: bool) -> InboxSummary:
        with self._write():
            row = self._find(message_id)
            if row.read_at is None or (archive and row.archived_at is None):
                now = _utcnow()
                row.read_at = row.read_at or now
                if archive:
                    row.archived_at = now
                self._event(row, "inbox.archive" if archive else "inbox.markRead")
            return InboxSummary.model_validate(row)
