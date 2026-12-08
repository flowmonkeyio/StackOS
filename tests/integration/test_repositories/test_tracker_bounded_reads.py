import hashlib
import json

import pytest

from stackos.repositories.base import ValidationError
from stackos.repositories.tracker import TrackerRepository


def test_task_and_ticket_pages_are_complete_and_fenced(session, project_id):
    repo = TrackerRepository(session)
    for index in range(55):
        repo.create_task(project_id=project_id, key=f"task-{index}", title=f"Task {index}")
        repo.create_ticket(
            project_id=project_id, task_key="task-0", key=f"ticket-{index}", title=f"Ticket {index}"
        )
    for index_only in (True, False):
        args = {
            "project_id": project_id,
            "include_graph": False,
            "page_size": 20,
            "task_index_only": index_only,
        }
        if not index_only:
            args["task_key"] = "task-0"
        seen = []
        while True:
            page = repo.get(**args)
            rows = page.tasks if index_only else page.tickets
            seen.extend(item.key for item in rows)
            assert page.page.total_matching == 55
            assert page.page.returned_count == len(rows)
            assert page.scope_complete is False
            if not page.page.has_more:
                break
            args["page_cursor"] = page.page.next_cursor
        assert len(seen) == len(set(seen)) == 55
    first = repo.get(project_id=project_id, include_graph=False, task_index_only=True, page_size=20)
    repo.create_task(project_id=project_id, key="later", title="Later")
    with pytest.raises(ValidationError, match="revision"):
        repo.get(
            project_id=project_id,
            include_graph=False,
            task_index_only=True,
            page_size=20,
            page_cursor=first.page.next_cursor,
        )


def test_large_field_chunks_roundtrip_and_reject_changed_content(session, project_id):
    repo = TrackerRepository(session)
    evidence = {"text": "😀é\n" * 30}
    repo.create_task(project_id=project_id, key="large", title="Large", context_json=evidence)
    args = {
        "project_id": project_id,
        "task_key": "large",
        "task_index_only": True,
        "include_graph": False,
        "detail_field": "context_json",
        "detail_max_bytes": 4,
    }
    chunks = []
    while True:
        part = repo.get(**args)
        chunks.append(part.content_part)
        assert 0 < part.returned_bytes <= 4
        if not part.has_more:
            break
        args.update(detail_offset_bytes=part.next_offset_bytes, detail_sha256=part.sha256)
    raw = "".join(chunks).encode()
    assert json.loads(raw) == evidence
    assert hashlib.sha256(raw).hexdigest() == part.sha256
    repo.update_task(
        project_id=project_id, task_key="large", patch_json={"context_json": {"changed": True}}
    )
    with pytest.raises(ValidationError, match="changed"):
        repo.get(**args)
