"""Phase S3 unit & contract verification: strict types, OpenAPI parity, and delivery modularity."""

from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import jsonschema
import pytest
from pydantic import BaseModel
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012
from sqlmodel import Session, SQLModel, select

from stackos.auth import UserPrincipal
from stackos.config import Settings
from stackos.db.connection import make_memory_engine, stamp_server_engine
from stackos.db.models import Project, TrackerItemStatus, TrackerRevision
from stackos.execution_context import ExecutionContext
from stackos.host_mcp import service as host_mcp_service
from stackos.host_mcp.agent_execution import ManagedProcessControl
from stackos.host_mcp.result import AgentRunResult
from stackos.host_mcp.service import (
    ActiveInvocation,
    AgentExecutionScope,
)
from stackos.local_runtime.connection import LocalBinding, LocalConnectionStore
from stackos.local_runtime.exchange import (
    InvocationCommand,
    InvocationExchange,
    InvocationReport,
    NativeLaunch,
    NativeResult,
)
from stackos.local_runtime.native import NativeAgentRunner
from stackos.local_runtime.worker import OutboundWorker
from stackos.mcp.context import MCPContext
from stackos.mcp.streaming import ProgressEmitter
from stackos.operations.access_policy import (
    PROJECT_SCOPED_OPERATIONS,
    resolve_server_access_policy,
)
from stackos.operations.local_runtime import (
    ConnectionInput,
    ConnectionRefInput,
    LocalRuntimeAuthorizeOut,
    LocalRuntimeConnectionStatusOut,
    LocalRuntimeListOut,
    LocalRuntimePollIdleOut,
    LocalRuntimePollLaunchOut,
    LocalRuntimePollOut,
    LocalRuntimePollStatusOut,
    LocalRuntimePollStopOut,
    LocalRuntimeReconcileOut,
    LocalRuntimeReportOut,
    LocalRuntimeRevokeOut,
    PollInput,
    ReconcileInput,
    ReportInput,
    authorize,
    list_connections,
    poll,
    reconcile,
    report,
    revoke,
    status,
)
from stackos.operations.registry import build_operation_registry
from stackos.operations.tracker.schemas import TrackerRejectTaskInput
from stackos.operations.tracker.write_handlers import tracker_reject_task
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.workspaces import LocalRuntimeConnectionRepository

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER_ORIGIN = "https://phase-s3.example.test"


def _make_server_session() -> tuple[Session, Settings, int, UserPrincipal]:
    engine = stamp_server_engine(make_memory_engine(), "s3-unit-env")
    SQLModel.metadata.create_all(engine)
    session = Session(engine)
    principal = UserPrincipal(user_id=str(uuid4()), environment_id="s3-unit-env")
    ExecutionContext.for_verified_user(
        user_id=principal.user_id,
        environment_id=principal.environment_id,
        surface="rest",
    ).with_session(session)
    project = Project(
        slug="s3-project",
        name="Phase S3 Project",
        domain="s3.example.test",
        locale="en-US",
        owner_user_id=principal.user_id,
        environment_id=principal.environment_id,
    )
    session.add(project)
    session.commit()
    session.refresh(project)
    assert project.id is not None
    settings = Settings().model_copy(
        update={
            "process_role": "server",
            "environment_id": principal.environment_id,
            "server_url": SERVER_ORIGIN,
        }
    )
    return session, settings, project.id, principal


def test_write_openapi_exports_phase_s3_contracts(tmp_path: Path) -> None:
    out_json = tmp_path / "openapi.json"
    env = {
        **os.environ,
        "STACKOS_STATE_DIR": str(tmp_path / "state"),
        "STACKOS_DATA_DIR": str(tmp_path / "data"),
    }
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "write-openapi.py"), str(out_json)],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    document = json.loads(out_json.read_text(encoding="utf-8"))
    schemas = document["components"]["schemas"]
    paths = document["paths"]

    # 1. localRuntime.* input & concrete Pydantic output schemas
    for name in (
        "ConnectionInput",
        "ConnectionRefInput",
        "PollInput",
        "ReportInput",
        "ReconcileInput",
        "LocalRuntimeAuthorizeOut",
        "LocalRuntimeConnectionStatusOut",
        "LocalRuntimeListOut",
        "LocalRuntimeRevokeOut",
        "LocalRuntimeReconcileOut",
        "LocalRuntimePollIdleOut",
        "LocalRuntimePollStatusOut",
        "LocalRuntimePollStopOut",
        "LocalRuntimePollLaunchOut",
        "LocalRuntimeReportOut",
        "LocalRuntimeUnresolvedTaskOut",
    ):
        assert name in schemas, f"Missing localRuntime schema: {name}"
        assert schemas[name].get("properties"), f"Schema {name} missing concrete properties"

    assert "LocalRuntimePollOut" in schemas
    poll_schema = schemas["LocalRuntimePollOut"]
    assert poll_schema.get("anyOf") == [
        {"$ref": "#/components/schemas/LocalRuntimePollIdleOut"},
        {"$ref": "#/components/schemas/LocalRuntimePollStatusOut"},
        {"$ref": "#/components/schemas/LocalRuntimePollStopOut"},
        {"$ref": "#/components/schemas/LocalRuntimePollLaunchOut"},
    ]

    # Validate poll variant payloads against the generated OpenAPI JSON schema directly.
    doc_resource = Resource.from_contents(document, default_specification=DRAFT202012)
    registry = Registry().with_resource("urn:stackos:openapi", doc_resource)
    poll_validator = jsonschema.Draft202012Validator(
        {"$ref": "urn:stackos:openapi#/components/schemas/LocalRuntimePollOut"},
        registry=registry,
    )
    poll_validator.validate({"state": "idle", "needs_attention": False})
    poll_validator.validate({"state": "unknown", "needs_attention": True})
    poll_validator.validate(
        {"state": "stop", "needs_attention": True, "invocation_id": "inv-1", "attempt": 1}
    )
    poll_validator.validate(
        {
            "state": "dispatched",
            "needs_attention": False,
            "invocation_id": "inv-1",
            "scope": {
                "project_id": 1,
                "task_key": "t",
                "ticket_key": "k",
                "agent": "delivery",
                "attempt": 1,
                "phase": "delivery",
                "request_id": None,
                "remote_invocation_id": None,
            },
        }
    )
    poll_validator.validate(
        {
            "state": "launch",
            "needs_attention": False,
            "invocation_id": "inv-1",
            "scope": {
                "project_id": 1,
                "task_key": "t",
                "ticket_key": "k",
                "agent": "delivery",
                "attempt": 1,
                "phase": "delivery",
                "request_id": None,
                "remote_invocation_id": None,
            },
            "host_key": "codex",
            "model": None,
            "launch": {
                "instructions": "Deliver",
                "prompt": "Run",
                "output_schema": {"type": "object"},
                "sandbox": "workspace-write",
                "provider": None,
                "profile": None,
                "model_reasoning_effort": None,
                "native_settings": None,
                "resume_thread_id": None,
                "candidate": None,
            },
        }
    )
    with pytest.raises(jsonschema.ValidationError):
        poll_validator.validate({"state": "idle", "needs_attention": False, "launch": None})
    with pytest.raises(jsonschema.ValidationError):
        poll_validator.validate({"state": "launch", "needs_attention": False})

    # 2. All /api/v1/auth/* JSON routes expose concrete response schemas (never bare object/unknown)
    expected_auth_routes = {
        ("/api/v1/auth/ui-token", "get"): "UiTokenResponse",
        ("/api/v1/auth/register", "post"): "AuthRegisterResponse",
        ("/api/v1/auth/login", "post"): "AuthSessionResponse",
        ("/api/v1/auth/resend", "post"): "AuthResendResponse",
        ("/api/v1/auth/recover", "post"): "AuthRecoverResponse",
        ("/api/v1/auth/verify", "post"): "AuthVerifyResponse",
        ("/api/v1/auth/session", "get"): "AuthSessionResponse",
        ("/api/v1/auth/refresh", "post"): "AuthRefreshResponse",
        ("/api/v1/auth/logout", "post"): "AuthLogoutResponse",
        ("/api/v1/auth/password", "post"): "AuthPasswordResetResponse",
    }
    for (route, method), schema_name in expected_auth_routes.items():
        schema_ref = paths[route][method]["responses"]["200"]["content"]["application/json"][
            "schema"
        ]
        assert schema_ref == {"$ref": f"#/components/schemas/{schema_name}"}
        assert schema_name in schemas

    # 3. POST /api/v1/projects/{project_id}/files/upload exposes ProjectFileUploadEnvelopeOut
    upload_ref = paths["/api/v1/projects/{project_id}/files/upload"]["post"]["responses"]["200"][
        "content"
    ]["application/json"]["schema"]
    assert upload_ref == {"$ref": "#/components/schemas/ProjectFileUploadEnvelopeOut"}
    assert "ProjectFileUploadEnvelopeOut" in schemas
    assert "FileUploadOut" in schemas
    assert {"artifact", "artifact_id", "download_uri", "sha256", "bytes", "replayed"} <= set(
        schemas["FileUploadOut"]["properties"]
    )

    # 4. Newly exported tracker/runPlan/plugin/project/artifact operation schemas
    for name in (
        "TrackerCreateTaskInput",
        "TrackerStartDeliveryInput",
        "TrackerRejectTaskInput",
        "RunPlanAbortInput",
        "RunPlanAbortOut",
        "PluginEnableInput",
        "PluginDisableInput",
        "PluginListInput",
        "ProjectCreateInput",
        "ArtifactCreateInput",
        "ArtifactOut",
    ):
        assert name in schemas, f"Missing exported operation schema: {name}"

    # 5. Generated ui/src/api.ts stays in parity with the exported schemas
    api_ts = (REPO_ROOT / "ui" / "src" / "api.ts").read_text(encoding="utf-8")
    for exported_type in (
        "SchemaAuthSessionResponse",
        "SchemaAuthRefreshResponse",
        "SchemaAuthLogoutResponse",
        "SchemaProjectFileUploadEnvelopeOut",
        "SchemaFileUploadOut",
        "SchemaLocalRuntimeConnectionStatusOut",
        "SchemaLocalRuntimeListOut",
        "SchemaLocalRuntimePollOut",
        "SchemaTrackerRejectTaskInput",
        "SchemaTrackerStartDeliveryInput",
    ):
        assert f"export type {exported_type} =" in api_ts


@pytest.mark.asyncio
async def test_local_runtime_output_models_validate_and_avoid_list_n_plus_one() -> None:
    session, settings, project_id, principal = _make_server_session()
    try:
        registry = build_operation_registry()
        expected_models: dict[str, type[BaseModel]] = {
            "localRuntime.authorize": LocalRuntimeAuthorizeOut,
            "localRuntime.list": LocalRuntimeListOut,
            "localRuntime.status": LocalRuntimeConnectionStatusOut,
            "localRuntime.revoke": LocalRuntimeRevokeOut,
            "localRuntime.reconcile": LocalRuntimeReconcileOut,
            "localRuntime.poll": LocalRuntimePollOut,
            "localRuntime.report": LocalRuntimeReportOut,
        }
        for op_name, model_cls in expected_models.items():
            assert registry.get(op_name).output_model is model_cls

        exchange = InvocationExchange()
        owner_ctx = MCPContext(
            session=session,
            request_id="s3-owner",
            project_id=project_id,
            principal=principal,
            extras={
                "settings": settings,
                "local_invocations": exchange,
                "auth_scope": "verified-user",
            },
        )
        runtime_ctx = MCPContext(
            session=session,
            request_id="s3-runtime",
            project_id=project_id,
            principal=principal,
            extras={
                "settings": settings,
                "local_invocations": exchange,
                "auth_scope": "local-runtime",
            },
        )
        emitter = ProgressEmitter(None, None)

        # Authorize two connections
        auth1 = await authorize(ConnectionInput(project_id=project_id), owner_ctx, emitter)
        auth2 = await authorize(ConnectionInput(project_id=project_id), owner_ctx, emitter)
        assert isinstance(auth1, LocalRuntimeAuthorizeOut)
        assert auth1.credential.startswith("stackos_runtime_")
        assert isinstance(auth2, LocalRuntimeAuthorizeOut)

        # list_connections must NOT trigger per-row repo.owned() N+1 queries
        with patch.object(
            LocalRuntimeConnectionRepository,
            "owned",
            side_effect=AssertionError("list_connections must use list_rows without N+1 owned()"),
        ):
            listed = await list_connections(
                ConnectionInput(project_id=project_id), owner_ctx, emitter
            )
        assert isinstance(listed, LocalRuntimeListOut)
        assert len(listed.items) == 2

        # status
        st = await status(
            ConnectionRefInput(project_id=project_id, connection_id=auth1.connection_id),
            owner_ctx,
            emitter,
        )
        assert isinstance(st, LocalRuntimeConnectionStatusOut)
        assert st.connection_id == auth1.connection_id

        # poll idle
        idle_poll = await poll(
            PollInput(project_id=project_id, connection_id=auth1.connection_id),
            runtime_ctx,
            emitter,
        )
        assert isinstance(idle_poll, LocalRuntimePollIdleOut)
        assert idle_poll.model_dump(mode="json") == {"state": "idle", "needs_attention": False}
        LocalRuntimePollOut.model_validate(idle_poll.model_dump(mode="json"))

        # offer an invocation and verify poll launch validates strictly as InvocationCommand
        row = LocalRuntimeConnectionRepository(session).owned(project_id, auth1.connection_id)
        scope = AgentExecutionScope(
            project_id=project_id,
            task_key="s3-task",
            ticket_key="s3-ticket",
            phase="delivery",
            attempt=1,
            agent="delivery",
        )
        call = ActiveInvocation(
            invocation_id="inv-s3-1",
            host_key="codex",
            model=None,
            started_at="2026-12-10T00:00:00Z",
            scope=scope,
            process_control=ManagedProcessControl(),
        )
        launch = NativeLaunch(
            instructions="Deliver the ticket.",
            prompt="Run checks.",
            output_schema={"type": "object"},
        )
        exchange.offer(row, call, launch)
        launch_poll = await poll(
            PollInput(project_id=project_id, connection_id=auth1.connection_id),
            runtime_ctx,
            emitter,
        )
        assert isinstance(launch_poll, LocalRuntimePollLaunchOut)
        assert isinstance(launch_poll, InvocationCommand)
        launch_dumped = launch_poll.model_dump(mode="json")
        assert "attempt" not in launch_dumped
        assert launch_dumped["model"] is None
        parsed_cmd = InvocationCommand.model_validate(launch_dumped)
        assert parsed_cmd.invocation_id == "inv-s3-1"

        # presence poll while dispatched returns LocalRuntimePollStatusOut without extra keys
        status_poll = await poll(
            PollInput(
                project_id=project_id,
                connection_id=auth1.connection_id,
                invocation_id="inv-s3-1",
            ),
            runtime_ctx,
            emitter,
        )
        assert isinstance(status_poll, LocalRuntimePollStatusOut)
        status_dumped = status_poll.model_dump(mode="json")
        assert status_dumped["state"] == "dispatched"
        assert "launch" not in status_dumped
        assert "attempt" not in status_dumped

        # cancelled dispatched poll with matching invocation_id returns LocalRuntimePollStopOut
        call.cancelled.set()
        stop_poll = await poll(
            PollInput(
                project_id=project_id,
                connection_id=auth1.connection_id,
                invocation_id="inv-s3-1",
            ),
            runtime_ctx,
            emitter,
        )
        assert isinstance(stop_poll, LocalRuntimePollStopOut)
        assert stop_poll.model_dump(mode="json") == {
            "state": "stop",
            "needs_attention": True,
            "invocation_id": "inv-s3-1",
            "attempt": 1,
        }
        call.cancelled.clear()

        # report unknown so we can also validate reconcile
        rep = await report(
            ReportInput(
                project_id=project_id,
                connection_id=auth1.connection_id,
                report=InvocationReport(
                    invocation_id="inv-s3-1",
                    attempt=1,
                    state="unknown",
                ),
            ),
            runtime_ctx,
            emitter,
        )
        assert isinstance(rep, LocalRuntimeReportOut)
        assert rep.state == "unknown"
        assert rep.replayed is False

        # Set up stopped uncertain task metadata for reconcile validation
        TrackerRepository(session).create_task(
            project_id=project_id,
            key="s3-task",
            title="S3 task",
            metadata_json={
                "delivery": {
                    "connection_id": auth1.connection_id,
                    "handoff_id": "handoff-s3-1",
                    "uncertain_invocation": "inv-s3-1",
                    "status": "stopped",
                    "needs_attention": True,
                }
            },
        )
        call.finished = True
        rec = await reconcile(
            ReconcileInput(
                project_id=project_id,
                connection_id=auth1.connection_id,
                task_key="s3-task",
                handoff_id="handoff-s3-1",
                invocation_id="inv-s3-1",
                confirmed_stopped=True,
                outcome_note="Confirmed stopped locally.",
            ),
            owner_ctx,
            emitter,
        )
        assert isinstance(rec, LocalRuntimeReconcileOut)
        assert rec.reconciled is True

        # revoke
        rev = await revoke(
            ConnectionRefInput(project_id=project_id, connection_id=auth1.connection_id),
            owner_ctx,
            emitter,
        )
        assert isinstance(rev, LocalRuntimeRevokeOut)
        assert rev.status == "revoked"
    finally:
        session.close()


def test_native_agent_runner_accepts_command_directly_without_reparse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    info = root.stat()
    state_dir = tmp_path / "state"
    state_dir.mkdir(mode=0o700)
    store = LocalConnectionStore(state_dir)
    binding = LocalBinding(
        server_url=SERVER_ORIGIN,
        environment_id="s3-env",
        user_id="user-1",
        project_id=1,
        connection_id=str(uuid4()),
        credential="stackos_runtime_secret",  # type: ignore[arg-type]
        root=str(root.resolve()),
        root_device=info.st_dev,
        root_inode=info.st_ino,
    )
    with store.mutation():
        store.replace([binding])

    cmd = InvocationCommand(
        invocation_id="inv-no-reparse",
        scope=AgentExecutionScope(
            project_id=1,
            task_key="s3-task",
            ticket_key="s3-ticket",
            phase="delivery",
            attempt=1,
            agent="delivery",
        ),
        state="launch",
        needs_attention=False,
        host_key="codex",
        model=None,
        launch=NativeLaunch(instructions="Do work", prompt="Now", output_schema={"type": "object"}),
    )

    monkeypatch.setattr("stackos.local_runtime.native.check_codex_source", lambda *_a, **_k: {})
    monkeypatch.setattr(
        "stackos.local_runtime.native.hosts.run_agent",
        lambda *_a, **_k: AgentRunResult(0, "thread-1", {"status": "success"}),
    )

    runner = NativeAgentRunner(store)
    assert runner.accepts_invocation_command is True

    # Passing an already-validated InvocationCommand must not re-run model_validate
    with patch.object(
        InvocationCommand,
        "model_validate",
        side_effect=AssertionError("unexpected serialize-then-reparse"),
    ):
        res_direct = runner(cmd, root, binding)
    assert res_direct.ok
    assert res_direct.thread_id == "thread-1"

    # Dict callers (existing unit tests) continue to work seamlessly
    res_dict = runner(cmd.model_dump(), root, binding)
    assert res_dict.ok
    assert res_dict.thread_id == "thread-1"

    # OutboundWorker passes InvocationCommand directly to NativeAgentRunner (no model_dump hop)
    received: list[object] = []

    class TrackingRunner(NativeAgentRunner):
        def __call__(self, request, root_path, bnd):  # type: ignore[override]
            received.append(request)
            return AgentRunResult(0, "thread-2", {"status": "success"})

    poll_calls = 0

    class FakeClient:
        def post(self, url: str, **_kwargs: object) -> SimpleNamespace:
            nonlocal poll_calls
            if url.endswith("localRuntime.status/call"):
                return SimpleNamespace(
                    status_code=200,
                    json=lambda: {
                        "server_url": binding.server_url,
                        "environment_id": binding.environment_id,
                        "user_id": binding.user_id,
                        "project_id": binding.project_id,
                        "connection_id": binding.connection_id,
                        "status": "authorized",
                    },
                )
            if url.endswith("localRuntime.poll/call"):
                poll_calls += 1
                return SimpleNamespace(status_code=200, json=lambda: cmd.model_dump(mode="json"))
            if url.endswith("localRuntime.report/call"):
                return SimpleNamespace(
                    status_code=200,
                    json=lambda: {
                        "invocation_id": cmd.invocation_id,
                        "state": "completed",
                        "replayed": False,
                    },
                )
            raise AssertionError(url)

    worker = OutboundWorker(FakeClient(), store, TrackingRunner(store), binding=binding)
    outcome = worker.exchange_once()
    assert outcome["state"] == "completed"
    assert len(received) == 1
    assert isinstance(received[0], InvocationCommand)
    # Smoke-check NativeResult compatibility
    assert (
        NativeResult(exit_code=0, thread_id="thread-2", result={"status": "success"})
        .host_result()
        .ok
    )


@pytest.mark.asyncio
async def test_tracker_reject_task_server_admission_actor_override_and_manual_cancellation() -> (
    None
):
    assert "tracker.rejectTask" in PROJECT_SCOPED_OPERATIONS
    assert resolve_server_access_policy("tracker.rejectTask").mode == "project_scoped"

    session, settings, project_id, principal = _make_server_session()
    expected_actor = f"server-user:{principal.environment_id}:{principal.user_id}"
    control = ManagedProcessControl()
    stopped_called = False

    def fake_stop(_timeout: float) -> str:
        nonlocal stopped_called
        stopped_called = True
        return "stopped"

    control.delegate_stop(fake_stop)
    invocation = ActiveInvocation(
        invocation_id="inv-manual-reject",
        host_key="codex",
        model=None,
        started_at="2026-12-10T00:00:00Z",
        scope=AgentExecutionScope(
            project_id=project_id,
            task_key="manual-active",
            ticket_key="manual-active-t1",
            phase="delivery",
            attempt=1,
            agent="delivery",
        ),
        process_control=control,
    )
    with host_mcp_service._active_invocations_lock:
        host_mcp_service._active_invocations[invocation.invocation_id] = invocation
    try:
        repo = TrackerRepository(session)
        repo.create_task(
            project_id=project_id,
            key="manual-active",
            title="Manual active delivery",
            status="in-progress",
            metadata_json={
                "delivery": {
                    "status": "running",
                    "handoff_id": "handoff-manual-1",
                    "slot_reserved": True,
                }
            },
        )
        invocation.retired.set()
        ctx = MCPContext(
            session=session,
            request_id="s3-reject",
            project_id=project_id,
            principal=principal,
            extras={"settings": settings, "auth_scope": "verified-user"},
        )
        res = await tracker_reject_task(
            TrackerRejectTaskInput(
                project_id=project_id,
                task_key="manual-active",
                reason="Operator rejected active manual task.",
                actor="spoofed-actor",
            ),
            ctx,
            ProgressEmitter(None, None),
        )
        assert res.data.task is not None
        assert res.data.task.status == TrackerItemStatus.ABORTED.value
        assert stopped_called is True
        assert invocation.cancelled.is_set()

        session.expire_all()
        revs = session.exec(
            select(TrackerRevision).where(
                TrackerRevision.project_id == project_id,
                TrackerRevision.entity_key == "manual-active",
                TrackerRevision.change_kind == "reject",
            )
        ).all()
        assert len(revs) == 1
        assert revs[0].actor == expected_actor
        assert revs[0].actor != "spoofed-actor"

        refreshed = repo.get(
            project_id=project_id, task_key="manual-active", include_graph=False
        ).tasks[0]
        assert refreshed.metadata_json is not None
        assert refreshed.metadata_json["rejected_by"] == expected_actor
        assert refreshed.metadata_json["delivery"]["status"] == "stopped"
        assert refreshed.metadata_json["delivery"]["slot_reserved"] is False
    finally:
        with host_mcp_service._active_invocations_lock:
            host_mcp_service._active_invocations.pop(invocation.invocation_id, None)
        session.close()


def test_local_runtime_uses_public_delivery_collaborators_without_private_imports() -> None:
    runtime_dir = REPO_ROOT / "stackos" / "local_runtime"
    delivery_imports: dict[str, list[tuple[str, str]]] = {}
    for path in sorted(runtime_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module == "stackos.task_delivery" or node.module.startswith(
                    "stackos.task_delivery."
                ):
                    raise AssertionError(
                        f"{path.name} must import public stackos.delivery collaborators, "
                        f"not {node.module}"
                    )
                if node.module == "stackos.delivery" or node.module.startswith("stackos.delivery."):
                    for alias in node.names:
                        assert not alias.name.startswith("_"), (
                            f"{path.name} imported private {alias.name} from {node.module}"
                        )
                        delivery_imports.setdefault(path.name, []).append((node.module, alias.name))

    assert ("stackos.delivery.worktree", "candidate_commit") in delivery_imports["native.py"]
    assert ("stackos.delivery.worktree", "baseline") in delivery_imports["source.py"]
    assert ("stackos.delivery.worktree", "candidate_commit") in delivery_imports["source.py"]
    assert ("stackos.delivery.worktree", "run_git") in delivery_imports["source.py"]


def test_target_modules_have_complete_annotations_and_linked_delivery_guide() -> None:
    target_paths = (
        sorted((REPO_ROOT / "stackos" / "local_runtime").glob("*.py"))
        + sorted((REPO_ROOT / "stackos" / "delivery").glob("*.py"))
        + [
            REPO_ROOT / "stackos" / "operations" / "local_runtime.py",
            REPO_ROOT / "stackos" / "api" / "auth.py",
        ]
    )
    untyped: list[str] = []
    for path in target_paths:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                args = node.args.posonlyargs + node.args.args + node.args.kwonlyargs
                missing_args = [
                    a.arg for a in args if a.arg not in ("self", "cls") and a.annotation is None
                ]
                if node.args.vararg and node.args.vararg.annotation is None:
                    missing_args.append("*" + node.args.vararg.arg)
                if node.args.kwarg and node.args.kwarg.annotation is None:
                    missing_args.append("**" + node.args.kwarg.arg)
                if missing_args or node.returns is None:
                    untyped.append(
                        f"{path.relative_to(REPO_ROOT)}:{node.lineno} {node.name} "
                        f"(args={missing_args}, missing_return={node.returns is None})"
                    )
    assert untyped == []
    assert (REPO_ROOT / "stackos" / "delivery" / "AGENTS.md").is_file()
    assert "stackos/delivery/AGENTS.md" in (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_tracker_reject_task_queued_prelaunch_connected_manual_task_is_state_only() -> None:
    from stackos.delivery.connected import connection_execution_state
    from stackos.task_delivery import reject_manual_task_delivery

    session, settings, project_id, principal = _make_server_session()
    try:
        exchange = InvocationExchange()
        conn_repo = LocalRuntimeConnectionRepository(session)
        authorized = conn_repo.authorize(project_id, settings.server_url)
        conn_id = authorized["connection_id"]
        conn_row = conn_repo.owned(project_id, conn_id)

        repo = TrackerRepository(session)
        repo.create_task(
            project_id=project_id,
            key="manual-queued-connected",
            title="Queued pre-launch connected manual task",
            status="in-progress",
            metadata_json={
                "delivery": {
                    "connection_id": conn_id,
                    "handoff_id": "handoff-queued-1",
                    "status": "queued",
                    "slot_reserved": True,
                }
            },
        )
        repo.create_ticket(
            project_id=project_id,
            task_key="manual-queued-connected",
            key="manual-queued-t1",
            title="Unlaunched ticket",
        )

        ctx = MCPContext(
            session=session,
            request_id="s3-reject-queued-connected",
            project_id=project_id,
            principal=principal,
            extras={"settings": settings, "auth_scope": "verified-user"},
        )
        res = await tracker_reject_task(
            TrackerRejectTaskInput(
                project_id=project_id,
                task_key="manual-queued-connected",
                reason="Operator cancelled before launch.",
            ),
            ctx,
            ProgressEmitter(None, None),
        )
        assert res.data.task is not None
        assert res.data.task.status == TrackerItemStatus.ABORTED.value

        session.expire_all()
        refreshed = repo.get(
            project_id=project_id, task_key="manual-queued-connected", include_graph=False
        ).tasks[0]
        assert refreshed.metadata_json is not None
        delivery = refreshed.metadata_json["delivery"]
        assert delivery["status"] == "stopped"
        assert delivery["slot_reserved"] is False
        assert delivery["needs_attention"] is False
        assert delivery["cancellation"] == {
            "status": "state_only",
            "invocation_count": 0,
            "stopped_count": 0,
            "prevented_count": 0,
            "external_sessions_terminated": False,
        }
        assert connection_execution_state(session, conn_row, exchange)["unresolved_tasks"] == []

        # Direct reject_manual_task_delivery helper mirrors the exact same state_only outcome.
        repo.create_task(
            project_id=project_id,
            key="manual-queued-connected-direct",
            title="Queued pre-launch connected manual task (direct)",
            status="in-progress",
            metadata_json={
                "delivery": {
                    "connection_id": conn_id,
                    "handoff_id": "handoff-queued-2",
                    "status": "queued",
                    "slot_reserved": True,
                }
            },
        )
        reject_manual_task_delivery(
            session,
            project_id=project_id,
            task_key="manual-queued-connected-direct",
            reason="Direct helper pre-launch rejection.",
        )
        session.expire_all()
        direct_task = repo.get(
            project_id=project_id,
            task_key="manual-queued-connected-direct",
            include_graph=False,
        ).tasks[0]
        assert direct_task.metadata_json is not None
        direct_delivery = direct_task.metadata_json["delivery"]
        assert direct_delivery["needs_attention"] is False
        assert direct_delivery["cancellation"]["status"] == "state_only"
        assert connection_execution_state(session, conn_row, exchange)["unresolved_tasks"] == []
    finally:
        session.close()


def test_delivery_worktree_candidate_commit_honors_facade_monkeypatches(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from stackos import task_delivery
    from stackos.delivery import worktree

    sha = "a" * 40
    head_calls: list[str] = []

    def fake_git(_project_dir: str, *args: str, strip: bool = True) -> str:
        if args[:2] == ("rev-parse", "--verify"):
            return sha
        return ""

    def fake_head(project_dir: str) -> str:
        head_calls.append(project_dir)
        return sha

    monkeypatch.setattr(task_delivery, "_git", fake_git)
    monkeypatch.setattr(task_delivery, "_committed_head", fake_head)

    assert task_delivery._candidate_commit("/tmp/repo-facade", sha, None) == sha
    assert worktree.candidate_commit("/tmp/repo-direct", sha, None) == sha
    assert head_calls == ["/tmp/repo-facade", "/tmp/repo-direct"]

    # Public facade attribute monkeypatch is also honored when legacy alias is untouched.
    monkeypatch.undo()
    public_calls: list[str] = []

    def fake_public_head(project_dir: str) -> str:
        public_calls.append(project_dir)
        return sha

    monkeypatch.setattr(task_delivery, "run_git", fake_git)
    monkeypatch.setattr(task_delivery, "committed_head", fake_public_head)
    assert worktree.candidate_commit("/tmp/repo-public", sha, None) == sha
    assert public_calls == ["/tmp/repo-public"]
