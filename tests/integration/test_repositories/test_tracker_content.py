from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlmodel import Session, create_engine, select

from stackos.db.models import IdempotencyKey, RunPlanStepStatus, TrackerRevision
from stackos.repositories.base import ConflictError, NotFoundError, ValidationError
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.tracker import TrackerRepository
from tests.helpers.sqlite_schema import capture_database_snapshot, restore_database_snapshot


def _create(session, project_id):
    return (
        TrackerRepository(session)
        .create_task(
            project_id=project_id,
            key="content-task",
            title="Keep title",
            goal="Keep goal",
            description="Original",
            context_json={"source": {"ref": "source-1"}},
        )
        .data.task
    )


def _save(session, project_id, task, intent="input-1", **content):
    return TrackerRepository(session).update_task_content(
        project_id=project_id,
        task_key=task.key,
        expected_updated_at=task.updated_at,
        idempotency_key=intent,
        **content,
    )


@pytest.mark.asyncio
async def test_verified_owner_content_dispatch(session, project_id, settings):
    from stackos.auth import UserPrincipal
    from stackos.db.models import Project
    from stackos.operations.dispatcher import OperationDispatcher
    from stackos.operations.registry import build_operation_registry

    task = _create(session, project_id)
    project = session.get(Project, project_id)
    project.owner_user_id = "owner-a"
    project.environment_id = "content-test"
    session.add(project)
    session.commit()
    session.info["user_principal"] = UserPrincipal("owner-a", "content-test")
    selected = settings.model_copy(
        update={"process_role": "server", "environment_id": "content-test"}
    )
    result = await OperationDispatcher(build_operation_registry()).dispatch(
        "tracker.updateTaskContent",
        {
            "project_id": project_id,
            "task_key": task.key,
            "expected_updated_at": task.updated_at.isoformat(),
            "idempotency_key": "server-intent",
            "additional_input": "Owner input",
            "response_mode": "raw",
        },
        session=session,
        surface="rest",
        settings=selected,
        auth_scope="verified-user",
    )
    assert result.payload["data"]["input"]["actor"] == "server-user:content-test:owner-a"
    assert set(result.payload["data"]["task"]) == {
        "id",
        "project_id",
        "key",
        "description",
        "updated_at",
    }


def test_content_save_preserves_execution_and_appends_audited_input(session, project_id):
    task = _create(session, project_id)
    before = task.model_dump(exclude={"description", "context_json", "updated_at"})
    result = _save(session, project_id, task, description="Revised", additional_input="First input")
    saved = result.data.task
    assert saved.model_dump(exclude={"description", "context_json", "updated_at"}) == before
    assert saved.description == "Revised"
    assert saved.context_json["source"] == {"ref": "source-1"}
    assert saved.context_json["operator_inputs"] == [result.data.input.model_dump(mode="json")]
    second = _save(session, project_id, saved, "input-2", description="", additional_input="Second")
    assert second.data.task.description == ""
    assert [item["text"] for item in second.data.task.context_json["operator_inputs"]] == [
        "First input",
        "Second",
    ]
    revisions = session.exec(
        select(TrackerRevision).where(TrackerRevision.change_kind == "content")
    ).all()
    assert len(revisions) == 2
    assert revisions[0].actor == "local-user:operator"
    assert revisions[0].patch_json["additional_input"]["text"] == "First input"
    assert revisions[0].before_json["description"] == "Original"
    assert revisions[0].after_json["description"] == "Revised"


def test_retry_is_intent_bound_and_stale_content_fails_without_writes(session, project_id):
    task = _create(session, project_id)
    first = _save(session, project_id, task, additional_input="Once")
    replay = _save(session, project_id, task, additional_input="Once")
    assert replay.data.replayed is True
    assert replay.data.rev == first.data.rev
    assert len(replay.data.task.context_json["operator_inputs"]) == 1
    with pytest.raises(ConflictError, match="different task content submission"):
        _save(session, project_id, task, additional_input="Changed intent")
    other = (
        TrackerRepository(session)
        .create_task(project_id=project_id, key="other-task", title="Other task")
        .data.task
    )
    with pytest.raises(ConflictError, match="different task content submission"):
        _save(session, project_id, other, additional_input="Once")
    with pytest.raises(ConflictError, match="task changed") as error:
        _save(session, project_id, task, "new-intent", description="Stale")
    assert "current_updated_at" in error.value.data
    assert len(session.exec(select(IdempotencyKey)).all()) == 1
    assert (
        len(
            session.exec(
                select(TrackerRevision).where(TrackerRevision.change_kind == "content")
            ).all()
        )
        == 1
    )


def test_legacy_local_fingerprint_and_receipt_cannot_be_adopted(session, project_id):
    import hashlib
    import json

    from stackos.auth import UserPrincipal
    from stackos.db.models import Project
    from stackos.repositories.tracker.schema import TrackerTaskContentOut, TrackerTaskOut

    task = _create(session, project_id)
    local = _save(session, project_id, task, additional_input="Once")
    expected_hash = hashlib.sha256(
        json.dumps(
            {
                "project_id": project_id,
                "task_key": task.key,
                "expected_updated_at": task.updated_at.isoformat(),
                "description": None,
                "additional_input": "Once",
            },
            sort_keys=True,
            ensure_ascii=False,
        ).encode()
    ).hexdigest()
    assert local.data.request_sha256 == expected_hash
    round_trip = TrackerTaskContentOut.model_validate_json(local.data.model_dump_json())
    assert isinstance(round_trip.task, TrackerTaskOut)
    assert round_trip.task == local.data.task
    stored_before = session.exec(select(IdempotencyKey)).one().model_dump(mode="json")
    project = session.get(Project, project_id)
    project.owner_user_id = "owner"
    project.environment_id = "content-test"
    session.add(project)
    session.commit()
    session.info["user_principal"] = UserPrincipal("owner", "content-test")
    with pytest.raises(ConflictError):
        _save(session, project_id, task, additional_input="Once")
    assert session.exec(select(IdempotencyKey)).one().model_dump(mode="json") == stored_before
    session.info.clear()
    replay = _save(session, project_id, task, additional_input="Once")
    assert replay.data.replayed is True
    assert replay.data.task == local.data.task


def test_content_save_redacts_text_in_task_history_and_raw_receipt(session, project_id):
    task = _create(session, project_id)
    secret = "sk-proj-" + "a" * 48
    result = _save(
        session,
        project_id,
        task,
        description=f"api_key={secret}",
        additional_input=f"Authorization: Bearer {secret}",
    )
    assert secret not in result.model_dump_json()
    for row in session.exec(select(TrackerRevision)).all():
        assert secret not in row.model_dump_json()
    assert secret not in session.exec(select(IdempotencyKey)).one().model_dump_json()


def test_malformed_inputs_are_not_replaced_and_failed_save_is_atomic(
    session, project_id, monkeypatch
):
    task = _create(session, project_id)
    repo = TrackerRepository(session)
    broken = repo.update_task(
        project_id=project_id,
        task_key=task.key,
        patch_json={"context_json": {"operator_inputs": "broken"}},
    ).data.task
    with pytest.raises(ValidationError, match="need repair"):
        _save(session, project_id, broken, description="Should not save", additional_input="No")
    current = repo.get(project_id=project_id).tasks[0]
    assert current.description == "Original"
    assert current.context_json["operator_inputs"] == "broken"
    original_record = repo._record_revision

    def fail_after_revision(*args, **kwargs):
        original_record(*args, **kwargs)
        raise RuntimeError("synthetic transaction failure")

    monkeypatch.setattr(repo, "_record_revision", fail_after_revision)
    with pytest.raises(RuntimeError, match="synthetic"):
        repo.update_task_content(
            project_id=project_id,
            task_key=current.key,
            expected_updated_at=current.updated_at,
            idempotency_key="failed-save",
            description="Never commit",
        )
    assert repo.get(project_id=project_id).tasks[0].description == "Original"
    assert session.exec(select(IdempotencyKey)).all() == []
    assert (
        session.exec(select(TrackerRevision).where(TrackerRevision.change_kind == "content")).all()
        == []
    )


def test_task_scope_and_mirror_content_survive_controller_sync(session, project_id):
    plans = RunPlanRepository(session)
    plan = plans.create(
        project_id=project_id,
        run_plan_json={
            "schema_version": "stackos.run-plan.v1",
            "key": "content-mirror",
            "title": "Workflow title",
            "goal": "Canonical goal",
            "steps": [{"id": "prepare", "title": "Prepare"}],
        },
        created_by="codex",
    ).data
    repo = TrackerRepository(session)
    before = repo.get(project_id=project_id, run_plan_id=plan.id)
    task = before.tasks[0]
    result = _save(
        session,
        project_id,
        task,
        description="Human description",
        additional_input="Retain this input",
    )
    after = repo.get(project_id=project_id, run_plan_id=plan.id)
    assert after.tickets == before.tickets
    assert after.dependencies == before.dependencies
    started = plans.start(plan.id, project_id=project_id).data
    plans.claim_step(
        run_plan_id=plan.id, run_id=started.run_id, step_id="prepare", claimed_by="codex"
    )
    plans.record_step(
        run_plan_id=plan.id,
        run_id=started.run_id,
        step_id="prepare",
        status=RunPlanStepStatus.SUCCESS,
        result_json={"summary": "Done"},
    )
    synced = repo.get(project_id=project_id, run_plan_id=plan.id).tasks[0]
    assert synced.description == "Human description"
    assert (
        synced.context_json["operator_inputs"] == result.data.task.context_json["operator_inputs"]
    )
    assert (synced.title, synced.goal) == (task.title, task.goal)
    with pytest.raises(NotFoundError):
        repo.update_task_content(
            project_id=project_id,
            task_key="unknown",
            expected_updated_at=task.updated_at,
            idempotency_key="missing",
            description="No",
        )


def test_concurrent_saves_serialize_and_reject_the_stale_writer(session, project_id, tmp_path):
    task = _create(session, project_id)
    engine = create_engine(
        f"sqlite:///{tmp_path / 'content.db'}",
        connect_args={"check_same_thread": False, "timeout": 10},
    )
    restore_database_snapshot(engine, capture_database_snapshot(session.get_bind()))
    barrier = Barrier(2)

    def submit(index):
        with Session(engine) as writer:
            barrier.wait(timeout=5)
            try:
                return _save(
                    writer,
                    project_id,
                    task,
                    f"concurrent-{index}",
                    additional_input=f"Input {index}",
                ).data
            except ConflictError:
                return None

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            results = list(executor.map(submit, [1, 2]))
        assert sum(result is not None for result in results) == 1
        with Session(engine) as reader:
            saved = TrackerRepository(reader).get(project_id=project_id).tasks[0]
            assert len(saved.context_json["operator_inputs"]) == 1
            assert len(reader.exec(select(IdempotencyKey)).all()) == 1
            assert (
                len(
                    reader.exec(
                        select(TrackerRevision).where(TrackerRevision.change_kind == "content")
                    ).all()
                )
                == 1
            )
    finally:
        engine.dispose()


@pytest.fixture
def content_postgres_engine(monkeypatch):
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
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def content_postgres_target(content_postgres_engine):
    from uuid import uuid4

    from sqlalchemy import delete

    from stackos.auth import UserPrincipal
    from stackos.db.connection import engine_server_environment_id
    from stackos.db.models import Project
    from stackos.repositories.projects import ProjectRepository

    env_id = engine_server_environment_id(content_postgres_engine) or "stackos-h2-955"
    principal = UserPrincipal(str(uuid4()), env_id)
    with Session(content_postgres_engine) as writer:
        writer.info["user_principal"] = principal
        project_id = (
            ProjectRepository(writer)
            .create(slug="content-" + uuid4().hex, name="Content proof", domain="example.test")
            .data.id
        )
        task = _create(writer, project_id)
    try:
        yield project_id, task, principal
    finally:
        with Session(content_postgres_engine) as cleanup:
            cleanup.execute(delete(Project).where(Project.id == project_id))
            cleanup.commit()


def _content_counts(engine, project_id):
    from stackos.db.models import TaskTracker, TrackerTask

    with Session(engine) as reader:
        task = reader.exec(select(TrackerTask).where(TrackerTask.project_id == project_id)).one()
        tracker = reader.exec(select(TaskTracker).where(TaskTracker.project_id == project_id)).one()
        revisions = reader.exec(
            select(TrackerRevision).where(
                TrackerRevision.project_id == project_id, TrackerRevision.change_kind == "content"
            )
        ).all()
        receipts = reader.exec(
            select(IdempotencyKey).where(IdempotencyKey.project_id == project_id)
        ).all()
        return (
            task.model_dump(mode="json"),
            tracker.rev,
            [r.model_dump(mode="json") for r in revisions],
            [r.response_json for r in receipts],
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("unit", ["seconds", "milliseconds"])
async def test_postgres_content_numeric_timestamp_receipt_and_replay(
    content_postgres_engine, content_postgres_target, unit
):
    from datetime import datetime
    from decimal import Decimal

    import httpx
    from pydantic import SecretStr
    from starlette.requests import Request

    from stackos.api.errors import conflict_handler
    from stackos.cli.server_session import (
        CONTENT_PATH,
        NativeSession,
        ServerSession,
        SessionFailure,
        catalogue_content_arguments,
    )
    from stackos.config import get_settings
    from stackos.operations.dispatcher import OperationDispatcher
    from stackos.operations.registry import build_operation_registry

    project_id, task, principal = content_postgres_target
    delta = task.updated_at - datetime(1970, 1, 1)
    seconds = Decimal(delta.days * 86400 + delta.seconds) + Decimal(delta.microseconds) / 1000000
    submitted = str(seconds if unit == "seconds" else seconds * 1000)
    args = {
        "project_id": project_id,
        "task_key": task.key,
        "expected_updated_at": submitted,
        "idempotency_key": "numeric-intent",
        "additional_input": "Numeric timestamp input",
        "response_mode": "raw",
    }
    assert catalogue_content_arguments({"arguments": args}) == args
    selected = get_settings()
    assert selected.environment_id == principal.environment_id
    native = ServerSession(selected)
    saved = NativeSession(
        server_url=native.origin,
        environment_id=principal.environment_id,
        user_id=principal.user_id,
        cookie=SecretStr("opaque-synthetic-cookie"),
        csrf_token=SecretStr("synthetic-csrf"),
    )
    dispatcher = OperationDispatcher(build_operation_registry())
    with Session(content_postgres_engine) as writer:
        writer.info["user_principal"] = principal
        first = await dispatcher.dispatch(
            "tracker.updateTaskContent",
            args,
            session=writer,
            surface="rest",
            settings=selected,
            auth_scope="verified-user",
        )
    # Observe actual commit before decoding; a decoder failure cannot hide rollback.
    persisted = _content_counts(content_postgres_engine, project_id)
    assert len(persisted[2]) == len(persisted[3]) == 1
    assert (
        native._content_response(httpx.Response(200, json=first.payload), saved, args)
        == first.payload
    )
    with Session(content_postgres_engine) as retry:
        retry.info["user_principal"] = principal
        replay = await dispatcher.dispatch(
            "tracker.updateTaskContent",
            args,
            session=retry,
            surface="rest",
            settings=selected,
            auth_scope="verified-user",
        )
    assert replay.payload["data"]["replayed"] is True
    assert (
        native._content_response(httpx.Response(200, json=replay.payload), saved, args)
        == replay.payload
    )
    stale_args = {**args, "idempotency_key": "numeric-stale"}
    with Session(content_postgres_engine) as stale:
        stale.info["user_principal"] = principal
        with pytest.raises(ConflictError) as error:
            await dispatcher.dispatch(
                "tracker.updateTaskContent",
                stale_args,
                session=stale,
                surface="rest",
                settings=selected,
                auth_scope="verified-user",
            )
    response = await conflict_handler(
        Request({"type": "http", "path": CONTENT_PATH, "headers": [], "query_string": b""}),
        error.value,
    )
    with pytest.raises(SessionFailure) as projected:
        native._data_response(
            httpx.Response(response.status_code, content=response.body),
            saved,
            CONTENT_PATH,
            params=stale_args,
        )
    assert projected.value.status == 409
    assert (
        projected.value.body["data"]["expected_updated_at"]
        == error.value.data["expected_updated_at"]
    )
    assert projected.value.body["data"]["next_operations"] == ["tracker.get"]
    assert _content_counts(content_postgres_engine, project_id) == persisted


@pytest.mark.parametrize("identical", [False, True], ids=["distinct-intents", "identical-intent"])
def test_postgres_content_contention(
    content_postgres_engine, content_postgres_target, identical, record_property
):
    from threading import Event
    from time import monotonic

    from sqlalchemy import event

    project_id, task, principal = content_postgres_target
    before = _content_counts(content_postgres_engine, project_id)
    barrier = Barrier(2)
    first_locked, second_attempting, overlap_observed = Event(), Event(), Event()
    backend_pids = {}

    def submit(index):
        with Session(content_postgres_engine) as writer:
            writer.info.update(
                user_principal=principal, server_environment_id=principal.environment_id
            )
            connection = writer.connection()
            backend_pids[index] = connection.exec_driver_sql("SELECT pg_backend_pid()").scalar_one()

            def before_lock(conn, cursor, statement, parameters, context, executemany):
                if statement.startswith("LOCK TABLE tracker_tasks") and index == 2:
                    assert first_locked.wait(timeout=10)
                    second_attempting.set()

            def after_lock(conn, cursor, statement, parameters, context, executemany):
                if statement.startswith("LOCK TABLE tracker_tasks") and index == 1:
                    first_locked.set()
                    assert second_attempting.wait(timeout=10)
                    deadline = monotonic() + 10
                    with content_postgres_engine.connect().execution_options(
                        isolation_level="AUTOCOMMIT"
                    ) as observer:
                        while monotonic() < deadline:
                            waiting = observer.exec_driver_sql(
                                "SELECT wait_event_type FROM pg_stat_activity WHERE pid=%s",
                                (backend_pids[2],),
                            ).scalar_one()
                            if waiting == "Lock":
                                overlap_observed.set()
                                return
                            overlap_observed.wait(timeout=0.01)
                    pytest.fail(
                        "second actual PostgreSQL writer never waited on the held reservation"
                    )

            event.listen(connection, "before_cursor_execute", before_lock)
            event.listen(connection, "after_cursor_execute", after_lock)
            barrier.wait(timeout=10)
            try:
                return _save(
                    writer,
                    project_id,
                    task,
                    "same" if identical else f"intent-{index}",
                    additional_input="Once" if identical else f"Input {index}",
                ).data
            except ConflictError:
                return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(submit, [1, 2]))
    assert overlap_observed.is_set()
    assert sum(row is not None for row in results) == (2 if identical else 1)
    if identical:
        assert sorted(row.replayed for row in results) == [False, True]
        assert results[0].task == results[1].task
    after = _content_counts(content_postgres_engine, project_id)
    record_property(
        "postgres_content",
        {
            "dialect": content_postgres_engine.dialect.name,
            "project_id": project_id,
            "task_id": task.id,
            "user_id": principal.user_id,
            "environment_id": principal.environment_id,
            "identical": identical,
            "overlapping_postgresql_lock_wait_observed": overlap_observed.is_set(),
            "revision_before": before[1],
            "revision_after": after[1],
            "content_revisions": len(after[2]),
            "receipts": len(after[3]),
            "inputs": len(after[0]["context_json"]["operator_inputs"]),
        },
    )
    assert after[1] == before[1] + 1
    assert len(after[2]) == len(after[3]) == 1
    assert len(after[0]["context_json"]["operator_inputs"]) == 1
    assert after[2][0]["actor"] == f"server-user:{principal.environment_id}:{principal.user_id}"
    assert set(after[3][0]["data"]["task"]) == {
        "id",
        "project_id",
        "key",
        "description",
        "updated_at",
    }
    assert {k: v for k, v in after[0].items() if k not in {"context_json", "updated_at"}} == {
        k: v for k, v in before[0].items() if k not in {"context_json", "updated_at"}
    }


@pytest.mark.parametrize("stage", ["revision-flushed", "receipt-flushed"])
def test_postgres_content_rollback(
    content_postgres_engine, content_postgres_target, monkeypatch, stage, record_property
):
    from sqlalchemy import event

    project_id, task, principal = content_postgres_target
    before = _content_counts(content_postgres_engine, project_id)
    with Session(content_postgres_engine) as writer:
        writer.info.update(user_principal=principal, server_environment_id=principal.environment_id)
        repo = TrackerRepository(writer)
        if stage == "revision-flushed":
            original = repo._record_revision

            def fail_after_revision(*args, **kwargs):
                original(*args, **kwargs)
                assert writer.exec(
                    select(TrackerRevision).where(
                        TrackerRevision.project_id == project_id,
                        TrackerRevision.change_kind == "content",
                    )
                ).one()
                raise RuntimeError("injected after revision flush")

            monkeypatch.setattr(repo, "_record_revision", fail_after_revision)
        else:

            def fail_after_receipt(session):
                session.flush()
                assert session.exec(
                    select(IdempotencyKey).where(IdempotencyKey.project_id == project_id)
                ).one()
                raise RuntimeError("injected after receipt flush")

            event.listen(writer, "before_commit", fail_after_receipt)
        with pytest.raises(RuntimeError, match="injected"):
            repo.update_task_content(
                project_id=project_id,
                task_key=task.key,
                expected_updated_at=task.updated_at,
                idempotency_key="rollback",
                description="Changed",
                additional_input="Once",
            )
    assert _content_counts(content_postgres_engine, project_id) == before
    with Session(content_postgres_engine) as retry:
        retry.info["user_principal"] = principal
        saved = _save(
            retry, project_id, task, "rollback", description="Changed", additional_input="Once"
        )
        assert saved.data.replayed is False
        replay = _save(
            retry, project_id, task, "rollback", description="Changed", additional_input="Once"
        )
        assert replay.data.replayed is True and replay.data.rev == saved.data.rev
    after = _content_counts(content_postgres_engine, project_id)
    record_property(
        "postgres_content",
        {
            "dialect": content_postgres_engine.dialect.name,
            "project_id": project_id,
            "task_id": task.id,
            "stage": stage,
            "fresh_reader_full_rollback": True,
            "revision_before": before[1],
            "revision_after_retry": after[1],
            "content_revisions": len(after[2]),
            "receipts": len(after[3]),
        },
    )
    assert after[1] == before[1] + 1
    assert len(after[2]) == len(after[3]) == 1


def test_postgres_content_current_owner_before_replay(
    content_postgres_engine, content_postgres_target
):
    from stackos.auth import UserPrincipal
    from stackos.db.models import Project

    project_id, task, principal = content_postgres_target
    with Session(content_postgres_engine) as writer:
        writer.info["user_principal"] = principal
        original = _save(writer, project_id, task, additional_input="Once")
    with Session(content_postgres_engine) as retained:
        retained.info["user_principal"] = principal
        assert retained.get(Project, project_id).owner_user_id == principal.user_id
        with Session(content_postgres_engine) as transfer:
            project = transfer.get(Project, project_id)
            project.owner_user_id = "new-owner"
            transfer.add(project)
            transfer.commit()
        with pytest.raises(NotFoundError):
            _save(retained, project_id, task, additional_input="Once")
        retained.info["user_principal"] = UserPrincipal("new-owner", principal.environment_id)
        with pytest.raises(ConflictError):
            _save(retained, project_id, task, additional_input="Once")
    after = _content_counts(content_postgres_engine, project_id)
    assert len(after[2]) == len(after[3]) == 1
    assert after[3][0]["data"]["request_sha256"] == original.data.request_sha256
