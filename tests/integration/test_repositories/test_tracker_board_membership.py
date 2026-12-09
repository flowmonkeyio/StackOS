from __future__ import annotations

import pytest
from sqlmodel import Session, create_engine, select

from stackos.db.models import ProjectEvent, TaskTrackerLane, TrackerRevision, TrackerTask
from stackos.repositories.base import ConflictError, ValidationError
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.tracker.schema import TrackerTaskOut
from tests.helpers.sqlite_schema import capture_database_snapshot, restore_database_snapshot


def delivery(status):
    agent = {"name": "worker", "instructions": "Frozen contract"}
    return {
        "delivery": {
            "status": status,
            "job_ref": "task-delivery:fixture",
            "delivery_agent": agent,
            "review_agent": agent,
        }
    }


@pytest.mark.parametrize(
    ("status", "lane", "state", "column"),
    [
        ("not-started", "backlog", None, "backlog"),
        ("not-started", "planning", None, "todo"),
        ("not-started", "implementation", "queued", "todo"),
        ("not-started", "backlog", "running", "in-progress"),
        ("in-progress", "implementation", None, "in-progress"),
        ("in-progress", "implementation", "queued", "todo"),
        ("in-progress", "implementation", "running", "in-progress"),
        ("in-progress", "implementation", "stopped", "stopped"),
        ("complete", "done", "stopped", "done"),
        ("aborted", "done", "stopped", "aborted"),
        ("failed", "done", "stopped", "failed"),
        ("skipped", "done", "stopped", "skipped"),
        ("deferred", "done", "stopped", "backlog"),
    ],
)
def test_membership_is_a_projection_not_a_lifecycle(
    session, project_id, status, lane, state, column
):
    repo = TrackerRepository(session)
    task = repo.create_task(
        project_id=project_id,
        key="task",
        title="Task",
        status=status,
        lane_key=lane,
        metadata_json=delivery(state) if state else None,
    ).data.task
    assert task.board_column == column
    session.expire_all()
    reread = repo.get(project_id=project_id).tasks[0]
    assert reread.board_column == column
    assert reread.status == status


def test_placement_is_lane_only_idempotent_and_reorders_projected_cohort(session, project_id):
    repo = TrackerRepository(session)
    first = repo.create_task(project_id=project_id, key="first", title="First").data.task
    second = repo.create_task(project_id=project_id, key="second", title="Second").data.task
    backlog = repo.update_task_board(
        project_id=project_id,
        task_key=first.key,
        expected_status=first.status,
        expected_updated_at=first.updated_at,
        idempotency_key="backlog",
        board_column="backlog",
    ).data.task
    assert backlog.lane_key == backlog.board_column == "backlog"
    assert backlog.status == "not-started" and backlog.metadata_json is None
    with pytest.raises(ConflictError, match="anchor changed"):
        repo.update_task_board(
            project_id=project_id,
            task_key=backlog.key,
            expected_status=backlog.status,
            expected_updated_at=backlog.updated_at,
            idempotency_key="wrong-cohort",
            anchor_task_key=second.key,
            placement="before",
        )
    assert {task.key: task.board_column for task in repo.get(project_id=project_id).tasks} == {
        "first": "backlog",
        "second": "todo",
    }


def test_placement_retry_stale_and_resume_boundaries(session, project_id):
    repo = TrackerRepository(session)
    task = repo.create_task(
        project_id=project_id, key="legacy", title="Legacy", lane_key="planning"
    ).data.task
    intent = dict(
        project_id=project_id,
        task_key=task.key,
        expected_status=task.status,
        expected_updated_at=task.updated_at,
        idempotency_key="place",
        board_column="backlog",
    )
    saved = repo.update_task_board(**intent).data
    replay = repo.update_task_board(**intent).data
    assert replay.replayed and replay.rev == saved.rev
    with pytest.raises(ConflictError):
        repo.update_task_board(**{**intent, "idempotency_key": "stale"})
    with Session(session.get_bind()) as reader:
        reread = TrackerRepository(reader).get(project_id=project_id).tasks[0]
        assert reread.lane_key == reread.board_column == "backlog"
        assert reread.started_at is None
    deferred = repo.create_task(
        project_id=project_id,
        key="later",
        title="Later",
        status="deferred",
        metadata_json={
            "resume_condition": "Operator supplies input",
            "resume_owner_ref": "operator",
        },
    ).data.task
    with pytest.raises(ValidationError, match="resume deferred"):
        repo.update_task_board(
            project_id=project_id,
            task_key=deferred.key,
            expected_status=deferred.status,
            expected_updated_at=deferred.updated_at,
            idempotency_key="no-resume",
            board_column="todo",
        )
    assert (
        repo.get(project_id=project_id, task_key="later").tasks[0].metadata_json
        == deferred.metadata_json
    )


def test_queue_uses_actual_receipts_and_stop_resume_preserves_order(session, project_id):
    repo = TrackerRepository(session)
    repo.create_task(
        project_id=project_id,
        key="work",
        title="Work",
        status="in-progress",
        metadata_json=delivery("queued"),
    )
    ticket = repo.create_ticket(
        project_id=project_id, task_key="work", key="child", title="Child", status="in-progress"
    ).data.ticket
    identity = {
        "agent": "worker",
        "host_key": "codex",
        "model": "model",
        "started_at": "2026-11-12T00:00:00+00:00",
        "ticket_key": ticket.key,
        "invocation_id": "actual-call",
    }
    # A launch attempt without actual execution still belongs to Todo.
    evidence = {"automatic_delivery": {"attempt": 1, "delivery": {"launch": identity}}}
    repo.update_ticket(
        project_id=project_id,
        ticket_key=ticket.key,
        patch_json={"completion_evidence_json": evidence},
    )
    assert repo.get(project_id=project_id).tasks[0].board_column == "todo"
    evidence["automatic_delivery"]["delivery"]["execution"] = identity
    repo.update_ticket(
        project_id=project_id,
        ticket_key=ticket.key,
        patch_json={"completion_evidence_json": evidence},
    )
    task = repo.get(project_id=project_id).tasks[0]
    assert task.board_column == "in-progress"
    other = repo.create_task(
        project_id=project_id,
        key="other",
        title="Other",
        status="in-progress",
        metadata_json=delivery("stopped"),
    ).data.task
    stopped = repo.update_task(
        project_id=project_id, task_key="work", patch_json={"metadata_json": delivery("stopped")}
    ).data.task
    assert stopped.board_column == "stopped" and stopped.order_index < other.order_index
    same = repo.update_task(
        project_id=project_id, task_key="work", patch_json={"title": "Still stopped"}
    ).data.task
    assert same.order_index == stopped.order_index
    resumed = repo.update_task(
        project_id=project_id, task_key="work", patch_json={"metadata_json": delivery("queued")}
    ).data.task
    assert resumed.board_column == "in-progress"
    # A waiting gap does not erase the actual invocation after a fresh DB session.
    with Session(session.get_bind()) as reader:
        assert (
            TrackerRepository(reader)
            .get(project_id=project_id, task_key="work")
            .tasks[0]
            .board_column
            == "in-progress"
        )


def test_reorder_joins_raw_statuses_only_within_the_projected_column(session, project_id):
    repo = TrackerRepository(session)
    deferred = repo.create_task(
        project_id=project_id, key="later", title="Later", status="deferred"
    ).data.task
    backlog = repo.create_task(
        project_id=project_id, key="backlog", title="Backlog", lane_key="backlog"
    ).data.task
    todo = repo.create_task(project_id=project_id, key="todo", title="Todo").data.task
    result = repo.update_task_board(
        project_id=project_id,
        task_key=backlog.key,
        expected_status=backlog.status,
        expected_updated_at=backlog.updated_at,
        idempotency_key="mixed",
        anchor_task_key=deferred.key,
        placement="after",
    ).data
    assert result.changed
    rows = {row.key: row for row in session.exec(select(TrackerTask)).all()}
    assert rows["later"].order_index < rows["backlog"].order_index
    assert rows["todo"].order_index == todo.order_index


def test_legacy_receipts_and_patch_writer_use_the_same_projection(session, project_id):
    repo = TrackerRepository(session)
    task = repo.create_task(
        project_id=project_id, key="legacy-done", title="Done", status="complete"
    ).data.task
    old_receipt = task.model_dump(exclude={"board_column"})
    assert TrackerTaskOut.model_validate(old_receipt).board_column == "done"
    # A lookalike status without the validated handoff cannot manufacture Stopped.
    work = repo.create_task(
        project_id=project_id,
        key="work",
        title="Work",
        status="in-progress",
        metadata_json={"delivery": {"status": "stopped"}},
    ).data.task
    assert work.board_column == "in-progress"
    repo.create_task(
        project_id=project_id,
        key="stopped",
        title="Stopped",
        status="in-progress",
        metadata_json=delivery("stopped"),
    )
    result = repo.patch(
        project_id=project_id,
        patch_json={
            "tasks": {
                "work": {"metadata_json": delivery("stopped")},
            }
        },
    )
    stopped = result.data.task
    assert stopped.board_column == "stopped"
    rows = {task.key: task for task in repo.get(project_id=project_id).tasks}
    assert rows["work"].order_index < rows["stopped"].order_index
    before = rows["work"].order_index
    repo.patch(project_id=project_id, patch_json={"tasks": {"work": {"title": "Same column"}}})
    assert repo.get(project_id=project_id, task_key="work").tasks[0].order_index == before


@pytest.mark.parametrize("state", ["queued", "running", "stopped", "complete"])
@pytest.mark.parametrize("role", [None, "main_agent", "custom-role_1"])
def test_placement_does_not_change_open_handoff_or_restart_completed_one(
    session, project_id, state, role
):
    repo = TrackerRepository(session)
    metadata = delivery(state)
    if role:
        handoff = metadata["delivery"]
        handoff["agents"] = {role: handoff.pop("delivery_agent")}
        handoff.pop("review_agent")
    task = repo.create_task(
        project_id=project_id, key="task", title="Task", metadata_json=metadata
    ).data.task
    intent = dict(
        project_id=project_id,
        task_key=task.key,
        expected_status=task.status,
        expected_updated_at=task.updated_at,
        idempotency_key="place",
        board_column="backlog",
    )
    if state == "complete":
        saved = repo.update_task_board(**intent).data.task
        assert saved.board_column == "backlog"
        assert saved.metadata_json == task.metadata_json
    else:
        with pytest.raises(ValidationError, match="open delivery handoff"):
            repo.update_task_board(**intent)
        assert repo.get(project_id=project_id).tasks[0] == task


def test_legacy_setup_adds_backlog_without_rewriting_placement(session, project_id):
    repo = TrackerRepository(session)
    task = repo.create_task(
        project_id=project_id, key="legacy", title="Legacy", lane_key="planning"
    ).data.task
    lanes = session.exec(select(TaskTrackerLane)).all()
    for lane in lanes:
        if lane.key == "backlog":
            session.delete(lane)
    session.commit()
    prior = {lane.key: (lane.label, lane.position) for lane in lanes if lane.key != "backlog"}
    repo.ensure_tracker(project_id=project_id)
    session.commit()
    after = {
        lane.key: (lane.label, lane.position)
        for lane in session.exec(select(TaskTrackerLane)).all()
    }
    assert after.keys() == prior.keys() | {"backlog"}
    assert {key: after[key] for key in prior} == prior
    assert repo.get(project_id=project_id).tasks[0] == task


def test_placement_survives_closing_and_reopening_file_database(session, project_id, tmp_path):
    url = f"sqlite:///{tmp_path / 'board.db'}"
    engine = create_engine(url)
    restore_database_snapshot(engine, capture_database_snapshot(session.get_bind()))
    try:
        with Session(engine) as writer:
            repo = TrackerRepository(writer)
            task = repo.create_task(project_id=project_id, key="durable", title="Durable").data.task
            repo.update_task_board(
                project_id=project_id,
                task_key=task.key,
                expected_status=task.status,
                expected_updated_at=task.updated_at,
                idempotency_key="disk",
                board_column="backlog",
            )
    finally:
        engine.dispose()
    reopened = create_engine(url)
    try:
        with Session(reopened) as reader:
            task = TrackerRepository(reader).get(project_id=project_id, task_key="durable").tasks[0]
            assert task.lane_key == task.board_column == "backlog"
            assert task.status == "not-started" and task.started_at is None
    finally:
        reopened.dispose()


@pytest.mark.parametrize("default_ticket", [False, True])
def test_initial_receipt_import_also_enters_at_top(session, project_id, default_ticket):
    repo = TrackerRepository(session)
    other = repo.create_task(
        project_id=project_id, key="other", title="Other", status="in-progress"
    ).data.task
    identity = {
        "agent": "worker",
        "host_key": "codex",
        "model": "model",
        "started_at": "2026-11-12T00:00:00+00:00",
        "ticket_key": "work-work",
        "invocation_id": "recorded-call",
    }
    evidence = {
        "automatic_delivery": {
            "attempt": 1,
            "delivery": {
                "launch": identity,
                "execution": identity,
            },
        }
    }
    task = repo.create_task(
        project_id=project_id,
        key="work",
        title="Work",
        status="in-progress",
        metadata_json=delivery("queued"),
        create_default_ticket=default_ticket,
        completion_evidence_json=evidence if default_ticket else None,
    ).data.task
    if not default_ticket:
        task = repo.create_ticket(
            project_id=project_id,
            task_key="work",
            key="work-work",
            title="Recorded work",
            status="in-progress",
            completion_evidence_json=evidence,
        ).data.task
    assert task.board_column == "in-progress"
    assert task.order_index < other.order_index


@pytest.mark.parametrize("writer", ["list-create", "list-update"])
def test_bulk_arrival_failure_rolls_back_rank_receipt_events_and_revision(
    session, project_id, monkeypatch, writer
):
    repo = TrackerRepository(session)
    repo.create_task(project_id=project_id, key="other", title="Other", status="in-progress")
    repo.create_task(
        project_id=project_id,
        key="work",
        title="Work",
        status="in-progress",
        metadata_json=delivery("queued"),
    )
    if writer == "list-update":
        repo.create_ticket(
            project_id=project_id, task_key="work", key="child", title="Child", status="in-progress"
        )
    before = repo.get(project_id=project_id, task_key="work").tasks[0]
    revisions = [row.id for row in session.exec(select(TrackerRevision)).all()]
    events = [row.id for row in session.exec(select(ProjectEvent)).all()]
    identity = {
        "agent": "worker",
        "host_key": "codex",
        "model": "fixture",
        "started_at": "2026-11-12T00:00:00+00:00",
        "ticket_key": "child",
        "invocation_id": "recorded-call",
    }
    evidence = {
        "automatic_delivery": {
            "attempt": 1,
            "delivery": {
                "launch": identity,
                "execution": identity,
            },
        }
    }
    original = repo._record_tracker_task_change_event

    def fail_after_event(task, fields, **kwargs):
        original(task, fields, **kwargs)
        raise ValidationError("fixture arrival failure")

    monkeypatch.setattr(repo, "_record_tracker_task_change_event", fail_after_event)
    if writer == "list-create":
        with pytest.raises(ValidationError, match="fixture arrival failure"):
            repo.create_ticket_list(
                project_id=project_id,
                ticket_list_json={
                    "task_key": "work",
                    "tickets": [
                        {
                            "key": "child",
                            "title": "Child",
                            "status": "in-progress",
                            "completion_evidence_json": evidence,
                        }
                    ],
                },
            )
    else:
        result = repo.update_ticket_list(
            project_id=project_id,
            updates_json=[
                {
                    "ticket_key": "child",
                    "patch_json": {"completion_evidence_json": evidence},
                }
            ],
        )
        assert not result.data.valid
        assert result.data.results[0].error == "fixture arrival failure"
    session.expire_all()
    after = repo.get(project_id=project_id, task_key="work")
    assert after.tasks[0] == before
    assert all(ticket.completion_evidence_json is None for ticket in after.tickets)
    assert [row.id for row in session.exec(select(TrackerRevision)).all()] == revisions
    assert [row.id for row in session.exec(select(ProjectEvent)).all()] == events


def test_board_write_standalone_fingerprint_unchanged_and_server_isolation(session, project_id):
    import hashlib
    import json

    from stackos.auth import UserPrincipal
    from stackos.db.models import IdempotencyKey, Project
    from stackos.repositories.base import NotFoundError

    repo = TrackerRepository(session)
    task = repo.create_task(project_id=project_id, key="board-fp", title="Board FP").data.task
    expected_standalone = hashlib.sha256(
        json.dumps(
            {
                "project_id": project_id,
                "task_key": task.key,
                "expected_status": task.status,
                "expected_updated_at": task.updated_at.isoformat(),
                "priority_key": "p0",
                "anchor_task_key": None,
                "placement": None,
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    local = repo.update_task_board(
        project_id=project_id,
        task_key=task.key,
        expected_status=task.status,
        expected_updated_at=task.updated_at,
        idempotency_key="local-intent",
        priority_key="p0",
        actor="local-user:operator",
    ).data
    assert local.request_sha256 == expected_standalone

    # Bind project to server principal; legacy standalone receipt cannot be adopted.
    project = session.get(Project, project_id)
    assert project is not None
    project.owner_user_id = "owner-a"
    project.environment_id = "board-env"
    session.add(project)
    session.commit()

    session.info["user_principal"] = UserPrincipal("owner-a", "board-env")
    session.info["server_environment_id"] = "board-env"
    with pytest.raises(ConflictError, match="different Board intent"):
        repo.update_task_board(
            project_id=project_id,
            task_key=task.key,
            expected_status=task.status,
            expected_updated_at=task.updated_at,
            idempotency_key="local-intent",
            priority_key="p0",
        )

    # Server write appends authenticated_identity to fingerprint OUTSIDE patch_json
    # and derives server-user actor regardless of caller actor string.
    saved = repo.update_task_board(
        project_id=project_id,
        task_key=task.key,
        expected_status=local.task.status,
        expected_updated_at=local.task.updated_at,
        idempotency_key="server-intent",
        priority_key="p1",
        actor="spoofed-actor",
    ).data
    assert saved.request_sha256 != expected_standalone
    rev = session.exec(
        select(TrackerRevision)
        .where(
            TrackerRevision.project_id == project_id,
            TrackerRevision.change_kind == "board",
        )
        .order_by(TrackerRevision.id.desc())
    ).first()
    assert rev is not None
    assert rev.actor == "server-user:board-env:owner-a"
    assert "authenticated_identity" not in (rev.patch_json or {})
    assert session.exec(select(IdempotencyKey)).all()

    # Foreign user gets NotFoundError inside the locked transaction.
    session.info["user_principal"] = UserPrincipal("owner-b", "board-env")
    with pytest.raises(NotFoundError):
        repo.update_task_board(
            project_id=project_id,
            task_key=task.key,
            expected_status=saved.task.status,
            expected_updated_at=saved.task.updated_at,
            idempotency_key="foreign-intent",
            priority_key="p3",
        )

    # Cleanup-in-progress project fails ConflictError inside the locked transaction.
    session.info["user_principal"] = UserPrincipal("owner-a", "board-env")
    project = session.get(Project, project_id)
    assert project is not None
    project.cleanup_json = {"status": "deleting"}
    session.add(project)
    session.commit()
    with pytest.raises(ConflictError, match="cleanup"):
        repo.update_task_board(
            project_id=project_id,
            task_key=task.key,
            expected_status=saved.task.status,
            expected_updated_at=saved.task.updated_at,
            idempotency_key="cleanup-intent",
            priority_key="p2",
        )


async def _exercise_server_work_operations_e2e(engine, selected, monkeypatch) -> None:
    from uuid import uuid4

    from apscheduler.schedulers.background import BackgroundScheduler
    from sqlalchemy import delete

    from stackos import task_delivery
    from stackos.auth import UserPrincipal
    from stackos.db.models import Experiment, Project, Run, TrackerTicket
    from stackos.local_runtime.exchange import InvocationExchange
    from stackos.operations.dispatcher import OperationDispatcher
    from stackos.operations.registry import build_operation_registry
    from stackos.repositories.projects import ProjectRepository
    from stackos.repositories.run_plans import RunPlanRepository
    from stackos.repositories.workspaces import LocalRuntimeConnectionRepository

    principal = UserPrincipal(str(uuid4()), selected.environment_id)
    expected_actor = f"server-user:{principal.environment_id}:{principal.user_id}"
    project_id: int | None = None
    scheduler = BackgroundScheduler()
    exchange = InvocationExchange()
    try:
        with Session(engine) as session:
            session.info["user_principal"] = principal
            session.info["server_environment_id"] = selected.environment_id
            project_id = (
                ProjectRepository(session)
                .create(
                    slug="pg-work-" + uuid4().hex,
                    name="PG Work proof",
                    domain="example.test",
                )
                .data.id
            )
        assert project_id is not None
        dispatcher = OperationDispatcher(build_operation_registry())
        registry = build_operation_registry()

        def bind(s: Session) -> Session:
            s.info["user_principal"] = principal
            s.info["server_environment_id"] = selected.environment_id
            return s

        # 1. tracker.createTask + board edits (LOCK TABLE IN SHARE ROW EXCLUSIVE MODE).
        with Session(engine) as session:
            bind(session)
            t1 = (
                await dispatcher.dispatch(
                    "tracker.createTask",
                    {
                        "project_id": project_id,
                        "key": "pg-alpha",
                        "title": "PG Alpha",
                        "created_by": "spoof",
                        "response_mode": "raw",
                    },
                    session=session,
                    surface="rest",
                    settings=selected,
                    auth_scope="verified-user",
                )
            ).payload["data"]["task"]
            assert t1["created_by"] == expected_actor
            await dispatcher.dispatch(
                "tracker.createTask",
                {
                    "project_id": project_id,
                    "key": "pg-beta",
                    "title": "PG Beta",
                    "response_mode": "raw",
                },
                session=session,
                surface="rest",
                settings=selected,
                auth_scope="verified-user",
            )
            prio = (
                await dispatcher.dispatch(
                    "tracker.updateTaskPriority",
                    {
                        "project_id": project_id,
                        "task_key": "pg-alpha",
                        "expected_status": t1["status"],
                        "expected_updated_at": t1["updated_at"],
                        "idempotency_key": "pg-prio-1",
                        "priority_key": "p0",
                        "response_mode": "raw",
                    },
                    session=session,
                    surface="rest",
                    settings=selected,
                    auth_scope="verified-user",
                )
            ).payload["data"]
            t1 = prio["task"]
            assert t1["priority_key"] == "p0"
            reordered = (
                await dispatcher.dispatch(
                    "tracker.reorderTask",
                    {
                        "project_id": project_id,
                        "task_key": "pg-alpha",
                        "expected_status": t1["status"],
                        "expected_updated_at": t1["updated_at"],
                        "idempotency_key": "pg-move-1",
                        "anchor_task_key": "pg-beta",
                        "placement": "before",
                        "response_mode": "raw",
                    },
                    session=session,
                    surface="rest",
                    settings=selected,
                    auth_scope="verified-user",
                )
            ).payload["data"]
            t1 = reordered["task"]
            placed = (
                await dispatcher.dispatch(
                    "tracker.placeTask",
                    {
                        "project_id": project_id,
                        "task_key": "pg-alpha",
                        "expected_status": t1["status"],
                        "expected_updated_at": t1["updated_at"],
                        "idempotency_key": "pg-place-1",
                        "board_column": "backlog",
                        "response_mode": "raw",
                    },
                    session=session,
                    surface="rest",
                    settings=selected,
                    auth_scope="verified-user",
                )
            ).payload["data"]
            assert placed["task"]["board_column"] == "backlog"
            # Verify LATERAL json_array_members on real PG via taskActivity (reorder batch event).
            act = (
                await dispatcher.dispatch(
                    "tracker.taskActivity",
                    {
                        "project_id": project_id,
                        "task_key": "pg-alpha",
                        "response_mode": "raw",
                    },
                    session=session,
                    surface="rest",
                    settings=selected,
                    auth_scope="verified-user",
                )
            ).payload
            assert any(item["kind"] == "tracker.tasks.changed" for item in act["items"])

        # 2. LATERAL + normalized type + scalar text extraction in taskResults and board SQL.
        with Session(engine) as session:
            bind(session)
            run = Run(project_id=project_id, kind="run-plan", status="running")
            session.add(run)
            session.flush()
            run_id = run.id
            assert run_id is not None
            repo = TrackerRepository(session)
            repo.create_ticket(
                project_id=project_id, task_key="pg-alpha", key="pg-child", title="PG Child"
            )
            ticket_row = session.exec(
                select(TrackerTicket).where(
                    TrackerTicket.project_id == project_id, TrackerTicket.key == "pg-child"
                )
            ).one()
            ticket_row.run_id = run_id
            session.add(ticket_row)
            good_exp = Experiment(
                project_id=project_id, hypothesis="Int run", linked_run_ids_json=[run_id]
            )
            bad_str = Experiment(
                project_id=project_id,
                hypothesis="Str run",
                linked_run_ids_json=[str(run_id)],  # type: ignore[list-item]
            )
            bad_bool = Experiment(
                project_id=project_id,
                hypothesis="Bool run",
                linked_run_ids_json=[True],  # type: ignore[list-item]
            )
            bad_float = Experiment(
                project_id=project_id,
                hypothesis="Float run",
                linked_run_ids_json=[float(run_id) + 0.5],  # type: ignore[list-item]
            )
            session.add_all([good_exp, bad_str, bad_bool, bad_float])
            session.commit()
            good_exp_id = good_exp.id

            res = repo.task_results(
                project_id=project_id, task_key="pg-alpha", source_kind="experiment"
            )
            assert [item.source_id for item in res.items] == [good_exp_id]
            empty_res = repo.task_results(project_id=project_id, task_key="pg-beta")
            assert empty_res.items == []

            # 3. Connected startDelivery, runPlan.abort, and localRuntime.reconcile on real PG.
            conn = LocalRuntimeConnectionRepository(session).authorize(
                project_id, selected.server_url
            )
            conn_row = LocalRuntimeConnectionRepository(session).owned(
                project_id, conn["connection_id"]
            )
            exchange.poll(conn_row, None)
            repo.create_task(project_id=project_id, key="pg-deliv", title="PG Delivery")
            repo.create_ticket(
                project_id=project_id, task_key="pg-deliv", key="pg-deliv-1", title="Work"
            )
            jobs: list[tuple] = []
            monkeypatch.setattr(scheduler, "add_job", lambda fn, **kw: jobs.append((fn, kw)))
            started_deliv = task_delivery.start_delivery(
                session=session,
                session_factory=lambda: bind(Session(engine)),
                scheduler=scheduler,
                project_id=project_id,
                task_key="pg-deliv",
                connection_id=conn["connection_id"],
                local_invocations=exchange,
                delivery_agent={"name": "builder", "instructions": "Build"},
                review_agent={"name": "reviewer", "instructions": "Review"},
            )
            assert started_deliv["status"] == "queued"
            assert len(jobs) == 1

            # Verify valid_delivery_json (LATERAL json_object_members) compiles & runs on PG.
            from stackos.repositories.tracker.board import valid_delivery_json

            valid_ids = session.exec(
                select(TrackerTask.id).where(
                    TrackerTask.project_id == project_id,
                    valid_delivery_json(TrackerTask.metadata_json),
                )
            ).all()
            assert len(valid_ids) >= 1

            # Reconcile an interrupted uncertain task on real PG.
            task_delivery._update_delivery(
                repo,
                project_id,
                "pg-deliv",
                status="stopped",
                slot_reserved=False,
                needs_attention=True,
                uncertain_invocation="pg-inv-1",
            )
            state_after = (
                repo.get(project_id=project_id, task_key="pg-deliv")
                .tasks[0]
                .metadata_json["delivery"]
            )
            reconciled = task_delivery.reconcile_connected_delivery(
                session,
                conn_row,
                exchange,
                task_key="pg-deliv",
                handoff_id=state_after["handoff_id"],
                invocation_id="pg-inv-1",
                outcome_note="Confirmed stopped on PG.",
            )
            assert reconciled["reconciled"] is True

            # runPlan.abort derives server-user actor on real PG.
            plan = (
                RunPlanRepository(session)
                .create(
                    project_id=project_id,
                    run_plan_json={
                        "schema_version": "stackos.run-plan.v1",
                        "key": "pg-abort-plan",
                        "title": "PG Abort",
                        "steps": [{"id": "work", "title": "Work"}],
                    },
                )
                .data
            )
            RunPlanRepository(session).start(plan.id, project_id=project_id)
            env, cancel = task_delivery.abort_run_plan(
                session,
                run_plan_id=plan.id,
                project_id=project_id,
                reason="PG abort check",
                actor="spoof",
                scheduler=scheduler,
            )
            assert env.data.status == "aborted"
            assert cancel["status"] == "state_only"
            abort_revs = session.exec(
                select(TrackerRevision).where(
                    TrackerRevision.project_id == project_id,
                    TrackerRevision.entity_key == f"workflow-{plan.id}",
                )
            ).all()
            assert any(rev.actor == expected_actor for rev in abort_revs)
            assert registry.get("tracker.taskResults") is not None
    finally:
        if project_id is not None:
            with Session(engine) as cleanup:
                cleanup.execute(delete(Project).where(Project.id == project_id))
                cleanup.commit()


@pytest.mark.asyncio
async def test_server_work_operations_e2e_on_sqlite(tmp_path, monkeypatch):
    from pydantic import SecretStr

    from stackos.config import Settings
    from stackos.db.connection import make_engine
    from stackos.db.migrate import upgrade_to_head

    base = Settings(
        data_dir=tmp_path / "data",
        state_dir=tmp_path / "state",
    )
    upgrade_to_head(base)
    selected = base.model_copy(
        update={
            "process_role": "server",
            "environment_id": "sqlite-work-e2e",
            "server_url": "http://127.0.0.1:18510",
            "supabase_url": "http://127.0.0.1:18521",
            "supabase_anon_key": SecretStr("synthetic-anon"),
        }
    )
    engine = make_engine(base.db_path)
    try:
        await _exercise_server_work_operations_e2e(engine, selected, monkeypatch)
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_postgres_work_operations_and_json_expressions(monkeypatch):
    import os

    from stackos.config import get_settings
    from stackos.db.connection import make_settings_engine
    from stackos.db.migrate import upgrade_to_head

    env_file = os.environ.get("STACKOS_TEST_POSTGRES_ENV_FILE")
    if not env_file:
        pytest.skip("real Postgres requires explicit STACKOS_TEST_POSTGRES_ENV_FILE")
    monkeypatch.setenv("STACKOS_ENV_FILE", env_file)
    selected = get_settings()
    assert selected.process_role == "server"
    upgrade_to_head(selected)
    engine = make_settings_engine(selected)
    assert engine.dialect.name == "postgresql"
    try:
        await _exercise_server_work_operations_e2e(engine, selected, monkeypatch)
    finally:
        engine.dispose()
