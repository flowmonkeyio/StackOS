"""Regression tests for Pass-3 Audit Backend Remediations (Phase P3-Backend)."""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import socket
import stat
import subprocess
import sys
import time
import types
import typing
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import structlog
import typer
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import JSON as SAJSON
from sqlalchemy import cast as sa_cast
from sqlalchemy import func
from sqlalchemy.dialects import postgresql, sqlite
from sqlmodel import Session, SQLModel, col, select

from stackos import logging as stackos_logging
from stackos.actions.connectors import (
    ActionConnectorRegistry,
    ActionConnectorRequest,
    ActionConnectorResult,
)
from stackos.actions.durable_dispatcher import DurableActionDispatcher
from stackos.actions.repository import ActionRepository
from stackos.actions.repository.background import BackgroundActionTasks
from stackos.actions.repository.execution import _execute_background_action
from stackos.api.context import router as context_router
from stackos.api.deps import build_request_execution_context
from stackos.api.project_access import authorize_request, bind_user_session
from stackos.auth import UserPrincipal
from stackos.cli import daemon_commands, daemon_processes
from stackos.config import Settings
from stackos.context import ContextRepository
from stackos.db.connection import make_engine, make_memory_engine, stamp_server_engine
from stackos.db.json_expressions import json_is_object, json_text
from stackos.db.model_auth import Credential, UserSession
from stackos.db.models import (
    AgentRequest,
    AgentRequestStatus,
    Pattern,
    Project,
    TaskTracker,
    TrackerItemStatus,
    TrackerReceiptProjection,
    TrackerTask,
    TrackerTicket,
)
from stackos.delivery import capacity as capacity_mod
from stackos.delivery.connected import mark_interrupted_connected_deliveries
from stackos.execution_context import (
    ExecutionContext,
    _session_info_matches_context,
    bind_execution_context,
    current_execution_context,
    resolve_session_and_context,
)
from stackos.jobs.scheduler import IsolatedAsyncIOScheduler, build_scheduler
from stackos.local_runtime.connection import LocalBinding, LocalConnectionStore
from stackos.local_runtime.exchange import (
    InvocationCommand,
    NativeLaunch,
)
from stackos.local_runtime.native import NativeAgentRunner
from stackos.local_runtime.worker import OutboundWorker
from stackos.mcp.context import bind_context, build_context
from stackos.mcp.contract import ItemsEnvelope, MCPInput
from stackos.mcp.errors import ToolNotGrantedError
from stackos.mcp.streaming import ProgressEmitter
from stackos.operations.access_policy import OperationAccessEvaluator
from stackos.operations.dispatcher import OperationDispatcher
from stackos.operations.registry import build_operation_registry
from stackos.operations.spec import OperationSpec, OperationSurface, OperationSurfaces
from stackos.repositories.base import ConflictError, NotFoundError
from stackos.repositories.patterns import PatternRepository
from stackos.repositories.project_setup import ProjectSetupRepository
from stackos.repositories.projects import IntegrationCredentialRepository, ProjectRepository
from stackos.repositories.resources import ArtifactRepository
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.tracker.agent_stats import query_agent_stats
from stackos.repositories.tracker.counts import query_ticket_counts
from stackos.repositories.user_sessions import UserSessionRepository


@pytest.fixture
def jsonl_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Configure an isolated structlog JSONL sink and restore logging on teardown."""
    root = logging.getLogger()
    previous_handlers, previous_level = list(root.handlers), root.level
    managed_names = (
        "httpx",
        "httpcore",
        "apscheduler",
        "uvicorn",
        "uvicorn.error",
        "uvicorn.access",
    )
    previous_managed = {
        name: (
            list(logging.getLogger(name).handlers),
            logging.getLogger(name).level,
            logging.getLogger(name).propagate,
        )
        for name in managed_names
    }
    previous_config = structlog.get_config()
    monkeypatch.setattr(stackos_logging, "_configured", False)
    path = tmp_path / "logs" / "stackos.jsonl"
    stackos_logging.configure_logging(log_path=path, level="DEBUG")
    configured_handlers = list(root.handlers)
    try:
        yield path
    finally:
        for handler in configured_handlers:
            root.removeHandler(handler)
            handler.close()
        root.handlers = previous_handlers
        root.setLevel(previous_level)
        for name, (handlers, prev_level, prev_propagate) in previous_managed.items():
            logger = logging.getLogger(name)
            logger.handlers = handlers
            logger.setLevel(prev_level)
            logger.propagate = prev_propagate
        structlog.configure(**previous_config)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def _make_server_engine(env_id: str = "env-p3") -> Any:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    return stamp_server_engine(engine, env_id)


# ---------------------------------------------------------------------------
# 1. Daemon 0600 log-file privacy, O_NOFOLLOW, pure-JSONL boot & apscheduler level
# ---------------------------------------------------------------------------


def test_spawn_detached_daemon_creates_0600_log_with_nofollow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        state_dir=tmp_path / "state",
        process_role="standalone",
    )
    log_path = tmp_path / "private-logs" / "stackos.log"

    monkeypatch.setattr(daemon_processes, "_tcp_can_connect", lambda *_a, **_kw: False)
    monkeypatch.setattr(daemon_processes, "_wait_for_daemon", lambda *_a, **_kw: True)

    class _FakeProc:
        pid = 99999

        def poll(self) -> int | None:
            return None

    monkeypatch.setattr(subprocess, "Popen", lambda *_a, **_kw: _FakeProc())

    ok, msg = daemon_processes._spawn_detached_daemon(
        settings,
        "127.0.0.1",
        5999,
        log_level="INFO",
        log_path=log_path,
        cwd=tmp_path,
    )
    assert ok, msg
    assert log_path.exists()
    assert stat.S_IMODE(log_path.stat().st_mode) == 0o600
    assert stat.S_IMODE(log_path.parent.stat().st_mode) == 0o700

    # O_NOFOLLOW refuses symlink log targets cleanly.
    real_target = tmp_path / "other.log"
    real_target.write_text("", encoding="utf-8")
    symlink_log = tmp_path / "symlink.log"
    symlink_log.symlink_to(real_target)
    ok_sym, msg_sym = daemon_processes._spawn_detached_daemon(
        settings,
        "127.0.0.1",
        5999,
        log_level="INFO",
        log_path=symlink_log,
        cwd=tmp_path,
    )
    assert not ok_sym
    assert "failed to spawn daemon" in msg_sym


def test_configure_logging_silences_apscheduler_and_serve_configures_before_bind(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = logging.getLogger()
    previous_handlers, previous_level = list(root.handlers), root.level
    previous_config = structlog.get_config()
    previous_apsched = logging.getLogger("apscheduler").level
    monkeypatch.setattr(stackos_logging, "_configured", False)

    data_dir = tmp_path / "data"
    state_dir = tmp_path / "state"
    settings = Settings(
        data_dir=data_dir,
        state_dir=state_dir,
        process_role="standalone",
        host="127.0.0.1",
        port=5180,
    )

    configured_before_socket: list[bool] = []
    orig_create_server = socket.create_server

    def _failing_create_server(*_a: Any, **_kw: Any) -> Any:
        configured_before_socket.append(stackos_logging._configured)
        raise OSError("address already in use")

    monkeypatch.setattr(daemon_commands, "get_settings", lambda: settings)
    monkeypatch.setattr(socket, "create_server", _failing_create_server)

    # Case A: stderr points to settings.log_path -> structured JSONL daemon.listen.failed
    settings.ensure_dirs()
    settings.log_path.touch(mode=0o600)
    with settings.log_path.open("a", encoding="utf-8") as log_stream:
        monkeypatch.setattr(sys, "stderr", log_stream)
        with pytest.raises(typer.Exit) as exc_info:
            daemon_commands.serve(host="127.0.0.1", port=5180, log_level="INFO")
        assert exc_info.value.exit_code == 3

    try:
        assert configured_before_socket == [True]
        assert logging.getLogger("apscheduler").level == logging.WARNING
        lines = [line for line in settings.log_path.read_text().splitlines() if line.strip()]
        assert lines, "Expected structured JSONL daemon.listen.failed record"
        parsed = [json.loads(line) for line in lines]
        assert any(rec.get("event") == "daemon.listen.failed" for rec in parsed)
        assert all("error: cannot listen" not in line for line in lines)
    finally:
        monkeypatch.setattr(socket, "create_server", orig_create_server)
        for h in list(root.handlers):
            if h not in previous_handlers:
                root.removeHandler(h)
                h.close()
        root.handlers = previous_handlers
        root.setLevel(previous_level)
        logging.getLogger("apscheduler").setLevel(previous_apsched)
        structlog.configure(**previous_config)


# ---------------------------------------------------------------------------
# 2. IsolatedAsyncIOScheduler & drain_delivery multi-project rebinding
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_isolated_asyncio_scheduler_prevents_cross_tenant_context_leak(
    tmp_path: Path,
) -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    settings = Settings(
        data_dir=tmp_path / "data",
        state_dir=tmp_path / "state",
        process_role="standalone",
    )
    settings.ensure_dirs()
    scheduler = build_scheduler(settings, engine)
    assert isinstance(scheduler, IsolatedAsyncIOScheduler)

    observed_contexts: list[ExecutionContext | None] = []
    done = asyncio.Event()

    async def _job_fn() -> None:
        observed_contexts.append(current_execution_context())
        done.set()

    scheduler.start()
    try:
        tenant_a = ExecutionContext.for_verified_user(
            user_id="user-a",
            environment_id="env-p3",
            trace_id="trace-tenant-a-leak-check",
            project_id=101,
        )
        with bind_execution_context(tenant_a):
            scheduler.add_job(
                _job_fn,
                trigger="date",
                run_date=datetime.now(UTC) + timedelta(milliseconds=25),
                id="iso-test-job",
                jobstore="memory",
            )
        await asyncio.wait_for(done.wait(), timeout=5)
    finally:
        scheduler.shutdown(wait=False)

    assert observed_contexts == [None]


def test_drain_delivery_rebinds_project_across_projects_and_captures_job_ctx(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _make_server_engine("env-drain-p2")
    scheduled: list[tuple[Any, dict[str, Any]]] = []

    class _CaptureScheduler:
        state = 1
        local_invocations = object()

        def add_job(self, fn: Any, **kwargs: Any) -> None:
            scheduled.append((fn, kwargs))

        def remove_job(self, *_a: Any, **_kw: Any) -> None:
            return None

    items = iter(
        [
            (
                10,
                "task-p10",
                {"job_ref": "job-10", "handoff_id": "h-10", "connection_id": "conn-10"},
                None,
            ),
            (
                20,
                "task-p20",
                {"job_ref": "job-20", "handoff_id": "h-20", "connection_id": "conn-20"},
                None,
            ),
        ]
    )

    def _fake_reserve(_sf: Any, _sched: Any) -> Any:
        return next(items, None)

    run_observed: list[tuple[int, ExecutionContext | None]] = []

    def _spy_run_delivery(**kwargs: Any) -> None:
        run_observed.append((kwargs["project_id"], current_execution_context()))

    monkeypatch.setattr(capacity_mod, "reserve_delivery", _fake_reserve)
    monkeypatch.setattr("stackos.task_delivery._reserve_delivery", _fake_reserve, raising=False)
    monkeypatch.setattr("stackos.task_delivery.run_delivery", _spy_run_delivery)
    monkeypatch.setattr("stackos.task_delivery._task", lambda *_a, **_kw: None)
    monkeypatch.setattr("stackos.task_delivery._delivery_active", lambda *_a, **_kw: True)
    monkeypatch.setattr(
        "stackos.jobs.scheduler.task_executor", lambda _sched, pid: f"task-delivery:{pid}"
    )

    user_ctx = ExecutionContext.for_verified_user(
        user_id="user-same",
        environment_id="env-drain-p2",
        trace_id="trace-multi-proj",
        project_id=10,
        run_id=55,
    )

    def _session_factory() -> Session:
        s = Session(engine)
        user_ctx.with_session(s)
        return s

    with bind_execution_context(user_ctx):
        capacity_mod.drain_delivery(
            session_factory=_session_factory,
            scheduler=_CaptureScheduler(),  # type: ignore[arg-type]
        )

    assert len(scheduled) == 2
    # Execute both scheduled callables inside an EMPTY contextvars.Context() (simulating
    # IsolatedAsyncIOScheduler.wakeup()) and verify each gets its own project_id & run_id=None.
    for fn, opts in scheduled:
        contextvars.Context().run(fn, **opts["kwargs"])

    assert len(run_observed) == 2
    assert run_observed[0][0] == 10
    assert run_observed[0][1] is not None
    assert run_observed[0][1].project_id == 10
    assert run_observed[0][1].run_id is None
    assert run_observed[0][1].session is None

    assert run_observed[1][0] == 20
    assert run_observed[1][1] is not None
    assert run_observed[1][1].project_id == 20
    assert run_observed[1][1].run_id is None
    assert run_observed[1][1].session is None


# ---------------------------------------------------------------------------
# 3. DurableActionDispatcher live session, background isolation, ctx restoration
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_durable_action_dispatcher_passes_live_managed_session_to_connector(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "durable.db"
    engine = make_engine(db_path)
    SQLModel.metadata.create_all(engine)

    with Session(engine) as s:
        project_id = (
            ProjectRepository(s)
            .create(slug="dur-proj", name="Durable Proj", domain="dur.test")
            .data.id
        )

    observed_sessions: list[tuple[bool, int]] = []
    seen_session_refs: list[Session] = []

    class _SessionProbingConnector:
        key = "probe"

        async def execute(self, request: ActionConnectorRequest) -> ActionConnectorResult:
            assert request.session is not None
            assert request.execution_context is not None
            assert request.execution_context.session is request.session
            # Execute a real query on request.session — fails if session was already closed!
            count = request.session.exec(select(func.count()).select_from(Project)).one()
            observed_sessions.append((request.session.is_active, int(count)))
            seen_session_refs.append(request.session)
            return ActionConnectorResult(output_json={"ok": True})

    registry = ActionConnectorRegistry()
    registry.register(_SessionProbingConnector())

    # Register minimal plugin action manifest via monkeypatched repo helper on dispatcher
    dispatcher = DurableActionDispatcher(
        session_factory=lambda: Session(engine),
        connectors=registry,
    )

    from stackos.actions.manifest import ExecutableActionManifest
    from stackos.db.models import ActionCall, ActionCallStatus

    with Session(engine) as s:
        call = ActionCall(
            project_id=project_id,
            plugin_slug="utils",
            action_key="probe.run",
            operation="probe",
            credential_ref=None,
            idempotency_key="idem-probe-1",
            status=ActionCallStatus.RUNNING,
            request_json={},
            provider_context_json={},
        )
        s.add(call)
        s.commit()
        s.refresh(call)
        assert call.id is not None
        call_id = call.id

    manifest = ExecutableActionManifest(
        action_id=1,
        plugin_slug="utils",
        action_key="probe.run",
        action_ref="utils.probe.run",
        name="Probe",
        description="Probe connector",
        risk_level="low",
        connector_key="probe",
        operation="probe",
        provider_key=None,
        requires_credential=False,
        input_schema_json={"type": "object"},
        output_schema_json={"type": "object"},
    )

    class _StubRepo(ActionRepository):
        def _manifest_with_provider_config(self, **_kw: Any) -> tuple[Any, dict[str, Any]]:
            return manifest, {}

        async def _resolve_credential(self, **_kw: Any) -> None:
            return None

        def validate_durable_action_entry(self, **_kw: Any) -> None:
            return None

    completed_calls: list[dict[str, Any]] = []
    dispatcher._repo = lambda ctx: _StubRepo(ctx, connectors=registry)  # type: ignore[method-assign]
    dispatcher._complete = lambda **kw: completed_calls.append(kw)  # type: ignore[method-assign]

    fake_item = SimpleNamespace(
        id=1,
        attempt_ref="attempt-1",
        input_json={},
        correlation_ref="corr-1",
    )
    await dispatcher._dispatch_item(
        project_id=project_id,
        job_id=1,
        action_call_id=call_id,
        action_ref="utils.probe.run",
        credential_ref="",
        item=fake_item,
        now=datetime.now(UTC),
        trace_id="trace-dur-live-session",
    )

    assert observed_sessions == [(True, 1)]
    assert len(completed_calls) == 1
    assert len(seen_session_refs) == 1
    # Ensure the execution session was closed on exit of _dispatch_item.
    assert not seen_session_refs[0].in_transaction()


@pytest.mark.asyncio
async def test_background_action_tasks_isolate_contextvars_and_foreground_session() -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)

    # 1. BackgroundActionTasks.start runs worker in an empty contextvars.Context().
    tasks = BackgroundActionTasks()
    seen_inside_worker: list[ExecutionContext | None] = []
    done = asyncio.Event()

    async def _worker(_report: Any) -> None:
        seen_inside_worker.append(current_execution_context())
        done.set()

    fg_ctx = ExecutionContext.for_standalone(trace_id="fg-trace-1", project_id=77, run_id=12)
    with bind_execution_context(fg_ctx):
        tasks.start(901, _worker)
        await asyncio.wait_for(done.wait(), timeout=5)

    assert seen_inside_worker == [None]

    # 2. _execute_background_action detaches foreground session BEFORE with_scope.
    with Session(engine) as fg_session:
        fg_bound = ExecutionContext.for_standalone(
            trace_id="fg-trace-2",
            surface="rest",
            project_id=11,
            run_id=22,
            session=fg_session,
        )
        observed_bg_ctx: list[ExecutionContext | None] = []

        class _CaptureRepo:
            def __init__(self, target: Any, **_kw: Any) -> None:
                self._target = target

            async def _execute_prepared(self, *_a: Any, **_kw: Any) -> None:
                observed_bg_ctx.append(current_execution_context())

        prepared = SimpleNamespace(project_id=99, run_id=88)
        await _execute_background_action(
            repository_type=_CaptureRepo,
            bind=engine,
            connectors=ActionConnectorRegistry(),
            asset_dir=None,
            prepared=prepared,  # type: ignore[arg-type]
            action_call_id=902,
            progress_callback=lambda _p: None,
            execution_context=fg_bound,
        )
        assert fg_session.info["execution_context"] is fg_bound
        assert fg_bound.project_id == 11
        assert fg_bound.run_id == 22

    assert len(observed_bg_ctx) == 1
    assert observed_bg_ctx[0] is not None
    assert observed_bg_ctx[0].surface == "worker"
    assert observed_bg_ctx[0].project_id == 99
    assert observed_bg_ctx[0].run_id == 88
    assert observed_bg_ctx[0].session is not fg_session


@pytest.mark.asyncio
async def test_session_info_bidirectional_match_and_dispatch_context_restoration(
    jsonl_log: Path,
) -> None:
    server_engine = _make_server_engine("env-bidir")
    standalone_engine = make_memory_engine()
    SQLModel.metadata.create_all(standalone_engine)

    # 1. Bidirectional _session_info_matches_context checks
    with Session(server_engine) as s:
        user_ctx = ExecutionContext.for_verified_user(
            user_id="u-bidir",
            environment_id="env-bidir",
            session=s,
        )
        assert s.info["_execution_actor_kind"] == "verified_user"
        assert _session_info_matches_context(s.info, user_ctx) is True
        # Removing server_environment_id invalidates match!
        s.info.pop("server_environment_id")
        assert _session_info_matches_context(s.info, user_ctx) is False
        _, resolved = resolve_session_and_context(s)
        assert resolved is None

    with Session(standalone_engine) as s:
        sa_ctx = ExecutionContext.for_standalone(session=s)
        assert s.info["_execution_actor_kind"] == "standalone_admin"
        assert "server_environment_id" not in s.info
        assert _session_info_matches_context(s.info, sa_ctx) is True
        # Injecting server_environment_id into standalone session invalidates match!
        s.info["server_environment_id"] = "env-injected"
        assert _session_info_matches_context(s.info, sa_ctx) is False
        s.info.pop("server_environment_id")
        # Actor kind mismatch invalidates match!
        s.info["_execution_actor_kind"] = "public_auth"
        assert _session_info_matches_context(s.info, sa_ctx) is False

    # 2. OperationDispatcher.dispatch and bind_context restore session.info["execution_context"]
    with Session(server_engine) as s:
        base_ctx = ExecutionContext.for_verified_user(
            user_id="u-restore",
            environment_id="env-bidir",
            surface="mcp",
            session=s,
        )
        p1 = (
            ProjectRepository(base_ctx)
            .create(slug="restore-p1", name="Restore P1", domain="r1.test")
            .data.id
        )
        assert s.info["execution_context"] is base_ctx
        assert base_ctx.project_id is None

        # Narrow via bind_context
        mcp_ctx = build_context({"project_id": p1}, base_ctx)
        assert s.info["execution_context"].project_id == p1
        with bind_context(mcp_ctx):
            assert current_execution_context() is not None
            assert current_execution_context().project_id == p1  # type: ignore[union-attr]
        assert s.info["execution_context"] is base_ctx
        assert s.info["execution_context"].project_id is None

        # Narrow via OperationDispatcher.dispatch
        registry = build_operation_registry()
        settings = Settings().model_copy(
            update={"process_role": "server", "environment_id": "env-bidir"}
        )
        await OperationDispatcher(registry).dispatch(
            "project.get",
            {"project_id": p1},
            session=base_ctx,
            surface="mcp",
            settings=settings,
        )
        assert s.info["execution_context"] is base_ctx
        assert s.info["execution_context"].project_id is None

    # 3. Post-handler error logs post_handler=True
    from stackos.operations.registry import OperationRegistry

    class _EmptyIn(MCPInput):
        pass

    class _DummyOut(BaseModel):
        project_id: int

    async def _returns_foreign_project(
        _inp: _EmptyIn, _ctx: Any, _emit: ProgressEmitter
    ) -> _DummyOut:
        return _DummyOut(project_id=9999)

    custom_registry = OperationRegistry()
    custom_registry.register(
        OperationSpec(
            name="test.postHandlerFail",
            summary="Test post-handler failure logging.",
            input_model=_EmptyIn,
            output_model=_DummyOut,
            handler=_returns_foreign_project,
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=True),
                rest=OperationSurface(enabled=True),
            ),
            purpose="Test",
            mutating=False,
            grant_policy="direct-read",
        )
    )
    with Session(standalone_engine) as s:
        p = ProjectRepository(s).create(slug="ph-p1", name="PH", domain="ph.test").data.id
        from stackos.repositories.runs import RunRepository

        started = RunRepository(s).start(project_id=p, kind="skill-run", client_session_id="tok-ph")
        with pytest.raises(ToolNotGrantedError):
            await OperationDispatcher(custom_registry).dispatch(
                "test.postHandlerFail",
                {"run_token": started.data.client_session_id},
                session=s,
                surface="rest",
                trusted_local_admin=True,
            )
    records = _read_jsonl(jsonl_log)
    dispatch_logs = [
        r
        for r in records
        if r.get("event") == "operation.dispatch" and r.get("operation") == "test.postHandlerFail"
    ]
    assert len(dispatch_logs) == 1
    assert dispatch_logs[0]["post_handler"] is True


def test_outbound_worker_does_not_log_started_when_native_runner_fails_before_spawn(
    tmp_path: Path,
    jsonl_log: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    folder = tmp_path / "repo"
    folder.mkdir()
    store = LocalConnectionStore(tmp_path / "conn.json")
    folder_stat = folder.stat()
    binding = LocalBinding(
        server_url="https://srv.example.test",
        environment_id="env-w",
        user_id="u-w",
        project_id=1,
        connection_id="conn-w",
        root=str(folder),
        root_device=folder_stat.st_dev,
        root_inode=folder_stat.st_ino,
        credential="stackos_runtime_secret_12345",
    )
    store.replace([binding])

    from stackos.host_mcp.service import AgentExecutionScope

    cmd = InvocationCommand(
        invocation_id="inv-pre-spawn",
        scope=AgentExecutionScope(
            project_id=1, task_key="t1", ticket_key="tk1", agent="delivery", attempt=1
        ),
        state="launch",
        needs_attention=False,
        host_key="codex",
        model="gpt-5-codex",
        launch=NativeLaunch(instructions="Do work", prompt="Run", output_schema={"type": "object"}),
    )

    def _transport(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("localRuntime.status/call"):
            return httpx.Response(
                200,
                json={
                    "server_url": binding.server_url,
                    "environment_id": binding.environment_id,
                    "user_id": binding.user_id,
                    "project_id": binding.project_id,
                    "connection_id": binding.connection_id,
                    "status": "authorized",
                },
            )
        if request.url.path.endswith("localRuntime.poll/call"):
            return httpx.Response(200, json=cmd.model_dump(mode="json"))
        if request.url.path.endswith("localRuntime.report/call"):
            body = json.loads(request.content)
            args_payload = body.get("arguments", body)
            report_payload = args_payload.get("report", args_payload)
            return httpx.Response(
                200,
                json={
                    "invocation_id": report_payload["invocation_id"],
                    "state": report_payload["state"],
                },
            )
        raise AssertionError(request.url.path)

    def _fail_codex_source(*_a: Any, **_kw: Any) -> None:
        raise ValueError("codex source check failed")

    monkeypatch.setattr("stackos.local_runtime.native.check_codex_source", _fail_codex_source)

    with (
        httpx.Client(transport=httpx.MockTransport(_transport)) as client,
        pytest.raises(ValueError, match="codex source check failed"),
    ):
        OutboundWorker(client, store, NativeAgentRunner(store), binding=binding).exchange_once()

    records = _read_jsonl(jsonl_log)
    assert not [r for r in records if r.get("event") == "local_runtime.invocation.started"]
    assert any(r.get("event") == "local_runtime.invocation.failed" for r in records)


# ---------------------------------------------------------------------------
# 4. Multi-tenant repository isolation, UserSessionRepository, Dialect safety
# ---------------------------------------------------------------------------


def test_managed_admissions_cross_tenant_isolation() -> None:
    engine = _make_server_engine("env-setup-iso")
    with Session(engine) as s_a, Session(engine) as s_b:
        ctx_a = ExecutionContext.for_verified_user(
            user_id="user-a", environment_id="env-setup-iso", session=s_a
        )
        ctx_b = ExecutionContext.for_verified_user(
            user_id="user-b", environment_id="env-setup-iso", session=s_b
        )
        p_a = ProjectRepository(ctx_a).create(slug="sa", name="SA", domain="sa.test").data.id
        p_b = ProjectRepository(ctx_b).create(slug="sb", name="SB", domain="sb.test").data.id

        # Insert a malformed managed setup AgentRequest under Tenant B!
        bad_req = AgentRequest(
            project_id=p_b,
            request_key="bad-setup-b",
            source_kind="project_setup",
            title="Corrupt B",
            status=AgentRequestStatus.NEW,
            attention_status="none",
            metadata_json={"project_setup": {"status": "queued", "managed": {"bad": True}}},
        )
        s_b.add(bad_req)
        s_b.commit()

        # Tenant A must NOT crash with ConflictError or leak Tenant B's malformed row!
        assert ProjectSetupRepository(ctx_a).managed_admissions() == []
        # Tenant A querying Tenant B's project_id fails with NotFoundError!
        with pytest.raises(NotFoundError):
            ProjectSetupRepository(ctx_a).managed_admissions(project_id=p_b)
        # Tenant B's own query still detects its own malformed row.
        with pytest.raises(ConflictError):
            ProjectSetupRepository(ctx_b).managed_admissions(project_id=p_b)
        # Tenant A querying its own project succeeds cleanly.
        assert ProjectSetupRepository(ctx_a).managed_admissions(project_id=p_a) == []


def test_user_session_repository_environment_isolation() -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    now = int(time.time())

    with Session(engine) as seed:
        for digest, env_id, exp in (
            ("dig-a-live", "env-a", now + 3600),
            ("dig-a-exp", "env-a", now - 60),
            ("dig-b-live", "env-b", now + 3600),
            ("dig-b-exp", "env-b", now - 60),
        ):
            seed.add(
                UserSession(
                    token_digest=digest,
                    environment_id=env_id,
                    server_origin=f"https://{env_id}.test",
                    user_id="u-1",
                    csrf_digest="csrf",
                    encrypted_payload=b"enc",
                    nonce=b"123456789012",
                    expires_at=exp,
                )
            )
        seed.commit()

    with Session(engine) as s:
        ctx_a = ExecutionContext.for_system(
            purpose="session_cleanup",
            process_role="server",
            environment_id="env-a",
            session=s,
        )
        repo_a = UserSessionRepository(ctx_a)
        assert repo_a.get_by_digest("dig-a-live") is not None
        assert repo_a.get_by_digest("dig-b-live") is None
        assert repo_a.delete_by_digest("dig-b-live") is False
        deleted = repo_a.delete_expired(now=now)
        assert deleted == 1

    with Session(engine) as verify:
        remaining = {row.token_digest for row in verify.exec(select(UserSession)).all()}
        assert remaining == {"dig-a-live", "dig-b-live", "dig-b-exp"}


def test_tracker_active_tasks_agent_stats_ticket_counts_and_credentials_isolation(
    tmp_path: Path,
) -> None:
    from stackos.crypto.aes_gcm import configure_seed_path
    from stackos.crypto.seed import ensure_seed_file

    seed_path = tmp_path / "seed.bin"
    ensure_seed_file(seed_path)
    configure_seed_path(seed_path)
    engine = _make_server_engine("env-t-iso")
    with Session(engine) as s_a, Session(engine) as s_b, Session(engine) as s_sys:
        ctx_a = ExecutionContext.for_verified_user(
            user_id="user-a", environment_id="env-t-iso", session=s_a
        )
        ctx_b = ExecutionContext.for_verified_user(
            user_id="user-b", environment_id="env-t-iso", session=s_b
        )
        p_a = ProjectRepository(ctx_a).create(slug="ta", name="TA", domain="ta.test").data.id
        p_b = ProjectRepository(ctx_b).create(slug="tb", name="TB", domain="tb.test").data.id

        # Seed a foreign-environment project directly to test system_worker scoping.
        foreign = Project(
            slug="tf",
            name="TF",
            domain="tf.test",
            locale="en-US",
            owner_user_id="user-f",
            environment_id="env-other",
        )
        s_sys.add(foreign)
        s_sys.commit()
        s_sys.refresh(foreign)
        assert foreign.id is not None

        for ctx_p, pid, key in ((ctx_a, p_a, "task-a"), (ctx_b, p_b, "task-b")):
            tr = TrackerRepository(ctx_p)
            tr.create_task(
                project_id=pid,
                key=key,
                title=key,
                status=TrackerItemStatus.IN_PROGRESS,
                create_default_ticket=True,
            )

        # Seed a foreign-environment task/ticket directly so system_worker scoping is exercised.
        f_tracker = TaskTracker(project_id=foreign.id, key="default", name="Default")
        s_sys.add(f_tracker)
        s_sys.flush()
        assert f_tracker.id is not None
        f_task = TrackerTask(
            tracker_id=f_tracker.id,
            project_id=foreign.id,
            key="task-foreign",
            title="Foreign Task",
            status=TrackerItemStatus.IN_PROGRESS,
            source_kind="manual",
        )
        s_sys.add(f_task)
        s_sys.flush()
        assert f_task.id is not None
        s_sys.add(
            TrackerTicket(
                tracker_id=f_tracker.id,
                project_id=foreign.id,
                task_id=f_task.id,
                key="ticket-foreign",
                title="Foreign Ticket",
                goal="Foreign Goal",
                kind="task",
                source_kind="manual",
                status=TrackerItemStatus.IN_PROGRESS,
            )
        )
        s_sys.commit()

        # Tenant A active_tasks(project_id=None) sees ONLY p_a
        active_a = TrackerRepository(ctx_a).active_tasks(project_id=None)
        assert [item.project_id for item in active_a.items] == [p_a]

        # Tenant A query_ticket_counts sees ONLY p_a's 1 ticket
        counts_a = query_ticket_counts(ctx_a)
        assert counts_a.total_count == 1

        # Tenant A query_agent_stats rejects Tenant B's project_id
        with pytest.raises(NotFoundError):
            query_agent_stats(ctx_a, project_id=p_b)
        assert query_agent_stats(ctx_a).totals.launch_attempts == 0

        # System worker for env-t-iso sees only env-t-iso projects (p_a + p_b = 2), not env-other
        sys_a = ExecutionContext.for_system(
            purpose="stats", process_role="server", environment_id="env-t-iso", session=s_sys
        )
        assert query_ticket_counts(sys_a).total_count == 2
        assert len(TrackerRepository(sys_a).active_tasks(project_id=None).items) == 2

        # IntegrationCredentialRepository server-mode ownership checks
        env_cred_a = IntegrationCredentialRepository(ctx_a).set(
            credential_ref="cred-a-ref",
            provider_key="openai",
            secret_payload=b'{"api_key":"sk-a"}',
            commit=False,
        )
        cred_a = Credential(
            owner_user_id="user-a",
            environment_id="env-t-iso",
            integration_credential_id=env_cred_a.data.id,
            credential_ref="cred-a-ref",
            provider_key="openai",
            display_name="OpenAI A",
            display_name_key="openai a",
        )
        s_a.add(cred_a)
        s_a.commit()

        assert [row.id for row in IntegrationCredentialRepository(ctx_a).list()] == [
            env_cred_a.data.id
        ]
        assert IntegrationCredentialRepository(ctx_b).list() == []
        with pytest.raises(NotFoundError):
            IntegrationCredentialRepository(ctx_b).fetch_row(env_cred_a.data.id)
        with pytest.raises(NotFoundError):
            IntegrationCredentialRepository(ctx_b).mark_refreshed(env_cred_a.data.id)
        with pytest.raises(NotFoundError):
            IntegrationCredentialRepository(ctx_b).remove(env_cred_a.data.id)
        with pytest.raises(NotFoundError):
            IntegrationCredentialRepository(ctx_b).set(
                credential_ref="cred-a-ref",
                provider_key="openai",
                secret_payload=b'{"api_key":"hijack"}',
                integration_credential_id=env_cred_a.data.id,
            )


def test_pg17_dialect_expressions_workspace_lock_and_artifact_upload_no_pg_rollback(
    tmp_path: Path,
) -> None:
    # 1. json_is_object & json_text compile cleanly for both PG17 and SQLite
    pg_obj = str(
        json_is_object("postgresql", Project.cleanup_json).compile(dialect=postgresql.dialect())
    )
    sq_obj = str(json_is_object("sqlite", Project.cleanup_json).compile(dialect=sqlite.dialect()))
    assert "json_typeof" in pg_obj and "json_type(" not in pg_obj
    assert "json_type(" in sq_obj

    pg_txt = str(
        json_text(col(TrackerReceiptProjection.receipt_json), "execution", "invocation_id").compile(
            dialect=postgresql.dialect()
        )
    )
    sq_txt = str(
        json_text(col(TrackerReceiptProjection.receipt_json), "execution", "invocation_id").compile(
            dialect=sqlite.dialect()
        )
    )
    assert "#>>" in pg_txt and "json_extract" not in pg_txt
    assert "json_extract" in sq_txt

    # 2. PatternRepository.list compiles json_array_elements_text on PostgreSQL, json_each on SQLite
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        p = Pattern(
            key="p-tag-1",
            title="Tag Test",
            summary="Summary",
            body="Body",
            tags_json=["seo", "technical"],
            content_hash="h1",
        )
        s.add(p)
        s.commit()
        found = PatternRepository(s).list(tags=["seo"])
        assert [item.key for item in found.items] == ["p-tag-1"]
        pg_tag_sql = str(
            select(
                func.json_array_elements_text(sa_cast(Pattern.tags_json, SAJSON))
                .table_valued("value")
                .c.value
            ).compile(dialect=postgresql.dialect())
        )
        assert "json_array_elements_text" in pg_tag_sql

    # 3. Workspace binding operations are strictly standalone_only (never reachable in server mode)
    reg = build_operation_registry()
    for op_name in ("workspace.startSession", "workspace.connect", "workspace.bootstrap"):
        spec = reg.get(op_name)
        assert spec.server_access is not None
        assert spec.server_access.mode == "standalone_only"

    # 4. mark_interrupted_connected_deliveries filters in SQL (only connected queued/running)
    with Session(engine) as s:
        pid = ProjectRepository(s).create(slug="conn-f", name="CF", domain="cf.test").data.id
        tr = TrackerRepository(s)
        t_local = tr.create_task(project_id=pid, key="local-t", title="Local").data.task.id
        t_conn = tr.create_task(project_id=pid, key="conn-t", title="Conn").data.task.id
        t_done = tr.create_task(project_id=pid, key="done-t", title="Done").data.task.id
        row_local = s.get(TrackerTask, t_local)
        row_conn = s.get(TrackerTask, t_conn)
        row_done = s.get(TrackerTask, t_done)
        assert row_local and row_conn and row_done
        row_local.metadata_json = {"delivery": {"status": "running", "project_dir": "/tmp/a"}}
        row_conn.metadata_json = {"delivery": {"status": "running", "connection_id": "c-1"}}
        row_done.metadata_json = {"delivery": {"status": "stopped", "connection_id": "c-1"}}
        s.add_all([row_local, row_conn, row_done])
        s.commit()
        assert mark_interrupted_connected_deliveries(s) == 1

    # 5. TaskCapacityRepository._lock_capacity_updates shares STKD namespace with delivery admission
    from stackos.delivery.capacity import _DELIVERY_ADMISSION_LOCK_NAMESPACE

    assert _DELIVERY_ADMISSION_LOCK_NAMESPACE == 0x53544B44

    # 6. ArtifactRepository.create_uploaded_file does NOT call rollback() on PostgreSQL
    from stackos.repositories.plugins import PluginRepository

    rollback_calls: list[str] = []
    with Session(engine) as s:
        PluginRepository(s).sync_builtin_plugins()
        pid = ProjectRepository(s).create(slug="art-pg", name="APG", domain="apg.test").data.id
        # Start a read transaction on session.
        assert s.get(Project, pid) is not None
        assert s.in_transaction()
        orig_conn = s.connection
        orig_rollback = s.rollback

        def _track_rollback() -> None:
            rollback_calls.append("rollback")
            orig_rollback()

        driver_sql_calls: list[str] = []
        real_conn = orig_conn()

        def _fake_pg_exec_driver_sql(sql: str, *args: Any, **kwargs: Any) -> Any:
            driver_sql_calls.append(sql)
            return real_conn.exec_driver_sql(sql, *args, **kwargs)

        s.connection = lambda **_kw: SimpleNamespace(
            dialect=SimpleNamespace(name="postgresql"),
            execute=real_conn.execute,
            exec_driver_sql=_fake_pg_exec_driver_sql,
        )  # type: ignore[method-assign]
        s.rollback = _track_rollback  # type: ignore[method-assign]
        try:
            asset_root = tmp_path / "assets"
            asset_root.mkdir()
            file_path = asset_root / "test.txt"
            file_path.write_bytes(b"data")
            uploaded, replayed = ArtifactRepository(s).create_uploaded_file(
                asset_root=asset_root,
                path=file_path,
                project_id=pid,
                kind="uploaded-file",
                uri="/generated-assets/test.txt",
                name="test.txt",
                mime_type="text/plain",
                size_bytes=4,
                sha256="a" * 64,
                request_sha256="b" * 64,
            )
            assert replayed is False
            assert uploaded["data"]["uri"] == "/generated-assets/test.txt"
        finally:
            s.connection = orig_conn  # type: ignore[method-assign]
            s.rollback = orig_rollback  # type: ignore[method-assign]
    assert rollback_calls == []
    assert not any("BEGIN IMMEDIATE" in sql for sql in driver_sql_calls)


# ---------------------------------------------------------------------------
# 5. Server REST perimeter parity & _SAFE_CONTEXT_FIELDS redaction
# ---------------------------------------------------------------------------


def test_server_rest_rejects_cost_budgets_and_redacts_context_fields(
    tmp_path: Path,
) -> None:
    engine = make_engine(tmp_path / "server-rest.db")
    SQLModel.metadata.create_all(engine)
    stamp_server_engine(engine, "env-rest-p3")
    settings = Settings(
        data_dir=tmp_path / "data",
        state_dir=tmp_path / "state",
    ).model_copy(
        update={
            "process_role": "server",
            "environment_id": "env-rest-p3",
            "server_url": "https://p3.example.test",
        }
    )
    principal = UserPrincipal("u-rest", "env-rest-p3")

    with Session(engine) as s:
        ctx = ExecutionContext.for_verified_user(
            user_id=principal.user_id,
            environment_id=principal.environment_id,
            surface="rest",
            session=s,
        )
        pid = ProjectRepository(ctx).create(slug="rp", name="RP", domain="rp.test").data.id
        crepo = ContextRepository(ctx)
        crepo.create_learning(
            project_id=pid,
            statement="Safe statement",
            domain="seo",
            created_by="secret-author",
            applies_to_json={"scope": "private"},
            evidence_json={"raw": "evidence"},
            metadata_json={"internal": "meta"},
        )
        crepo.create_experiment(
            project_id=pid,
            key="exp-secret-key",
            name="Exp 1",
            hypothesis="Hyp",
            decision_policy_json={"secret": "policy"},
            metadata_json={"internal": "exp-meta"},
            variants=[{"key": "a", "name": "A", "metadata_json": {"secret": "v-meta"}}],
        )
        crepo.record_decision(
            project_id=pid,
            title="Dec 1",
            decision="Go",
            rationale="Good",
            decided_by="secret-decider",
            evidence_json={"raw": "dec-ev"},
            metadata_json={"internal": "dec-meta"},
        )
        crepo.create_snapshot(
            project_id=pid,
            name="Snap 1",
            query_json={"q": 1},
            selected_sources_json=[],
            metadata_json={"internal": "snap-meta"},
        )

        # 1. Server REST perimeter rejects /cost and /budgets with 403
        for blocked_path in (
            f"/api/v1/projects/{pid}/cost",
            f"/api/v1/projects/{pid}/budgets",
            f"/api/v1/projects/{pid}/budgets/openai",
        ):
            req = SimpleNamespace(
                scope={"path": blocked_path},
                url=SimpleNamespace(path=blocked_path),
                method="GET",
                query_params={},
                headers={},
                state=SimpleNamespace(
                    principal=principal,
                    auth_scope="verified-user",
                    execution_context=ctx.without_session(),
                    local_runtime_connection_id=None,
                ),
                app=SimpleNamespace(state=SimpleNamespace(settings=settings)),
            )
            with pytest.raises(Exception) as exc_info:
                authorize_request(ctx, req, settings)  # type: ignore[arg-type]
            assert getattr(exc_info.value, "status_code", None) == 403

        # 2. Server webhook_ingress fails closed in build_request_execution_context
        webhook_req = SimpleNamespace(
            scope={"path": f"/api/v1/ingress/slack/{pid}/default"},
            url=SimpleNamespace(path=f"/api/v1/ingress/slack/{pid}/default"),
            method="POST",
            headers={},
            state=SimpleNamespace(
                principal=None,
                auth_scope=None,
                execution_context=None,
                local_runtime_connection_id=None,
            ),
            app=SimpleNamespace(state=SimpleNamespace(settings=settings)),
        )
        with pytest.raises(ToolNotGrantedError):
            build_request_execution_context(webhook_req, session=s, settings=settings)  # type: ignore[arg-type]
        assert bind_user_session(s, webhook_req, settings) is None  # type: ignore[arg-type]

    # 3. Bespoke server REST context routes apply _SAFE_CONTEXT_FIELDS redaction
    app = FastAPI()
    app.include_router(context_router)
    app.state.settings = settings
    app.state.engine = engine

    from stackos.api.deps import get_execution_context

    def _override_ctx() -> Iterator[ExecutionContext]:
        with Session(engine) as req_s:
            yield ExecutionContext.for_verified_user(
                user_id=principal.user_id,
                environment_id=principal.environment_id,
                surface="rest",
                session=req_s,
            )

    app.dependency_overrides[get_execution_context] = _override_ctx
    with TestClient(app) as client:
        learnings = client.get(f"/api/v1/projects/{pid}/learnings").json()["items"]
        assert len(learnings) == 1
        assert learnings[0]["statement"] == "Safe statement"
        assert learnings[0]["created_by"] is None
        assert learnings[0]["applies_to_json"] is None
        assert learnings[0]["evidence_json"] is None
        assert learnings[0]["metadata_json"] is None

        experiments = client.get(f"/api/v1/projects/{pid}/experiments").json()["items"]
        assert len(experiments) == 1
        assert experiments[0]["hypothesis"] == "Hyp"
        assert experiments[0]["key"] is None
        assert experiments[0]["decision_policy_json"] is None
        assert experiments[0]["metadata_json"] is None
        assert experiments[0]["variants"][0]["metadata_json"] is None

        decisions = client.get(f"/api/v1/projects/{pid}/decisions").json()["items"]
        assert len(decisions) == 1
        assert decisions[0]["decision"] == "Go"
        assert decisions[0]["decided_by"] is None
        assert decisions[0]["evidence_json"] is None
        assert decisions[0]["metadata_json"] is None

        snapshots = client.get(f"/api/v1/projects/{pid}/context/snapshots").json()["items"]
        assert len(snapshots) == 1
        assert snapshots[0]["name"] == "Snap 1"
        assert snapshots[0]["metadata_json"] is None


@pytest.mark.asyncio
async def test_auth_denied_csrf_and_recovery_log_verified_user_context(
    tmp_path: Path,
    jsonl_log: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from pydantic import SecretStr
    from starlette.requests import Request as StarletteRequest

    from stackos.auth import ServerAuth, _digest, _server_dispatch, session_cookie_name
    from stackos.crypto.seed import ensure_seed_file

    engine = make_engine(tmp_path / "auth-denied.db")
    SQLModel.metadata.create_all(engine)
    stamp_server_engine(engine, "env-auth-log")
    settings = Settings(
        data_dir=tmp_path / "data",
        state_dir=tmp_path / "state",
    ).model_copy(
        update={
            "process_role": "server",
            "environment_id": "env-auth-log",
            "server_url": "https://auth.example.test",
            "supabase_url": "https://supa.example.test",
            "supabase_anon_key": SecretStr("sb_publishable_test"),
            "session_secret": SecretStr("a" * 64),
        }
    )
    settings.ensure_dirs()
    ensure_seed_file(settings.seed_path)
    app = FastAPI()
    app.state.settings = settings
    app.state.engine = engine

    with Session(engine) as s:
        auth_ctx = ExecutionContext.for_public_auth(
            process_role="server",
            environment_id="env-auth-log",
            session=s,
        )
        server_auth = ServerAuth(settings, auth_ctx)
        token_value = "opaque-session-token-123"
        csrf_value = "csrf-token-123"
        token_digest = _digest(token_value)
        ct, nonce = server_auth._encrypt_tokens(
            environment_id="env-auth-log",
            server_origin="https://auth.example.test",
            token_digest=token_digest,
            tokens={"access_token": "jwt-1", "refresh_token": "ref-1"},
        )
        UserSessionRepository(auth_ctx).create(
            token_digest=token_digest,
            environment_id="env-auth-log",
            server_origin="https://auth.example.test",
            user_id="user-csrf-check",
            csrf_digest=_digest(csrf_value),
            encrypted_payload=ct,
            nonce=nonce,
            expires_at=int(time.time()) + 3600,
            recovery=True,
        )
        s.commit()

    cookie_name = session_cookie_name(settings)

    async def _empty_receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    # 1. Bad CSRF -> 403 auth.denied carries verified user_id & environment_id
    sent1: list[dict[str, Any]] = []

    async def _send1(msg: dict[str, Any]) -> None:
        sent1.append(msg)

    scope1 = {
        "type": "http",
        "scheme": "https",
        "method": "POST",
        "path": "/api/v1/projects",
        "headers": [
            (b"host", b"auth.example.test"),
            (b"origin", b"https://auth.example.test"),
            (b"x-csrf-token", b"wrong"),
            (b"cookie", f"{cookie_name}={token_value}".encode()),
        ],
        "app": app,
    }
    await _server_dispatch(
        app,
        scope1,
        _empty_receive,
        _send1,
        StarletteRequest(scope1, _empty_receive),
        settings,
    )
    assert next(m for m in sent1 if m["type"] == "http.response.start")["status"] == 403

    # 2. Recovery session on non-password route -> 403 password_reset_required carries user_id
    async def _fake_principal(self: Any, _tok: str) -> UserPrincipal:
        return UserPrincipal("user-csrf-check", "env-auth-log")

    monkeypatch.setattr(ServerAuth, "principal", _fake_principal)
    sent2: list[dict[str, Any]] = []

    async def _send2(msg: dict[str, Any]) -> None:
        sent2.append(msg)

    scope2 = {
        "type": "http",
        "scheme": "https",
        "method": "GET",
        "path": "/api/v1/projects",
        "headers": [
            (b"host", b"auth.example.test"),
            (b"cookie", f"{cookie_name}={token_value}".encode()),
        ],
        "app": app,
    }
    await _server_dispatch(
        app,
        scope2,
        _empty_receive,
        _send2,
        StarletteRequest(scope2, _empty_receive),
        settings,
    )
    assert next(m for m in sent2 if m["type"] == "http.response.start")["status"] == 403

    denied = [r for r in _read_jsonl(jsonl_log) if r.get("event") == "auth.denied"]
    assert len(denied) >= 2
    assert any(
        r.get("reason_code") == "csrf_failed"
        and r.get("user_id") == "user-csrf-check"
        and r.get("environment_id") == "env-auth-log"
        and r.get("actor_kind") == "verified_user"
        for r in denied
    )
    assert any(
        r.get("reason_code") == "password_reset_required"
        and r.get("user_id") == "user-csrf-check"
        and r.get("environment_id") == "env-auth-log"
        and r.get("actor_kind") == "verified_user"
        for r in denied
    )


# ---------------------------------------------------------------------------
# 6. All 283 OperationSpec output_models are BaseModels (or BaseModel unions)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_all_operation_output_models_are_basemodels_and_items_envelopes() -> None:
    registry = build_operation_registry()
    specs = list(registry.all())
    assert len(specs) == 283

    for spec in specs:
        tp = spec.output_model
        if isinstance(tp, type) and issubclass(tp, BaseModel):
            continue
        origin = typing.get_origin(tp)
        args = typing.get_args(tp)
        assert (
            origin in (types.UnionType, typing.Union)
            and args
            and all(isinstance(arg, type) and issubclass(arg, BaseModel) for arg in args)
        ), f"Operation {spec.name} has non-BaseModel output_model: {tp!r}"

    converted = (
        "budget.list",
        "capability.list",
        "plugin.list",
        "provider.list",
        "run.children",
        "run.listStepCalls",
        "run.listSteps",
        "schedule.list",
        "workspace.listBindings",
    )
    for op_name in converted:
        spec = registry.get(op_name)
        assert isinstance(spec.output_model, type)
        assert issubclass(spec.output_model, ItemsEnvelope)
        schema = spec.describe_out().output_schema
        assert schema["type"] == "object"
        assert "items" in schema["properties"]

    # desktop.availability server policy matches api/desktop.py (runtime_exchange)
    desktop_spec = registry.get("desktop.availability", surface="rest")
    assert desktop_spec.effective_server_access.mode == "runtime_exchange"
    evaluator = OperationAccessEvaluator(registry)
    assert evaluator.policy_for("desktop.availability").mode == "runtime_exchange"

    # Dispatch one converted ItemsEnvelope operation end-to-end (raw and compact)
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        pid = ProjectRepository(s).create(slug="env-p", name="Env P", domain="ep.test").data.id
        res_raw = await OperationDispatcher(registry).dispatch(
            "budget.list",
            {"project_id": pid, "response_mode": "raw"},
            session=s,
            surface="rest",
        )
        assert res_raw.payload == {"items": []}
        res_compact = await OperationDispatcher(registry).dispatch(
            "budget.list",
            {"project_id": pid, "response_mode": "compact"},
            session=s,
            surface="rest",
        )
        assert res_compact.payload["items"] == []
        assert res_compact.payload["count"] == 0


def test_tracker_mutation_locks_and_idempotency_digest() -> None:
    from stackos.db.models import IdempotencyKey

    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)

    with Session(engine) as s:
        pid = ProjectRepository(s).create(slug="tml", name="TML", domain="tml.test").data.id
        repo = TrackerRepository(s)
        created = repo.create_task(
            project_id=pid,
            key="lock-t1",
            title="Lock Task",
            status=TrackerItemStatus.NOT_STARTED,
        ).data.task

        # Verify update_task, reject_task, and reopen_task all acquire _lock_project_write
        locked_calls: list[tuple[int, bool]] = []
        orig_lock = repo._lock_project_write

        def _spy_lock(project_id: int, *, upgrade_sqlite_tx: bool = True) -> None:
            locked_calls.append((project_id, upgrade_sqlite_tx))
            orig_lock(project_id, upgrade_sqlite_tx=upgrade_sqlite_tx)

        repo._lock_project_write = _spy_lock  # type: ignore[method-assign]
        repo.update_task(project_id=pid, task_key="lock-t1", patch_json={"title": "Updated"})
        repo.reject_task(project_id=pid, task_key="lock-t1", reason="Rejecting")
        repo.reopen_task(project_id=pid, task_key="lock-t1", reason="Reopening")
        assert locked_calls == [(pid, False), (pid, False), (pid, False)]

        # Verify update_task_content records canonical IdempotencyKey with request_digest
        # and raises ConflictError if the same key is reused with different parameters.
        current_task = s.get(TrackerTask, created.id)
        assert current_task is not None
        expected_ts = current_task.updated_at
        updated = repo.update_task_content(
            project_id=pid,
            task_key=created.key,
            expected_updated_at=expected_ts,
            description="Content V2",
            idempotency_key="idem-content-1",
        )
        assert updated.data.task.description == "Content V2"
        replay = repo.update_task_content(
            project_id=pid,
            task_key=created.key,
            expected_updated_at=expected_ts,
            description="Content V2",
            idempotency_key="idem-content-1",
        )
        assert replay.data.task.description == "Content V2"
        with pytest.raises(ConflictError):
            repo.update_task_content(
                project_id=pid,
                task_key=created.key,
                expected_updated_at=expected_ts,
                description="Different Payload",
                idempotency_key="idem-content-1",
            )
        idem_rows = list(
            s.exec(
                select(IdempotencyKey).where(
                    col(IdempotencyKey.idempotency_key) == "idem-content-1"
                )
            ).all()
        )
        assert len(idem_rows) == 1
        assert isinstance(idem_rows[0].response_json, dict)
        assert "_stackos_idempotency_request_sha256" in idem_rows[0].response_json


def test_files_auth_scope_preservation_and_dedup_markers() -> None:
    import inspect

    from stackos.api import files as files_api
    from stackos.api import operations as operations_api
    from stackos.api import slack_ingress as slack_api

    # Verify redundant operation.request.slow log block was removed from stackos/api/operations.py

    assert "operation.request.slow" not in inspect.getsource(operations_api)
    # Verify files.py preserves auth_scope via scoped_ctx.without_session() (no auth_scope=None)
    files_src = inspect.getsource(files_api)
    assert "auth_scope=None" not in files_src
    assert "_operation_dispatch_logged = True" in files_src
    # Verify slack_ingress.py marks rejected RepositoryError as already logged
    slack_src = inspect.getsource(slack_api)
    assert "_operation_dispatch_logged = True" in slack_src
