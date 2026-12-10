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
        structlog.configure(**previous_config)


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [
        json.loads(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.startswith("{")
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

    with TestClient(app, raise_server_exceptions=False) as client:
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

        # 2. Inbound header matching CSRF or session secret is NOT forwarded.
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
        assert len(upstream_headers) == 2
        for hdrs in upstream_headers:
            assert "x-request-id" not in hdrs
            assert "x-trace-id" not in hdrs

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
