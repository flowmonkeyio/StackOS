"""Project inbox invariants on real SQLite sessions and disposable project roots."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import event
from sqlmodel import Session, SQLModel, select

from stackos.config import Settings
from stackos.db.connection import make_engine
from stackos.db.models import InboxMessage, Project, ProjectEvent, RunKind
from stackos.project_cleanup import ProjectCleanupService
from stackos.repositories.base import ConflictError, NotFoundError, ValidationError
from stackos.repositories.inbox import InboxRepository
from stackos.repositories.project_events import StackOSEventEmitter
from stackos.repositories.projects import ProjectRepository
from stackos.repositories.runs import RunRepository
from stackos.repositories.workspaces import WorkspaceRepository


@pytest.fixture
def inbox(tmp_path):
    settings = Settings(_env_file=None, data_dir=tmp_path / "data", state_dir=tmp_path / "state")
    settings.ensure_dirs()
    engine = make_engine(settings.db_path)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        projects = ProjectRepository(session)
        a = projects.create(slug="alpha", name="Alpha", domain="test").data
        b = projects.create(slug="beta", name="Beta", domain="test").data
        yield session, settings, a, b
    engine.dispose()


def send(repo, destination, key="unique-test-key", **changes):
    data = dict(kind="failure", subject="Synthetic failure", body="A fixture body.")
    return repo.send(to_project_id=destination, idempotency_key=key, **(data | changes))


def events(session):
    return session.exec(
        select(ProjectEvent).where(ProjectEvent.source_type == "inbox").order_by(ProjectEvent.id)
    ).all()


def test_send_receipt_access_and_monotone_triage(inbox):
    s, _, a, b = inbox
    sender, recipient = InboxRepository(s, a.id), InboxRepository(s, b.id)
    assert not ProjectRepository(s).update(b.id, is_active=False).data.is_active
    receipt = send(sender, b.id)
    assert set(receipt.model_dump()) == {
        "message_id",
        "from_project_id",
        "to_project_id",
        "created_at",
    }
    assert receipt.from_project_id == a.id and receipt.to_project_id == b.id
    mid = receipt.message_id
    assert sender.list().items == []
    for operation in (sender.get, sender.mark_read, sender.archive):
        with pytest.raises(NotFoundError) as foreign:
            operation(mid)
        with pytest.raises(NotFoundError) as missing:
            operation("0" * 32)
        assert foreign.value.to_dict() == missing.value.to_dict()
    detail = recipient.get(mid)
    assert detail.body == "A fixture body." and detail.from_project_name == "Alpha"
    assert detail.read_at is None and detail.archived_at is None
    page = recipient.list(folder="unread")
    assert page.unread_count == 1 and page.items[0].message_id == mid
    assert "body" not in page.items[0].model_dump()
    read = recipient.mark_read(mid)
    assert read.read_at and not read.archived_at
    assert recipient.mark_read(mid) == read
    assert recipient.list(folder="unread").items == []
    assert recipient.list().items == [read]
    archived = recipient.archive(mid)
    assert archived.read_at == read.read_at and archived.archived_at
    assert recipient.mark_read(mid) == recipient.archive(mid) == archived
    assert recipient.list().items == []
    assert recipient.list(folder="archived").items == [archived]
    assert send(sender, b.id) == receipt
    assert recipient.get(mid).archived_at == archived.archived_at
    for destination, changes in (
        (a.id, {}),
        (b.id, {"kind": "feedback"}),
        (b.id, {"subject": "Different"}),
        (b.id, {"body": "A fixture body. "}),
    ):
        with pytest.raises(ConflictError):
            send(sender, destination, **changes)
    assert len(s.exec(select(InboxMessage)).all()) == 1
    row = s.exec(select(InboxMessage)).one()
    assert "unique-test-key" not in str(row.model_dump())
    for value in ("unique-test-key", "A fixture body.", "Synthetic failure"):
        assert value not in str(events(s))
    assert [e.event_type for e in events(s) if e.project_id == a.id] == ["inbox.send"]
    assert [e.event_type for e in events(s) if e.project_id == b.id] == [
        "inbox.received",
        "inbox.markRead",
        "inbox.archive",
    ]


def test_pagination_self_send_and_sender_key_scope(inbox):
    s, _, a, b = inbox
    sender, recipient = InboxRepository(s, a.id), InboxRepository(s, b.id)
    first = send(sender, b.id)
    second = send(recipient, b.id, kind="feature_request")
    third = send(sender, b.id, "3")
    page = recipient.list(kind="failure", limit=1)
    assert page.items[0].message_id == third.message_id and page.next_cursor
    assert page.unread_count == 3
    with pytest.raises(ValidationError):
        sender.list(cursor=page.next_cursor)
    archived = recipient.archive(third.message_id)
    assert archived.read_at and archived.archived_at
    send(sender, b.id, "4", kind="message")
    tail = recipient.list(kind="failure", limit=1, cursor=page.next_cursor)
    assert tail.items[0].message_id == first.message_id
    assert tail.next_cursor is None and tail.unread_count == 3
    assert recipient.list(kind="feature_request").items[0].message_id == second.message_id
    with pytest.raises(ValidationError):
        recipient.list(limit=101)


def test_sender_filters_use_delivery_identity_before_paging(inbox):
    s, _, a, b = inbox
    projects = ProjectRepository(s)
    other = projects.create(slug="other", name="Alpha", domain="test").data
    sender, recipient = InboxRepository(s, a.id), InboxRepository(s, b.id)
    first = send(sender, b.id)
    send(InboxRepository(s, other.id), b.id)
    latest = send(sender, b.id, "latest")
    send(sender, b.id, "feedback", kind="feedback")
    projects.update(a.id, name="New_100%")
    renamed = send(sender, b.id, "renamed")
    send(sender, other.id, "foreign")

    filters = dict(
        folder="unread", kind="failure", from_project_id=a.id, sender_query="lph", limit=1
    )
    page = recipient.list(**filters)
    assert [row.message_id for row in page.items] == [latest.message_id]
    assert page.next_cursor == latest.message_id and page.unread_count == 5
    with pytest.raises(ValidationError):
        sender.list(**filters, cursor=page.next_cursor)
    recipient.archive(latest.message_id)
    tail = recipient.list(**filters, cursor=page.next_cursor)
    assert [row.message_id for row in tail.items] == [first.message_id]
    assert tail.next_cursor is None and tail.unread_count == 4
    assert (
        recipient.list(**(filters | {"folder": "archived"})).items[0].message_id
        == latest.message_id
    )
    assert len(recipient.list(sender_query="Alpha").items) == 3
    assert len(recipient.list(from_project_id=a.id).items) == 3
    for query in ("%", "_"):
        assert [row.message_id for row in recipient.list(sender_query=query).items] == [
            renamed.message_id
        ]
    assert recipient.list(sender_query="New", from_project_id=other.id).items == []
    assert recipient.list(count_only=True, kind="feedback").unread_count == 4


@pytest.mark.parametrize("change", ["mark_read", "arrival", "after_cursor"])
def test_list_uses_a_single_snapshot_during_concurrent_changes(inbox, change):
    s, _, a, b = inbox
    sender, recipient = InboxRepository(s, a.id), InboxRepository(s, b.id)
    original = send(sender, b.id) if change != "arrival" else None
    cursor = None
    if change == "after_cursor":
        cursor = send(sender, b.id, "boundary").message_id
        recipient.mark_read(cursor)
    engine = s.get_bind()
    writes = []

    def interleave(_conn, _cursor, statement, *_args):
        if writes or "inbox_messages" not in statement.lower():
            return
        if change == "after_cursor" and "inbox_messages.message_id =" not in statement:
            return
        writes.append(change)
        with Session(engine) as other:
            if original:
                InboxRepository(other, b.id).mark_read(original.message_id)
            else:
                send(InboxRepository(other, a.id), b.id)

    event.listen(engine, "after_cursor_execute", interleave)
    try:
        page = recipient.list(cursor=cursor)
    finally:
        event.remove(engine, "after_cursor_execute", interleave)
    assert writes == [change]
    assert not s.connection().connection.driver_connection.in_transaction
    assert page.unread_count == len(page.items) == (1 if original else 0)
    assert all(row.read_at is None for row in page.items)
    assert recipient.list(cursor=cursor).unread_count == (0 if original else 1)


def test_list_preserves_caller_transaction_and_releases_snapshot_on_error(inbox):
    s, _, a, b = inbox
    recipient = InboxRepository(s, b.id)
    db = s.connection().connection.driver_connection
    assert not db.in_transaction
    with pytest.raises(ValidationError, match="cursor"):
        recipient.list(cursor="a" * 32)
    assert not db.in_transaction
    row = s.get(Project, a.id)
    row.name = "Pending"
    s.flush()
    assert db.in_transaction
    assert recipient.list().unread_count == 0
    with pytest.raises(ValidationError, match="cursor"):
        recipient.list(cursor="a" * 32)
    assert db.in_transaction and s.get(Project, a.id).name == "Pending"
    s.rollback()
    assert s.get(Project, a.id).name == a.name


def test_discovery_and_cleanup_fences(inbox):
    s, _, a, b = inbox
    sender, recipient = InboxRepository(s, a.id), InboxRepository(s, b.id)
    page = sender.destinations(limit=1)
    assert page.items[0].model_dump() == {"id": a.id, "name": "Alpha"}
    assert sender.destinations(cursor=page.next_cursor).items[0].id == b.id
    assert sender.destinations(query="eta").items[0].name == "Beta"
    assert sender.destinations(query="%").items == []
    receipt = send(sender, b.id)
    cached = s.get(Project, b.id)
    assert cached.cleanup_json is None
    with Session(s.get_bind()) as writer:
        row = writer.get(Project, b.id)
        row.cleanup_json = {"status": "incomplete", "detail": "private-fixture"}
        writer.commit()
    assert sender.destinations(query="Beta").items == []
    with pytest.raises(NotFoundError) as resuming:
        send(sender, b.id)
    with pytest.raises(NotFoundError) as absent:
        send(sender, 1000)
    assert resuming.value.to_dict() == absent.value.to_dict()
    assert "private-fixture" not in str(resuming.value.to_dict())
    with pytest.raises(ConflictError):
        send(recipient, a.id)
    with pytest.raises(ConflictError):
        recipient.archive(receipt.message_id)
    with pytest.raises(ConflictError):
        recipient.list(count_only=True)
    with pytest.raises(ConflictError):
        WorkspaceRepository(s).start_session(runtime="test", global_session=True, project_id=b.id)
    assert s.exec(select(InboxMessage)).one().read_at is None


def test_concurrent_duplicate_and_triage(inbox):
    s, _, a, b = inbox
    engine = s.get_bind()
    barrier = Barrier(2)

    def write(_):
        with Session(engine) as worker:
            barrier.wait(timeout=5)
            return send(InboxRepository(worker, a.id), b.id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = pool.map(write, range(2))
    assert one == two
    assert len(events(s)) == 2

    def triage(archive):
        with Session(engine) as worker:
            repo = InboxRepository(worker, b.id)
            barrier.wait(timeout=5)
            return repo.archive(one.message_id) if archive else repo.mark_read(one.message_id)

    with ThreadPoolExecutor(max_workers=2) as pool:
        read, archived = pool.map(triage, (False, True))
    assert archived.read_at == read.read_at and archived.archived_at
    assert InboxRepository(s, b.id).get(one.message_id).archived_at == archived.archived_at
    assert [e.event_type for e in events(s)].count("inbox.archive") == 1


def test_event_failure_rolls_back_send_and_triage(inbox, monkeypatch):
    s, _, a, b = inbox
    engine = s.get_bind()
    one = send(InboxRepository(s, a.id), b.id)
    emit = StackOSEventEmitter.emit

    def fail(emitter, event):
        emit(emitter, event)
        raise RuntimeError("fixture audit failure")

    monkeypatch.setattr(StackOSEventEmitter, "emit", fail)
    with pytest.raises(RuntimeError, match="fixture audit failure"):
        send(InboxRepository(s, a.id), b.id, "new-key")
    with pytest.raises(RuntimeError, match="fixture audit failure"):
        InboxRepository(s, b.id).archive(one.message_id)
    with Session(engine) as verify:
        assert len(events(verify)) == 2
        row = verify.exec(select(InboxMessage)).one()
        assert row.message_id == one.message_id and row.archived_at is None


@pytest.mark.parametrize(
    "change",
    [
        {"body": "🔧" * 4097},
        {"body": "\u0000"},
        {"body": " "},
        {"subject": "x" * 161},
        {"subject": "API_KEY=private"},
        {"body": "Bearer example"},
        {"body": "$secret_ref"},
        {"body": "see secret_0123456789abcdef for details"},
        {"key": ""},
        {"kind": "reply"},
    ],
)
def test_reject_invalid_or_sensitive_payload(inbox, change):
    s, _, a, b = inbox
    with pytest.raises(ValidationError):
        send(InboxRepository(s, a.id), b.id, **change)
    assert not s.exec(select(InboxMessage)).all() and not events(s)


def test_run_scope_and_exact_byte_limits(inbox):
    s, _, a, b = inbox
    run = RunRepository(s).start(project_id=a.id, kind=RunKind.MAINTENANCE).data
    receipt = send(
        InboxRepository(s, a.id, run_id=run.id), b.id, subject="x" * 160, body="🔧" * 4096
    )
    assert InboxRepository(s, b.id).get(receipt.message_id).body == "🔧" * 4096
    assert [(e.project_id, e.run_id) for e in events(s)] == [(a.id, run.id), (b.id, None)]


@pytest.mark.asyncio
async def test_delete_source_then_recipient(inbox):
    s, settings, a, b = inbox
    receipt = send(InboxRepository(s, a.id), b.id)
    service = ProjectCleanupService(s, settings)

    async def remove(project):
        result = await service.delete(
            project.id,
            confirmation={
                "permanent": True,
                "project_id": project.id,
                "project_slug": project.slug,
            },
        )
        assert result.status == "deleted"

    await remove(a)
    page = InboxRepository(s, b.id).list(from_project_id=a.id, sender_query="Alpha")
    assert [row.message_id for row in page.items] == [receipt.message_id]
    detail = InboxRepository(s, b.id).get(receipt.message_id)
    assert detail.from_project_id == a.id and detail.from_project_name == "Alpha"
    await remove(b)
    assert not s.exec(select(InboxMessage)).all()
