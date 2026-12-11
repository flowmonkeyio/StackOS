"""Connected cron reuses native stream lifetime and invocation readiness."""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlmodel import Session, select

from stackos.auth import UserPrincipal
from stackos.config import Settings
from stackos.db.connection import make_engine
from stackos.db.models import (
    AgentRequest,
    AgentRequestStatus,
    LocalRuntimeConnection,
    Project,
    RunPlan,
    ScheduledJob,
)
from stackos.host_mcp import service as native_host
from stackos.jobs.scheduler import build_scheduler
from stackos.jobs.workflow_schedules import WorkflowScheduleRuntime
from stackos.local_runtime.exchange import InvocationExchange, InvocationReport, NativeResult
from stackos.repositories.projects import ScheduledJobRepository, ScheduleExecution
from stackos.repositories.tracker import TrackerRepository
from stackos.workflows.template_loader import WorkflowTemplateLoader
from stackos.workflows.template_schema import WorkflowTemplateSpec
from tests.helpers.sqlite_schema import capture_database_snapshot, restore_database_snapshot


def test_schedule_selects_exactly_one_execution_target():
    connection_id = str(uuid4())
    assert ScheduleExecution(connection_id=connection_id).connection_id == connection_id
    assert ScheduleExecution(project_dir="/local").project_dir == "/local"
    for values in (
        {"project_dir": "/local", "connection_id": connection_id},
        {"connection_id": connection_id, "mcp_config_ref": {"path": "/local", "sha256": "a" * 64}},
    ):
        with pytest.raises(ValidationError):
            ScheduleExecution(**values)


@pytest.fixture
def engine(engine, tmp_path):
    database = make_engine(tmp_path / "connected-schedules.sqlite")
    restore_database_snapshot(database, capture_database_snapshot(engine))
    try:
        yield database
    finally:
        native_host.shutdown_usage()
        database.dispose()


@pytest.fixture
def connected_schedule(engine, tmp_path, monkeypatch):
    monkeypatch.setattr(native_host, "agent_selection_error", lambda *a, **kw: None)
    principal = UserPrincipal(str(uuid4()), "schedule-proof")
    exchange = InvocationExchange()
    settings = Settings()
    settings = settings.model_copy(
        update={"process_role": "server", "environment_id": principal.environment_id}
    )
    services = {"settings": settings, "local_invocations": exchange}
    clock = [datetime(2030, 1, 1, tzinfo=UTC)]
    with Session(engine) as session:
        project = Project(
            slug="connected-cron",
            name="Cron",
            domain="example.test",
            locale="en-US",
            owner_user_id=principal.user_id,
            environment_id=principal.environment_id,
        )
        session.add(project)
        session.flush()
        connection = LocalRuntimeConnection(
            id=str(uuid4()),
            project_id=project.id,
            owner_user_id=principal.user_id,
            environment_id=principal.environment_id,
            server_origin="http://127.0.0.1:20460",
            credential_digest=uuid4().hex,
            expires_at=time.time() + 3600,
        )
        session.add(connection)
        session.commit()
        session.info.update(
            user_principal=principal,
            server_environment_id=principal.environment_id,
            operation_services=services,
        )
        spec = WorkflowTemplateSpec.model_validate(
            {
                "schema_version": "stackos.workflow-template.v1",
                "key": "proof.connected-cron",
                "name": "Cron",
                "version": "0.1.0",
                "steps": [{"id": "work", "title": "Work"}],
            }
        )
        WorkflowTemplateLoader(session).save_project_template(project_id=project.id, spec=spec)
        row = (
            ScheduledJobRepository(session)
            .set(
                project_id=project.id,
                kind="proof",
                name="Proof",
                goal="Review the connected project's current context",
                cron_expr="* * * * *",
                timezone="UTC",
                template_key=spec.key,
                inputs_json={},
                execution_json={"connection_id": connection.id},
                enabled=True,
            )
            .data
        )
        session.expunge(connection)
    scheduler = build_scheduler(Settings(), engine)
    runtime = WorkflowScheduleRuntime(
        scheduler, lambda: Session(engine), operation_services=services, now=lambda: clock[0]
    )
    return runtime, scheduler, clock, connection, exchange, row.id


def test_disabled_supplied_target_must_be_owned(connected_schedule, engine):
    from stackos.repositories.base import NotFoundError

    _runtime, _scheduler, _clock, connection, _exchange, row_id = connected_schedule
    with Session(engine) as session:
        session.info.update(
            user_principal=UserPrincipal(connection.owner_user_id, connection.environment_id),
            server_environment_id=connection.environment_id,
        )
        repo = ScheduledJobRepository(session)
        before = session.get(ScheduledJob, row_id).model_dump()
        with pytest.raises(NotFoundError):
            repo.set(
                project_id=connection.project_id,
                kind="proof",
                cron_expr="* * * * *",
                enabled=False,
                execution_json={"connection_id": str(uuid4())},
            )
        assert session.get(ScheduledJob, row_id).model_dump() == before


@pytest.mark.parametrize(
    "target", ["absent", "revoked", "expired", "foreign", "environment", "project"]
)
def test_disabled_target_integrity_and_activation(connected_schedule, engine, target):
    from stackos.repositories.base import NotFoundError, ValidationError

    _runtime, _scheduler, _clock, connection, _exchange, _row_id = connected_schedule
    with Session(engine) as session:
        session.info.update(
            user_principal=UserPrincipal(connection.owner_user_id, connection.environment_id),
            server_environment_id=connection.environment_id,
        )
        execution = None
        if target != "absent":
            row = session.get(LocalRuntimeConnection, connection.id)
            if target == "revoked":
                row.revoked_at = datetime.now(UTC).replace(tzinfo=None)
            elif target == "expired":
                row.expires_at = time.time() - 1
            elif target == "foreign":
                row.owner_user_id = str(uuid4())
            elif target == "environment":
                row.environment_id = "another-environment"
            elif target == "project":
                # Keep the persisted connection but ask from another owned project.
                project = Project(
                    slug="other",
                    name="Other",
                    domain="example.test",
                    locale="en-US",
                    owner_user_id=connection.owner_user_id,
                    environment_id=connection.environment_id,
                )
                session.add(project)
                session.flush()
            session.add(row)
            session.commit()
            execution = {"connection_id": connection.id}
        project_id = project.id if target == "project" else connection.project_id
        repo = ScheduledJobRepository(session)
        args = dict(
            project_id=project_id,
            kind="draft",
            cron_expr="* * * * *",
            name="Draft",
            goal="Harmless",
            timezone="UTC",
            execution_json=execution,
        )
        if target in {"foreign", "environment", "project"}:
            with pytest.raises(NotFoundError):
                repo.set(**args, enabled=False)
            assert not any(row.kind == "draft" for row in repo.list(project_id))
        else:
            saved = repo.set(**args, enabled=False).data
            assert not saved.enabled
            with pytest.raises(ValidationError):
                repo.set(**args, enabled=True)
            assert not repo.list(project_id)[-1].enabled


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["edit", "disable", "remove"])
async def test_dispatched_native_snapshot_survives_future_changes(
    connected_schedule, engine, monkeypatch, change
):
    runtime, _scheduler, clock, connection, exchange, row_id = connected_schedule
    exchange.poll(connection, None)
    runtime.connect(connection_id=connection.id)
    commands = []
    reports = []
    reporter = ThreadPoolExecutor(max_workers=1)
    original_offer = exchange.offer

    def native_boundary(selected, call, launch, *, trace_id: str | None = None):
        handoff = original_offer(selected, call, launch, trace_id=trace_id)
        command = exchange.poll(selected, None)
        commands.append(command)
        original_identity = handoff.identity
        original_launch = handoff.launch.model_copy(deep=True)
        with Session(engine) as session:
            session.info.update(
                user_principal=UserPrincipal(connection.owner_user_id, connection.environment_id),
                server_environment_id=connection.environment_id,
                operation_services={"schedule_reconcile": runtime.reconcile},
            )
            repo = ScheduledJobRepository(session)
            if change == "remove":
                repo.remove(row_id, project_id=connection.project_id)
            elif change == "disable":
                repo.toggle(row_id, project_id=connection.project_id, enabled=False)
            else:
                second = LocalRuntimeConnection(
                    id=str(uuid4()),
                    project_id=connection.project_id,
                    owner_user_id=connection.owner_user_id,
                    environment_id=connection.environment_id,
                    server_origin=connection.server_origin,
                    credential_digest=uuid4().hex,
                    expires_at=time.time() + 3600,
                )
                session.add(second)
                session.commit()
                repo.set(
                    project_id=connection.project_id,
                    kind="proof",
                    name="Future B",
                    goal="Future B goal",
                    cron_expr="* * * * *",
                    timezone="UTC",
                    enabled=True,
                    execution_json={"connection_id": second.id},
                )
        assert exchange._calls[connection.id] is handoff
        assert selected.id == connection.id
        assert handoff.identity == original_identity
        assert handoff.launch == original_launch
        assert not call.cancelled.is_set()
        retained = exchange.poll(selected, call.invocation_id)
        assert retained["invocation_id"] == command["invocation_id"]
        assert retained["state"] == "dispatched"
        assert not retained["needs_attention"]

        def delayed_report():
            # Enter invoke's real wait loop before the original computer reports.
            # A synchronous report from offer hides post-dispatch generation fences.
            time.sleep(1.25)
            return exchange.report(
                selected,
                InvocationReport(
                    invocation_id=call.invocation_id,
                    attempt=call.scope.attempt,
                    state="completed",
                    outcome=NativeResult(
                        exit_code=0,
                        thread_id="original-a-session",
                        result={
                            "status": "success",
                            "summary": "Original A result",
                            "run_plan_id": None,
                        },
                    ),
                ),
            )

        reports.append(reporter.submit(delayed_report))
        return handoff

    monkeypatch.setattr(exchange, "offer", native_boundary)
    registration = runtime.registrations[row_id]
    clock[0] = registration.due
    try:
        await runtime._fire(row_id=row_id, registration=registration)
    finally:
        reporter.shutdown(wait=True)
    for report in reports:
        report.result()
    assert len(commands) == 1
    with Session(engine) as session:
        request = session.exec(select(AgentRequest)).one()
        assert request.status == AgentRequestStatus.RESOLVED, request.metadata_json.get(
            "schedule_error"
        )
        native = request.metadata_json["native_execution"]
        assert "original-a-session" in str(native)
        assert "Original A result" in str(native)
        assert request.metadata_json["goal"] == "Review the connected project's current context"
        assert json.loads(commands[0]["launch"]["prompt"])["goal"] == request.metadata_json["goal"]


@pytest.mark.asyncio
async def test_target_edit_fences_queued_a_and_arms_future_b(connected_schedule, engine):
    runtime, _scheduler, _clock, connection, _exchange, row_id = connected_schedule
    runtime.connect(connection_id=connection.id)
    original = runtime.registrations[row_id]
    with Session(engine) as session:
        session.info.update(
            user_principal=UserPrincipal(connection.owner_user_id, connection.environment_id),
            server_environment_id=connection.environment_id,
            operation_services={"schedule_reconcile": runtime.reconcile},
        )
        second = LocalRuntimeConnection(
            id=str(uuid4()),
            project_id=connection.project_id,
            owner_user_id=connection.owner_user_id,
            environment_id=connection.environment_id,
            server_origin=connection.server_origin,
            credential_digest=uuid4().hex,
            expires_at=time.time() + 3600,
        )
        session.add(second)
        session.commit()
        second_id = second.id
        ScheduledJobRepository(session).set(
            project_id=connection.project_id,
            kind="proof",
            name="Future B",
            goal="Future B goal",
            cron_expr="* * * * *",
            timezone="UTC",
            enabled=True,
            execution_json={"connection_id": second_id},
        )
    assert runtime._current(row_id, original) is None
    await runtime._fire(row_id=row_id, registration=original)
    runtime.connect(connection_id=second_id)
    current = runtime.registrations[row_id]
    assert current is not original
    assert runtime._current(row_id, current).execution_json["connection_id"] == second_id
    with Session(engine) as session:
        assert session.exec(select(AgentRequest)).all() == []


@pytest.mark.asyncio
async def test_connected_stream_is_scoped_and_reconnect_is_future_only(connected_schedule, engine):
    runtime, scheduler, clock, connection, _exchange, row_id = connected_schedule
    scheduler.start(paused=True)
    try:
        local = runtime.connect()  # Standalone presence cannot arm online schedules.
        foreign = runtime.connect(connection_id=str(uuid4()))
        assert row_id not in runtime.registrations
        native = runtime.connect(connection_id=connection.id)
        old = runtime.registrations[row_id]
        runtime.disconnect(local)
        runtime.disconnect(foreign)
        assert runtime.registrations[row_id] is old
        runtime.disconnect(native)
        clock[0] = old.due + timedelta(minutes=10)
        current = runtime.connect(connection_id=connection.id)
        assert runtime.registrations[row_id].due > clock[0]
        runtime.disconnect(native)
        await runtime._fire(row_id=row_id, registration=old)
        with Session(engine) as session:
            assert session.exec(select(AgentRequest)).all() == []
        runtime.disconnect(current)
    finally:
        scheduler.shutdown(wait=False)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "unavailable", ["never_polled", "stale", "revoked", "expired", "unresolved"]
)
async def test_admission_rechecks_bound_computer_before_creating_work(
    connected_schedule, engine, unavailable
):
    runtime, _scheduler, clock, connection, exchange, row_id = connected_schedule
    runtime.connect(connection_id=connection.id)
    if unavailable != "never_polled":
        exchange.poll(connection, None)
    if unavailable == "stale":
        identity, seen = exchange._seen[connection.id]
        exchange._seen[connection.id] = identity, seen - 31
    if unavailable == "unresolved":
        with Session(engine) as session:
            TrackerRepository(session).create_task(
                project_id=connection.project_id,
                key="uncertain",
                title="Unknown prior outcome",
                metadata_json={
                    "delivery": {"connection_id": connection.id, "needs_attention": True}
                },
            )
    if unavailable in {"revoked", "expired"}:
        with Session(engine) as session:
            row = session.get(LocalRuntimeConnection, connection.id)
            if unavailable == "revoked":
                row.revoked_at = datetime.now(UTC).replace(tzinfo=None)
            else:
                row.expires_at = time.time() - 1
            session.add(row)
            session.commit()
    registration = runtime.registrations[row_id]
    clock[0] = registration.due
    await runtime._fire(row_id=row_id, registration=registration)
    with Session(engine) as session:
        assert session.exec(select(AgentRequest)).all() == []
        assert session.get(ScheduledJob, row_id).last_run_status == "unavailable"


@pytest.mark.asyncio
@pytest.mark.parametrize("outcome", ["success", "blocked", "unknown"])
async def test_ready_connected_schedule_runs_project_main_without_creating_workflow(
    connected_schedule, engine, monkeypatch, outcome
):
    runtime, _scheduler, clock, connection, exchange, row_id = connected_schedule
    exchange.poll(connection, None)
    runtime.connect(connection_id=connection.id)
    commands = []
    offer = exchange.offer

    def report_native_result(connection, call, launch, *, trace_id: str | None = None):
        handoff = offer(connection, call, launch, trace_id=trace_id)
        commands.append(exchange.poll(connection, None))
        exchange.report(
            connection,
            InvocationReport(
                invocation_id=call.invocation_id,
                attempt=call.scope.attempt,
                state="unknown" if outcome == "unknown" else "completed",
                outcome=None
                if outcome == "unknown"
                else NativeResult(
                    exit_code=0,
                    thread_id="connected-main",
                    result={
                        "status": outcome,
                        "summary": "Observed native result",
                        "run_plan_id": None,
                    },
                ),
            ),
        )
        return handoff

    monkeypatch.setattr(exchange, "offer", report_native_result)
    registration = runtime.registrations[row_id]
    clock[0] = registration.due
    await runtime._fire(row_id=row_id, registration=registration)
    with Session(engine) as session:
        recorded = session.exec(select(AgentRequest)).all()
        assert len(commands) == 1, [
            request.metadata_json.get("schedule_error") for request in recorded
        ]
    command = commands[0]
    assert command["scope"]["agent"] == "project-main"
    assert command["scope"]["request_id"] is not None
    assert "project_dir" not in command["launch"]["prompt"]
    assert "scheduler has created no plan" in command["launch"]["instructions"]
    with Session(engine) as session:
        request = session.exec(select(AgentRequest)).one()
        assert request.id == command["scope"]["request_id"]
        assert request.status == (
            AgentRequestStatus.RESOLVED if outcome == "success" else AgentRequestStatus.CLAIMED
        )
        assert request.metadata_json["native_execution"]["snapshot"]["project_dir"] is None
        assert session.exec(select(RunPlan)).all() == []
        assert session.get(ScheduledJob, row_id).last_run_status == (
            "failed" if outcome == "unknown" else outcome
        )
    if outcome == "unknown":
        assert exchange.snapshot(connection)["needs_attention"]
    else:
        assert connection.id not in exchange._calls
    # The same occurrence cannot be admitted twice, including blocked/unknown work.
    await runtime._launch(
        runtime._current(row_id, runtime.registrations[row_id]), registration.due, lambda: True
    )
    assert len(commands) == 1
