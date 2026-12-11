"""Unit and integration tests for ExecutionContext, fail-closed server sessions, and logging."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import structlog
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, SecretStr
from sqlmodel import Session, SQLModel

from stackos import logging as stackos_logging
from stackos.actions.connectors import ActionConnectorRegistry
from stackos.actions.durable_dispatcher import DurableActionDispatcher
from stackos.actions.repository import ActionRepository
from stackos.api.errors import RequestIdMiddleware
from stackos.auth import UserPrincipal, session_cookie_name
from stackos.auth_providers import AuthRepository
from stackos.cli.server_session import ServerSession
from stackos.config import Settings
from stackos.db.connection import make_memory_engine, stamp_server_engine
from stackos.db.models import (
    ActionCall,
    ActionCallStatus,
    Credential,
    DurableActionItem,
    DurableActionItemStatus,
    DurableActionJob,
    DurableActionJobStatus,
    Project,
    Run,
    RunKind,
    RunStatus,
    ScheduledJob,
    TaskTracker,
    TrackerItemStatus,
    TrackerSourceKind,
    TrackerTask,
)
from stackos.execution_context import (
    ExecutionActor,
    ExecutionContext,
    bind_execution_context,
    current_execution_context,
    normalize_trace_id,
    resolve_session_and_context,
)
from stackos.host_mcp import service as native_host
from stackos.host_mcp.result import AgentRunResult
from stackos.jobs.scheduler import build_scheduler
from stackos.jobs.workflow_schedules import WorkflowScheduleRuntime
from stackos.local_runtime.catalogue import mount_catalogue
from stackos.local_runtime.connection import LocalBinding, LocalConnectionStore
from stackos.local_runtime.worker import OutboundWorker
from stackos.logging import get_logger, project_id_var, request_id_var, run_id_var
from stackos.mcp.context import bind_context, build_context
from stackos.mcp.contract import MCPInput
from stackos.mcp.errors import ToolNotGrantedError
from stackos.operations.dispatcher import OperationDispatcher
from stackos.operations.registry import OperationRegistry
from stackos.operations.spec import (
    OperationResponsePolicy,
    OperationSpec,
    OperationSurface,
    OperationSurfaces,
)
from stackos.repositories.base import NotFoundError, RepositoryError
from stackos.repositories.patterns import PatternRepository
from stackos.repositories.plugins import PluginRepository
from stackos.repositories.project_access import (
    authorize_operation,
    is_system_maintenance,
    project_owner_filter,
    require_project,
    server_environment_id,
    system_environment_id,
    user_principal,
)
from stackos.repositories.projects import ProjectRepository
from stackos.repositories.resources import ArtifactRepository, ResourceRepository
from stackos.repositories.runs import RunRepository
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.workspaces import LocalRuntimeConnectionRepository, WorkspaceRepository
from stackos.task_delivery import mark_interrupted_connected_deliveries


@pytest.fixture
def jsonl_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """Capture actual structlog JSONL output to an isolated file sink."""
    root = logging.getLogger()
    previous_handlers, previous_level = list(root.handlers), root.level
    managed_names = ("httpx", "httpcore", "uvicorn", "uvicorn.error", "uvicorn.access")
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


def _make_server_engine(environment_id: str = "env-alpha") -> Any:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    return stamp_server_engine(engine, environment_id)


# ---------------------------------------------------------------------------
# 1. ExecutionActor & ExecutionContext contracts
# ---------------------------------------------------------------------------


def test_normalize_trace_id_accepts_safe_tokens_and_rejects_unsafe() -> None:
    assert normalize_trace_id("h1-proof:1", "fallback") == "h1-proof:1"
    assert normalize_trace_id("bad\nheader", "a" * 128) == "a" * 128
    assert normalize_trace_id(None, "valid.trace_id-1:2") == "valid.trace_id-1:2"
    for unsafe in ("", "x" * 129, "bad space", "email@example.test", "\x7f", ":leading-colon"):
        minted = normalize_trace_id(unsafe)
        assert str(UUID(minted)) == minted
        assert minted != unsafe


def test_execution_actor_server_invariants() -> None:
    with pytest.raises(ValueError, match="environment_id"):
        ExecutionActor(kind="verified_user", process_role="server", user_id="u1")
    with pytest.raises(ValueError, match="standalone_admin"):
        ExecutionActor(
            kind="standalone_admin",
            process_role="server",
            environment_id="env-1",
        )
    with pytest.raises(ValueError, match="user_id"):
        ExecutionActor(
            kind="verified_user",
            process_role="server",
            environment_id="env-1",
        )
    with pytest.raises(ValueError, match="connection_id"):
        ExecutionActor(
            kind="local_runtime",
            process_role="server",
            environment_id="env-1",
            user_id="u1",
        )
    with pytest.raises(ValueError, match="system_purpose"):
        ExecutionActor(
            kind="system_worker",
            process_role="server",
            environment_id="env-1",
        )

    verified = ExecutionActor(
        kind="verified_user",
        process_role="server",
        environment_id="env-1",
        user_id="u1",
    )
    assert verified.principal == UserPrincipal("u1", "env-1")

    worker = ExecutionActor(
        kind="system_worker",
        process_role="server",
        environment_id="env-1",
        system_purpose="reaper",
    )
    assert worker.principal is None


def test_execution_context_session_binding_and_restoration() -> None:
    engine = _make_server_engine("env-1")
    unbound = ExecutionContext.for_verified_user(
        user_id="u1", environment_id="env-1", trace_id="trace-1"
    )
    with pytest.raises(RuntimeError, match="no bound database session"):
        unbound.require_session()

    with Session(engine) as session:
        with pytest.raises(ValueError, match="mismatched role or environment"):
            ExecutionContext.for_standalone().with_session(session)
        with pytest.raises(ValueError, match="mismatched role or environment"):
            ExecutionContext.for_verified_user(user_id="u1", environment_id="env-2").with_session(
                session
            )

        bound = unbound.with_session(session)
        assert bound.require_session() is session
        assert session.info["execution_context"] == bound
        assert session.info["user_principal"] == UserPrincipal("u1", "env-1")
        assert session.info["server_environment_id"] == "env-1"
        assert session.info["local_runtime_connection_id"] is None
        assert session.info["system_worker_purpose"] is None
        assert resolve_session_and_context(bound) == (session, bound)
        assert resolve_session_and_context(session) == (session, bound)

        narrowed = bound.with_scope(project_id=7, run_id=19)
        assert narrowed.project_id == 7
        assert narrowed.run_id == 19
        assert narrowed.with_scope(project_id=8).run_id == 19

    # Exception restoration
    with (
        pytest.raises(RuntimeError, match="boom"),
        bind_execution_context(unbound.with_scope(project_id=4, run_id=9)),
    ):
        assert current_execution_context() is not None
        assert request_id_var.get() == "trace-1"
        assert project_id_var.get() == 4
        assert run_id_var.get() == "9"
        raise RuntimeError("boom")
    assert current_execution_context() is None
    assert request_id_var.get() is None
    assert project_id_var.get() is None
    assert run_id_var.get() is None


@pytest.mark.asyncio
async def test_bind_execution_context_restores_on_cancellation() -> None:
    ctx = ExecutionContext.for_standalone(trace_id="cancel-trace", project_id=3, run_id=12)
    entered = asyncio.Event()

    async def worker() -> None:
        with bind_execution_context(ctx):
            assert request_id_var.get() == "cancel-trace"
            assert project_id_var.get() == 3
            assert run_id_var.get() == "12"
            entered.set()
            await asyncio.sleep(10)

    task = asyncio.create_task(worker())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert current_execution_context() is None
    assert request_id_var.get() is None
    assert project_id_var.get() is None
    assert run_id_var.get() is None


# ---------------------------------------------------------------------------
# 2. Fail-closed server engine sessions, Repo(ctx), and system_worker scoping
# ---------------------------------------------------------------------------


def test_fail_closed_server_sessions_repo_ctx_and_tenant_isolation() -> None:
    engine = _make_server_engine("env-alpha")

    # Seed cross-tenant and cross-environment rows directly with system_worker for env-alpha,
    # plus a foreign env-beta row via low-level ORM insert.
    with Session(engine) as seed:
        proj_a = Project(
            slug="proj-a",
            name="Project A",
            domain="a.test",
            locale="en-US",
            owner_user_id="user-a",
            environment_id="env-alpha",
        )
        proj_b = Project(
            slug="proj-b",
            name="Project B",
            domain="b.test",
            locale="en-US",
            owner_user_id="user-b",
            environment_id="env-alpha",
        )
        proj_beta = Project(
            slug="proj-beta",
            name="Project Beta",
            domain="beta.test",
            locale="en-US",
            owner_user_id="user-a",
            environment_id="env-beta",
        )
        seed.add(proj_a)
        seed.add(proj_b)
        seed.add(proj_beta)
        seed.commit()
        seed.refresh(proj_a)
        seed.refresh(proj_b)
        seed.refresh(proj_beta)
        assert proj_a.id is not None and proj_b.id is not None and proj_beta.id is not None
        proj_a_id, proj_b_id, proj_beta_id = proj_a.id, proj_b.id, proj_beta.id

        # Seed stale running runs in both environments to verify system_worker scoping.
        old = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=1)
        run_alpha = Run(
            project_id=proj_a_id,
            kind=RunKind.ACTION,
            status=RunStatus.RUNNING,
            heartbeat_at=old,
        )
        run_beta = Run(
            project_id=proj_beta_id,
            kind=RunKind.ACTION,
            status=RunStatus.RUNNING,
            heartbeat_at=old,
        )
        call_alpha = ActionCall(
            project_id=proj_a_id,
            action_key="test.op",
            plugin_slug="utils",
            operation="action.run",
            status=ActionCallStatus.RUNNING,
        )
        call_beta = ActionCall(
            project_id=proj_beta_id,
            action_key="test.op",
            plugin_slug="utils",
            operation="action.run",
            status=ActionCallStatus.RUNNING,
        )
        tracker_alpha = TaskTracker(project_id=proj_a_id, key="default", name="Alpha")
        tracker_beta = TaskTracker(project_id=proj_beta_id, key="default", name="Beta")
        seed.add(tracker_alpha)
        seed.add(tracker_beta)
        seed.flush()
        assert tracker_alpha.id is not None and tracker_beta.id is not None

        task_alpha = TrackerTask(
            tracker_id=tracker_alpha.id,
            project_id=proj_a_id,
            key="t-alpha",
            title="Alpha",
            status=TrackerItemStatus.IN_PROGRESS,
            source_kind=TrackerSourceKind.MANUAL,
            metadata_json={"delivery": {"connection_id": "conn-1", "status": "running"}},
        )
        task_beta = TrackerTask(
            tracker_id=tracker_beta.id,
            project_id=proj_beta_id,
            key="t-beta",
            title="Beta",
            status=TrackerItemStatus.IN_PROGRESS,
            source_kind=TrackerSourceKind.MANUAL,
            metadata_json={"delivery": {"connection_id": "conn-2", "status": "running"}},
        )
        for obj in (run_alpha, run_beta, call_alpha, call_beta, task_alpha, task_beta):
            seed.add(obj)
        seed.commit()
        run_alpha_id, run_beta_id = run_alpha.id, run_beta.id
        call_alpha_id, call_beta_id = call_alpha.id, call_beta.id
        task_alpha_id, task_beta_id = task_alpha.id, task_beta.id

    # A. Unbound Session(server_engine) MUST fail closed BEFORE any transaction starts.
    with Session(engine) as unbound_session:
        assert server_environment_id(unbound_session) == "env-alpha"
        assert unbound_session.info["server_environment_id"] == "env-alpha"
        with pytest.raises(ToolNotGrantedError, match="verified environment principal required"):
            user_principal(unbound_session)
        with pytest.raises(ToolNotGrantedError, match="verified environment principal required"):
            project_owner_filter(unbound_session)
        with pytest.raises(ToolNotGrantedError, match="verified environment principal required"):
            require_project(unbound_session, proj_a_id)
        with pytest.raises(ToolNotGrantedError, match="verified environment principal required"):
            ProjectRepository(unbound_session).list()
        with pytest.raises(ToolNotGrantedError, match="verified environment principal required"):
            RunRepository(unbound_session).reap_stale(stale_after_seconds=60)
        with pytest.raises(ToolNotGrantedError, match="verified environment principal required"):
            ActionRepository(unbound_session).reconcile_running_calls()
        with pytest.raises(ToolNotGrantedError, match="verified environment principal required"):
            mark_interrupted_connected_deliveries(unbound_session)

    # B. Verified user ctx isolates projects strictly to (user-a, env-alpha) across Repo(ctx).
    with Session(engine) as user_session:
        ctx_a = ExecutionContext.for_verified_user(
            user_id="user-a",
            environment_id="env-alpha",
            trace_id="tenant-proof-a",
        ).with_session(user_session)
        assert not is_system_maintenance(ctx_a)
        assert system_environment_id(ctx_a) is None

        proj_repo = ProjectRepository(ctx_a)
        listed = proj_repo.list().items
        assert [p.id for p in listed] == [proj_a_id]
        assert proj_repo.get(proj_a_id).id == proj_a_id
        with pytest.raises(NotFoundError):
            proj_repo.get(proj_b_id)
        with pytest.raises(NotFoundError):
            proj_repo.get(proj_beta_id)

        # Verify Repo(ctx) works across non-BaseRepository and BaseRepository classes.
        for repo_cls in (
            PluginRepository,
            PatternRepository,
            WorkspaceRepository,
            LocalRuntimeConnectionRepository,
            ActionRepository,
            AuthRepository,
            ResourceRepository,
            ArtifactRepository,
            RunRepository,
            TrackerRepository,
        ):
            repo_instance = repo_cls(ctx_a)
            assert repo_instance._s is user_session

        assert LocalRuntimeConnectionRepository(ctx_a).list(proj_a_id) == []
        with pytest.raises(NotFoundError):
            LocalRuntimeConnectionRepository(ctx_a).list(proj_b_id)

    # C. Explicit system_worker ctx scopes maintenance strictly to env-alpha.
    with Session(engine) as sys_session:
        sys_ctx = ExecutionContext.for_system(
            purpose="startup_maintenance",
            process_role="server",
            environment_id="env-alpha",
            trace_id="sys-maint-1",
        ).with_session(sys_session)
        assert is_system_maintenance(sys_ctx)
        assert system_environment_id(sys_ctx) == "env-alpha"
        assert user_principal(sys_ctx) is None

        # system_worker can inspect env-alpha projects but NOT env-beta projects.
        assert require_project(sys_ctx, proj_a_id).id == proj_a_id
        assert require_project(sys_ctx, proj_b_id).id == proj_b_id
        with pytest.raises(NotFoundError):
            require_project(sys_ctx, proj_beta_id)

        # system_worker CANNOT invoke operations or create server projects.
        with pytest.raises(ToolNotGrantedError, match="system maintenance"):
            authorize_operation(sys_ctx, "project.list", {})
        with pytest.raises(ToolNotGrantedError, match="verified environment principal required"):
            ProjectRepository(sys_ctx).create(slug="bad", name="Bad", domain="bad.test")

        # Maintenance sweeps affect ONLY env-alpha rows, leaving env-beta untouched.
        assert RunRepository(sys_ctx).reap_stale(stale_after_seconds=60) == 1
        assert ActionRepository(sys_ctx).reconcile_running_calls() == 1
        assert mark_interrupted_connected_deliveries(sys_ctx) == 1

    with Session(engine) as verify_session:
        assert verify_session.get(Run, run_alpha_id).status == RunStatus.ABORTED  # type: ignore[union-attr]
        assert verify_session.get(Run, run_beta_id).status == RunStatus.RUNNING  # type: ignore[union-attr]
        assert verify_session.get(ActionCall, call_alpha_id).status == ActionCallStatus.FAILED  # type: ignore[union-attr]
        assert verify_session.get(ActionCall, call_beta_id).status == ActionCallStatus.RUNNING  # type: ignore[union-attr]
        assert (
            verify_session.get(TrackerTask, task_alpha_id).metadata_json["delivery"]["status"]  # type: ignore[union-attr,index]
            == "stopped"
        )
        assert (
            verify_session.get(TrackerTask, task_beta_id).metadata_json["delivery"]["status"]  # type: ignore[union-attr,index]
            == "running"
        )


# ---------------------------------------------------------------------------
# 3. Pure ASGI RequestIdMiddleware (StreamingResponse, exception, cancellation)
# ---------------------------------------------------------------------------


def test_pure_asgi_request_id_middleware_preserves_id_in_streaming_body_and_resets() -> None:
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)
    seen_in_stream: list[str | None] = []

    @app.get("/stream")
    async def stream_endpoint() -> StreamingResponse:
        async def chunks() -> AsyncIterator[bytes]:
            for index in range(3):
                seen_in_stream.append(request_id_var.get())
                await asyncio.sleep(0)
                yield f"chunk-{index}:{request_id_var.get()}\n".encode()

        return StreamingResponse(chunks(), media_type="text/plain")

    @app.get("/explode")
    async def explode_endpoint() -> dict[str, str]:
        assert request_id_var.get() == "explode-trace:42"
        raise RuntimeError("route exploded")

    with TestClient(
        app, base_url="http://127.0.0.1:18510", raise_server_exceptions=False
    ) as client:
        # X-Trace-Id takes priority over X-Request-Id and stays bound across streaming body.
        resp = client.get(
            "/stream",
            headers={"X-Trace-Id": "stream-trace:1", "X-Request-Id": "ignored-req-id"},
        )
        assert resp.status_code == 200
        assert resp.headers["x-request-id"] == "stream-trace:1"
        assert resp.headers["x-trace-id"] == "stream-trace:1"
        assert seen_in_stream == ["stream-trace:1", "stream-trace:1", "stream-trace:1"]
        assert "chunk-2:stream-trace:1" in resp.text
        assert request_id_var.get() is None

        # Exception inside route resets request_id_var cleanly.
        err_resp = client.get("/explode", headers={"X-Request-Id": "explode-trace:42"})
        assert err_resp.status_code == 500
        assert request_id_var.get() is None


@pytest.mark.asyncio
async def test_pure_asgi_request_id_middleware_resets_on_cancellation() -> None:
    started = asyncio.Event()

    async def hanging_app(scope: Any, receive: Any, send: Any) -> None:
        assert request_id_var.get() == "cancel-asgi:1"
        started.set()
        await asyncio.sleep(10)

    middleware = RequestIdMiddleware(hanging_app)
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/sse",
        "headers": [(b"x-trace-id", b"cancel-asgi:1")],
    }

    async def dummy_receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def dummy_send(_message: Any) -> None:
        return None

    task = asyncio.create_task(middleware(scope, dummy_receive, dummy_send))
    await started.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert request_id_var.get() is None


# ---------------------------------------------------------------------------
# 4. Concurrent async ExecutionContexts: zero cross-talk & zero secret leakage
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_concurrent_execution_contexts_isolate_jsonl_logs_without_secret_leakage(
    jsonl_log: Path,
) -> None:
    secret_marker = "sk-live-SUPER_SECRET_NEVER_LOG_987654"
    log = get_logger("test.concurrency")

    ctx_a = ExecutionContext.for_verified_user(
        user_id="user-alpha",
        environment_id="env-1",
        trace_id="trace-alpha",
        surface="rest",
        project_id=101,
        run_id=501,
    )
    ctx_b = ExecutionContext.for_local_runtime(
        user_id="user-beta",
        environment_id="env-2",
        connection_id="conn-beta",
        trace_id="trace-beta",
        surface="worker",
        project_id=202,
    )

    async def run_task(ctx: ExecutionContext, label: str, _unused_secret: str) -> None:
        with bind_execution_context(ctx):
            log.info("task.step", label=label, phase="start")
            await asyncio.sleep(0)
            log.info("task.step", label=label, phase="end")

    await asyncio.gather(
        run_task(ctx_a, "A", secret_marker),
        run_task(ctx_b, "B", secret_marker),
    )

    # Outside any context, logging must attach NO correlation/actor fields.
    log.info("task.outside")

    raw_text = jsonl_log.read_text(encoding="utf-8")
    assert secret_marker not in raw_text

    records = _read_jsonl(jsonl_log)
    step_a = [r for r in records if r.get("event") == "task.step" and r.get("label") == "A"]
    step_b = [r for r in records if r.get("event") == "task.step" and r.get("label") == "B"]
    outside = [r for r in records if r.get("event") == "task.outside"]

    assert len(step_a) == 2
    for rec in step_a:
        assert rec["trace_id"] == "trace-alpha"
        assert rec["request_id"] == "trace-alpha"
        assert rec["actor_kind"] == "verified_user"
        assert rec["environment_id"] == "env-1"
        assert rec["user_id"] == "user-alpha"
        assert rec["project_id"] == 101
        assert rec["run_id"] == "501"
        assert rec["surface"] == "rest"
        assert "connection_id" not in rec

    assert len(step_b) == 2
    for rec in step_b:
        assert rec["trace_id"] == "trace-beta"
        assert rec["request_id"] == "trace-beta"
        assert rec["actor_kind"] == "local_runtime"
        assert rec["environment_id"] == "env-2"
        assert rec["user_id"] == "user-beta"
        assert rec["connection_id"] == "conn-beta"
        assert rec["project_id"] == 202
        assert rec["surface"] == "worker"

    assert len(outside) == 1
    for forbidden in ("request_id", "trace_id", "actor_kind", "environment_id", "user_id"):
        assert forbidden not in outside[0]


# ---------------------------------------------------------------------------
# 5. MCPContext reuses active trace_id and restores context vars
# ---------------------------------------------------------------------------


def test_mcp_context_reuses_request_id_var_and_restores() -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    token = request_id_var.set("inbound-mcp-trace:9")
    try:
        with Session(engine) as session:
            mcp_ctx = build_context({"project_id": 42}, session)
            assert mcp_ctx.request_id == "inbound-mcp-trace:9"
            assert mcp_ctx.trace_id == "inbound-mcp-trace:9"
            assert mcp_ctx.execution_context is not None
            assert mcp_ctx.execution_context.trace_id == "inbound-mcp-trace:9"
            with bind_context(mcp_ctx):
                assert current_execution_context() == mcp_ctx.execution_context
                assert project_id_var.get() == 42
            assert current_execution_context() is None
            assert project_id_var.get() is None
    finally:
        request_id_var.reset(token)
    assert request_id_var.get() is None


# ---------------------------------------------------------------------------
# 6. OutboundWorker fencing & cross-process trace_id propagation
# ---------------------------------------------------------------------------


def test_outbound_worker_fencing_emits_structured_event_with_trace_id(
    tmp_path: Path,
    jsonl_log: Path,
) -> None:
    folder = tmp_path / "repo"
    folder.mkdir()
    folder_stat = folder.stat()
    state_dir = tmp_path / "runtime-state"
    state_dir.mkdir(mode=0o700)
    store = LocalConnectionStore(state_dir)
    secret_cred = "stackos_runtime_SECRET_CREDENTIAL_XYZ"
    binding = LocalBinding(
        server_url="http://127.0.0.1:19510",
        environment_id="env-runtime",
        user_id="user-1",
        project_id=7,
        connection_id=str(uuid4()),
        credential=SecretStr(secret_cred),
        root=str(folder.resolve()),
        root_device=folder_stat.st_dev,
        root_inode=folder_stat.st_ino,
    )
    with store.mutation():
        store.replace([binding])

    seen_headers: list[dict[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.append(dict(request.headers))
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
            return httpx.Response(200, json={"state": "idle", "needs_attention": True})
        raise AssertionError(f"unexpected path: {request.url.path}")

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        worker = OutboundWorker(
            client,
            store,
            runner=lambda *_a: AgentRunResult(exit_code=0, result={}),
            binding=binding,
        )
        with pytest.raises(ValueError, match=r"needs_attention|reconciliation"):
            worker.exchange_once()

    raw_logs = jsonl_log.read_text(encoding="utf-8")
    assert secret_cred not in raw_logs

    records = _read_jsonl(jsonl_log)
    fenced = [r for r in records if r.get("event") == "local_runtime.worker.fenced"]
    assert len(fenced) == 1
    fenced_event = fenced[0]
    assert fenced_event["connection_id"] == binding.connection_id
    assert fenced_event["project_id"] == 7
    assert fenced_event["state"] == "needs_attention"
    assert fenced_event["actor_kind"] == "system_worker"
    assert fenced_event["surface"] == "worker"
    trace_id = fenced_event["trace_id"]
    assert trace_id and str(UUID(trace_id)) == trace_id

    # Both status and poll HTTP calls carried the exact same trace_id as the worker log!
    assert len(seen_headers) == 2
    for hdrs in seen_headers:
        assert hdrs["x-trace-id"] == trace_id
        assert hdrs["x-request-id"] == trace_id


# ---------------------------------------------------------------------------
# 7. OperationDispatcher terminal logging & raw exception hiding
# ---------------------------------------------------------------------------


class _EchoIn(MCPInput):
    model_config = ConfigDict(extra="forbid")
    value: str = "ok"


class _EchoOut(BaseModel):
    value: str


def _make_test_registry(handler: Any, *, name: str = "test.echo") -> OperationRegistry:
    registry = OperationRegistry()
    registry.register(
        OperationSpec(
            name=name,
            summary="Test op",
            input_model=_EchoIn,
            output_model=_EchoOut,
            handler=handler,
            mutating=False,
            grant_policy="read",
            surfaces=OperationSurfaces(
                mcp=OperationSurface(enabled=True),
                rest=OperationSurface(enabled=True, path=f"/api/v1/operations/{name}/call"),
                cli=OperationSurface(enabled=False),
            ),
            response_policy=OperationResponsePolicy(
                default_mode="raw",
                allowed_modes=("raw",),
                ack_safe=False,
            ),
            purpose="Unit test operation.",
            prerequisites=(),
            returns=("Echo output.",),
            examples=(),
        )
    )
    return registry


@pytest.mark.asyncio
async def test_operation_dispatcher_logs_terminal_outcomes_and_hides_raw_exceptions(
    jsonl_log: Path,
) -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)

    # 1. Success outcome
    async def ok_handler(inp: _EchoIn, _ctx: Any, _emitter: Any) -> _EchoOut:
        return _EchoOut(value=inp.value)

    # 2. Unhandled exception with secret text in message
    raw_secret_exc = "SECRET_SQL_CREDENTIAL_LEAK_42"

    async def boom_handler(_inp: _EchoIn, _ctx: Any, _emitter: Any) -> _EchoOut:
        raise RuntimeError(raw_secret_exc)

    # 3. CancelledError outcome
    async def cancel_handler(_inp: _EchoIn, _ctx: Any, _emitter: Any) -> _EchoOut:
        raise asyncio.CancelledError

    with Session(engine) as session:
        ctx = ExecutionContext.for_standalone(trace_id="dispatch-trace-1").with_session(session)
        res = await OperationDispatcher(_make_test_registry(ok_handler, name="test.ok")).dispatch(
            "test.ok",
            {"value": "hello"},
            session=ctx,
            surface="rest",
            trusted_local_admin=True,
        )
        assert res.payload == {"value": "hello"}

        with pytest.raises(RepositoryError) as exc_info:
            await OperationDispatcher(_make_test_registry(boom_handler, name="test.boom")).dispatch(
                "test.boom",
                {},
                session=ctx,
                surface="rest",
                trusted_local_admin=True,
            )
        assert exc_info.value.data == {"operation": "test.boom", "error_type": "RuntimeError"}
        assert "error" not in exc_info.value.data
        assert raw_secret_exc not in str(exc_info.value.data)

        with pytest.raises(asyncio.CancelledError):
            await OperationDispatcher(
                _make_test_registry(cancel_handler, name="test.cancel")
            ).dispatch(
                "test.cancel",
                {},
                session=ctx,
                surface="rest",
                trusted_local_admin=True,
            )

    # 4. Denied outcome (system_worker cannot invoke operations)
    server_engine = _make_server_engine("env-disp")
    with Session(server_engine) as server_session:
        sys_ctx = ExecutionContext.for_system(
            purpose="reaper",
            process_role="server",
            environment_id="env-disp",
            trace_id="dispatch-trace-denied",
        ).with_session(server_session)
        with pytest.raises(ToolNotGrantedError):
            await OperationDispatcher(_make_test_registry(ok_handler, name="test.ok")).dispatch(
                "test.ok", {}, session=sys_ctx, surface="rest"
            )

    raw_logs = jsonl_log.read_text(encoding="utf-8")
    assert raw_secret_exc not in raw_logs

    dispatch_events = [r for r in _read_jsonl(jsonl_log) if r.get("event") == "operation.dispatch"]
    by_op = {e["operation"]: e for e in dispatch_events}
    assert len(dispatch_events) == 4
    assert by_op["test.ok"]["outcome"] in {"ok", "denied"}
    outcomes = [(e["operation"], e["outcome"]) for e in dispatch_events]
    assert outcomes == [
        ("test.ok", "ok"),
        ("test.boom", "failed"),
        ("test.cancel", "aborted"),
        ("test.ok", "denied"),
    ]
    boom_event = dispatch_events[1]
    assert boom_event["error_type"] == "RuntimeError"
    assert boom_event["error_code"] == -32603
    assert boom_event["trace_id"] == "dispatch-trace-1"
    assert isinstance(boom_event["duration_ms"], int)


# ---------------------------------------------------------------------------
# 8. Background workers fail closed on server engines
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_workflow_schedule_server_mode_denies_missing_connection_without_standalone_fallback(
    jsonl_log: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _make_server_engine("env-sched")
    called_native = False

    def forbidden_run_agent(*_args: Any, **_kwargs: Any) -> AgentRunResult:
        nonlocal called_native
        called_native = True
        return AgentRunResult(exit_code=0, result={})

    monkeypatch.setattr(native_host, "run_agent", forbidden_run_agent)

    with Session(engine) as seed:
        project = Project(
            slug="sched-proj",
            name="Sched",
            domain="sched.test",
            locale="en-US",
            owner_user_id="user-sched",
            environment_id="env-sched",
        )
        seed.add(project)
        seed.commit()
        seed.refresh(project)
        assert project.id is not None
        job = ScheduledJob(
            project_id=project.id,
            kind="nightly",
            cron_expr="* * * * *",
            enabled=True,
            name="Nightly",
            timezone="UTC",
            goal="Run report",
            execution_json={},  # Missing connection_id on a server engine!
        )
        seed.add(job)
        seed.commit()
        seed.refresh(job)
        job_id = job.id
        seed.expunge(job)

    settings = Settings().model_copy(
        update={"process_role": "server", "environment_id": "env-sched"}
    )
    scheduler = build_scheduler(settings, engine)
    runtime = WorkflowScheduleRuntime(
        scheduler,
        lambda: Session(engine),
        operation_services={"settings": settings},
    )
    due = datetime.now(UTC)
    await runtime._launch(job, due, lambda: True)

    assert not called_native
    with Session(engine) as check:
        updated = check.get(ScheduledJob, job_id)
        assert updated is not None
        assert updated.last_run_status == "unavailable"

    denied_events = [
        r for r in _read_jsonl(jsonl_log) if r.get("event") == "schedule.launch.denied"
    ]
    assert len(denied_events) == 1
    assert denied_events[0]["reason"] == "missing_connection_id"
    assert denied_events[0]["trace_id"]


@pytest.mark.asyncio
async def test_durable_action_dispatcher_fails_closed_when_project_owner_missing_on_server(
    jsonl_log: Path,
) -> None:
    engine = _make_server_engine("env-durable")
    connector_called = False

    class _SpyConnector:
        key = "spy"

        async def execute(self, _request: Any) -> Any:
            nonlocal connector_called
            connector_called = True
            raise AssertionError("connector must never run for unowned server project")

    registry = ActionConnectorRegistry()
    registry.register(_SpyConnector())  # type: ignore[arg-type]

    now = datetime.now(UTC).replace(tzinfo=None)
    with Session(engine) as seed:
        # Project in server env with missing owner_user_id!
        unowned_project = Project(
            slug="unowned",
            name="Unowned",
            domain="unowned.test",
            locale="en-US",
            owner_user_id=None,
            environment_id="env-durable",
        )
        seed.add(unowned_project)
        seed.commit()
        seed.refresh(unowned_project)
        assert unowned_project.id is not None

        call = ActionCall(
            project_id=unowned_project.id,
            action_key="utils.spy",
            plugin_slug="utils",
            operation="action.run",
            status=ActionCallStatus.RUNNING,
        )
        seed.add(call)
        seed.commit()
        seed.refresh(call)
        assert call.id is not None

        cred = Credential(
            credential_ref="cred-unowned-test",
            provider_key="utils",
            display_name="Test",
            display_name_key="test",
            auth_method_key="api_key",
            status="connected",
            environment_id="env-durable",
        )
        seed.add(cred)
        seed.flush()
        assert cred.id is not None

        job = DurableActionJob(
            project_id=unowned_project.id,
            action_call_id=call.id,
            credential_id=cred.id,
            credential_ref=cred.credential_ref,
            action_ref="utils.spy",
            input_digest="abc",
            state=DurableActionJobStatus.SCHEDULED,
            due_at=now - timedelta(seconds=5),
            pacing_json={"account_interval_seconds": 1.0, "destination_interval_seconds": 1.0},
        )
        seed.add(job)
        seed.commit()
        seed.refresh(job)
        assert job.id is not None

        item = DurableActionItem(
            job_id=job.id,
            ordinal=0,
            destination_ref="dest-1",
            correlation_ref="corr-1",
            input_digest="item-abc",
            input_json={"msg": "hi"},
            state=DurableActionItemStatus.PENDING,
            next_eligible_at=now - timedelta(seconds=5),
        )
        seed.add(item)
        seed.commit()

    dispatcher = DurableActionDispatcher(
        session_factory=lambda: Session(engine),
        connectors=registry,
    )
    attempted = await dispatcher.run_once(now=now)
    assert attempted == 0
    assert not connector_called
    denied = [r for r in _read_jsonl(jsonl_log) if r.get("event") == "durable_action.claim.denied"]
    assert len(denied) == 1


# ---------------------------------------------------------------------------
# 9. ServerSession & Catalogue correlation forwarding without weakening scrubbing
# ---------------------------------------------------------------------------


def test_catalogue_forwards_safe_trace_id_and_blocks_secret_or_invalid_ids(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_dir = tmp_path / "cat-state"
    state_dir.mkdir(mode=0o700)
    selected = Settings().model_copy(
        update={
            "process_role": "runtime",
            "environment_id": "cat-env",
            "server_url": "http://127.0.0.1:19610",
            "host": "127.0.0.1",
            "port": 19611,
            "state_dir": state_dir,
        }
    )
    native = ServerSession(selected)
    original_client = httpx.Client
    with original_client() as c:
        c.cookies.set(session_cookie_name(selected), "opaque-session-secret")
        native.save(
            c,
            {
                "user_id": "u-cat",
                "environment_id": "cat-env",
                "csrf_token": "csrf-secret-token",
            },
        )

    upstream_headers: list[dict[str, str]] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        upstream_headers.append(dict(request.headers))
        if request.url.path.endswith("/auth/session"):
            return httpx.Response(
                200,
                json={
                    "status": "authenticated",
                    "user_id": "u-cat",
                    "environment_id": "cat-env",
                    "csrf_token": "csrf-secret-token",
                },
            )
        return httpx.Response(
            200,
            json={"items": [], "next_cursor": None, "total_estimate": 0},
        )

    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: original_client(transport=httpx.MockTransport(upstream), **kw),
    )

    app = FastAPI()
    mount_catalogue(app, selected)
    with TestClient(app, base_url="http://127.0.0.1:19611") as client:
        # 1. Clean inbound X-Trace-Id is forwarded upstream.
        resp_ok = client.get(
            "/api/v1/projects",
            headers={
                "Origin": "http://127.0.0.1:19611",
                "X-CSRF-Token": "csrf-secret-token",
                "X-Trace-Id": "cat-trace:42",
            },
        )
        assert resp_ok.status_code == 200
        assert len(upstream_headers) == 2
        for hdrs in upstream_headers:
            assert hdrs["x-trace-id"] == "cat-trace:42"
            assert hdrs["x-request-id"] == "cat-trace:42"

        # 2. Inbound header matching CSRF or session secret is scrubbed at ingress and replaced
        # with a fresh UUID4 before binding request_id_var or calling upstream.
        upstream_headers.clear()
        resp_secret = client.get(
            "/api/v1/projects",
            headers={
                "Origin": "http://127.0.0.1:19611",
                "X-CSRF-Token": "csrf-secret-token",
                "X-Request-Id": "opaque-session-secret",
            },
        )
        assert resp_secret.status_code == 200
        assert "opaque-session-secret" not in resp_secret.headers.get("x-trace-id", "")
        assert "opaque-session-secret" not in resp_secret.headers.get("x-request-id", "")
        fresh_trace = resp_secret.headers["x-trace-id"]
        assert UUID(fresh_trace)
        assert len(upstream_headers) == 2
        for hdrs in upstream_headers:
            assert "opaque-session-secret" not in (hdrs.get("x-request-id") or "")
            assert "opaque-session-secret" not in (hdrs.get("x-trace-id") or "")
            assert hdrs.get("x-trace-id") == fresh_trace
            assert hdrs.get("x-request-id") == fresh_trace

        # Direct ServerSession._headers also blocks a secret-tainted request_id_var.
        saved_row = native.load()
        tainted_hdrs = ServerSession._headers(saved_row, request_id="opaque-session-secret")
        assert "X-Request-Id" not in tainted_hdrs
        assert "X-Trace-Id" not in tainted_hdrs

        # 3. Public ServerSession.headers() also forwards active request_id_var correlation.
        upstream_headers.clear()
        with bind_execution_context(ExecutionContext.for_standalone(trace_id="cli-trace-99")):
            cli_hdrs = native.headers()
        assert cli_hdrs["X-Request-Id"] == "cli-trace-99"
        assert cli_hdrs["X-Trace-Id"] == "cli-trace-99"
        assert upstream_headers[-1]["x-trace-id"] == "cli-trace-99"


class _MutateInput(MCPInput):
    model_config = ConfigDict(extra="forbid")
    project_id: int
    idempotency_key: str | None = None


@pytest.mark.asyncio
async def test_dispatcher_cancel_rolls_back_partial_writes_and_retains_marker() -> None:
    from sqlmodel import select

    from stackos.db.models import IdempotencyKey

    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    with Session(engine) as seed:
        proj = Project(slug="cancel-proj", name="Original", domain="c.test", locale="en-US")
        seed.add(proj)
        seed.commit()
        seed.refresh(proj)
        assert proj.id is not None
        pid = proj.id

    entered = asyncio.Event()

    async def cancel_handler(payload: _MutateInput, ctx: Any, _progress: Any) -> dict[str, Any]:
        row = ctx.session.get(Project, payload.project_id)
        assert row is not None
        row.name = "PartialUncommitted"
        ctx.session.add(row)
        ctx.session.flush()
        entered.set()
        await asyncio.sleep(10)
        return {"ok": True}

    async def fail_handler(payload: _MutateInput, ctx: Any, _progress: Any) -> dict[str, Any]:
        row = ctx.session.get(Project, payload.project_id)
        assert row is not None
        row.name = "FailedUncommitted"
        ctx.session.add(row)
        ctx.session.flush()
        raise RepositoryError("domain failure")

    registry = OperationRegistry()
    for name, fn in [("test.cancelWrite", cancel_handler), ("test.failWrite", fail_handler)]:
        registry.register(
            OperationSpec(
                name=name,
                summary="Test write",
                input_model=_MutateInput,
                output_model=dict,
                handler=fn,
                surfaces=OperationSurfaces(rest=OperationSurface(enabled=True)),
                purpose="Test cancellation and rollback invariants.",
                response_policy=OperationResponsePolicy(default_mode="raw", allowed_modes=("raw",)),
            )
        )

    with Session(engine) as s:
        task = asyncio.create_task(
            OperationDispatcher(registry).dispatch(
                "test.cancelWrite",
                {"project_id": pid, "idempotency_key": "cancel-key"},
                session=s,
                surface="rest",
                trusted_local_admin=True,
            )
        )
        await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    with Session(engine) as verify:
        persisted = verify.get(Project, pid)
        assert persisted is not None and persisted.name == "Original"
        keys = verify.exec(
            select(IdempotencyKey).where(IdempotencyKey.idempotency_key == "cancel-key")
        ).all()
        assert len(keys) == 1 and keys[0].response_json is None

    with Session(engine) as s2, pytest.raises(RepositoryError, match="domain failure"):
        await OperationDispatcher(registry).dispatch(
            "test.failWrite",
            {"project_id": pid, "idempotency_key": "fail-key"},
            session=s2,
            surface="rest",
            trusted_local_admin=True,
        )

    with Session(engine) as verify2:
        persisted2 = verify2.get(Project, pid)
        assert persisted2 is not None and persisted2.name == "Original"
        fail_keys = verify2.exec(
            select(IdempotencyKey).where(IdempotencyKey.idempotency_key == "fail-key")
        ).all()
        assert len(fail_keys) == 0


def test_outbound_worker_http_denial_logs_fenced_with_trace_id_once(
    tmp_path: Path,
    jsonl_log: Path,
) -> None:
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    resolved_root = repo_root.resolve()
    root_stat = resolved_root.stat()
    state_dir = tmp_path / "rt-state"
    state_dir.mkdir(mode=0o700)
    store = LocalConnectionStore(state_dir)
    binding = LocalBinding(
        server_url="http://127.0.0.1:19620",
        environment_id="env-rt",
        user_id="u-rt",
        project_id=9,
        connection_id="conn-revoked",
        credential=SecretStr("stackos_runtime_revoked_secret"),
        root=str(resolved_root),
        root_device=root_stat.st_dev,
        root_inode=root_stat.st_ino,
    )
    with store.mutation():
        store.replace([binding])

    seen_traces: list[str] = []

    def revoked_transport(request: httpx.Request) -> httpx.Response:
        seen_traces.append(request.headers.get("x-trace-id", ""))
        return httpx.Response(401, json={"detail": {"code": "connection_unavailable"}})

    with httpx.Client(transport=httpx.MockTransport(revoked_transport)) as client:
        worker = OutboundWorker(
            client,
            store,
            runner=lambda *_a: AgentRunResult(0, result={}),
            binding=binding,
        )
        with pytest.raises(ValueError, match="HTTP 401") as exc_info:
            worker.exchange_once()
        assert getattr(exc_info.value, "_stackos_worker_fenced_logged", False) is True

    fenced = [e for e in _read_jsonl(jsonl_log) if e.get("event") == "local_runtime.worker.fenced"]
    assert len(fenced) == 1
    assert seen_traces and fenced[0]["trace_id"] == seen_traces[0]
    assert fenced[0]["request_id"] == seen_traces[0]
    assert fenced[0]["connection_id"] == "conn-revoked"
    assert fenced[0]["error_type"] == "ValueError"


# ---------------------------------------------------------------------------
# 10. Phase F1: Pure-ASGI middleware, dedicated actors, thread/TDLib & trace_id
# ---------------------------------------------------------------------------


def test_execution_context_with_scope_updates_session_info() -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        base = ExecutionContext.for_verified_user(
            user_id="user-scope",
            environment_id="env-scope",
            trace_id="trace-scope-1",
            session=session,
        )
        assert session.info["execution_context"] is base
        narrowed = base.with_scope(project_id=42, run_id=7)
        assert narrowed.project_id == 42
        assert narrowed.run_id == 7
        assert narrowed.session is session
        assert session.info["execution_context"] is narrowed


def test_webhook_ingress_and_public_auth_actors_rejected_by_dispatcher() -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    registry = OperationRegistry()

    class _PingIn(MCPInput):
        model_config = ConfigDict(extra="forbid")

    async def _ping(_inp: _PingIn, _ctx: Any, _emit: Any) -> dict[str, bool]:
        return {"ok": True}

    registry.register(
        OperationSpec(
            name="test.ping",
            summary="Test ping",
            input_model=_PingIn,
            output_model=dict,
            handler=_ping,
            surfaces=OperationSurfaces(rest=OperationSurface(enabled=True)),
            purpose="Verify non-user actors cannot invoke operations.",
            response_policy=OperationResponsePolicy(default_mode="raw", allowed_modes=("raw",)),
        )
    )

    with Session(engine) as session:
        webhook_ctx = ExecutionContext.for_webhook_ingress(
            provider="slack",
            process_role="standalone",
            trace_id="trace-webhook-1",
            session=session,
        )
        assert webhook_ctx.actor.kind == "webhook_ingress"
        assert webhook_ctx.actor.webhook_provider == "slack"
        assert webhook_ctx.surface == "webhook"
        assert webhook_ctx.actor.principal is None
        assert is_system_maintenance(webhook_ctx) is False
        with pytest.raises(ToolNotGrantedError, match="webhook_ingress"):
            asyncio.run(
                OperationDispatcher(registry).dispatch(
                    "test.ping",
                    {},
                    session=webhook_ctx,
                    surface="rest",
                )
            )

    with Session(engine) as session:
        public_ctx = ExecutionContext.for_public_auth(
            process_role="server",
            environment_id="env-pub",
            trace_id="trace-pub-1",
            session=session,
        )
        assert public_ctx.actor.kind == "public_auth"
        assert public_ctx.actor.principal is None
        assert is_system_maintenance(public_ctx) is False
        with pytest.raises(ToolNotGrantedError, match="public_auth"):
            asyncio.run(
                OperationDispatcher(registry).dispatch(
                    "test.ping",
                    {},
                    session=public_ctx,
                    surface="rest",
                )
            )


def test_pure_asgi_middleware_preserves_context_in_timing_logs_and_streaming(
    tmp_path: Path,
    jsonl_log: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    import stackos.server as server_mod
    from stackos.api.deps import get_settings
    from stackos.auth import BearerTokenMiddleware, ServerAuth

    server_only_settings = Settings(
        data_dir=tmp_path / "srv-only-data",
        state_dir=tmp_path / "srv-only-state",
    ).model_copy(
        update={
            "process_role": "server",
            "environment_id": "env-asgi",
            "server_url": "http://127.0.0.1:18510",
            "supabase_url": "https://auth.example.test",
            "supabase_anon_key": SecretStr("anon-key"),
        }
    )
    server_only_settings.ensure_dirs()
    _ = server_mod.create_app(server_only_settings)
    # Server mode must never materialize a standalone auth.token file.
    assert not server_only_settings.token_path.exists()

    base_settings = Settings(
        data_dir=tmp_path / "srv-data",
        state_dir=tmp_path / "srv-state",
    )
    base_settings.ensure_dirs()
    app = server_mod.create_app(base_settings)
    server_settings = base_settings.model_copy(
        update={
            "process_role": "server",
            "environment_id": "env-asgi",
            "server_url": "http://127.0.0.1:18510",
            "supabase_url": "https://auth.example.test",
            "supabase_anon_key": SecretStr("anon-key"),
        }
    )

    principal = UserPrincipal(user_id="user-asgi-1", environment_id="env-asgi")

    async def _fake_principal(self: ServerAuth, access_token: str) -> UserPrincipal:
        return principal

    monkeypatch.setattr(
        ServerAuth,
        "resolve",
        lambda self, request, *, lock=False: SimpleNamespace(
            user_id="user-asgi-1",
            environment_id="env-asgi",
            recovery=False,
            token_digest="digest-asgi",
        ),
    )
    monkeypatch.setattr(
        ServerAuth,
        "tokens",
        lambda self, row: {"csrf": "csrf-ok", "access_token": "tok"},
    )
    monkeypatch.setattr(ServerAuth, "principal", _fake_principal)
    monkeypatch.setattr(
        "stackos.api.project_access.authorize_request",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(server_mod, "_SLOW_REQUEST_MS", 0)

    stream_observed: list[tuple[str | None, str | None, str | None, str | None]] = []

    @app.get("/api/v1/test-asgi-stream")
    async def _test_stream() -> StreamingResponse:
        async def _gen() -> AsyncIterator[str]:
            for idx in range(2):
                ctx = current_execution_context()
                stream_observed.append(
                    (
                        ctx.actor.kind if ctx else None,
                        ctx.actor.user_id if ctx else None,
                        ctx.actor.environment_id if ctx else None,
                        ctx.trace_id if ctx else None,
                    )
                )
                yield f"data: {idx}\n\n"
                await asyncio.sleep(0)

        return StreamingResponse(_gen(), media_type="text/event-stream")

    @app.get("/api/v1/test-asgi-boom")
    async def _test_boom() -> dict[str, str]:
        raise RuntimeError("boom-secret-detail")

    # Place test GET routes ahead of the SPA static catch-all mount.
    app.router.routes[0:0] = app.router.routes[-2:]
    del app.router.routes[-2:]

    assert not hasattr(BearerTokenMiddleware, "dispatch")
    assert not hasattr(server_mod.RequestTimingMiddleware, "dispatch")
    assert not hasattr(server_mod.HostHeaderMiddleware, "dispatch")

    with TestClient(
        app, base_url="http://127.0.0.1:18510", raise_server_exceptions=False
    ) as client:
        app.state.settings = server_settings
        app.dependency_overrides[get_settings] = lambda: server_settings
        r_stream = client.get(
            "/api/v1/test-asgi-stream",
            headers={"X-Trace-Id": "trace-asgi-stream"},
        )
        assert r_stream.status_code == 200
        assert "data: 1" in r_stream.text
        assert stream_observed == [
            ("verified_user", "user-asgi-1", "env-asgi", "trace-asgi-stream"),
            ("verified_user", "user-asgi-1", "env-asgi", "trace-asgi-stream"),
        ]

        r_boom = client.get(
            "/api/v1/test-asgi-boom",
            headers={"X-Trace-Id": "trace-asgi-boom"},
        )
        assert r_boom.status_code == 500

    records = _read_jsonl(jsonl_log)
    slow_records = [
        e
        for e in records
        if e.get("event") == "http.request.slow" and e.get("trace_id") == "trace-asgi-stream"
    ]
    assert len(slow_records) >= 1
    assert slow_records[0]["actor_kind"] == "verified_user"
    assert slow_records[0]["user_id"] == "user-asgi-1"
    assert slow_records[0]["environment_id"] == "env-asgi"
    assert slow_records[0]["surface"] == "rest"

    failed_records = [
        e
        for e in records
        if e.get("event") == "http.request.failed" and e.get("trace_id") == "trace-asgi-boom"
    ]
    assert len(failed_records) == 1
    assert failed_records[0]["actor_kind"] == "verified_user"
    assert failed_records[0]["user_id"] == "user-asgi-1"
    assert failed_records[0]["environment_id"] == "env-asgi"
    assert failed_records[0]["surface"] == "rest"
    assert failed_records[0]["error_type"] == "RuntimeError"
    assert "exception" not in failed_records[0]
    assert "boom-secret-detail" not in json.dumps(failed_records[0])


def test_server_refresh_logout_and_webhooks_bind_authentic_execution_contexts(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from fastapi import Depends

    import stackos.server as server_mod
    from stackos.api.deps import get_execution_context, get_settings
    from stackos.auth import ServerAuth

    # 1. Server mode: /refresh & /logout bind verified_user; /register binds public_auth.
    base_server_settings = Settings(
        data_dir=tmp_path / "s-data",
        state_dir=tmp_path / "s-state",
    )
    base_server_settings.ensure_dirs()
    server_app = server_mod.create_app(base_server_settings)
    server_settings = base_server_settings.model_copy(
        update={
            "process_role": "server",
            "environment_id": "env-auth-ctx",
            "server_url": "http://127.0.0.1:18510",
            "supabase_url": "https://auth.example.test",
            "supabase_anon_key": SecretStr("anon-key"),
        }
    )

    seen_auth_ctx: list[tuple[str, str, str | None, str | None]] = []

    def _fake_resolve(self: ServerAuth, request: Any, *, lock: bool = False) -> Any:
        return SimpleNamespace(
            user_id="user-refresh-1",
            environment_id="env-auth-ctx",
            recovery=False,
            token_digest="digest-refresh",
        )

    def _fake_csrf(self: ServerAuth, request: Any, row: Any) -> None:
        return None

    async def _fake_renew(self: ServerAuth, row: Any) -> None:
        ctx = current_execution_context()
        assert ctx is not None
        seen_auth_ctx.append(
            ("/api/v1/auth/refresh", ctx.actor.kind, ctx.actor.user_id, ctx.actor.environment_id)
        )

    def _fake_delete_row(self: Any, row: Any) -> None:
        ctx = current_execution_context()
        assert ctx is not None
        seen_auth_ctx.append(
            ("/api/v1/auth/logout", ctx.actor.kind, ctx.actor.user_id, ctx.actor.environment_id)
        )

    async def _fake_call(self: ServerAuth, method: str, path: str, **_kw: Any) -> dict[str, Any]:
        ctx = current_execution_context()
        assert ctx is not None
        seen_auth_ctx.append((path, ctx.actor.kind, ctx.actor.user_id, ctx.actor.environment_id))
        return {}

    monkeypatch.setattr(ServerAuth, "resolve", _fake_resolve)
    monkeypatch.setattr(ServerAuth, "csrf", _fake_csrf)
    monkeypatch.setattr(ServerAuth, "renew", _fake_renew)
    monkeypatch.setattr(
        ServerAuth, "tokens", lambda self, row: {"csrf": "csrf-ok", "access_token": "tok"}
    )
    monkeypatch.setattr(ServerAuth, "call", _fake_call)
    monkeypatch.setattr(ServerAuth, "invalidate_principal_token", lambda self, tok: None)

    from stackos.repositories.user_sessions import UserSessionRepository

    monkeypatch.setattr(UserSessionRepository, "delete_row", _fake_delete_row)

    with TestClient(server_app, base_url="http://127.0.0.1:18510") as client:
        server_app.state.settings = server_settings
        server_app.dependency_overrides[get_settings] = lambda: server_settings
        origin_headers = {"Origin": "http://127.0.0.1:18510", "X-CSRF-Token": "csrf-ok"}
        r_ref = client.post("/api/v1/auth/refresh", headers=origin_headers)
        assert r_ref.status_code == 200
        r_out = client.post("/api/v1/auth/logout", headers=origin_headers)
        assert r_out.status_code == 200
        r_reg = client.post(
            "/api/v1/auth/register",
            headers={"Origin": "http://127.0.0.1:18510"},
            json={"email": "a@example.com", "password": "password123"},
        )
        assert r_reg.status_code == 200

    assert (
        "/api/v1/auth/refresh",
        "verified_user",
        "user-refresh-1",
        "env-auth-ctx",
    ) in seen_auth_ctx
    assert (
        "/api/v1/auth/logout",
        "verified_user",
        "user-refresh-1",
        "env-auth-ctx",
    ) in seen_auth_ctx
    assert ("signup", "public_auth", None, "env-auth-ctx") in seen_auth_ctx

    # 2. Standalone mode: Slack and HubSpot webhook paths bind webhook_ingress,
    # NEVER standalone_admin.
    standalone_settings = Settings(
        data_dir=tmp_path / "loc-data",
        state_dir=tmp_path / "loc-state",
        process_role="standalone",
    )
    standalone_settings.ensure_dirs()
    standalone_app = server_mod.create_app(standalone_settings)

    webhook_seen: list[tuple[str, str, str | None, str]] = []

    @standalone_app.post("/api/v1/ingress/slack/test-probe")
    async def _slack_probe(
        ctx: ExecutionContext = Depends(get_execution_context),
    ) -> dict[str, Any]:
        active = current_execution_context()
        assert active is not None
        webhook_seen.append(("slack", ctx.actor.kind, ctx.actor.webhook_provider, active.surface))
        return {"actor": ctx.actor.kind}

    @standalone_app.post("/api/v1/ingress/hubspot/test-probe")
    async def _hubspot_probe(
        ctx: ExecutionContext = Depends(get_execution_context),
    ) -> dict[str, Any]:
        active = current_execution_context()
        assert active is not None
        webhook_seen.append(("hubspot", ctx.actor.kind, ctx.actor.webhook_provider, active.surface))
        return {"actor": ctx.actor.kind}

    with TestClient(standalone_app) as client:
        assert client.post("/api/v1/ingress/slack/test-probe").status_code == 200
        assert client.post("/api/v1/ingress/hubspot/test-probe").status_code == 200

    assert webhook_seen == [
        ("slack", "webhook_ingress", "slack", "webhook"),
        ("hubspot", "webhook_ingress", "hubspot", "webhook"),
    ]


def test_context_thread_pool_and_spawn_context_thread_propagate_contextvars() -> None:
    from stackos.execution_context import ContextThreadPoolExecutor, spawn_context_thread

    origin = ExecutionContext.for_verified_user(
        user_id="user-pool",
        environment_id="env-pool",
        trace_id="trace-pool-99",
        project_id=17,
        run_id=88,
    )
    pool_seen: dict[str, Any] = {}
    thread_seen: dict[str, Any] = {}

    def _pool_task() -> None:
        ctx = current_execution_context()
        pool_seen["actor_kind"] = ctx.actor.kind if ctx else None
        pool_seen["user_id"] = ctx.actor.user_id if ctx else None
        pool_seen["trace_id"] = request_id_var.get()
        pool_seen["project_id"] = project_id_var.get()
        pool_seen["run_id"] = run_id_var.get()

    def _thread_task() -> None:
        ctx = current_execution_context()
        thread_seen["actor_kind"] = ctx.actor.kind if ctx else None
        thread_seen["user_id"] = ctx.actor.user_id if ctx else None
        thread_seen["trace_id"] = request_id_var.get()
        thread_seen["project_id"] = project_id_var.get()

    with bind_execution_context(origin):
        with ContextThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(_pool_task).result(timeout=5)
        t = spawn_context_thread(target=_thread_task, daemon=True)
        t.start()
        t.join(timeout=5)
        assert not t.is_alive()

    assert pool_seen == {
        "actor_kind": "verified_user",
        "user_id": "user-pool",
        "trace_id": "trace-pool-99",
        "project_id": 17,
        "run_id": "88",
    }
    assert thread_seen == {
        "actor_kind": "verified_user",
        "user_id": "user-pool",
        "trace_id": "trace-pool-99",
        "project_id": 17,
    }


def test_run_delivery_and_bound_session_factory_propagate_trace_and_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import stackos.task_delivery as task_delivery
    from stackos.delivery.capacity import bound_session_factory

    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)

    with Session(engine) as seed:
        proj = Project(slug="deliv-ctx", name="Deliv Ctx", domain="d.test", locale="en-US")
        seed.add(proj)
        seed.commit()
        seed.refresh(proj)
        assert proj.id is not None
        pid = proj.id

    with bind_execution_context(
        ExecutionContext.for_standalone(trace_id="trace-deliv-standalone", project_id=pid)
    ):
        standalone_factory = bound_session_factory(
            lambda: Session(engine), None, None, project_id=pid
        )

    observed_in_delivery: list[tuple[str | None, str | None, int | None]] = []

    def _capture_task(repo: Any, project_id: int, task_key: str) -> Any:
        ctx = current_execution_context()
        observed_in_delivery.append(
            (
                ctx.actor.kind if ctx else None,
                request_id_var.get(),
                ctx.project_id if ctx else None,
            )
        )
        raise RuntimeError("stop-early")

    monkeypatch.setattr(task_delivery, "_task", _capture_task)
    # Run outside any outer contextvar binding to verify bound_session_factory
    # and run_delivery bind it.
    with pytest.raises(RuntimeError, match="stop-early"):
        task_delivery.run_delivery(
            session_factory=standalone_factory,
            project_id=pid,
            task_key="task-1",
            handoff_id="handoff-1",
        )
    assert len(observed_in_delivery) == 2
    assert all(
        item == ("standalone_admin", "trace-deliv-standalone", pid) for item in observed_in_delivery
    )


@pytest.mark.asyncio
async def test_workflow_schedule_launch_binds_launch_ctx_through_agent_execution(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    project_dir = tmp_path / "sched-repo"
    project_dir.mkdir()
    with Session(engine) as s:
        proj = Project(
            slug="sched-proj",
            name="Sched Proj",
            domain="sched.test",
            locale="en-US",
            project_dir=str(project_dir),
        )
        s.add(proj)
        s.commit()
        s.refresh(proj)
        assert proj.id is not None
        pid = proj.id
        job = ScheduledJob(
            project_id=pid,
            kind="workflow",
            name="nightly",
            cron_expr="0 9 * * *",
            timezone="UTC",
            enabled=True,
            goal="Check status",
            execution_json={"host_key": "codex", "sandbox": "workspace-write"},
        )
        s.add(job)
        s.commit()
        s.refresh(job)

    settings = Settings(data_dir=tmp_path / "d", state_dir=tmp_path / "s")
    scheduler = build_scheduler(settings, engine)
    runtime = WorkflowScheduleRuntime(
        scheduler,
        lambda: Session(engine),
        operation_services={"settings": settings},
    )

    from stackos.repositories.projects import ScheduledJobRepository

    monkeypatch.setattr(
        ScheduledJobRepository,
        "validate_configuration",
        lambda self, project_id, cfg: {
            "host_key": "codex",
            "project_dir": str(project_dir),
            "sandbox": "workspace-write",
        },
    )
    seen_in_agent: list[tuple[str | None, str | None, str | None, int | None]] = []

    def _fake_run_agent(*_args: Any, **_kwargs: Any) -> AgentRunResult:
        ctx = current_execution_context()
        seen_in_agent.append(
            (
                ctx.actor.kind if ctx else None,
                ctx.surface if ctx else None,
                request_id_var.get(),
                ctx.project_id if ctx else None,
            )
        )
        return AgentRunResult(
            0,
            result={"status": "success", "summary": "done", "run_plan_id": None},
        )

    monkeypatch.setattr(native_host, "run_agent", _fake_run_agent)
    await runtime._launch(job, datetime.now(UTC), lambda: True)

    assert len(seen_in_agent) == 1
    actor_kind, surface, trace_id, observed_pid = seen_in_agent[0]
    assert actor_kind == "standalone_admin"
    assert surface == "scheduler"
    assert trace_id is not None and UUID(trace_id)
    assert observed_pid == pid


@pytest.mark.asyncio
async def test_tdlib_receiver_isolates_caller_context_and_sinks_mint_fresh_traces(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from stackos.integrations.telegram_tdlib.daemon import build_telegram_runtime
    from stackos.integrations.telegram_tdlib.service import TelegramTdlibService
    from stackos.integrations.telegram_tdlib.sessions import TelegramTdlibSessionRegistration

    # 1. Receiver task must NOT inherit caller HTTP trace_id / ExecutionContext.
    receiver_seen: list[tuple[Any, Any]] = []
    receiver_done = asyncio.Event()

    class _FakeSession:
        def __init__(self) -> None:
            self._sent = False

        async def next_update(self) -> dict[str, Any]:
            if not self._sent:
                self._sent = True
                receiver_seen.append((current_execution_context(), request_id_var.get()))
                receiver_done.set()
                return {
                    "@type": "updateAuthorizationState",
                    "authorization_state": {"@type": "authorizationStateReady"},
                }
            await asyncio.sleep(60)
            return {}

        async def close(self) -> None:
            return None

    class _FakeRegistry:
        async def configure(self, **kwargs: Any) -> TelegramTdlibSessionRegistration:
            return TelegramTdlibSessionRegistration(
                account_ref="cred_tg_iso",
                session=_FakeSession(),  # type: ignore[arg-type]
                receipt=SimpleNamespace(ready=True),  # type: ignore[arg-type]
            )

        async def close(self, *, account_ref: str, timeout_seconds: float = 10.0) -> None:
            return None

    svc = TelegramTdlibService(session_registry=_FakeRegistry())  # type: ignore[arg-type]
    caller_ctx = ExecutionContext.for_standalone(trace_id="caller-http-trace-must-not-leak")
    with bind_execution_context(caller_ctx):
        await svc.configure(
            account_ref="cred_tg_iso",
            generation=1,
            config=SimpleNamespace(files_directory=tmp_path),  # type: ignore[arg-type]
        )
        await asyncio.wait_for(receiver_done.wait(), timeout=2.0)
        await svc.close(account_ref="cred_tg_iso", generation=1)

    assert receiver_seen == [(None, None)]

    # 2. Daemon sinks mint a fresh system ExecutionContext per inbound event.
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    sink_settings = Settings(data_dir=tmp_path / "tg-d", state_dir=tmp_path / "tg-s")
    runtime = build_telegram_runtime(engine, sink_settings)
    sink_contexts: list[tuple[str | None, str | None, str | None]] = []

    def _fake_record(self: AuthRepository, **_kw: Any) -> Any:
        ctx = current_execution_context()
        sink_contexts.append(
            (
                ctx.actor.kind if ctx else None,
                ctx.actor.system_purpose if ctx else None,
                ctx.trace_id if ctx else None,
            )
        )
        return SimpleNamespace(status="connected")

    monkeypatch.setattr(AuthRepository, "record_telegram_authorization_state", _fake_record)
    assert runtime._authorization_sink is not None
    await runtime._authorization_sink("cred_tg_1", 1, {"@type": "authorizationStateReady"})
    await runtime._authorization_sink("cred_tg_1", 1, {"@type": "authorizationStateReady"})
    assert len(sink_contexts) == 2
    assert sink_contexts[0][:2] == ("system_worker", "tdlib_authorization_sink")
    assert sink_contexts[1][:2] == ("system_worker", "tdlib_authorization_sink")
    assert sink_contexts[0][2] is not None and sink_contexts[1][2] is not None
    assert sink_contexts[0][2] != sink_contexts[1][2]


def test_catalogue_mints_trace_id_when_browser_sends_none(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state_dir = tmp_path / "cat-mint-state"
    state_dir.mkdir(mode=0o700)
    selected = Settings().model_copy(
        update={
            "process_role": "runtime",
            "environment_id": "cat-mint-env",
            "server_url": "http://127.0.0.1:19612",
            "host": "127.0.0.1",
            "port": 19613,
            "state_dir": state_dir,
        }
    )
    native = ServerSession(selected)
    original_client = httpx.Client
    with original_client() as c:
        c.cookies.set(session_cookie_name(selected), "opaque-mint-cookie")
        native.save(
            c,
            {
                "user_id": "u-mint",
                "environment_id": "cat-mint-env",
                "csrf_token": "csrf-mint-token",
            },
        )

    upstream_headers: list[dict[str, str]] = []

    def upstream(request: httpx.Request) -> httpx.Response:
        upstream_headers.append(dict(request.headers))
        if request.url.path.endswith("/auth/session"):
            return httpx.Response(
                200,
                json={
                    "status": "authenticated",
                    "user_id": "u-mint",
                    "environment_id": "cat-mint-env",
                    "csrf_token": "csrf-mint-token",
                },
            )
        return httpx.Response(
            200,
            json={"items": [], "next_cursor": None, "total_estimate": 0},
        )

    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: original_client(transport=httpx.MockTransport(upstream), **kw),
    )

    app = FastAPI()
    mount_catalogue(app, selected)
    with TestClient(app, base_url="http://127.0.0.1:19613") as client:
        resp = client.get(
            "/api/v1/projects",
            headers={
                "Origin": "http://127.0.0.1:19613",
                "X-CSRF-Token": "csrf-mint-token",
            },
        )
        assert resp.status_code == 200
        minted = resp.headers.get("x-trace-id")
        assert minted is not None and UUID(minted)
        assert resp.headers.get("x-request-id") == minted
        assert len(upstream_headers) == 2
        for hdrs in upstream_headers:
            assert hdrs["x-trace-id"] == minted
            assert hdrs["x-request-id"] == minted


def test_invocation_command_propagates_trace_id_through_outbound_worker_and_retry(
    tmp_path: Path,
    jsonl_log: Path,
) -> None:
    from stackos.db.model_runtime import LocalRuntimeConnection
    from stackos.host_mcp.service import ActiveInvocation, AgentExecutionScope
    from stackos.local_runtime.exchange import InvocationExchange, NativeLaunch

    repo_root = tmp_path / "worker-repo"
    repo_root.mkdir()
    resolved_root = repo_root.resolve()
    root_stat = resolved_root.stat()
    state_dir = tmp_path / "worker-state"
    state_dir.mkdir(mode=0o700)
    store = LocalConnectionStore(state_dir)
    binding = LocalBinding(
        server_url="http://127.0.0.1:19621",
        environment_id="env-prop",
        user_id="u-prop",
        project_id=5,
        connection_id="conn-prop-1",
        credential=SecretStr("stackos_runtime_prop_secret"),
        root=str(resolved_root),
        root_device=root_stat.st_dev,
        root_inode=root_stat.st_ino,
    )
    with store.mutation():
        store.replace([binding])

    exchange = InvocationExchange()
    conn_row = LocalRuntimeConnection(
        id="conn-prop-1",
        project_id=5,
        owner_user_id="u-prop",
        environment_id="env-prop",
        server_origin="http://127.0.0.1:19621",
        token_digest="digest",
        expires_at=datetime.now(UTC).timestamp() + 3600,
    )
    exchange.poll(conn_row, None)
    call = ActiveInvocation(
        invocation_id="inv-trace-1",
        host_key="codex",
        model="gpt-5",
        started_at=datetime.now(UTC).isoformat(),
        scope=AgentExecutionScope(
            project_id=5,
            agent="delivery_agent",
            task_key="task-1",
            ticket_key="T-1",
            attempt=1,
        ),
    )
    origin_trace = "server-delivery-trace-777"
    with bind_execution_context(
        ExecutionContext.for_verified_user(
            user_id="u-prop",
            environment_id="env-prop",
            trace_id=origin_trace,
            project_id=5,
        )
    ):
        exchange.offer(
            conn_row,
            call,
            NativeLaunch(
                instructions="Do work",
                prompt="Run",
                output_schema={"type": "object"},
            ),
        )

    report_attempts = 0
    seen_report_traces: list[str] = []
    runner_trace: list[str | None] = []

    def server_transport(request: httpx.Request) -> httpx.Response:
        nonlocal report_attempts
        path = request.url.path
        body = json.loads(request.content)["arguments"]
        if path.endswith("localRuntime.status/call"):
            return httpx.Response(
                200,
                json={
                    "connection_id": "conn-prop-1",
                    "project_id": 5,
                    "user_id": "u-prop",
                    "environment_id": "env-prop",
                    "server_url": "http://127.0.0.1:19621",
                    "expires_at": conn_row.expires_at,
                    "status": "authorized",
                },
            )
        if path.endswith("localRuntime.poll/call"):
            return httpx.Response(200, json=exchange.poll(conn_row, body.get("invocation_id")))
        if path.endswith("localRuntime.report/call"):
            report_attempts += 1
            seen_report_traces.append(request.headers.get("x-trace-id", ""))
            if report_attempts == 1:
                return httpx.Response(503, json={"detail": "transient"})
            from stackos.local_runtime.exchange import InvocationReport

            return httpx.Response(
                200,
                json=exchange.report(conn_row, InvocationReport.model_validate(body["report"])),
            )
        return httpx.Response(404)

    def _runner(_cmd: Any, _root: Path, _binding: LocalBinding) -> AgentRunResult:
        runner_trace.append(request_id_var.get())
        return AgentRunResult(0, result={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(server_transport)) as client:
        worker = OutboundWorker(client, store, runner=_runner, binding=binding)
        # First exchange launches, runs under origin_trace, and fails transiently on report.
        from stackos.local_runtime.connection import UpstreamUnavailable

        with pytest.raises(UpstreamUnavailable):
            worker.exchange_once()
        # Second exchange retries the pending report under the SAME origin_trace!
        reported = worker.exchange_once()
        assert reported["state"] == "completed"

    assert runner_trace == [origin_trace]
    assert seen_report_traces == [origin_trace, origin_trace]
    records = _read_jsonl(jsonl_log)
    started_logs = [e for e in records if e.get("event") == "local_runtime.invocation.started"]
    completed_logs = [e for e in records if e.get("event") == "local_runtime.invocation.completed"]
    assert started_logs and started_logs[-1]["trace_id"] == origin_trace
    assert completed_logs and completed_logs[-1]["trace_id"] == origin_trace
    assert completed_logs[-1]["state"] == "completed"
    assert isinstance(completed_logs[-1]["duration_ms"], int)


def test_mcp_bridge_propagates_trace_id_to_mcp_files_and_diagnostics(
    tmp_path: Path,
) -> None:
    import hashlib

    from stackos.mcp.bridge.diagnostics import BridgeLifecycle, emit_bridge_diagnostic
    from stackos.mcp.bridge.proxy import AgentBridgeProxy

    seen_http: list[tuple[str, str, str | None, str | None]] = []
    file_bytes = b"hello-bridge-trace"
    file_sha = hashlib.sha256(file_bytes).hexdigest()

    def _bridge_transport(request: httpx.Request) -> httpx.Response:
        seen_http.append(
            (
                request.method,
                request.url.path,
                request.headers.get("x-trace-id"),
                request.headers.get("x-request-id"),
            )
        )
        if request.url.path == "/mcp":
            body = json.loads(request.content)
            method = body.get("method")
            req_id = body.get("id")
            if method == "tools/call" and body["params"]["name"] == "artifact.download":
                return httpx.Response(
                    200,
                    json={
                        "jsonrpc": "2.0",
                        "id": req_id,
                        "result": {
                            "structuredContent": {
                                "download_uri": "/api/v1/projects/7/files/artifact/11",
                                "sha256": file_sha,
                                "bytes": len(file_bytes),
                            },
                            "content": [{"type": "text", "text": "{}"}],
                            "isError": False,
                        },
                    },
                )
            return httpx.Response(
                200,
                json={"jsonrpc": "2.0", "id": req_id, "result": {"ok": True}},
            )
        if request.url.path == "/api/v1/projects/7/files/upload":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "artifact_id": 11,
                        "bytes": len(file_bytes),
                        "sha256": file_sha,
                        "artifact": {
                            "id": 11,
                            "project_id": 7,
                            "kind": "text",
                            "uri": "/api/v1/projects/7/files/artifact/11",
                            "status": "draft",
                        },
                    },
                    "project_id": 7,
                },
            )
        if request.url.path == "/api/v1/projects/7/files/artifact/11":
            return httpx.Response(200, content=file_bytes)
        return httpx.Response(404)

    proxy = AgentBridgeProxy(
        url="http://127.0.0.1:5180/mcp",
        headers={"Authorization": "Bearer bridge-secret"},
        connected_project_id=7,
    )
    src_file = tmp_path / "src.txt"
    src_file.write_bytes(file_bytes)
    dst_file = tmp_path / "dst.txt"

    with httpx.Client(transport=httpx.MockTransport(_bridge_transport)) as client:
        # 1. Plain MCP call mints and propagates trace_id.
        ping_payload = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
        proxy.handle(client, payload=ping_payload, line=json.dumps(ping_payload), request_id=1)

        # 2. Upload call propagates trace_id to /files/upload.
        upload_payload = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "name": "artifact.upload",
                "arguments": {
                    "project_id": 7,
                    "kind": "text",
                    "source_path": str(src_file),
                },
            },
        }
        proxy.request_daemon(client, json.dumps(upload_payload))

        # 3. Download call shares ONE trace_id across /mcp descriptor AND /files/artifact/11 GET!
        download_payload = {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {
                "name": "artifact.download",
                "arguments": {
                    "project_id": 7,
                    "artifact_id": 11,
                    "destination_path": str(dst_file),
                },
            },
        }
        proxy.request_daemon(client, json.dumps(download_payload))

    assert dst_file.read_bytes() == file_bytes
    assert len(seen_http) == 4
    for _method, _path, trace_hdr, req_hdr in seen_http:
        assert trace_hdr is not None and UUID(trace_hdr)
        assert req_hdr == trace_hdr
    # Download descriptor (/mcp) and file fetch (/files/artifact/11) share the exact same trace_id!
    assert seen_http[2][1] == "/mcp"
    assert seen_http[3][1] == "/api/v1/projects/7/files/artifact/11"
    assert seen_http[2][2] == seen_http[3][2]

    # 4. Bridge diagnostics JSONL records persist safe trace_id.
    diag_log = tmp_path / "mcp-bridge.log"
    attempt_id = uuid4().hex
    tok = request_id_var.set("bridge-diag-trace-42")
    try:
        lc = BridgeLifecycle(attempt_id, 0.0)
        lc.log_path = diag_log
        lc.stage("request")
        emit_bridge_diagnostic(
            phase="request",
            started_at=0.0,
            original=httpx.ReadTimeout("secret-must-not-leak"),
            log_path=diag_log,
            attempt_id=attempt_id,
        )
    finally:
        request_id_var.reset(tok)

    diag_entries = [json.loads(line) for line in diag_log.read_text().splitlines() if line.strip()]
    assert len(diag_entries) == 2
    assert all(entry.get("trace_id") == "bridge-diag-trace-42" for entry in diag_entries)
    assert "secret-must-not-leak" not in diag_log.read_text()


# ---------------------------------------------------------------------------
# Phase F1 audit remediation regression tests
# ---------------------------------------------------------------------------


def test_mcp_bridge_scrubs_cookie_auth_csrf_secrets_across_proxy_uploads_downloads_diagnostics(
    tmp_path: Path,
) -> None:
    import hashlib

    from stackos.mcp.bridge.diagnostics import (
        BridgeLifecycle,
        emit_bridge_diagnostic,
        scrub_bridge_trace_id,
    )
    from stackos.mcp.bridge.downloads import materialize_download
    from stackos.mcp.bridge.proxy import AgentBridgeProxy
    from stackos.mcp.bridge.uploads import _prepare_upload_headers

    cookie_secret = "opaque_cookie_val_987654321"
    bearer_secret = "bearer_tok_secret_112233"
    csrf_secret = "csrf_secret_445566"
    active_headers = {
        "Cookie": f"theme=dark; stackos_session={cookie_secret}; other=v",
        "Authorization": f"Bearer {bearer_secret}",
        "X-CSRF-Token": csrf_secret,
    }

    # 1. Shared helper scrubs Cookie `name=secret` values, Bearer tokens, and CSRF tokens.
    for tainted in (
        f"trace-{cookie_secret}",
        f"stackos_session={cookie_secret}",
        f"prefix-{bearer_secret}",
        f"x-{csrf_secret}",
    ):
        scrubbed = scrub_bridge_trace_id(tainted, active_headers)
        assert UUID(scrubbed)
        assert cookie_secret not in scrubbed
        assert bearer_secret not in scrubbed
        assert csrf_secret not in scrubbed
    assert scrub_bridge_trace_id("clean-trace-id-7", active_headers) == "clean-trace-id-7"

    # 2. proxy.py scrubs BEFORE request_id_var.set and strips stale X-Request-Id/X-Trace-Id.
    seen_proxy_headers: list[dict[str, str]] = []
    seen_var_inside_call: list[str | None] = []
    provider_calls = 0

    def _headers_provider() -> dict[str, str]:
        nonlocal provider_calls
        provider_calls += 1
        return {
            **active_headers,
            "X-Request-Id": f"stale-req-{provider_calls}",
            "x-trace-id": f"stale-trace-{provider_calls}",
        }

    def _proxy_transport(request: httpx.Request) -> httpx.Response:
        seen_proxy_headers.append(dict(request.headers))
        seen_var_inside_call.append(request_id_var.get())
        body = json.loads(request.content)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body.get("id"), "result": {}})

    proxy = AgentBridgeProxy(
        url="http://127.0.0.1:5180/mcp",
        headers={**active_headers, "X-Trace-Id": "old-init-trace"},
        headers_provider=_headers_provider,
    )
    with httpx.Client(transport=httpx.MockTransport(_proxy_transport)) as client:
        tok = request_id_var.set(f"leaked-{cookie_secret}")
        try:
            ping = {"jsonrpc": "2.0", "id": 1, "method": "ping"}
            proxy.handle(client, payload=ping, line=json.dumps(ping), request_id=1)
        finally:
            request_id_var.reset(tok)
        # Second call with clean context must NOT inherit stale headers from headers_provider.
        ping2 = {"jsonrpc": "2.0", "id": 2, "method": "ping"}
        proxy.request_daemon(client, json.dumps(ping2))

    assert len(seen_proxy_headers) == 2
    for hdrs, var_val in zip(seen_proxy_headers, seen_var_inside_call, strict=True):
        assert cookie_secret not in (hdrs.get("x-trace-id") or "")
        assert cookie_secret not in (hdrs.get("x-request-id") or "")
        assert cookie_secret not in (var_val or "")
        assert "stale-" not in (hdrs.get("x-trace-id") or "")
        assert "stale-" not in (hdrs.get("x-request-id") or "")
        assert UUID(hdrs["x-trace-id"])
    assert "x-trace-id" not in {k.lower() for k in proxy.headers}
    assert "x-request-id" not in {k.lower() for k in proxy.headers}

    # 3. uploads.py scrubs tainted request_id_var AND tainted caller X-Trace-Id headers.
    tok = request_id_var.set(f"upload-{cookie_secret}")
    try:
        prepared = _prepare_upload_headers({**active_headers, "X-Trace-Id": f"hdr-{cookie_secret}"})
    finally:
        request_id_var.reset(tok)
    assert cookie_secret not in prepared["X-Trace-Id"]
    assert cookie_secret not in prepared["X-Request-Id"]
    assert UUID(prepared["X-Trace-Id"])
    assert UUID(prepared["X-Request-Id"])

    # 4. downloads.py scrubs tainted request_id_var AND tainted caller headers.
    payload_bytes = b"download-scrub-proof"
    sha = hashlib.sha256(payload_bytes).hexdigest()
    seen_dl_headers: list[dict[str, str]] = []

    def _dl_transport(request: httpx.Request) -> httpx.Response:
        seen_dl_headers.append(dict(request.headers))
        return httpx.Response(200, content=payload_bytes)

    dst = tmp_path / "dl.bin"
    with httpx.Client(transport=httpx.MockTransport(_dl_transport)) as client:
        tok = request_id_var.set(f"dl-{cookie_secret}")
        try:
            materialize_download(
                client,
                server_url="http://127.0.0.1:5180/mcp",
                headers={**active_headers, "X-Request-Id": f"req-{cookie_secret}"},
                tool_name="artifact.download",
                arguments={"project_id": 5, "artifact_id": 9},
                descriptor={
                    "download_uri": "/api/v1/projects/5/files/artifact/9",
                    "sha256": sha,
                    "bytes": len(payload_bytes),
                },
                destination_path=str(dst),
            )
        finally:
            request_id_var.reset(tok)
    assert dst.read_bytes() == payload_bytes
    assert cookie_secret not in seen_dl_headers[0]["x-trace-id"]
    assert cookie_secret not in seen_dl_headers[0]["x-request-id"]
    assert UUID(seen_dl_headers[0]["x-trace-id"])
    assert UUID(seen_dl_headers[0]["x-request-id"])

    # 5. diagnostics.py never writes secret-tainted trace_id to mcp-bridge.log or stderr.
    diag_log = tmp_path / "scrub-bridge.log"
    attempt_id = uuid4().hex
    tok = request_id_var.set(f"diag-{cookie_secret}")
    try:
        lc = BridgeLifecycle(attempt_id, 0.0, headers=active_headers)
        lc.log_path = diag_log
        lc.stage("request")
        event = emit_bridge_diagnostic(
            phase="request",
            started_at=0.0,
            original=httpx.ReadTimeout("timeout"),
            log_path=diag_log,
            attempt_id=attempt_id,
            headers=active_headers,
        )
    finally:
        request_id_var.reset(tok)
    assert "trace_id" not in event
    raw_diag = diag_log.read_text(encoding="utf-8")
    assert cookie_secret not in raw_diag
    assert bearer_secret not in raw_diag
    assert csrf_secret not in raw_diag


def test_local_runtime_health_and_availability_scrub_app_token_auth_and_cookie_from_trace_id(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import stackos.local_runtime.service as runtime_service

    folder = tmp_path / "proj"
    folder.mkdir()
    folder_stat = folder.stat()
    state_dir = tmp_path / "rt-state"
    state_dir.mkdir(mode=0o700)
    data_dir = tmp_path / "rt-data"
    data_dir.mkdir(mode=0o700)

    settings = Settings(data_dir=data_dir, state_dir=state_dir).model_copy(
        update={
            "process_role": "runtime",
            "environment_id": "env-rt-scrub",
            "server_url": "http://127.0.0.1:19510",
        }
    )
    binding_cred = "stackos_runtime_binding_secret_777"
    binding = LocalBinding(
        server_url="http://127.0.0.1:19510",
        environment_id="env-rt-scrub",
        user_id="user-rt-1",
        project_id=3,
        connection_id=str(uuid4()),
        credential=SecretStr(binding_cred),
        root=str(folder.resolve()),
        root_device=folder_stat.st_dev,
        root_inode=folder_stat.st_ino,
    )
    store = LocalConnectionStore(state_dir)
    with store.mutation():
        store.replace([binding])

    # Avoid background polling/upstream calls during lifespan startup.
    monkeypatch.setattr(runtime_service, "connection_state", lambda *_a, **_kw: "authorized")
    monkeypatch.setattr(runtime_service, "consume_invocations", lambda *_a, **_kw: None)

    seen_health_traces: list[str | None] = []

    def _fake_connection_health(
        _settings: Settings, *, local: bool = False, connection_id: str | None = None
    ) -> tuple[int, dict[str, Any]]:
        seen_health_traces.append(request_id_var.get())
        return 200, {"status": "ok", "process_role": "runtime"}

    monkeypatch.setattr(runtime_service, "connection_health", _fake_connection_health)

    upstream_stream_headers: list[dict[str, str]] = []

    class _FakeUpstreamResponse:
        status_code = 200

        def raise_for_status(self) -> None:
            return None

        async def aiter_bytes(self) -> AsyncIterator[bytes]:
            if False:
                yield b""

        async def aclose(self) -> None:
            return None

    class _FakeAsyncClient:
        def __init__(self, **_kwargs: Any) -> None:
            pass

        def build_request(
            self, method: str, url: str, *, headers: dict[str, str]
        ) -> dict[str, Any]:
            return {"method": method, "url": url, "headers": headers}

        async def send(
            self, request: dict[str, Any], *, stream: bool = False
        ) -> _FakeUpstreamResponse:
            if upstream_stream_headers:
                raise ValueError("test stream retired")
            upstream_stream_headers.append(dict(request["headers"]))
            return _FakeUpstreamResponse()

        async def aclose(self) -> None:
            return None

    monkeypatch.setattr(runtime_service.httpx, "AsyncClient", _FakeAsyncClient)

    app = runtime_service.create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:5180") as client:
        desktop_token = app.state.token
        assert isinstance(desktop_token, str) and desktop_token

        # 1. /api/v1/health scrubs app.state.token, Authorization, Cookie `name=secret`,
        # and saved binding credential from inbound X-Trace-Id.
        cookie_secret = "health_cookie_secret_999"
        auth_secret = "health_bearer_secret_888"
        for hdrs, forbidden in (
            ({"X-Trace-Id": f"leak-{desktop_token}"}, desktop_token),
            (
                {
                    "Authorization": f"Bearer {auth_secret}",
                    "X-Trace-Id": f"leak-{auth_secret}",
                },
                auth_secret,
            ),
            (
                {
                    "Cookie": f"a=1; stackos_session={cookie_secret}",
                    "X-Trace-Id": f"leak-{cookie_secret}",
                },
                cookie_secret,
            ),
            ({"X-Trace-Id": f"leak-{binding_cred}"}, binding_cred),
        ):
            resp = client.get("/api/v1/health", headers=hdrs)
            assert resp.status_code == 200
            assert forbidden not in resp.headers["x-trace-id"]
            assert forbidden not in resp.headers["x-request-id"]
            assert UUID(resp.headers["x-trace-id"])
            assert seen_health_traces[-1] == resp.headers["x-trace-id"]

        # 2. /api/v1/desktop/availability scrubs app.state.token and binding credential
        # before calling upstream open_stream.
        with client.stream(
            "POST",
            "/api/v1/desktop/availability",
            headers={
                "Authorization": f"Bearer {desktop_token}",
                "X-Trace-Id": f"leak-{desktop_token}",
            },
        ) as stream_resp:
            assert stream_resp.status_code == 200
            first_chunk = next(stream_resp.iter_bytes())
            assert first_chunk == b": presence\n\n"
            assert desktop_token not in stream_resp.headers["x-trace-id"]
            assert UUID(stream_resp.headers["x-trace-id"])

    assert len(upstream_stream_headers) >= 1
    assert desktop_token not in upstream_stream_headers[0]["X-Trace-Id"]
    assert desktop_token not in upstream_stream_headers[0]["X-Request-Id"]
    assert UUID(upstream_stream_headers[0]["X-Trace-Id"])


def test_spawn_context_thread_and_context_pool_detach_session_and_clear_mcp_context() -> None:
    from stackos.execution_context import ContextThreadPoolExecutor, spawn_context_thread
    from stackos.mcp.context import current_context, mcp_context_var

    engine = _make_server_engine("env-detach")
    with Session(engine) as session:
        bound_ctx = ExecutionContext.for_verified_user(
            user_id="user-detach",
            environment_id="env-detach",
            trace_id="trace-detach-1",
            project_id=14,
            run_id=28,
            session=session,
        )
        mcp_ctx = build_context({"project_id": 14}, bound_ctx)

        thread_obs: dict[str, Any] = {}
        pool_obs: dict[str, Any] = {}

        def _thread_fn() -> None:
            ec = current_execution_context()
            thread_obs["ctx"] = ec
            thread_obs["session"] = ec.session if ec is not None else "missing"
            thread_obs["mcp"] = current_context()
            thread_obs["trace_id"] = request_id_var.get()

        def _pool_fn() -> None:
            ec = current_execution_context()
            pool_obs["ctx"] = ec
            pool_obs["session"] = ec.session if ec is not None else "missing"
            pool_obs["mcp"] = current_context()
            pool_obs["trace_id"] = request_id_var.get()

        with bind_context(mcp_ctx):
            assert current_execution_context() is bound_ctx or (
                current_execution_context() is not None
                and current_execution_context().session is session
            )
            assert current_context() is mcp_ctx

            worker = spawn_context_thread(target=_thread_fn)
            worker.start()
            worker.join(timeout=5)
            assert not worker.is_alive()

            with ContextThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(_pool_fn).result(timeout=5)

            # Parent thread retains its own live session and mcp_context_var.
            parent_ec = current_execution_context()
            assert parent_ec is not None and parent_ec.session is session
            assert mcp_context_var.get() is mcp_ctx

    assert thread_obs["ctx"] is not None
    assert thread_obs["session"] is None
    assert thread_obs["mcp"] is None
    assert thread_obs["trace_id"] == "trace-detach-1"

    assert pool_obs["ctx"] is not None
    assert pool_obs["session"] is None
    assert pool_obs["mcp"] is None
    assert pool_obs["trace_id"] == "trace-detach-1"


@pytest.mark.asyncio
async def test_drain_delivery_and_task_delivery_drain_prevent_cross_tenant_and_session_mutation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from stackos.delivery import capacity as capacity_mod

    # 1. drain_delivery with owner_principal=User B under active User A context NEVER inherits
    # User A's context or mutates User A's session.info["execution_context"].
    engine = _make_server_engine("env-drain-iso")
    captured_job_ctx: list[ExecutionContext | None] = []
    captured_factory_ctx: list[ExecutionContext | None] = []

    class _FakeScheduler:
        state = 1
        local_invocations = object()

        def add_job(self, _fn: Any, **_kwargs: Any) -> None:
            captured_job_ctx.append(current_execution_context())
            factory = _kwargs["kwargs"]["session_factory"]
            with factory() as s:
                captured_factory_ctx.append(s.info.get("execution_context"))

        def remove_job(self, *_args: Any, **_kwargs: Any) -> None:
            return None

    reserve_calls = 0

    def _fake_reserve(_sf: Any, _sched: Any) -> tuple[int, str, dict[str, Any], Any] | None:
        nonlocal reserve_calls
        reserve_calls += 1
        if reserve_calls == 1:
            return (
                202,
                "task-b",
                {"job_ref": "task-delivery:b", "handoff_id": "h-b", "connection_id": "conn-b"},
                UserPrincipal("user-b", "env-drain-iso"),
            )
        return None

    monkeypatch.setattr(capacity_mod, "reserve_delivery", _fake_reserve)
    monkeypatch.setattr("stackos.task_delivery._reserve_delivery", _fake_reserve, raising=False)
    monkeypatch.setattr("stackos.task_delivery._task", lambda *_a, **_kw: None)
    monkeypatch.setattr("stackos.task_delivery._delivery_active", lambda *_a, **_kw: True)
    monkeypatch.setattr(
        "stackos.jobs.scheduler.task_executor", lambda _sched, pid: f"task-delivery:{pid}"
    )

    def _server_sys_session() -> Session:
        s = Session(engine)
        ExecutionContext.for_system(
            purpose="task_delivery_scheduler",
            process_role="server",
            environment_id="env-drain-iso",
            surface="scheduler",
        ).with_session(s)
        return s

    with Session(engine) as caller_session:
        user_a_ctx = ExecutionContext.for_verified_user(
            user_id="user-a",
            environment_id="env-drain-iso",
            trace_id="trace-user-a-999",
            project_id=101,
            run_id=55,
            session=caller_session,
        )
        with bind_execution_context(user_a_ctx):
            capacity_mod.drain_delivery(
                session_factory=_server_sys_session,
                scheduler=_FakeScheduler(),  # type: ignore[arg-type]
            )
        # Caller's live session.info["execution_context"] MUST remain untouched!
        assert caller_session.info["execution_context"] is user_a_ctx

    assert len(captured_job_ctx) == 1
    job_ctx = captured_job_ctx[0]
    assert job_ctx is not None
    assert job_ctx.actor.kind == "verified_user"
    assert job_ctx.actor.user_id == "user-b"
    assert job_ctx.actor.environment_id == "env-drain-iso"
    assert job_ctx.project_id == 202
    assert job_ctx.trace_id != "trace-user-a-999"
    assert job_ctx.session is None

    assert len(captured_factory_ctx) == 1
    assert captured_factory_ctx[0] is not None
    assert captured_factory_ctx[0].actor.user_id == "user-b"
    assert captured_factory_ctx[0].trace_id == job_ctx.trace_id

    # 2. Standalone drain_delivery detaches caller's session BEFORE scoping and clears run_id.
    standalone_engine = make_memory_engine()
    SQLModel.metadata.create_all(standalone_engine)
    standalone_job_ctx: list[ExecutionContext | None] = []
    reserve_calls = 0

    def _fake_standalone_reserve(
        _sf: Any, _sched: Any
    ) -> tuple[int, str, dict[str, Any], Any] | None:
        nonlocal reserve_calls
        reserve_calls += 1
        if reserve_calls == 1:
            return (
                101,
                "task-s",
                {"job_ref": "task-delivery:s", "handoff_id": "h-s"},
                None,
            )
        return None

    class _StandaloneScheduler:
        state = 1

        def add_job(self, _fn: Any, **_kwargs: Any) -> None:
            standalone_job_ctx.append(current_execution_context())

        def remove_job(self, *_args: Any, **_kwargs: Any) -> None:
            return None

    monkeypatch.setattr(capacity_mod, "reserve_delivery", _fake_standalone_reserve)
    monkeypatch.setattr(
        "stackos.task_delivery._reserve_delivery", _fake_standalone_reserve, raising=False
    )

    with Session(standalone_engine) as standalone_session:
        caller_sa_ctx = ExecutionContext.for_standalone(
            trace_id="trace-sa-101",
            project_id=101,
            run_id=77,
            session=standalone_session,
        )
        with bind_execution_context(caller_sa_ctx):
            capacity_mod.drain_delivery(
                session_factory=lambda: Session(standalone_engine),
                scheduler=_StandaloneScheduler(),  # type: ignore[arg-type]
            )
        assert standalone_session.info["execution_context"] is caller_sa_ctx

    assert len(standalone_job_ctx) == 1
    sa_ctx = standalone_job_ctx[0]
    assert sa_ctx is not None
    assert sa_ctx.session is None
    assert sa_ctx.project_id == 101
    assert sa_ctx.run_id is None
    assert sa_ctx.trace_id == "trace-sa-101"

    # 3. build_scheduler().task_delivery_drain runs in an isolated empty contextvars.Context().
    drain_observed_ctx: list[ExecutionContext | None] = []
    drain_done = asyncio.Event()

    def _spy_drain(**_kwargs: Any) -> None:
        drain_observed_ctx.append(current_execution_context())
        drain_done.set()

    monkeypatch.setattr("stackos.task_delivery.drain_delivery", _spy_drain)
    sched_settings = Settings(
        data_dir=tmp_path / "sched-data",
        state_dir=tmp_path / "sched-state",
        process_role="standalone",
    )
    sched_settings.ensure_dirs()
    scheduler = build_scheduler(sched_settings, standalone_engine)
    leaked_caller_ctx = ExecutionContext.for_verified_user(
        user_id="user-a",
        environment_id="env-drain-iso",
        trace_id="must-not-leak-into-loop-drain",
        project_id=999,
    )
    with bind_execution_context(leaked_caller_ctx):
        scheduler.task_delivery_drain()
    await asyncio.wait_for(drain_done.wait(), timeout=5)
    assert drain_observed_ctx == [None]


@pytest.mark.asyncio
async def test_host_header_middleware_rejects_forged_host_even_with_ingress_root_path() -> None:
    from stackos.server import HostHeaderMiddleware, RequestTimingMiddleware

    inner_called = False

    async def _inner(scope: Any, _receive: Any, send: Any) -> None:
        nonlocal inner_called
        inner_called = True
        assert isinstance(scope.get("state"), dict)
        await send({"type": "http.response.start", "status": 200, "headers": []})
        await send({"type": "http.response.body", "body": b"ok"})

    mw = RequestTimingMiddleware(HostHeaderMiddleware(_inner, oauth_callback_host="127.0.0.1"))
    messages: list[dict[str, Any]] = []

    async def _receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def _send(msg: dict[str, Any]) -> None:
        messages.append(msg)

    forged_scope = {
        "type": "http",
        "method": "GET",
        "root_path": "/api/v1/ingress/slack",
        "path": "/api/v1/projects",
        "headers": [(b"host", b"evil.attacker.test")],
    }
    await mw(forged_scope, _receive, _send)
    assert not inner_called
    assert isinstance(forged_scope.get("state"), dict)
    start = next(m for m in messages if m["type"] == "http.response.start")
    assert start["status"] == 421


def test_hermetic_bind_execution_context_and_post_init_session_guard() -> None:
    from dataclasses import replace

    # 1. Hermetic nesting: unscoped inner ExecutionContext clears outer project_id_var/run_id_var.
    outer = ExecutionContext.for_standalone(trace_id="outer-trace", project_id=42, run_id=108)
    inner = ExecutionContext.for_system(
        purpose="background_sweep", process_role="standalone", trace_id="inner-trace"
    )
    with bind_execution_context(outer):
        assert project_id_var.get() == 42
        assert run_id_var.get() == "108"
        with bind_execution_context(inner):
            assert project_id_var.get() is None
            assert run_id_var.get() is None
            assert request_id_var.get() == "inner-trace"
        assert project_id_var.get() == 42
        assert run_id_var.get() == "108"
        assert request_id_var.get() == "outer-trace"
    assert project_id_var.get() is None
    assert run_id_var.get() is None

    # 2. Hermetic MCP bind_context also resets outer project_id_var/run_id_var when unscoped.
    sa_engine = make_memory_engine()
    SQLModel.metadata.create_all(sa_engine)
    with Session(sa_engine) as sa_session:
        unscoped_mcp = build_context({}, sa_session)
        with bind_execution_context(outer):
            with bind_context(unscoped_mcp):
                assert project_id_var.get() is None
                assert run_id_var.get() is None
            assert project_id_var.get() == 42
            assert run_id_var.get() == "108"

    # 3. Direct ExecutionContext(..., session=server_session) and replace(..., session=...)
    # enforce server role/env invariants and stamp session.info in __post_init__.
    server_engine = _make_server_engine("env-post-init")
    with Session(server_engine) as srv_session:
        with pytest.raises(ValueError, match="mismatched role or environment"):
            ExecutionContext(
                trace_id="direct-bad-1",
                actor=ExecutionActor(kind="standalone_admin", process_role="standalone"),
                surface="rest",
                session=srv_session,
            )
        wrong_env_unbound = ExecutionContext.for_verified_user(
            user_id="u1", environment_id="env-wrong", trace_id="replace-bad-1"
        )
        with pytest.raises(ValueError, match="mismatched role or environment"):
            replace(wrong_env_unbound, session=srv_session)

        valid_direct = ExecutionContext(
            trace_id="direct-ok-1",
            actor=ExecutionActor(
                kind="verified_user",
                process_role="server",
                environment_id="env-post-init",
                user_id="u-ok",
            ),
            surface="rest",
            session=srv_session,
        )
        assert srv_session.info["execution_context"] is valid_direct
        assert srv_session.info["user_principal"] == UserPrincipal("u-ok", "env-post-init")
        assert srv_session.info["server_environment_id"] == "env-post-init"


@pytest.mark.asyncio
async def test_auth_dispatch_error_headers_streaming_exception_and_client_disconnect(
    tmp_path: Path,
) -> None:
    from fastapi import HTTPException
    from starlette.requests import ClientDisconnect

    from stackos.api.deps import get_execution_context
    from stackos.auth import BearerTokenMiddleware, _server_dispatch, derive_ui_token

    # 1. _server_dispatch sends middleware HTTPException through api_send
    # (preserving Referrer-Policy and exc.headers) and does NOT catch downstream
    # HTTPException after response start.
    srv_settings = Settings(
        data_dir=tmp_path / "ad-data",
        state_dir=tmp_path / "ad-state",
    ).model_copy(
        update={
            "process_role": "server",
            "environment_id": "env-ad",
            "server_url": "http://127.0.0.1:18510",
            "supabase_url": "https://auth.example.test",
            "supabase_anon_key": SecretStr("anon"),
        }
    )
    app = FastAPI()
    app.state.settings = srv_settings
    app.state.engine = _make_server_engine("env-ad")

    err_messages: list[dict[str, Any]] = []

    async def _send_err(msg: dict[str, Any]) -> None:
        err_messages.append(msg)

    async def _empty_receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    from starlette.requests import Request as StarletteRequest

    ui_token_scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/auth/ui-token",
        "headers": [(b"host", b"127.0.0.1:18510")],
        "app": app,
    }
    await _server_dispatch(
        app,
        ui_token_scope,
        _empty_receive,
        _send_err,
        StarletteRequest(ui_token_scope, _empty_receive),
        srv_settings,
    )
    start_msg = next(m for m in err_messages if m["type"] == "http.response.start")
    assert start_msg["status"] == 401
    hdr_map = {k.lower(): v for k, v in start_msg["headers"]}
    assert hdr_map[b"cache-control"] == b"no-store"
    assert hdr_map[b"referrer-policy"] == b"no-referrer"

    # Downstream streaming HTTPException after response.start must propagate (not double-respond).
    started_count = 0

    async def _streaming_failing_app(_scope: Any, _receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise HTTPException(500, "late streaming error")

    async def _count_send(msg: dict[str, Any]) -> None:
        nonlocal started_count
        if msg["type"] == "http.response.start":
            started_count += 1

    health_scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/v1/health",
        "headers": [(b"host", b"127.0.0.1:18510")],
        "app": app,
    }
    with pytest.raises(HTTPException, match="late streaming error"):
        await _server_dispatch(
            _streaming_failing_app,
            health_scope,
            _empty_receive,
            _count_send,
            StarletteRequest(health_scope, _empty_receive),
            srv_settings,
        )
    assert started_count == 1

    # 2. BearerTokenMiddleware catches ClientDisconnect on ui-plugin-enable body read cleanly.
    token = "standalone-admin-tok"
    ui_tok = derive_ui_token(token)
    mw = BearerTokenMiddleware(app, token=token, ui_token=ui_tok)

    async def _disconnect_receive() -> dict[str, Any]:
        raise ClientDisconnect()

    sent_on_disconnect: list[dict[str, Any]] = []

    async def _collect_send(msg: dict[str, Any]) -> None:
        sent_on_disconnect.append(msg)

    plugin_enable_scope = {
        "type": "http",
        "method": "POST",
        "path": "/api/v1/projects/1/plugins/utils/enable",
        "headers": [(b"authorization", f"Bearer {ui_tok}".encode())],
        "app": app,
    }
    app.state.settings = Settings(
        data_dir=tmp_path / "sa-data",
        state_dir=tmp_path / "sa-state",
        process_role="standalone",
    )
    await mw(plugin_enable_scope, _disconnect_receive, _collect_send)
    assert sent_on_disconnect == []

    # 3. Synthetic bare Request without `headers` works in get_execution_context and preserves
    # app.state.operation_services via setdefault.
    sa_engine = make_memory_engine()
    SQLModel.metadata.create_all(sa_engine)
    bare_app = FastAPI()
    bare_app.state.settings = app.state.settings
    bare_app.state.operation_services = {"sentinel": True}
    bare_req = StarletteRequest({"type": "http", "path": "/api/v1/projects", "app": bare_app})
    with Session(sa_engine) as bare_session:
        ctx = get_execution_context(bare_req, session=bare_session)
        assert ctx.actor.kind == "standalone_admin"
        assert bare_session.info["operation_services"] == {"sentinel": True}


def test_outbound_worker_refuses_command_trace_id_containing_binding_credential(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "repo-w"
    folder.mkdir()
    folder_stat = folder.stat()
    state_dir = tmp_path / "state-w"
    state_dir.mkdir(mode=0o700)
    store = LocalConnectionStore(state_dir)
    cred_secret = "stackos_runtime_NEVER_ECHO_IN_TRACE_555"
    binding = LocalBinding(
        server_url="http://127.0.0.1:19510",
        environment_id="env-w",
        user_id="user-w",
        project_id=9,
        connection_id=str(uuid4()),
        credential=SecretStr(cred_secret),
        root=str(folder.resolve()),
        root_device=folder_stat.st_dev,
        root_inode=folder_stat.st_ino,
    )
    with store.mutation():
        store.replace([binding])

    runner_trace: list[str | None] = []
    report_headers: list[dict[str, str]] = []
    inv_id = uuid4().hex

    def _handler(request: httpx.Request) -> httpx.Response:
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
            return httpx.Response(
                200,
                json={
                    "invocation_id": inv_id,
                    "scope": {
                        "project_id": binding.project_id,
                        "task_key": "t1",
                        "ticket_key": "tk1",
                        "agent": "delivery",
                        "attempt": 1,
                        "phase": "delivery",
                    },
                    "state": "launch",
                    "needs_attention": False,
                    "host_key": "codex",
                    "model": None,
                    "launch": {
                        "instructions": "run",
                        "prompt": "do",
                        "output_schema": {},
                    },
                    "trace_id": f"bad-{cred_secret}",
                },
            )
        if request.url.path.endswith("localRuntime.report/call"):
            report_headers.append(dict(request.headers))
            return httpx.Response(200, json={"invocation_id": inv_id, "state": "completed"})
        raise AssertionError(request.url.path)

    def _runner(_cmd: Any, _root: Path, _binding: LocalBinding) -> AgentRunResult:
        runner_trace.append(request_id_var.get())
        return AgentRunResult(exit_code=0, result={"ok": True})

    with httpx.Client(transport=httpx.MockTransport(_handler)) as client:
        worker = OutboundWorker(client, store, runner=_runner, binding=binding)
        res = worker.exchange_once()
        assert res["state"] == "completed"

    assert len(runner_trace) == 1
    assert runner_trace[0] is not None
    assert cred_secret not in runner_trace[0]
    assert UUID(runner_trace[0])
    assert len(report_headers) == 1
    assert cred_secret not in report_headers[0]["x-trace-id"]
    assert report_headers[0]["x-trace-id"] == runner_trace[0]


# ---------------------------------------------------------------------------
# Phase F2: Pure JSONL Sink, Zero Exception/Traceback Leaks & Lifecycle Logs
# ---------------------------------------------------------------------------


def test_pure_jsonl_sink_formats_stdlib_and_structlog_exceptions_without_leaks(
    jsonl_log: Path,
) -> None:
    """Every line written by stdlib logging or structlog is single-line JSON with zero leaks."""
    ctx = ExecutionContext.for_verified_user(
        user_id="user-f2",
        environment_id="env-f2",
        trace_id="stdlib-trace-f2-99",
        surface="rest",
        project_id=17,
    )
    with bind_execution_context(ctx):
        logging.getLogger("uvicorn.error").error(
            "boom", exc_info=RuntimeError("SECRET_DB_PASSWORD")
        )
        try:
            raise ValueError("SECRET_AUTH_HEADER_LEAK")
        except ValueError:
            logging.getLogger("apscheduler.executors").exception("job crashed")
        logging.getLogger("sqlalchemy.engine").warning("line-one\nline-two", stack_info=True)
        get_logger("test.f2.structlog").error(
            "structlog.boom", exc_info=KeyError("SECRET_STRUCTLOG_EXC")
        )

    raw_text = jsonl_log.read_text(encoding="utf-8")
    for secret in (
        "SECRET_DB_PASSWORD",
        "SECRET_AUTH_HEADER_LEAK",
        "SECRET_STRUCTLOG_EXC",
        "Traceback (most recent call last)",
        "Stack (most recent call last)",
    ):
        assert secret not in raw_text

    records = _read_jsonl(jsonl_log)
    by_event = {rec["event"]: rec for rec in records}

    boom = by_event["boom"]
    assert boom["error_type"] == "RuntimeError"
    assert boom["trace_id"] == "stdlib-trace-f2-99"
    assert boom["actor_kind"] == "verified_user"
    assert boom["project_id"] == 17
    assert "exc_info" not in boom and "exception" not in boom and "stack_info" not in boom

    crashed = by_event["job crashed"]
    assert crashed["error_type"] == "ValueError"
    assert crashed["trace_id"] == "stdlib-trace-f2-99"
    assert "exc_info" not in crashed and "exception" not in crashed

    multiline = by_event["line-one\nline-two"]
    assert multiline["trace_id"] == "stdlib-trace-f2-99"
    assert "stack_info" not in multiline and "stack" not in multiline

    sl_boom = by_event["structlog.boom"]
    assert sl_boom["error_type"] == "KeyError"
    assert sl_boom["trace_id"] == "stdlib-trace-f2-99"
    assert "exc_info" not in sl_boom and "exception" not in sl_boom


@pytest.mark.asyncio
async def test_mcp_dispatcher_hides_unexpected_error_and_avoids_duplicate_op_logs(
    jsonl_log: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from stackos.mcp import dispatcher as mcp_dispatcher_mod
    from stackos.mcp.dispatcher import MCPDispatcher
    from stackos.mcp.errors import JSONRPC_INTERNAL
    from stackos.mcp.tool_registry import ToolRegistry, ToolSpec
    from stackos.operations import dispatcher as op_dispatcher_mod

    monkeypatch.setattr(mcp_dispatcher_mod, "check_call_grant", lambda *_a, **_k: None)
    monkeypatch.setattr(op_dispatcher_mod, "check_call_grant", lambda *_a, **_k: None)

    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)

    secret_msg = "RAW_DB_DSN_SECRET_999"

    async def boom_tool(_inp: _EchoIn, _ctx: Any, _emitter: Any) -> _EchoOut:
        raise RuntimeError(secret_msg)

    async def ok_op(inp: _EchoIn, _ctx: Any, _emitter: Any) -> _EchoOut:
        return _EchoOut(value=inp.value)

    op_registry = _make_test_registry(ok_op, name="test.echo")
    tool_registry = ToolRegistry()
    tool_registry.register(
        ToolSpec(
            name="direct.boom",
            description="Explodes directly",
            input_model=_EchoIn,
            output_model=_EchoOut,
            handler=boom_tool,
            read_only=True,
        )
    )
    tool_registry.register(
        ToolSpec(
            name="test.echo",
            description="Operation-backed echo",
            input_model=_EchoIn,
            output_model=_EchoOut,
            handler=ok_op,
            read_only=True,
            operation_name="test.echo",
        )
    )
    dispatcher = MCPDispatcher(
        tool_registry,
        engine_resolver=lambda: engine,
        operation_registry=op_registry,
    )

    with bind_execution_context(
        ExecutionContext.for_standalone(trace_id="mcp-f2-trace-1", surface="mcp")
    ):
        err_res = await dispatcher.dispatch("direct.boom", {"value": "x"})
        ok_res = await dispatcher.dispatch("test.echo", {"value": "hello"})

    assert err_res.is_error is True
    assert err_res.payload == {
        "error": {
            "code": JSONRPC_INTERNAL,
            "message": "RepositoryError",
            "data": {
                "detail": "internal tool error",
                "tool": "direct.boom",
                "error_type": "RuntimeError",
            },
        }
    }
    assert secret_msg not in json.dumps(err_res.payload)
    assert ok_res.is_error is False
    assert ok_res.payload == {"value": "hello"}

    raw_text = jsonl_log.read_text(encoding="utf-8")
    assert secret_msg not in raw_text
    assert "Traceback" not in raw_text

    records = _read_jsonl(jsonl_log)
    unexpected = [r for r in records if r.get("event") == "mcp.dispatch.unexpected_error"]
    assert len(unexpected) == 1
    assert unexpected[0]["tool"] == "direct.boom"
    assert unexpected[0]["error_type"] == "RuntimeError"
    assert unexpected[0]["trace_id"] == "mcp-f2-trace-1"

    op_dispatches = [
        r
        for r in records
        if r.get("event") == "operation.dispatch" and r.get("operation") == "test.echo"
    ]
    assert len(op_dispatches) == 1
    assert op_dispatches[0]["surface"] == "mcp"
    assert op_dispatches[0]["outcome"] == "ok"
    assert [r for r in records if r.get("event") == "mcp.dispatch.ok"] == []


def test_rest_errors_avoid_duplicate_operation_logs_and_data_dumps(
    jsonl_log: Path,
) -> None:
    from stackos.api.errors import register_error_handlers
    from stackos.repositories.base import BudgetExceededError, ValidationError

    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)

    async def failing_op(_inp: _EchoIn, _ctx: Any, _emitter: Any) -> _EchoOut:
        raise ValidationError("OP_SECRET_DETAIL_1", data={"leaked_field": "OP_SECRET_DATA_1"})

    op_registry = _make_test_registry(failing_op, name="test.fail")
    app = FastAPI()
    app.add_middleware(RequestIdMiddleware)
    register_error_handlers(app)

    @app.post("/api/v1/operations/test.fail/call")
    async def call_fail() -> dict[str, Any]:
        with Session(engine) as session:
            ctx = ExecutionContext.for_standalone(
                trace_id=request_id_var.get(), surface="rest"
            ).with_session(session)
            with bind_execution_context(ctx):
                res = await OperationDispatcher(op_registry).dispatch(
                    "test.fail", {}, session=ctx, surface="rest", trusted_local_admin=True
                )
                return res.payload

    @app.get("/api/v1/custom/budget")
    async def fail_budget() -> dict[str, Any]:
        raise BudgetExceededError(
            "BUDGET_SECRET_DETAIL_2",
            data={"secret_token": "BUDGET_SECRET_DATA_2"},
        )

    @app.get("/api/v1/custom/internal")
    async def fail_internal() -> dict[str, Any]:
        raise RepositoryError(
            "INTERNAL_SECRET_DETAIL_3",
            data={"secret_token": "INTERNAL_SECRET_DATA_3"},
        )

    with TestClient(app, base_url="http://127.0.0.1:18515") as client:
        r1 = client.post(
            "/api/v1/operations/test.fail/call", headers={"X-Trace-Id": "rest-op-trace-1"}
        )
        assert r1.status_code == 422
        r2 = client.get("/api/v1/custom/budget", headers={"X-Trace-Id": "rest-budget-trace-2"})
        assert r2.status_code == 402
        r3 = client.get("/api/v1/custom/internal", headers={"X-Trace-Id": "rest-internal-trace-3"})
        assert r3.status_code == 500

    raw_text = jsonl_log.read_text(encoding="utf-8")
    for forbidden in (
        "OP_SECRET_DETAIL_1",
        "OP_SECRET_DATA_1",
        "BUDGET_SECRET_DETAIL_2",
        "BUDGET_SECRET_DATA_2",
        "INTERNAL_SECRET_DETAIL_3",
        "INTERNAL_SECRET_DATA_3",
    ):
        assert forbidden not in raw_text

    records = _read_jsonl(jsonl_log)
    op_events = [r for r in records if r.get("trace_id") == "rest-op-trace-1"]
    assert [r["event"] for r in op_events] == ["operation.dispatch"]
    assert op_events[0]["outcome"] == "failed"
    assert op_events[0]["surface"] == "rest"

    budget_events = [
        r
        for r in records
        if r.get("event") == "repository.budget_exceeded"
        and r.get("trace_id") == "rest-budget-trace-2"
    ]
    assert len(budget_events) == 1
    assert budget_events[0]["error_type"] == "BudgetExceededError"
    assert budget_events[0]["http_status"] == 402
    assert "data" not in budget_events[0] and "detail" not in budget_events[0]

    internal_events = [
        r
        for r in records
        if r.get("event") == "repository.error.internal"
        and r.get("trace_id") == "rest-internal-trace-3"
    ]
    assert len(internal_events) == 1
    assert internal_events[0]["error_type"] == "RepositoryError"
    assert internal_events[0]["http_status"] == 500
    assert "data" not in internal_events[0] and "detail" not in internal_events[0]


@pytest.mark.asyncio
async def test_phase_f2_ingress_oauth_cleanup_and_exchange_lifecycle_logs(
    tmp_path: Path,
    jsonl_log: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from stackos.communications.contracts import (
        CommunicationDecision,
        NormalizedInboundEvent,
        NormalizedResourceWrite,
    )
    from stackos.communications.processor import process_inbound_event
    from stackos.host_mcp.service import ActiveInvocation, AgentExecutionScope
    from stackos.local_runtime.exchange import (
        InvocationExchange,
        InvocationReport,
        NativeLaunch,
        NativeResult,
    )
    from stackos.project_cleanup import ProjectCleanupService
    from stackos.server import create_app

    settings = Settings(
        data_dir=tmp_path / "f2-data",
        state_dir=tmp_path / "f2-state",
        process_role="standalone",
        host="127.0.0.1",
        port=18520,
    )
    app = create_app(settings)

    async def _explode_oauth(_self: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("SECRET_OAUTH_PROVIDER_BODY_XYZ")

    monkeypatch.setattr(AuthRepository, "complete_oauth_callback", _explode_oauth)

    with TestClient(app, base_url="http://127.0.0.1:18520") as client:
        engine = app.state.engine

        with Session(engine) as session:
            proj = ProjectRepository(
                ExecutionContext.for_standalone(
                    trace_id="f2-setup-proj", surface="system"
                ).with_session(session)
            ).create(slug="f2-cleanup-proj", name="F2 Cleanup", domain="f2.test")
            pid = proj.data.id

        # 1. Slack webhook rejected (missing profile/signature) -> ingress.webhook.rejected
        slack_resp = client.post(
            f"/api/v1/ingress/slack/{pid}/default",
            content=b"{}",
            headers={"X-Trace-Id": "f2-slack-rej-1"},
        )
        assert slack_resp.status_code == 403

        # 2. HubSpot webhook rejected (unsupported content-type) -> ingress.webhook.rejected
        hs_resp = client.post(
            f"/api/v1/ingress/hubspot/{pid}/default",
            content=b"not-json",
            headers={"Content-Type": "text/plain", "X-Trace-Id": "f2-hs-rej-1"},
        )
        assert hs_resp.status_code == 415

        # 3. OAuth callback exception -> auth.oauth.callback warning with error_type, zero secret
        oauth_resp = client.get(
            "/api/v1/auth/oauth/callback?state=st-1&code=SECRET_OAUTH_CODE_123",
            headers={"X-Trace-Id": "f2-oauth-cb-1"},
            follow_redirects=False,
        )
        assert oauth_resp.status_code == 303

        # 4. process_inbound_event -> ingress.event.processed

        with Session(engine) as session:
            wh_ctx = ExecutionContext.for_webhook_ingress(
                provider="slack",
                process_role="standalone",
                trace_id="f2-inbound-proc-1",
                project_id=pid,
                session=session,
            )
            with bind_execution_context(wh_ctx):
                process_inbound_event(
                    wh_ctx,
                    project_id=pid,
                    event=NormalizedInboundEvent(
                        provider_key="slack-bot",
                        profile_key="default",
                        event_key="evt-1",
                        update_type="message",
                        source_kind="slack-message",
                        request_key="req-1",
                        request_title="Hello",
                        body_preview="hi",
                        event=NormalizedResourceWrite(
                            resource_key="communication-event",
                            external_id="evt:1",
                            title="Event",
                            data_json={},
                            provenance_json={"source": "test"},
                        ),
                    ),
                    decision=CommunicationDecision(
                        status="ignored",
                        store=False,
                        create_request=False,
                    ),
                )

        # 5. Project cleanup -> project.cleanup.deleted with count & zero paths
        project_dir = settings.data_dir / "projects" / str(pid)
        project_dir.mkdir(parents=True, exist_ok=True)
        secret_filename = "SECRET_LOCAL_FILENAME_DO_NOT_LOG.txt"
        (project_dir / secret_filename).write_text("data", encoding="utf-8")

        with Session(engine) as session:
            clean_ctx = ExecutionContext.for_standalone(
                trace_id="f2-cleanup-1",
                surface="rest",
                project_id=pid,
                session=session,
            )
            with bind_execution_context(clean_ctx):
                res = await ProjectCleanupService(clean_ctx, settings).delete(
                    pid,
                    confirmation={
                        "permanent": True,
                        "project_id": pid,
                        "project_slug": "f2-cleanup-proj",
                    },
                )
                assert res.status == "deleted"

    # 6. LocalRuntimeConnection authorize/revoke + InvocationExchange transitions
    srv_engine = _make_server_engine("env-ex")
    with Session(srv_engine) as session:
        user_ctx = ExecutionContext.for_verified_user(
            user_id="u-ex",
            environment_id="env-ex",
            trace_id="f2-conn-trace-1",
            surface="rest",
            session=session,
        )
        with bind_execution_context(user_ctx):
            p = ProjectRepository(user_ctx).create(slug="ex-proj", name="Ex", domain="ex.test")
            conn_repo = LocalRuntimeConnectionRepository(user_ctx)
            authorized = conn_repo.authorize(p.data.id, "https://srv.test")
            conn_secret = authorized["credential"]
            conn_id = authorized["connection_id"]
            conn_row = conn_repo.owned(p.data.id, conn_id)

            exchange = InvocationExchange()
            # Idle poll must emit ZERO exchange logs.
            assert exchange.poll(conn_row, None)["state"] == "idle"
            call = ActiveInvocation(
                invocation_id="inv-ex-1",
                scope=AgentExecutionScope(
                    project_id=p.data.id,
                    task_key="t-1",
                    ticket_key="tk-1",
                    agent="delivery",
                    attempt=1,
                    phase="delivery",
                ),
                host_key="codex",
                model="gpt-5",
                started_at=datetime.now(UTC).isoformat(),
            )
            exchange.offer(
                conn_row,
                call,
                NativeLaunch(instructions="i", prompt="p", output_schema={}),
            )
            polled = exchange.poll(conn_row, None)
            assert polled["state"] == "launch"
            # Missing invocation_id on dispatched handoff triggers uncertain ONCE (no spam).
            assert exchange.poll(conn_row, None)["needs_attention"] is True
            assert exchange.poll(conn_row, None)["needs_attention"] is True
            exchange.report(
                conn_row,
                InvocationReport(
                    invocation_id="inv-ex-1",
                    attempt=1,
                    state="completed",
                    outcome=NativeResult(exit_code=0, result={"ok": True}),
                ),
            )
            conn_repo.revoke(p.data.id, conn_id)

    raw_text = jsonl_log.read_text(encoding="utf-8")
    for secret in (
        "SECRET_OAUTH_PROVIDER_BODY_XYZ",
        "SECRET_OAUTH_CODE_123",
        secret_filename,
        str(project_dir),
        conn_secret,
    ):
        assert secret not in raw_text

    records = _read_jsonl(jsonl_log)

    slack_rej = [
        r
        for r in records
        if r.get("event") == "ingress.webhook.rejected" and r.get("trace_id") == "f2-slack-rej-1"
    ]
    assert len(slack_rej) == 1
    assert slack_rej[0]["provider"] == "slack"
    assert slack_rej[0]["actor_kind"] == "webhook_ingress"
    assert slack_rej[0]["http_status"] == 403

    hs_rej = [
        r
        for r in records
        if r.get("event") == "ingress.webhook.rejected" and r.get("trace_id") == "f2-hs-rej-1"
    ]
    assert len(hs_rej) == 1
    assert hs_rej[0]["provider"] == "hubspot"
    assert hs_rej[0]["actor_kind"] == "webhook_ingress"
    assert hs_rej[0]["http_status"] == 415

    oauth_ev = [
        r
        for r in records
        if r.get("event") == "auth.oauth.callback" and r.get("trace_id") == "f2-oauth-cb-1"
    ]
    assert len(oauth_ev) == 1
    assert oauth_ev[0]["outcome"] == "error"
    assert oauth_ev[0]["error_type"] == "RuntimeError"

    inbound_ev = [
        r
        for r in records
        if r.get("event") == "ingress.event.processed" and r.get("trace_id") == "f2-inbound-proc-1"
    ]
    assert len(inbound_ev) == 1
    assert inbound_ev[0]["provider_key"] == "slack-bot"
    assert inbound_ev[0]["stored"] is False
    assert inbound_ev[0]["actor_kind"] == "webhook_ingress"

    cleanup_ev = [
        r
        for r in records
        if r.get("event") == "project.cleanup.deleted" and r.get("trace_id") == "f2-cleanup-1"
    ]
    assert len(cleanup_ev) == 1
    assert cleanup_ev[0]["deleted_files_count"] >= 1
    assert cleanup_ev[0]["actor_kind"] == "standalone_admin"

    conn_events = [r["event"] for r in records if r.get("trace_id") == "f2-conn-trace-1"]
    assert "local_runtime.connection.authorized" in conn_events
    assert "local_runtime.connection.revoked" in conn_events
    assert conn_events.count("local_runtime.exchange.offered") == 1
    assert conn_events.count("local_runtime.exchange.dispatched") == 1
    assert conn_events.count("local_runtime.exchange.uncertain") == 1
    assert conn_events.count("local_runtime.exchange.reported") == 1


@pytest.mark.asyncio
async def test_phase_f2_schedule_delivery_backup_and_background_lifecycle_logs(
    tmp_path: Path,
    jsonl_log: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from stackos.actions.repository.background import BACKGROUND_ACTION_TASKS
    from stackos.backups.models import BackupPolicy
    from stackos.backups.service import run_due_backup, save_policy
    from stackos.delivery.capacity import queue_delivery
    from stackos.delivery.connected import mark_interrupted_connected_deliveries
    from stackos.host_mcp.service import (
        ActiveInvocation,
        AgentExecutionScope,
        _notify_execution,
    )
    from stackos.repositories.tracker import TrackerRepository

    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)

    # 1. Schedule availability + overlap + launch lifecycle logs
    sched_settings = Settings(
        data_dir=tmp_path / "sched-data",
        state_dir=tmp_path / "sched-state",
        process_role="standalone",
    )
    scheduler = build_scheduler(sched_settings, engine)
    scheduler.start()
    try:
        with Session(engine) as session:
            sa_ctx = ExecutionContext.for_standalone(
                trace_id="f2-sched-setup", surface="system", session=session
            )
            proj = ProjectRepository(sa_ctx).create(
                slug="sched-f2", name="Sched F2", domain="sched.test"
            )
            pid = proj.data.id
            job = ScheduledJob(
                project_id=pid,
                name="nightly",
                kind="workflow",
                cron_expr="0 3 * * *",
                timezone="UTC",
                goal="check status",
                enabled=True,
                execution_json={},
            )
            session.add(job)
            session.commit()
            session.refresh(job)
            job_id = job.id
            assert job_id is not None

        runtime = WorkflowScheduleRuntime(scheduler, lambda: Session(engine))
        conn = runtime.connect()
        runtime.disconnect(conn)

        # Trigger _launch failure (no project_dir configured) -> schedule.launch.failed
        with Session(engine) as session:
            loaded_job = session.get(ScheduledJob, job_id)
            assert loaded_job is not None
            await runtime._launch(loaded_job, datetime.now(UTC), lambda: True)
    finally:
        scheduler.shutdown(wait=False)

    # 2. Task delivery queue & interrupted fencing logs
    with Session(engine) as session:
        del_ctx = ExecutionContext.for_standalone(
            trace_id="f2-delivery-trace-1",
            surface="worker",
            project_id=pid,
            session=session,
        )
        with bind_execution_context(del_ctx):
            tracker_repo = TrackerRepository(del_ctx)
            created_task = tracker_repo.create_task(
                project_id=pid,
                key="f2-task-1",
                title="F2 Task",
            ).data
            work_dir = tmp_path / "work-repo"
            work_dir.mkdir()
            queue_delivery(
                del_ctx,
                tracker_repo,
                pid,
                "f2-task-1",
                status="queued",
                admission_id="adm-f2",
                slot_reserved=False,
                project_dir=str(work_dir),
                host_key="codex",
                agents={},
            )
            # Mark a connected delivery task as running and fence it on startup.
            t_conn = tracker_repo.create_task(
                project_id=pid,
                key="f2-conn-task",
                title="Connected Task",
            ).data
            row_conn = session.get(TrackerTask, t_conn.task.id)
            assert row_conn is not None
            row_conn.metadata_json = {
                "delivery": {"connection_id": "conn-f2-1", "status": "running"}
            }
            session.add(row_conn)
            session.commit()
            assert mark_interrupted_connected_deliveries(del_ctx) == 1
            assert created_task.task.id is not None

    # 3. Backup scheduled failure (enabled policy missing source files -> backup.scheduled.failed)
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey

    b_settings = Settings(
        data_dir=tmp_path / "b-data",
        state_dir=tmp_path / "b-state",
        process_role="standalone",
    )
    b_settings.ensure_dirs()
    pub_pem = (
        X25519PrivateKey.generate()
        .public_key()
        .public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("ascii")
    )
    save_policy(
        b_settings,
        BackupPolicy(enabled=True, recipient_public_key=pub_pem, interval_hours=24, keep_last=2),
    )
    b_result = run_due_backup(b_settings, now=datetime.now(UTC))
    assert b_result["status"] == "failed"

    # 4. host_mcp _notify_execution and BackgroundActionTasks.start emit bounded error_type
    with bind_execution_context(
        ExecutionContext.for_standalone(trace_id="f2-bg-trace-1", surface="worker", project_id=pid)
    ):
        sample_call = ActiveInvocation(
            invocation_id="inv-notify-1",
            scope=AgentExecutionScope(
                project_id=pid,
                task_key="f2-task-1",
                ticket_key="tk-1",
                agent="delivery",
            ),
            host_key="codex",
            model="gpt-5",
            started_at=datetime.now(UTC).isoformat(),
        )

        def _bad_cb(_c: Any, _active: bool) -> None:
            raise RuntimeError("SECRET_CALLBACK_FAILURE_XYZ")

        _notify_execution(_bad_cb, sample_call, True)

        async def _bad_bg(_report: Any) -> None:
            raise ValueError("SECRET_BACKGROUND_ACTION_XYZ")

        BACKGROUND_ACTION_TASKS.start(4242, _bad_bg)
        await asyncio.sleep(0.05)

    raw_text = jsonl_log.read_text(encoding="utf-8")
    assert "SECRET_CALLBACK_FAILURE_XYZ" not in raw_text
    assert "SECRET_BACKGROUND_ACTION_XYZ" not in raw_text
    assert "Traceback" not in raw_text

    records = _read_jsonl(jsonl_log)
    avail_events = [r for r in records if r.get("event") == "schedule.availability.changed"]
    assert [e["connected"] for e in avail_events] == [True, False]
    assert avail_events[0]["scheduled_jobs"] == 1
    assert avail_events[1]["scheduled_jobs"] == 0

    sched_failed = [r for r in records if r.get("event") == "schedule.launch.failed"]
    assert len(sched_failed) == 1
    assert sched_failed[0]["job_id"] == job_id
    assert sched_failed[0]["project_id"] == pid

    queued_ev = [
        r
        for r in records
        if r.get("event") == "delivery.queued" and r.get("trace_id") == "f2-delivery-trace-1"
    ]
    assert len(queued_ev) == 1
    assert queued_ev[0]["mode"] == "local"
    assert queued_ev[0]["actor_kind"] == "standalone_admin"

    fenced_ev = [
        r
        for r in records
        if r.get("event") == "delivery.interrupted_fenced"
        and r.get("trace_id") == "f2-delivery-trace-1"
    ]
    assert len(fenced_ev) == 1
    assert fenced_ev[0]["fenced_count"] == 1

    backup_failed = [r for r in records if r.get("event") == "backup.scheduled.failed"]
    assert len(backup_failed) == 1
    assert backup_failed[0]["error_type"] == "BackupError"

    notify_failed = [
        r for r in records if r.get("event") == "host_mcp.execution_transition.notify_failed"
    ]
    assert len(notify_failed) == 1
    assert notify_failed[0]["error_type"] == "RuntimeError"
    assert notify_failed[0]["trace_id"] == "f2-bg-trace-1"

    bg_failed = [r for r in records if r.get("event") == "action.background.failed"]
    assert len(bg_failed) == 1
    assert bg_failed[0]["action_call_id"] == 4242
    assert bg_failed[0]["error_type"] == "ValueError"
    assert bg_failed[0]["trace_id"] == "f2-bg-trace-1"


# ---------------------------------------------------------------------------
# Phase F2 Audit Remediation Regression Tests (P0-1 through P2-10)
# ---------------------------------------------------------------------------


def test_phase_f2_uvicorn_routing_base_exception_sanitization_and_private_permissions(
    jsonl_log: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify P0-1, P0-2, P1-4, and P1-6: uvicorn routing, BaseException scrubbing, 0o600/0o700."""
    import stat

    # P1-6: Log directory is 0o700 and log file is 0o600.
    assert stat.S_IMODE(jsonl_log.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(jsonl_log.stat().st_mode) == 0o600

    # P0-1: uvicorn/uvicorn.error propagate cleanly; uvicorn.access is silenced.
    assert logging.getLogger("uvicorn").handlers == []
    assert logging.getLogger("uvicorn").propagate is True
    assert logging.getLogger("uvicorn.error").handlers == []
    assert logging.getLogger("uvicorn.error").propagate is True
    assert not any(
        type(h).__name__ != "LogCaptureHandler"
        for h in logging.getLogger("uvicorn.access").handlers
    )
    assert logging.getLogger("uvicorn.access").propagate is False
    assert logging.getLogger("uvicorn.access").level == logging.CRITICAL

    ctx = ExecutionContext.for_verified_user(
        user_id="user-remed",
        environment_id="env-remed",
        trace_id="f2-remed-trace-1",
        surface="rest",
        project_id=23,
    )
    with bind_execution_context(ctx):
        # P0-1 & P0-2: BaseException passed as stdlib msg with exc_info=True
        logging.getLogger("uvicorn.error").error(
            RuntimeError("SECRET_UVICORN_CRASH"), exc_info=True
        )
        # P0-1: uvicorn.access must never emit query strings
        logging.getLogger("uvicorn.access").info(
            "GET /api/v1/auth/oauth/callback?code=SECRET_ACCESS_QUERY_TOKEN"
        )
        # P0-2: BaseException passed as structlog event or kwarg
        get_logger("test.f2.remed").error(KeyError("SECRET_STRUCTLOG_EVENT_EXC"))
        get_logger("test.f2.remed").error("kwarg.exc", cause=ValueError("SECRET_KWARG_EXC"))

    raw_text = jsonl_log.read_text(encoding="utf-8")
    for secret in (
        "SECRET_UVICORN_CRASH",
        "SECRET_ACCESS_QUERY_TOKEN",
        "SECRET_STRUCTLOG_EVENT_EXC",
        "SECRET_KWARG_EXC",
        "Traceback (most recent call last)",
    ):
        assert secret not in raw_text

    # Every line is valid single-line JSON.
    records = _read_jsonl(jsonl_log)
    uvicorn_recs = [
        r
        for r in records
        if r.get("event") == "RuntimeError" and r.get("trace_id") == "f2-remed-trace-1"
    ]
    assert len(uvicorn_recs) == 1
    assert uvicorn_recs[0]["error_type"] == "RuntimeError"
    assert "exc_info" not in uvicorn_recs[0] and "exception" not in uvicorn_recs[0]

    event_exc_recs = [
        r
        for r in records
        if r.get("event") == "KeyError" and r.get("trace_id") == "f2-remed-trace-1"
    ]
    assert len(event_exc_recs) == 1
    assert event_exc_recs[0]["error_type"] == "KeyError"

    kwarg_exc_recs = [r for r in records if r.get("event") == "kwarg.exc"]
    assert len(kwarg_exc_recs) == 1
    assert kwarg_exc_recs[0]["cause"] == "ValueError"
    assert kwarg_exc_recs[0]["error_type"] == "ValueError"

    # P1-4 & P0-1: cache_logger_on_first_use=False, case-insensitive level normalization,
    # and configure_logging clears pre-existing handlers on uvicorn loggers.
    early_log = get_logger("test.f2.reconfig")
    reconfig_path = tmp_path / "reconfig-logs" / "stackos.jsonl"
    reconfig_handlers: list[logging.Handler] = []
    try:
        for uvicorn_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
            logging.getLogger(uvicorn_name).addHandler(logging.StreamHandler())
        monkeypatch.setattr(stackos_logging, "_configured", False)
        stackos_logging.configure_logging(log_path=reconfig_path, level="info")
        for uvicorn_name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
            assert logging.getLogger(uvicorn_name).handlers == []
        reconfig_handlers.extend(logging.getLogger().handlers)
        early_log.debug("reconfig.hidden_at_info")
        monkeypatch.setattr(stackos_logging, "_configured", False)
        stackos_logging.configure_logging(log_path=reconfig_path, level="debug")
        reconfig_handlers.extend(logging.getLogger().handlers)
        early_log.debug("reconfig.visible_at_debug")
    finally:
        for handler in dict.fromkeys(reconfig_handlers):
            logging.getLogger().removeHandler(handler)
            handler.close()

    assert stat.S_IMODE(reconfig_path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(reconfig_path.stat().st_mode) == 0o600
    reconfig_events = [r.get("event") for r in _read_jsonl(reconfig_path)]
    assert "reconfig.hidden_at_info" not in reconfig_events
    assert "reconfig.visible_at_debug" in reconfig_events


@pytest.mark.asyncio
async def test_phase_f2_mcp_dispatch_operation_hides_non_repository_exception_outside_handler(
    jsonl_log: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify P0-2: MCPDispatcher._dispatch_operation contains non-RepositoryError exceptions."""
    from stackos.mcp.dispatcher import MCPDispatcher
    from stackos.mcp.errors import JSONRPC_INTERNAL
    from stackos.mcp.tool_registry import ToolRegistry, ToolSpec
    from stackos.operations.access_policy import OperationAccessEvaluator
    from stackos.operations.dispatcher import OperationDispatcher as RealOperationDispatcher

    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)

    async def ok_op(inp: _EchoIn, _ctx: Any, _emitter: Any) -> _EchoOut:
        return _EchoOut(value=inp.value)

    op_registry = _make_test_registry(ok_op, name="test.echo")
    tool_registry = ToolRegistry()
    tool_registry.register(
        ToolSpec(
            name="test.echo",
            description="Operation-backed echo",
            input_model=_EchoIn,
            output_model=_EchoOut,
            handler=ok_op,
            read_only=True,
            operation_name="test.echo",
        )
    )
    dispatcher = MCPDispatcher(
        tool_registry,
        engine_resolver=lambda: engine,
        operation_registry=op_registry,
    )

    # Case A: Non-RepositoryError raised in preflight inside OperationDispatcher.dispatch
    # (outside spec.handler). OperationDispatcher logs once and stamps _operation_dispatch_logged,
    # so MCPDispatcher returns bounded JSONRPC_INTERNAL without double-logging.
    preflight_secret = "SECRET_PREFLIGHT_LEAK_404"

    def _boom_preflight(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError(preflight_secret)

    with monkeypatch.context() as mp:
        mp.setattr(OperationAccessEvaluator, "preflight_raw_arguments", _boom_preflight)
        with bind_execution_context(
            ExecutionContext.for_standalone(trace_id="mcp-op-preflight-1", surface="mcp")
        ):
            res_a = await dispatcher.dispatch("test.echo", {"value": "x"})

    assert res_a.is_error is True
    assert res_a.payload == {
        "error": {
            "code": JSONRPC_INTERNAL,
            "message": "RepositoryError",
            "data": {
                "detail": "internal tool error",
                "tool": "test.echo",
                "error_type": "RuntimeError",
            },
        }
    }
    assert preflight_secret not in json.dumps(res_a.payload)

    # Case B: Non-RepositoryError raised before OperationDispatcher emits a terminal log.
    unlogged_secret = "SECRET_UNLOGGED_DISPATCH_909"

    async def _boom_dispatch(*_args: Any, **_kwargs: Any) -> Any:
        raise ValueError(unlogged_secret)

    with monkeypatch.context() as mp:
        mp.setattr(RealOperationDispatcher, "dispatch", _boom_dispatch)
        with bind_execution_context(
            ExecutionContext.for_standalone(trace_id="mcp-op-unlogged-2", surface="mcp")
        ):
            res_b = await dispatcher.dispatch("test.echo", {"value": "x"})

    assert res_b.is_error is True
    assert res_b.payload == {
        "error": {
            "code": JSONRPC_INTERNAL,
            "message": "RepositoryError",
            "data": {
                "detail": "internal tool error",
                "tool": "test.echo",
                "error_type": "ValueError",
            },
        }
    }
    assert unlogged_secret not in json.dumps(res_b.payload)

    raw_text = jsonl_log.read_text(encoding="utf-8")
    assert preflight_secret not in raw_text
    assert unlogged_secret not in raw_text
    assert "Traceback" not in raw_text

    records = _read_jsonl(jsonl_log)
    trace_a = [r for r in records if r.get("trace_id") == "mcp-op-preflight-1"]
    assert [r["event"] for r in trace_a] == ["operation.dispatch"]
    assert trace_a[0]["outcome"] == "failed"
    assert trace_a[0]["error_type"] == "RuntimeError"

    trace_b = [r for r in records if r.get("trace_id") == "mcp-op-unlogged-2"]
    assert [r["event"] for r in trace_b] == ["mcp.dispatch.unexpected_error"]
    assert trace_b[0]["tool"] == "test.echo"
    assert trace_b[0]["operation"] == "test.echo"
    assert trace_b[0]["error_type"] == "ValueError"


def test_phase_f2_operation_dispatch_logged_dedupes_auth_routes_and_logs_pre_dispatcher_errors(
    tmp_path: Path,
    jsonl_log: Path,
) -> None:
    """Verify P1-5 & P2-10: exact _operation_dispatch_logged deduplication and file record_id."""
    from stackos.server import create_app

    settings = Settings(
        data_dir=tmp_path / "f2-err-data",
        state_dir=tmp_path / "f2-err-state",
        process_role="standalone",
        host="127.0.0.1",
        port=18525,
    )
    app = create_app(settings)
    base_url = "http://127.0.0.1:18525"

    with TestClient(app, base_url=base_url) as client:
        admin_token = settings.token_path.read_text(encoding="utf-8").strip()
        admin_headers = {"Authorization": f"Bearer {admin_token}"}

        # 1. auth_providers.py route calling OperationDispatcher -> ONLY operation.dispatch,
        # NO duplicate repository.not_found.
        r_auth = client.post(
            "/api/v1/auth/accounts/unknown-provider-xyz/start",
            json={},
            headers={**admin_headers, "X-Trace-Id": "f2-auth-op-dedupe-1"},
        )
        assert r_auth.status_code == 404

        # 2. Pre-dispatcher 404 on GET /api/v1/operations/{unknown} IS logged.
        r_unknown = client.get(
            "/api/v1/operations/nonexistent.operation.xyz",
            headers={**admin_headers, "X-Trace-Id": "f2-pre-op-404"},
        )
        assert r_unknown.status_code == 404

        # 3. Pre-dispatcher 403 on POST /api/v1/operations/plugin.enable/call
        # (check_forbidden_arguments under ui-plugin-enable scope) IS logged.
        ui_token_resp = client.get(
            "/api/v1/auth/ui-token",
            headers={"Origin": base_url},
        )
        assert ui_token_resp.status_code == 200, ui_token_resp.text
        ui_token = ui_token_resp.json()["token"]
        r_forbidden = client.post(
            "/api/v1/operations/plugin.enable/call",
            json={
                "arguments": {
                    "project_id": 1,
                    "plugin_slug": "utils",
                    "config_json": {"forbidden": True},
                }
            },
            headers={
                "Authorization": f"Bearer {ui_token}",
                "Origin": base_url,
                "X-Trace-Id": "f2-pre-op-403",
            },
        )
        assert r_forbidden.status_code == 403

        # 4. P2-10: files.download.rejected includes record_id matching files.download.completed.
        r_file = client.get(
            "/api/v1/projects/99999/files/artifact/777",
            headers={**admin_headers, "X-Trace-Id": "f2-file-rej-record-id"},
        )
        assert r_file.status_code == 404

    records = _read_jsonl(jsonl_log)

    auth_events = [
        r["event"]
        for r in records
        if r.get("trace_id") == "f2-auth-op-dedupe-1"
        and r.get("event") not in {"http.request", "http.request.slow"}
    ]
    assert auth_events == ["operation.dispatch"]

    pre_404 = [
        r
        for r in records
        if r.get("trace_id") == "f2-pre-op-404" and r.get("event") == "repository.not_found"
    ]
    assert len(pre_404) == 1
    assert pre_404[0]["http_status"] == 404
    assert pre_404[0]["error_type"] == "NotFoundError"

    pre_403 = [
        r
        for r in records
        if r.get("trace_id") == "f2-pre-op-403" and r.get("event") == "repository.error.internal"
    ]
    assert len(pre_403) == 1
    assert pre_403[0]["http_status"] == 403
    assert pre_403[0]["error_type"] == "ToolNotGrantedError"

    file_rej = [
        r
        for r in records
        if r.get("trace_id") == "f2-file-rej-record-id"
        and r.get("event") == "files.download.rejected"
    ]
    assert len(file_rej) == 1
    assert file_rej[0]["record_id"] == 777
    assert file_rej[0]["artifact_id"] == 777


@pytest.mark.asyncio
async def test_phase_f2_exchange_poll_binds_originating_trace_and_compat_seams(
    jsonl_log: Path,
) -> None:
    """Verify P1-8 (handoff.trace_id across HTTP polls), P0-3 seams, and P1-7 schedule denial."""
    from types import SimpleNamespace

    from stackos.actions.connectors import request_target
    from stackos.host_mcp.service import ActiveInvocation, AgentExecutionScope
    from stackos.local_runtime.exchange import (
        InvocationExchange,
        InvocationReport,
        NativeLaunch,
        NativeResult,
    )

    srv_engine = _make_server_engine("env-remed-ex")
    with Session(srv_engine) as session:
        user_ctx = ExecutionContext.for_verified_user(
            user_id="u-remed-ex",
            environment_id="env-remed-ex",
            trace_id="orig-handoff-trace-777",
            surface="rest",
            session=session,
        )
        # P0-3 seam 2: request_target supports SimpleNamespace(session=...) stubs
        assert request_target(SimpleNamespace(session=session)) is session
        assert request_target(SimpleNamespace(execution_context=user_ctx, session=session)) is (
            user_ctx
        )

        with bind_execution_context(user_ctx):
            proj = ProjectRepository(user_ctx).create(
                slug="remed-ex-proj", name="Remed Ex", domain="remed-ex.test"
            )
            conn_repo = LocalRuntimeConnectionRepository(user_ctx)
            authorized = conn_repo.authorize(proj.data.id, "https://srv.test")
            conn_id = authorized["connection_id"]
            conn_row = conn_repo.owned(proj.data.id, conn_id)

            exchange = InvocationExchange()
            call = ActiveInvocation(
                invocation_id="inv-remed-1",
                scope=AgentExecutionScope(
                    project_id=proj.data.id,
                    task_key="t-remed",
                    ticket_key="tk-remed",
                    agent="delivery",
                    attempt=1,
                    phase="delivery",
                ),
                host_key="codex",
                model="gpt-5",
                started_at=datetime.now(UTC).isoformat(),
            )
            handoff = exchange.offer(
                conn_row,
                call,
                NativeLaunch(instructions="i", prompt="p", output_schema={}),
            )
            assert handoff.trace_id == "orig-handoff-trace-777"

        # P1-8: Poll under a DIFFERENT HTTP poll ExecutionContext with throwaway trace_id.
        poll_ctx = ExecutionContext.for_local_runtime(
            user_id="u-remed-ex",
            environment_id="env-remed-ex",
            connection_id=conn_id,
            trace_id="poll-http-throwaway-111",
            surface="rest",
            project_id=proj.data.id,
        )
        with bind_execution_context(poll_ctx):
            polled = exchange.poll(conn_row, None)
            assert polled["state"] == "launch"
            assert polled["trace_id"] == "orig-handoff-trace-777"
            assert current_execution_context() == poll_ctx
            # Missing invocation_id on dispatched handoff triggers uncertain with originating trace.
            uncertain_res = exchange.poll(conn_row, None)
            assert uncertain_res["needs_attention"] is True
            assert current_execution_context() == poll_ctx

        # Report under a DIFFERENT HTTP report ExecutionContext.
        report_ctx = ExecutionContext.for_local_runtime(
            user_id="u-remed-ex",
            environment_id="env-remed-ex",
            connection_id=conn_id,
            trace_id="report-http-throwaway-222",
            surface="rest",
            project_id=proj.data.id,
        )
        with bind_execution_context(report_ctx):
            exchange.report(
                conn_row,
                InvocationReport(
                    invocation_id="inv-remed-1",
                    attempt=1,
                    state="completed",
                    outcome=NativeResult(exit_code=0, result={"ok": True}),
                ),
            )
            assert current_execution_context() == report_ctx

        # P0-3 seam 1: InvocationExchange.invoke handles legacy 3-arg monkeypatched offer doubles.
        legacy_exchange = InvocationExchange()
        legacy_exchange.poll(conn_row, None)
        real_offer = legacy_exchange.offer
        legacy_called = False

        def legacy_three_arg_offer(selected: Any, active_call: Any, launch_obj: Any) -> Any:
            nonlocal legacy_called
            legacy_called = True
            h = real_offer(selected, active_call, launch_obj)
            legacy_exchange.poll(selected, None)
            legacy_exchange.report(
                selected,
                InvocationReport(
                    invocation_id=active_call.invocation_id,
                    attempt=active_call.scope.attempt,
                    state="completed",
                    outcome=NativeResult(exit_code=0, result={"ok": True}),
                ),
            )
            return h

        legacy_exchange.offer = legacy_three_arg_offer  # type: ignore[method-assign]
        call2 = ActiveInvocation(
            invocation_id="inv-remed-2",
            scope=AgentExecutionScope(
                project_id=proj.data.id,
                task_key="t-remed-2",
                ticket_key="tk-remed-2",
                agent="delivery",
                attempt=1,
                phase="delivery",
            ),
            host_key="codex",
            model="gpt-5",
            started_at=datetime.now(UTC).isoformat(),
        )
        res = legacy_exchange.invoke(
            conn_row,
            call2,
            NativeLaunch(instructions="i", prompt="p", output_schema={}),
            launch_allowed=lambda: True,
            trace_id="legacy-invoke-trace-333",
        )
        assert legacy_called is True
        assert res.exit_code == 0

        # P1-7: Schedule denial for invalid connection commits 'unavailable' and emits ONLY
        # schedule.launch.denied (with job_id) and ZERO schedule.launch.failed.
        bad_job = ScheduledJob(
            project_id=proj.data.id,
            kind="nightly",
            cron_expr="* * * * *",
            enabled=True,
            name="BadConn",
            timezone="UTC",
            goal="Run report",
            execution_json={"connection_id": "nonexistent-conn-id"},
        )
        session.add(bad_job)
        session.commit()
        session.refresh(bad_job)
        bad_job_id = bad_job.id
        assert bad_job_id is not None
        session.expunge(bad_job)

    sched_settings = Settings().model_copy(
        update={"process_role": "server", "environment_id": "env-remed-ex"}
    )
    sched = build_scheduler(sched_settings, srv_engine)
    sched_runtime = WorkflowScheduleRuntime(
        sched,
        lambda: Session(srv_engine),
        operation_services={"settings": sched_settings},
    )
    await sched_runtime._launch(bad_job, datetime.now(UTC), lambda: True)

    with Session(srv_engine) as verify:
        refreshed = verify.get(ScheduledJob, bad_job_id)
        assert refreshed is not None
        assert refreshed.last_run_status == "unavailable"

    records = _read_jsonl(jsonl_log)
    for event_name in (
        "local_runtime.exchange.offered",
        "local_runtime.exchange.dispatched",
        "local_runtime.exchange.uncertain",
        "local_runtime.exchange.reported",
    ):
        matched = [
            r
            for r in records
            if r.get("event") == event_name and r.get("invocation_id") == "inv-remed-1"
        ]
        assert len(matched) == 1, f"expected 1 {event_name}, got {matched}"
        assert matched[0]["trace_id"] == "orig-handoff-trace-777"
        assert matched[0]["request_id"] == "orig-handoff-trace-777"
        if event_name != "local_runtime.exchange.offered":
            assert matched[0]["actor_kind"] == "local_runtime"

    denied = [
        r
        for r in records
        if r.get("event") == "schedule.launch.denied" and r.get("job_id") == bad_job_id
    ]
    assert len(denied) == 1
    assert denied[0]["reason"] == "invalid_connection_or_owner"
    failed_for_bad_job = [
        r
        for r in records
        if r.get("event") == "schedule.launch.failed" and r.get("job_id") == bad_job_id
    ]
    assert failed_for_bad_job == []
