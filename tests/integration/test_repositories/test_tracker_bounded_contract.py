import hashlib
import json

import pytest
from sqlalchemy import event
from sqlmodel import Session

from stackos.db.models import Project
from stackos.operations.tracker.schemas import TrackerGetInput
from stackos.repositories.base import ValidationError
from stackos.repositories.tracker import TrackerRepository


def test_page_cursor_scope_fresh_revision_and_bounded_hydration(session, project_id, monkeypatch):
    repo = TrackerRepository(session)
    for key in ("a", "b", "c"):
        repo.create_task(project_id=project_id, key=key, title=key)
    hydrated = []
    original = repo._task_out_many

    def hydrate(tracker, rows, **kw):
        hydrated.append(len(rows))
        return original(tracker, rows, **kw)

    monkeypatch.setattr(repo, "_task_out_many", hydrate)
    sql = []

    def capture(_conn, _cursor, statement, _parameters, _context, _many):
        sql.append(statement)

    event.listen(session.get_bind(), "before_cursor_execute", capture)
    args = {
        "project_id": project_id,
        "include_graph": False,
        "task_index_only": True,
        "page_size": 1,
    }
    first = repo.get(**args)
    event.remove(session.get_bind(), "before_cursor_execute", capture)
    assert hydrated == [1]
    assert any("FROM tracker_tasks" in statement and "LIMIT" in statement for statement in sql)
    cursor = first.page.next_cursor
    foreign = Project(name="Foreign", slug="bounded-foreign", domain="foreign.example", locale="en")
    session.add(foreign)
    session.commit()
    repo.create_task(project_id=foreign.id, key="foreign", title="Foreign")
    for change in (
        {"project_id": foreign.id},
        {"task_statuses": ["not-started"]},
        {"page_size": 2},
    ):
        with pytest.raises(ValidationError, match="cursor"):
            repo.get(**{**args, **change, "page_cursor": cursor})
    for invalid in ("", "not-a-cursor", "e30=", "bnVsbA=="):
        with pytest.raises(ValidationError, match="cursor"):
            repo.get(**args, page_cursor=invalid)
    with Session(session.get_bind()) as writer:
        TrackerRepository(writer).update_task(
            project_id=project_id, task_key="b", patch_json={"title": "Changed"}
        )
    with pytest.raises(ValidationError, match="revision"):
        repo.get(**args, page_cursor=cursor)
    fresh = repo.get(**{**args, "page_size": 3})
    assert fresh.tracker.rev == fresh.page.read_revision
    assert next(task for task in fresh.tasks if task.key == "b").title == "Changed"


def test_oversized_stable_field_roundtrip_across_unrelated_change(session, project_id):
    repo = TrackerRepository(session)
    evidence = {"x": "😀é\n" * 80_000}
    repo.create_task(project_id=project_id, key="stable", title="Stable", context_json=evidence)
    args = {
        "project_id": project_id,
        "task_key": "stable",
        "task_index_only": True,
        "include_graph": False,
        "detail_field": "context_json",
        "detail_max_bytes": 16384,
    }
    first = repo.get(**args)
    assert first.total_bytes > 512 * 1024
    repo.update_task(project_id=project_id, task_key="stable", patch_json={"title": "Other field"})
    chunks = [first.content_part]
    part = first
    while part.has_more:
        part = repo.get(
            **args, detail_offset_bytes=part.next_offset_bytes, detail_sha256=part.sha256
        )
        assert part.sha256 == first.sha256
        assert 0 < part.returned_bytes <= 16384
        chunks.append(part.content_part)
    data = "".join(chunks).encode()
    assert len(data) == part.total_bytes
    assert hashlib.sha256(data).hexdigest() == part.sha256
    assert json.loads(data) == evidence
    for change in (
        {"detail_offset_bytes": 1},
        {"detail_field": "context_json.x"},
        {"detail_max_bytes": 3},
    ):
        with pytest.raises(ValidationError):
            repo.get(**{**args, **change})


@pytest.mark.parametrize(
    "change",
    [
        {"projection": "ui"},
        {"include_graph": True},
        {"page_size": 51},
        {"task_index_only": False},
        {"detail_field": "context_json"},
        {"block_state": "blocked"},
        {"dependency_ticket_key": "x"},
    ],
)
def test_invalid_page_scopes_reject_as_schema_errors(change):
    from pydantic import ValidationError as SchemaError

    with pytest.raises(SchemaError):
        TrackerGetInput.model_validate(
            {
                "project_id": 1,
                "task_index_only": True,
                "include_graph": False,
                "page_size": 20,
                **change,
            }
        )


def test_ticket_page_filters_and_empty_selection_keep_truthful_totals(session, project_id):
    repo = TrackerRepository(session)
    repo.create_task(
        project_id=project_id,
        key="filtered",
        title="Filtered",
        source_json={"template_key": "fixture"},
    )
    for index in range(4):
        repo.create_ticket(
            project_id=project_id,
            task_key="filtered",
            key=f"f-{index}",
            title="Ticket",
            assignee="chosen" if index % 2 == 0 else "other",
        )
    args = {
        "project_id": project_id,
        "task_key": "filtered",
        "include_graph": False,
        "page_size": 1,
        "assignee": "chosen",
        "workflow_key": "fixture",
        "statuses": ["not-started"],
    }
    first = repo.get(**args)
    second = repo.get(**args, page_cursor=first.page.next_cursor)
    assert [first.tickets[0].key, second.tickets[0].key] == ["f-0", "f-2"]
    assert first.page.total_matching == second.page.total_matching == 2
    assert not second.page.has_more
    empty = repo.get(**{**args, "statuses": ["complete"]})
    assert empty.page.total_matching == empty.page.returned_count == 0
    assert empty.scope_complete is True


@pytest.mark.parametrize("ticket_page", [False, True])
def test_change_during_hydration_does_not_return_mixed_revision_page(
    session, project_id, monkeypatch, ticket_page
):
    repo = TrackerRepository(session)
    repo.create_task(project_id=project_id, key="race", title="Before")
    if ticket_page:
        repo.create_ticket(project_id=project_id, task_key="race", key="child", title="Child")
    original = repo._task_out_many

    def changed(tracker, rows, **kwargs):
        result = original(tracker, rows, **kwargs)
        with Session(session.get_bind()) as writer:
            TrackerRepository(writer).update_task(
                project_id=project_id, task_key="race", patch_json={"title": "After"}
            )
        return result

    monkeypatch.setattr(repo, "_task_out_many", changed)
    with pytest.raises(ValidationError, match="revision"):
        repo.get(
            project_id=project_id,
            task_index_only=not ticket_page,
            task_key="race" if ticket_page else None,
            include_graph=False,
            page_size=1,
        )


def test_ticket_page_refreshes_held_parent_after_external_update(session, project_id):
    repo = TrackerRepository(session)
    repo.create_task(project_id=project_id, key="parent", title="Before")
    repo.create_ticket(project_id=project_id, task_key="parent", key="child", title="Child")
    tracker = repo._tracker_or_none(project_id=project_id)
    held_parent = repo._task_by_key(tracker.id, "parent")
    assert held_parent.title == "Before"

    with Session(session.get_bind()) as writer:
        TrackerRepository(writer).update_task(
            project_id=project_id,
            task_key="parent",
            patch_json={"title": "After", "context_json": {"revision": "current"}},
        )

    page = repo.get(project_id=project_id, task_key="parent", include_graph=False, page_size=1)
    assert page.scope_complete is True
    assert page.page.read_revision == page.tracker.rev
    assert page.tasks[0].title == "After"
    assert page.tasks[0].context_json == {"revision": "current"}
    assert page.tickets[0].task_key == "parent"
