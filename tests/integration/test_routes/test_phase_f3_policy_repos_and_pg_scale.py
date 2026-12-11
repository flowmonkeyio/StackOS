"""Phase F3 verification suite: declarative ServerAccessPolicy, repo purity, and PG scale."""

from __future__ import annotations

import ast
import asyncio
import inspect
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event
from sqlmodel import Session, SQLModel, select

from stackos.api import auth_providers as auth_providers_api
from stackos.api import files as files_api
from stackos.api.deps import get_settings
from stackos.auth import ServerAuth, UserPrincipal
from stackos.auth_providers import AuthRepository
from stackos.auth_providers.repository.resolution import (
    _MAX_OAUTH_REFRESH_LOCKS,
    CredentialResolutionMixin,
    _get_oauth_refresh_lock,
)
from stackos.communications.profiles import (
    communication_profile_account_uses,
    validate_communication_profile_ingress_ownership,
)
from stackos.config import Settings
from stackos.crypto.aes_gcm import configure_seed_path
from stackos.crypto.seed import ensure_seed_file
from stackos.db.connection import make_engine, make_memory_engine, stamp_server_engine
from stackos.db.models import (
    Artifact,
    Credential,
    CredentialAccount,
    IdempotencyKey,
    IntegrationCredential,
    Project,
    ProjectCredential,
    Run,
    RunKind,
    RunStatus,
    RunStep,
    RunStepStatus,
    TrackerItemStatus,
    TrackerTask,
)
from stackos.delivery import capacity as delivery_capacity_mod
from stackos.delivery.capacity import (
    _delivery_admission_lock_key,
    continue_delivery,
    delivery_capacity,
    lock_delivery_admission,
    lock_tenant_delivery_admission,
    reserve_delivery,
)
from stackos.execution_context import ExecutionContext
from stackos.integrations._rate_limit import _MAX_BUCKETS, _buckets, get_bucket, reset_buckets
from stackos.local_runtime import server_session as runtime_server_session
from stackos.local_runtime.server_session import (
    _MAX_POOLED_HTTP_CLIENTS,
    ServerSession,
    close_http_client_pool,
)
from stackos.mcp.context import build_context
from stackos.mcp.contract import MCPInput
from stackos.mcp.dispatcher import MCPDispatcher
from stackos.mcp.errors import ToolNotGrantedError
from stackos.mcp.streaming import ProgressEmitter
from stackos.mcp.tool_registry import ToolRegistry, ToolSpec
from stackos.operations.access_policy import (
    SERVER_ACCESS_POLICIES,
    OperationAccessEvaluator,
    ServerAccessPolicy,
    validate_registry_server_access_policies,
)
from stackos.operations.dispatcher import OperationDispatcher
from stackos.operations.handlers.cost import CostQueryAllInput, _cost_query_all
from stackos.operations.registry import OperationRegistry, build_operation_registry
from stackos.operations.spec import OperationSpec, OperationSurface, OperationSurfaces
from stackos.project_cleanup import ProjectCleanupService
from stackos.repositories.base import (
    BudgetExceededError,
    ConflictError,
    NotFoundError,
    ValidationError,
)
from stackos.repositories.plugins import PluginRepository
from stackos.repositories.projects import (
    IntegrationBudgetRepository,
    ProjectRepository,
    ScheduledJobRepository,
)
from stackos.repositories.resources import ArtifactRepository, ResourceRepository
from stackos.repositories.runs import IdempotencyKeyRepository
from stackos.repositories.task_capacity import TaskCapacityRepository
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.tracker.mutations import _tracker_project_lock_key
from stackos.repositories.user_sessions import UserSessionRepository
from stackos.server import (
    SESSION_EXPIRY_REAPER_JOB_ID,
    _server_url_hosts_and_origins,
    create_app,
    reap_expired_user_sessions,
)

REPO_ROOT = Path(__file__).resolve().parents[3]


def _make_db_engine(tmp_path: Path, *, env_id: str | None = None) -> Any:
    seed_path = tmp_path / "seed.bin"
    ensure_seed_file(seed_path)
    configure_seed_path(seed_path)
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    if env_id is not None:
        stamp_server_engine(engine, environment_id=env_id)
    return engine


def _server_settings(
    tmp_path: Path,
    *,
    env_id: str = "f3-env",
    server_url: str = "https://app.stackos.example:8443",
    db_path: Path | None = None,
) -> Settings:
    base = Settings(data_dir=tmp_path / "data", state_dir=tmp_path / "state")
    update: dict[str, Any] = {
        "process_role": "server",
        "environment_id": env_id,
        "server_url": server_url,
        "supabase_url": "https://auth.stackos.example",
        "supabase_anon_key": SecretStr("synthetic-anon"),
    }
    if db_path is not None:
        update["db_path"] = db_path
    return base.model_copy(update=update)


def _user_ctx(
    session: Session,
    *,
    user_id: str,
    environment_id: str = "f3-env",
) -> ExecutionContext:
    return ExecutionContext.for_verified_user(
        user_id=user_id,
        environment_id=environment_id,
        surface="rest",
    ).with_session(session)


def _sys_ctx(
    session: Session,
    *,
    environment_id: str = "f3-env",
    purpose: str = "f3_test",
) -> ExecutionContext:
    return ExecutionContext.for_system(
        purpose=purpose,
        process_role="server",
        environment_id=environment_id,
    ).with_session(session)


# ---------------------------------------------------------------------------
# 1. Inline Declarative ServerAccessPolicy, Pure Evaluator & Layer Invariants
# ---------------------------------------------------------------------------


def test_inline_server_access_completeness_and_ast_layer_invariants() -> None:
    registry = build_operation_registry()
    validate_registry_server_access_policies(registry)
    specs = registry.all()
    assert specs
    for spec in specs:
        assert spec.server_access is not None, f"{spec.name} missing inline server_access"
        assert spec.server_access == SERVER_ACCESS_POLICIES[spec.name]

    # OperationAccessEvaluator must NEVER branch on operation name.
    policy_tree = ast.parse(
        (REPO_ROOT / "stackos" / "operations" / "access_policy.py").read_text(encoding="utf-8")
    )
    evaluator_cls = next(
        node
        for node in policy_tree.body
        if isinstance(node, ast.ClassDef) and node.name == "OperationAccessEvaluator"
    )
    name_comparisons: list[str] = []
    for node in ast.walk(evaluator_cls):
        if isinstance(node, ast.Compare):
            if isinstance(node.left, ast.Name) and node.left.id == "name":
                name_comparisons.append(ast.unparse(node))
            for comp in node.comparators:
                if isinstance(comp, ast.Name) and comp.id == "name":
                    name_comparisons.append(ast.unparse(node))
    assert name_comparisons == []

    # Zero stackos.mcp.tools imports inside stackos/operations/**.
    mcp_tool_imports: list[str] = []
    for path in sorted((REPO_ROOT / "stackos" / "operations").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module and "mcp.tools" in node.module:
                mcp_tool_imports.append(f"{path}:{node.module}")
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if "mcp.tools" in alias.name:
                        mcp_tool_imports.append(f"{path}:{alias.name}")
    assert mcp_tool_imports == []

    # Zero LOCK TABLE tracker_tasks anywhere in stackos/**.
    table_locks = [
        str(path)
        for path in sorted((REPO_ROOT / "stackos").rglob("*.py"))
        if "LOCK TABLE tracker_tasks" in path.read_text(encoding="utf-8")
    ]
    assert table_locks == []

    # Zero Repository(ctx.session) unwraps anywhere in stackos/**.
    raw_repo_session_calls: list[str] = []
    for path in sorted((REPO_ROOT / "stackos").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id.endswith("Repository")
                and node.args
                and isinstance(node.args[0], ast.Attribute)
                and isinstance(node.args[0].value, ast.Name)
                and node.args[0].value.id == "ctx"
                and node.args[0].attr == "session"
            ):
                raw_repo_session_calls.append(f"{path}:{node.lineno}:{ast.unparse(node)}")
    assert raw_repo_session_calls == []


def test_pure_policy_field_evaluator_honors_custom_operation_names(tmp_path: Path) -> None:
    class _EmptyInput(MCPInput):
        project_id: int | None = None

    async def _noop(_inp: Any, _ctx: Any, _emit: Any) -> dict[str, Any]:
        return {}

    custom_registry = OperationRegistry()
    custom_registry.register(
        OperationSpec(
            name="custom.pluginSwitch",
            summary="Custom plugin toggle",
            input_model=_EmptyInput,
            output_model=dict,
            handler=_noop,
            surfaces=OperationSurfaces(rest=OperationSurface(enabled=True)),
            purpose="Test preflight_plugin_activation field without hardcoded names",
            server_access=ServerAccessPolicy(
                mode="direct_owner_only",
                forbid_run_token=True,
                require_direct_rest=True,
                forbid_repo_root=True,
                preflight_plugin_activation=True,
                direct_owner_subject="custom plugin switch",
            ),
        )
    )
    custom_registry.register(
        OperationSpec(
            name="custom.contentEdit",
            summary="Custom server-only direct-owner edit",
            input_model=_EmptyInput,
            output_model=dict,
            handler=_noop,
            surfaces=OperationSurfaces(rest=OperationSurface(enabled=True)),
            purpose="Test server_only_direct_owner field without hardcoded names",
            server_access=ServerAccessPolicy(
                mode="direct_owner_only",
                forbid_run_token=True,
                require_direct_rest=True,
                server_only_direct_owner=True,
                direct_owner_subject="custom content",
            ),
        )
    )

    evaluator = OperationAccessEvaluator(custom_registry)
    engine = _make_db_engine(tmp_path, env_id="f3-env")
    settings = _server_settings(tmp_path, env_id="f3-env")

    with Session(engine) as session:
        ctx = _user_ctx(session, user_id=str(uuid4()))
        with pytest.raises(
            ToolNotGrantedError,
            match=(
                "custom plugin switch requires direct verified owner authority without a run token"
            ),
        ):
            evaluator.preflight_raw_arguments(
                "custom.pluginSwitch",
                {"project_id": 1, "run_token": "tok"},
                session_or_ctx=ctx,
                settings=settings,
            )

        standalone_engine = _make_db_engine(tmp_path / "standalone")
        with Session(standalone_engine) as standalone_session:
            mcp_ctx = build_context({}, standalone_session)
            with pytest.raises(
                ToolNotGrantedError,
                match="custom content requires direct verified owner authority",
            ):
                evaluator.authorize_call_context("custom.contentEdit", mcp_ctx)


# ---------------------------------------------------------------------------
# 2. All auth_providers.py Routes Require & Forward Server Settings + Files Router
# ---------------------------------------------------------------------------


def test_auth_providers_dispatch_requires_settings_and_enforces_server_mode(
    api: TestClient,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sig = inspect.signature(auth_providers_api._dispatch_auth_operation)
    assert sig.parameters["settings"].kind is inspect.Parameter.KEYWORD_ONLY
    assert sig.parameters["settings"].default is inspect.Parameter.empty

    # Verify via AST that every call to _dispatch_auth_operation passes settings=.
    tree = ast.parse(
        (REPO_ROOT / "stackos" / "api" / "auth_providers.py").read_text(encoding="utf-8")
    )
    dispatch_calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "_dispatch_auth_operation"
    ]
    assert len(dispatch_calls) >= 12
    for call in dispatch_calls:
        assert any(kw.arg == "settings" for kw in call.keywords)

    origin = "http://127.0.0.1:18640"
    selected = settings.model_copy(
        update={
            "process_role": "server",
            "environment_id": "f3-auth-env",
            "server_url": origin,
            "supabase_url": "http://127.0.0.1:18641",
            "supabase_anon_key": SecretStr("synthetic-anon"),
        }
    )
    api.app.state.settings = selected  # type: ignore[attr-defined]
    api.app.dependency_overrides[get_settings] = lambda: selected  # type: ignore[attr-defined]
    api.base_url = httpx.URL(origin)
    api.headers.clear()
    api.headers["Origin"] = origin
    user_id = str(uuid4())

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/user"):
            return httpx.Response(
                200,
                json={"id": user_id, "email_confirmed_at": "2026-12-01T00:00:00Z"},
            )
        return httpx.Response(
            200,
            json={"access_token": user_id, "refresh_token": f"refresh-{user_id}"},
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        "stackos.auth.httpx.AsyncClient",
        lambda **kw: original(**kw, transport=httpx.MockTransport(respond)),
    )
    login = api.post(
        "/api/v1/auth/login",
        json={"email": "owner@example.test", "password": "password-123"},
    )
    assert login.status_code == 200, login.text
    api.headers["X-CSRF-Token"] = login.json()["csrf_token"]

    seen_settings: list[Settings | None] = []
    from stackos.operations.dispatcher import OperationDispatcher

    orig_dispatch = OperationDispatcher.dispatch

    async def spy_dispatch(self: Any, *args: Any, **kwargs: Any) -> Any:
        seen_settings.append(kwargs.get("settings"))
        return await orig_dispatch(self, *args, **kwargs)

    monkeypatch.setattr(OperationDispatcher, "dispatch", spy_dispatch)

    p_res = api.post(
        "/api/v1/projects",
        json={"slug": "f3-auth-proj", "name": "F3 Auth", "domain": "f3.example.test"},
    )
    assert p_res.status_code == 201, p_res.text
    pid = p_res.json()["data"]["id"]

    # Admitted server account routes must reach OperationDispatcher with server settings.
    seen_settings.clear()
    admitted_routes = [
        ("GET", "/api/v1/auth/accounts", None),
        ("GET", f"/api/v1/projects/{pid}/connections/accounts", None),
        ("GET", "/api/v1/auth/accounts/cred_missing", None),
        ("PATCH", "/api/v1/auth/accounts/cred_missing", {"display_name": "Updated"}),
        ("POST", "/api/v1/auth/accounts/cred_missing/test", None),
        ("POST", "/api/v1/auth/accounts/cred_missing/revoke", None),
        ("POST", f"/api/v1/projects/{pid}/connections/accounts/cred_missing", None),
        ("DELETE", f"/api/v1/projects/{pid}/connections/accounts/cred_missing", None),
    ]
    for method, path, body in admitted_routes:
        before = len(seen_settings)
        api.request(method, path, json=body)
        assert len(seen_settings) == before + 1, f"{method} {path} did not dispatch"
        assert seen_settings[-1] is selected, f"{method} {path} omitted server settings"

    # Standalone-only auth routes fail closed in server mode with 403.
    for method, path, body in (
        ("GET", "/api/v1/auth/telegram/application", None),
        ("GET", f"/api/v1/projects/{pid}/connections/accounts/cred_missing/session", None),
        ("POST", f"/api/v1/projects/{pid}/connections/accounts/cred_missing/session/connect", None),
        (
            "POST",
            f"/api/v1/projects/{pid}/connections/accounts/cred_missing/session/disconnect",
            None,
        ),
        ("GET", "/api/v1/auth/accounts/cred_missing/authorization", None),
        (
            "POST",
            "/api/v1/auth/accounts/cred_missing/authorization",
            {"generation": 1, "answer": {}},
        ),
        ("DELETE", "/api/v1/auth/accounts/cred_missing/authorization?generation=1", None),
    ):
        resp = api.request(method, path, json=body)
        assert resp.status_code == 403, f"expected 403 for {method} {path}, got {resp.status_code}"

    # Extracted files router is mounted with exact OpenAPI paths.
    paths = {route.path for route in files_api.router.routes}
    assert "/api/v1/projects/{project_id}/files/{source}/{file_id}" in paths
    assert "/api/v1/projects/{project_id}/files/upload" in paths


# ---------------------------------------------------------------------------
# 3. MCPDispatcher Idempotency Rollback & Digest 409 + Artifact Upload Digest 409
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_mcp_dispatcher_idempotency_forget_rollback_and_digest_conflict(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("stackos.mcp.dispatcher.check_call_grant", lambda *_a, **_kw: None)
    engine = _make_db_engine(tmp_path)
    with Session(engine) as session:
        pid = (
            ProjectRepository(session)
            .create(slug="mcp-idem", name="MCP", domain="mcp.test")
            .data.id
        )

    class _WriteInput(MCPInput):
        project_id: int
        label: str

    calls = {"count": 0}

    async def _failing_write(inp: _WriteInput, ctx: Any, _emit: ProgressEmitter) -> dict[str, Any]:
        ctx.session.add(Project(slug=f"uncommitted-{inp.label}", name="Dirty", domain="dirty.test"))
        ctx.session.flush()
        raise ValidationError("simulated write failure")

    async def _ok_write(inp: _WriteInput, _ctx: Any, _emit: ProgressEmitter) -> dict[str, Any]:
        calls["count"] += 1
        return {"ok": True, "label": inp.label, "count": calls["count"]}

    registry = ToolRegistry()
    registry.register(
        ToolSpec(
            name="custom.failWrite",
            description="Failing write tool",
            input_model=_WriteInput,
            output_model=dict,
            handler=_failing_write,
            read_only=False,
        )
    )
    registry.register(
        ToolSpec(
            name="custom.okWrite",
            description="Successful write tool",
            input_model=_WriteInput,
            output_model=dict,
            handler=_ok_write,
            read_only=False,
        )
    )
    dispatcher = MCPDispatcher(registry, engine_resolver=lambda: engine)

    # 1) Failing write rolls back staged Project row AND deletes pending IdempotencyKey.
    failed = await dispatcher.dispatch(
        "custom.failWrite",
        {"project_id": pid, "label": "boom", "idempotency_key": "k-mcp-fail"},
    )
    assert failed.is_error is True
    with Session(engine) as session:
        assert (
            session.exec(select(Project).where(Project.slug == "uncommitted-boom")).first() is None
        )
        assert (
            session.exec(
                select(IdempotencyKey).where(IdempotencyKey.idempotency_key == "k-mcp-fail")
            ).first()
            is None
        )

    # 2) Successful write caches response, identical replay hits cache, changed payload returns 409.
    first = await dispatcher.dispatch(
        "custom.okWrite",
        {"project_id": pid, "label": "alpha", "idempotency_key": "k-mcp-ok"},
    )
    assert not first.is_error
    assert first.payload == {"ok": True, "label": "alpha", "count": 1}

    replay = await dispatcher.dispatch(
        "custom.okWrite",
        {"project_id": pid, "label": "alpha", "idempotency_key": "k-mcp-ok"},
    )
    assert not replay.is_error
    assert replay.payload == {"ok": True, "label": "alpha", "count": 1}
    assert calls["count"] == 1

    mismatch = await dispatcher.dispatch(
        "custom.okWrite",
        {"project_id": pid, "label": "beta", "idempotency_key": "k-mcp-ok"},
    )
    assert mismatch.is_error is True
    assert mismatch.payload["error"]["message"] == "ConflictError"
    assert mismatch.payload["error"]["data"].get("payload_mismatch") is True

    # Completed key must never be deleted by forget().
    with Session(engine) as session:
        IdempotencyKeyRepository(session).forget(
            project_id=pid, run_id=None, tool_name="custom.okWrite", key="k-mcp-ok"
        )
        assert (
            session.exec(
                select(IdempotencyKey).where(IdempotencyKey.idempotency_key == "k-mcp-ok")
            ).first()
            is not None
        )


def test_artifact_upload_delegates_idempotency_conflict_to_repository(tmp_path: Path) -> None:
    engine = _make_db_engine(tmp_path)
    asset_root = (tmp_path / "generated-assets").resolve()
    with Session(engine) as session:
        pid = (
            ProjectRepository(session)
            .create(slug="up-idem", name="Upload", domain="u.test")
            .data.id
        )
        upload_dir = asset_root / "projects" / str(pid) / "uploads"
        upload_dir.mkdir(parents=True, exist_ok=True)
        file_a = upload_dir / "a.txt"
        file_a.write_bytes(b"hello-a")
        payload_1, replayed_1 = ArtifactRepository(session).create_uploaded_file(
            asset_root=asset_root,
            path=file_a,
            project_id=pid,
            kind="document",
            uri=f"/generated-assets/projects/{pid}/uploads/a.txt",
            size_bytes=7,
            sha256="a" * 64,
            request_sha256="req-a" + "0" * 59,
            idempotency_key="upload-k1",
        )
        assert replayed_1 is False
        assert payload_1["data"]["replayed"] is False

        # Exact same request_sha256 replays cleanly.
        file_dup = upload_dir / "a-dup.txt"
        file_dup.write_bytes(b"hello-a")
        payload_2, replayed_2 = ArtifactRepository(session).create_uploaded_file(
            asset_root=asset_root,
            path=file_dup,
            project_id=pid,
            kind="document",
            uri=f"/generated-assets/projects/{pid}/uploads/a-dup.txt",
            size_bytes=7,
            sha256="a" * 64,
            request_sha256="req-a" + "0" * 59,
            idempotency_key="upload-k1",
        )
        assert replayed_2 is True
        assert payload_2["data"]["artifact_id"] == payload_1["data"]["artifact_id"]

        # Different request_sha256 raises 409 ConflictError from IdempotencyKeyRepository.
        file_b = upload_dir / "b.txt"
        file_b.write_bytes(b"hello-b")
        with pytest.raises(ConflictError, match="different request payload"):
            ArtifactRepository(session).create_uploaded_file(
                asset_root=asset_root,
                path=file_b,
                project_id=pid,
                kind="document",
                uri=f"/generated-assets/projects/{pid}/uploads/b.txt",
                size_bytes=7,
                sha256="b" * 64,
                request_sha256="req-b" + "0" * 59,
                idempotency_key="upload-k1",
            )


# ---------------------------------------------------------------------------
# 4. Session Reaper, Startup local_invocations, Tenant Repo Guards & TaskCapacity
# ---------------------------------------------------------------------------


def test_session_reaper_dead_lock_rows_removed_and_startup_scheduler_wiring(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert not hasattr(ServerAuth, "lock_rows")

    db_path = tmp_path / "server.db"
    server_settings = _server_settings(
        tmp_path,
        env_id="f3-reaper-env",
        server_url="https://app.stackos.example:8443",
        db_path=db_path,
    )
    from stackos.db.connection import make_engine

    sqlite_engine = make_engine(db_path)
    stamp_server_engine(sqlite_engine, environment_id="f3-reaper-env")
    monkeypatch.setattr("stackos.server.upgrade_to_head", lambda _settings: None)
    monkeypatch.setattr("stackos.server.make_settings_engine", lambda _settings: sqlite_engine)

    app = create_app(server_settings)
    with TestClient(app, base_url="https://app.stackos.example:8443") as client:
        # 1) scheduler.local_invocations is initialized immediately at startup.
        assert (
            app.state.scheduler.local_invocations
            is app.state.operation_services["local_invocations"]
        )
        # 2) Periodic session expiry reaper job is scheduled in server mode.
        assert app.state.scheduler.get_job(SESSION_EXPIRY_REAPER_JOB_ID) is not None

        # 3) Insert expired and live sessions; verify reap_expired_user_sessions reaps only expired.
        engine = app.state.engine
        with Session(engine) as session:
            sys_ctx = _sys_ctx(session, environment_id="f3-reaper-env")
            repo = UserSessionRepository(sys_ctx)
            now = int(time.time())
            repo.create(
                token_digest="expired-digest",
                environment_id="f3-reaper-env",
                server_origin="https://app.stackos.example:8443",
                user_id=str(uuid4()),
                csrf_digest="csrf-1",
                encrypted_payload=b"enc",
                nonce=b"0" * 12,
                expires_at=now - 60,
            )
            repo.create(
                token_digest="live-digest",
                environment_id="f3-reaper-env",
                server_origin="https://app.stackos.example:8443",
                user_id=str(uuid4()),
                csrf_digest="csrf-2",
                encrypted_payload=b"enc",
                nonce=b"1" * 12,
                expires_at=now + 3600,
            )

        deleted = reap_expired_user_sessions(engine, server_settings)
        assert deleted == 1
        assert reap_expired_user_sessions(engine, server_settings) == 0
        with Session(engine) as session:
            sys_ctx = _sys_ctx(session, environment_id="f3-reaper-env")
            repo = UserSessionRepository(sys_ctx)
            assert repo.get_by_digest("expired-digest") is None
            assert repo.get_by_digest("live-digest") is not None

        # 4) HostHeaderMiddleware & CORSMiddleware honor settings.server_url and X-CSRF-Token.
        ok_health = client.get(
            "/api/v1/health",
            headers={"Host": "app.stackos.example:8443"},
        )
        assert ok_health.status_code == 200

        bad_host = client.get(
            "/api/v1/health",
            headers={"Host": "evil.attacker.test"},
        )
        assert bad_host.status_code == 421

        preflight = client.options(
            "/api/v1/auth/session",
            headers={
                "Host": "app.stackos.example:8443",
                "Origin": "https://app.stackos.example:8443",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "x-csrf-token,x-trace-id,x-request-id",
            },
        )
        assert preflight.status_code == 200
        assert (
            preflight.headers["access-control-allow-origin"] == "https://app.stackos.example:8443"
        )
        allow_headers = preflight.headers["access-control-allow-headers"].lower()
        assert "x-csrf-token" in allow_headers
        assert "x-trace-id" in allow_headers
        assert "x-request-id" in allow_headers

        # Server mode must NOT include localhost http://{host}:{port} when server_url differs.
        assert _server_url_hosts_and_origins(server_settings) == (
            ("app.stackos.example",),
            ["https://app.stackos.example:8443"],
        )
        standalone_settings = Settings(data_dir=tmp_path / "sd", state_dir=tmp_path / "ss")
        assert _server_url_hosts_and_origins(standalone_settings) == (
            (),
            [f"http://{standalone_settings.host}:{standalone_settings.port}"],
        )
        local_origin_preflight = client.options(
            "/api/v1/auth/session",
            headers={
                "Host": "app.stackos.example:8443",
                "Origin": f"http://{server_settings.host}:{server_settings.port}",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert "access-control-allow-origin" not in local_origin_preflight.headers


def test_system_worker_and_task_capacity_tenant_isolation(tmp_path: Path) -> None:
    engine = _make_db_engine(tmp_path, env_id="env-a")
    u1, u2 = str(uuid4()), str(uuid4())

    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="env-a")
        p1 = ProjectRepository(ctx_u1).create(slug="cap-p1", name="P1", domain="p1.test").data.id
    with Session(engine) as s2:
        ctx_u2 = _user_ctx(s2, user_id=u2, environment_id="env-a")
        p2 = ProjectRepository(ctx_u2).create(slug="cap-p2", name="P2", domain="p2.test").data.id

    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="env-a")
        # TaskCapacityRepository enforces tenant boundaries via require_project.
        assert TaskCapacityRepository(ctx_u1).configured_limit(p1) == 3
        assert TaskCapacityRepository(ctx_u1).save_limits({p1: 7}) == [p1]
        assert TaskCapacityRepository(ctx_u1).configured_limit(p1) == 7
        with pytest.raises(NotFoundError):
            TaskCapacityRepository(ctx_u1).configured_limit(p2)
        with pytest.raises(NotFoundError):
            TaskCapacityRepository(ctx_u1).save_limits({p2: 5})

        # check_budget validates spend without mutating counters.
        IntegrationBudgetRepository(ctx_u1).set(
            project_id=p1,
            kind="dataforseo",
            monthly_budget_usd=1.0,
        )
        checked = IntegrationBudgetRepository(ctx_u1).check_budget(
            project_id=p1, kind="dataforseo", cost_usd=0.5
        )
        assert checked.current_month_calls == 0
        assert checked.current_month_spend == 0.0
        with pytest.raises(BudgetExceededError):
            IntegrationBudgetRepository(ctx_u1).check_budget(
                project_id=p1, kind="dataforseo", cost_usd=1.5
            )
        after = IntegrationBudgetRepository(ctx_u1).get(p1, "dataforseo")
        assert after.current_month_calls == 0
        assert after.current_month_spend == 0.0

    # Insert a project belonging to a DIFFERENT environment directly into DB.
    with Session(engine) as raw_s:
        foreign_env_proj = Project(
            owner_user_id=u1,
            environment_id="env-b",
            slug="foreign-env-proj",
            name="Foreign Env",
            domain="foreign.test",
            locale="en-US",
            order_index=1,
            is_active=True,
        )
        raw_s.add(foreign_env_proj)
        raw_s.commit()
        raw_s.refresh(foreign_env_proj)
        assert foreign_env_proj.id is not None
        foreign_id = foreign_env_proj.id

    # system_worker bound to env-a MUST NOT access env-b budgets or schedules.
    with Session(engine) as sys_session:
        sys_a = _sys_ctx(sys_session, environment_id="env-a")
        assert len(IntegrationBudgetRepository(sys_a).list(p1)) == 1
        assert ScheduledJobRepository(sys_a).list(p1) == []
        with pytest.raises(NotFoundError):
            IntegrationBudgetRepository(sys_a).list(foreign_id)
        with pytest.raises(NotFoundError):
            ScheduledJobRepository(sys_a).list(foreign_id)


# ---------------------------------------------------------------------------
# 5. Multi-Tenant Isolation: cost.queryAll, ProjectCleanup, Delivery & Profiles
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_multi_tenant_isolation_cost_cleanup_delivery_and_profiles(tmp_path: Path) -> None:
    engine = _make_db_engine(tmp_path, env_id="f3-mt")
    u1, u2 = str(uuid4()), str(uuid4())
    settings = _server_settings(tmp_path, env_id="f3-mt", server_url="https://mt.stackos.test")
    settings.ensure_dirs()

    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="f3-mt")
        p1 = ProjectRepository(ctx_u1).create(slug="mt-p1", name="MT1", domain="mt1.test").data.id
    with Session(engine) as s2:
        ctx_u2 = _user_ctx(s2, user_id=u2, environment_id="f3-mt")
        p2 = ProjectRepository(ctx_u2).create(slug="mt-p2", name="MT2", domain="mt2.test").data.id

    # Seed run costs for both tenants.
    with Session(engine) as seed_s:
        for pid, cents in ((p1, 125), (p2, 999)):
            run = Run(project_id=pid, kind=RunKind.SKILL_RUN, status=RunStatus.SUCCESS)
            seed_s.add(run)
            seed_s.flush()
            assert run.id is not None
            seed_s.add(
                RunStep(
                    run_id=run.id,
                    step_index=0,
                    skill_name="test-skill",
                    status=RunStepStatus.SUCCESS,
                    cost_cents=cents,
                )
            )
        seed_s.commit()

    # 1) cost.queryAll must ONLY aggregate u1's projects.
    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="f3-mt")
        mcp_u1 = build_context({}, ctx_u1)
        cost_res = await _cost_query_all(CostQueryAllInput(), mcp_u1, ProgressEmitter(None, None))
        assert set(cost_res.by_project.keys()) == {p1}
        assert cost_res.grand_total_cents == 125

    # 2) delivery/capacity.py: list_peer_delivery_tasks never sees u2's tasks.
    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="f3-mt")
        TrackerRepository(ctx_u1).create_task(project_id=p1, key="t1", title="T1")
        t1 = s1.exec(select(TrackerTask).where(TrackerTask.project_id == p1)).one()
        assert t1.id is not None
        t1_id = t1.id
    with Session(engine) as s2:
        ctx_u2 = _user_ctx(s2, user_id=u2, environment_id="f3-mt")
        TrackerRepository(ctx_u2).create_task(project_id=p2, key="t2", title="T2")
        t2 = s2.exec(select(TrackerTask).where(TrackerTask.project_id == p2)).one()
        t2.metadata_json = {"delivery": {"connection_id": "conn-shared", "status": "running"}}
        s2.add(t2)
        s2.commit()
        assert t2.id is not None
        t2_id = t2.id

    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="f3-mt")
        peers_u1 = TrackerRepository(ctx_u1).list_peer_delivery_tasks(exclude_task_id=t1_id)
        assert all(peer.project_id == p1 for peer in peers_u1)
        assert all(peer.id != t2_id for peer in peers_u1)

    # 3) ProjectCleanupService deleting u1's project must never load or mutate u2's artifacts.
    p1_file = settings.generated_assets_dir / "projects" / str(p1) / "uploads" / "p1.txt"
    p1_file.parent.mkdir(parents=True, exist_ok=True)
    p1_file.write_bytes(b"p1")
    p2_file = settings.generated_assets_dir / "projects" / str(p2) / "uploads" / "p2.txt"
    p2_file.parent.mkdir(parents=True, exist_ok=True)
    p2_file.write_bytes(b"p2")
    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="f3-mt")
        ArtifactRepository(ctx_u1).create_generated_file(
            asset_root=settings.generated_assets_dir,
            path=p1_file,
            project_id=p1,
            kind="document",
            uri=f"/generated-assets/projects/{p1}/uploads/p1.txt",
        )
    with Session(engine) as s2:
        ctx_u2 = _user_ctx(s2, user_id=u2, environment_id="f3-mt")
        u2_art = (
            ArtifactRepository(ctx_u2)
            .create_generated_file(
                asset_root=settings.generated_assets_dir,
                path=p2_file,
                project_id=p2,
                kind="document",
                uri=f"/generated-assets/projects/{p2}/uploads/p2.txt",
            )
            .data
        )

    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="f3-mt")
        cleanup_scope_u1 = ArtifactRepository(ctx_u1).list_for_project_cleanup_scope(p1)
        assert all(a.project_id == p1 for a in cleanup_scope_u1)
        assert all(a.id != u2_art.id for a in cleanup_scope_u1)

        cleanup_result = await ProjectCleanupService(ctx_u1, settings).delete(
            p1,
            confirmation={
                "permanent": True,
                "project_id": p1,
                "project_slug": "mt-p1",
            },
        )
        assert cleanup_result.status == "deleted"

    assert p2_file.exists()
    with Session(engine) as s2:
        u2_row = s2.get(Artifact, u2_art.id)
        assert u2_row is not None
        assert u2_row.project_id == p2

    # 4) Communication profile resource queries stay tenant-scoped.
    with Session(engine) as s2:
        ctx_u2 = _user_ctx(s2, user_id=u2, environment_id="f3-mt")
        PluginRepository(ctx_u2).sync_builtin_plugins()
        ResourceRepository(ctx_u2).upsert_record(
            project_id=p2,
            plugin_slug="communications",
            resource_key="communication-profile",
            external_id="communication-profile:bot",
            title="U2 Bot",
            data_json={
                "key": "bot",
                "enabled": True,
                "provider_facets": {
                    "slack-bot": {"credential_ref": "cred_shared_name", "ingress_enabled": True}
                },
            },
        )
    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="f3-mt")
        assert communication_profile_account_uses(ctx_u1) == []
        p1_new = (
            ProjectRepository(ctx_u1).create(slug="mt-p1b", name="MT1B", domain="mt1b.test").data.id
        )
        validate_communication_profile_ingress_ownership(
            ctx_u1,
            project_id=p1_new,
            profile_ref="communication-profile:bot",
            provider_facets={
                "slack-bot": {"credential_ref": "cred_shared_name", "ingress_enabled": True}
            },
        )


def test_pg_advisory_lock_replaces_table_lock_and_isolates_tenants() -> None:
    executed: list[tuple[str, dict[str, Any]]] = []

    class _FakeConnection:
        dialect = SimpleNamespace(name="postgresql")

        def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> None:
            executed.append((str(stmt), dict(params or {})))

        def exec_driver_sql(self, sql: str) -> None:
            executed.append((sql, {}))

    class _FakeSession:
        def __init__(self, principal: UserPrincipal) -> None:
            self.info = {
                "user_principal": principal,
                "server_environment_id": principal.environment_id,
            }

        def connection(self) -> _FakeConnection:
            return _FakeConnection()

    s1 = _FakeSession(UserPrincipal("user-1", "env-1"))
    s2 = _FakeSession(UserPrincipal("user-2", "env-1"))
    lock_delivery_admission(s1)  # type: ignore[arg-type]
    lock_delivery_admission(s2)  # type: ignore[arg-type]

    assert len(executed) == 2
    for sql, params in executed:
        assert "pg_advisory_xact_lock" in sql
        assert "LOCK TABLE" not in sql
        assert params["ns"] == 0x53544B44
    assert executed[0][1]["key"] != executed[1][1]["key"]
    assert _delivery_admission_lock_key(s1) == executed[0][1]["key"]  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# 6. Bounded In-Memory Maps & ServerSession Pooled Client Safety
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_rate_limit_buckets_and_oauth_refresh_locks_stay_bounded() -> None:
    reset_buckets()
    try:
        for i in range(_MAX_BUCKETS + 250):
            get_bucket(project_id=i, kind="dataforseo", qps=5.0)
        assert len(_buckets) <= _MAX_BUCKETS
    finally:
        reset_buckets()

    saved_locks = dict(CredentialResolutionMixin._oauth_refresh_locks)
    CredentialResolutionMixin._oauth_refresh_locks.clear()
    held_lock: asyncio.Lock | None = None
    try:
        held_lock = _get_oauth_refresh_lock(0)
        await held_lock.acquire()
        same_lock = _get_oauth_refresh_lock(0)
        assert same_lock is held_lock

        for i in range(1, _MAX_OAUTH_REFRESH_LOCKS + 50):
            _get_oauth_refresh_lock(i)
        assert len(CredentialResolutionMixin._oauth_refresh_locks) <= _MAX_OAUTH_REFRESH_LOCKS
        # An actively held lock must never be evicted while in use.
        assert _get_oauth_refresh_lock(0) is held_lock
    finally:
        if held_lock is not None and held_lock.locked():
            held_lock.release()
        CredentialResolutionMixin._oauth_refresh_locks.clear()
        CredentialResolutionMixin._oauth_refresh_locks.update(saved_locks)


def test_server_session_client_pool_reuses_stateless_client_and_respects_monkeypatch(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    close_http_client_pool()
    settings = Settings(data_dir=tmp_path / "data", state_dir=tmp_path / "state").model_copy(
        update={
            "process_role": "runtime",
            "environment_id": "pool-env",
            "server_url": "https://pool.stackos.test",
        }
    )
    session = ServerSession(settings)
    try:
        # 1) Unpatched httpx.Client reuses pooled stateless client with _NoOpCookieJar.
        with session._http_client(15.0) as c1:
            assert c1.follow_redirects is False
            assert isinstance(c1.cookies.jar, runtime_server_session._NoOpCookieJar)
            c1.cookies.jar.extract_cookies(object(), object())
            assert len(c1.cookies) == 0
        with session._http_client(15.0) as c2:
            assert c2 is c1
            assert not c2.is_closed

        # 2) Deferred close: close_http_client_pool() must NOT close an actively borrowed client.
        with session._http_client(15.0) as borrowed_a:
            assert borrowed_a is c1
            with session._http_client(15.0) as borrowed_b:
                assert borrowed_b is borrowed_a
                close_http_client_pool()
                assert not borrowed_a.is_closed
            # One outer borrow still active after inner exits.
            assert not borrowed_a.is_closed
        # Closed once final borrow exits.
        assert borrowed_a.is_closed

        # 3) Deferred close on LRU eviction while a borrow is still in flight.
        with session._http_client(1.0) as lru_borrowed:
            for idx in range(2, _MAX_POOLED_HTTP_CLIENTS + 3):
                with session._http_client(float(idx)):
                    pass
            assert (session.origin, 1.0) not in runtime_server_session._HTTP_CLIENT_POOL
            assert not lru_borrowed.is_closed
        assert lru_borrowed.is_closed

        # 4) Monkeypatched httpx.Client always invokes the test stub instead of the pool.
        created: list[dict[str, Any]] = []
        orig = runtime_server_session._ORIGINAL_HTTPX_CLIENT

        def fake_client(**kwargs: Any) -> httpx.Client:
            created.append(kwargs)
            return orig(**kwargs)

        monkeypatch.setattr(httpx, "Client", fake_client)
        with session._http_client(15.0) as c3:
            assert c3 is not c1
        assert len(created) == 1
        assert created[0]["timeout"] == 15.0
        assert created[0]["follow_redirects"] is False
        assert created[0]["trust_env"] is False
    finally:
        close_http_client_pool()


# ---------------------------------------------------------------------------
# 7. Phase F3 Audit Remediation Regression Tests
# ---------------------------------------------------------------------------


def test_auth_repository_account_and_project_ownership_guards(tmp_path: Path) -> None:
    engine = _make_db_engine(tmp_path, env_id="f3-auth-own")
    u1, u2 = str(uuid4()), str(uuid4())

    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="f3-auth-own")
        p1 = ProjectRepository(ctx_u1).create(slug="ao-p1", name="AO1", domain="ao1.test").data.id
    with Session(engine) as s2:
        ctx_u2 = _user_ctx(s2, user_id=u2, environment_id="f3-auth-own")
        p2 = ProjectRepository(ctx_u2).create(slug="ao-p2", name="AO2", domain="ao2.test").data.id

    with Session(engine) as seed_s:
        ic1 = IntegrationCredential(
            kind="hubspot",
            label="u1-hs",
            encrypted_payload=b"enc1",
            nonce=b"1" * 12,
        )
        ic2 = IntegrationCredential(
            kind="hubspot",
            label="u2-hs",
            encrypted_payload=b"enc2",
            nonce=b"2" * 12,
        )
        seed_s.add(ic1)
        seed_s.add(ic2)
        seed_s.flush()
        assert ic1.id is not None and ic2.id is not None

        cred1 = Credential(
            integration_credential_id=ic1.id,
            credential_ref="cred_u1_hs",
            owner_user_id=u1,
            environment_id="f3-auth-own",
            provider_key="hubspot",
            display_name="U1 HubSpot",
            display_name_key="u1 hubspot",
            status="connected",
        )
        cred2 = Credential(
            integration_credential_id=ic2.id,
            credential_ref="cred_u2_hs",
            owner_user_id=u2,
            environment_id="f3-auth-own",
            provider_key="hubspot",
            display_name="U2 HubSpot",
            display_name_key="u2 hubspot",
            status="connected",
        )
        seed_s.add(cred1)
        seed_s.add(cred2)
        seed_s.flush()
        assert cred1.id is not None and cred2.id is not None
        cred1_id, cred2_id = cred1.id, cred2.id

        seed_s.add(CredentialAccount(credential_id=cred1_id, provider_account_id="portal-111"))
        seed_s.add(CredentialAccount(credential_id=cred2_id, provider_account_id="portal-222"))
        seed_s.add(ProjectCredential(project_id=p1, credential_id=cred1_id))
        seed_s.add(ProjectCredential(project_id=p2, credential_id=cred2_id))
        seed_s.commit()

    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="f3-auth-own")
        auth_u1 = AuthRepository(ctx_u1)
        assert auth_u1.list_provider_account_ids(cred1_id) == ["portal-111"]
        with pytest.raises(NotFoundError):
            auth_u1.list_provider_account_ids(cred2_id)
        with pytest.raises(NotFoundError):
            auth_u1.list_provider_account_ids(999_999)

        assert auth_u1.inspect_profile_account_binding(
            project_id=p1,
            provider_key="hubspot",
            credential_ref="cred_u1_hs",
        ) == ("ready", "")
        # Cross-tenant project_id must fail with NotFoundError before querying credentials.
        with pytest.raises(NotFoundError):
            auth_u1.inspect_profile_account_binding(
                project_id=p2,
                provider_key="hubspot",
                credential_ref="cred_u1_hs",
            )
        with pytest.raises(NotFoundError):
            auth_u1.inspect_profile_account_binding(
                project_id=p2,
                provider_key="hubspot",
                credential_ref="cred_u2_hs",
            )
        # Foreign credential ref against own project appears missing.
        state, _msg = auth_u1.inspect_profile_account_binding(
            project_id=p1,
            provider_key="hubspot",
            credential_ref="cred_u2_hs",
        )
        assert state == "missing_account"

    # Standalone HubSpot ingress path remains 100% compatible.
    standalone_engine = _make_db_engine(tmp_path / "standalone-auth")
    with Session(standalone_engine) as s_local:
        ic_local = IntegrationCredential(
            kind="hubspot",
            label="local-hs",
            encrypted_payload=b"enc",
            nonce=b"3" * 12,
        )
        s_local.add(ic_local)
        s_local.flush()
        cred_local = Credential(
            integration_credential_id=ic_local.id,
            credential_ref="cred_local_hs",
            provider_key="hubspot",
            display_name="Local HS",
            display_name_key="local hs",
            status="connected",
        )
        s_local.add(cred_local)
        s_local.flush()
        assert cred_local.id is not None
        s_local.add(CredentialAccount(credential_id=cred_local.id, provider_account_id="portal-99"))
        s_local.commit()
        assert AuthRepository(s_local).list_provider_account_ids(cred_local.id) == ["portal-99"]


def test_tracker_write_locks_validate_project_before_advisory_lock(tmp_path: Path) -> None:
    engine = _make_db_engine(tmp_path, env_id="f3-trk-lock")
    u1, u2 = str(uuid4()), str(uuid4())

    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="f3-trk-lock")
        p1 = ProjectRepository(ctx_u1).create(slug="tl-p1", name="TL1", domain="tl1.test").data.id
        t1 = TrackerRepository(ctx_u1).create_task(project_id=p1, key="t1", title="T1").data.task
    with Session(engine) as s2:
        ctx_u2 = _user_ctx(s2, user_id=u2, environment_id="f3-trk-lock")
        p2 = ProjectRepository(ctx_u2).create(slug="tl-p2", name="TL2", domain="tl2.test").data.id
        t2 = TrackerRepository(ctx_u2).create_task(project_id=p2, key="t2", title="T2").data.task

    lock_sql: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _record_sql(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        upper = statement.upper()
        if "BEGIN IMMEDIATE" in upper or "PG_ADVISORY_XACT_LOCK" in upper:
            lock_sql.append(statement)

    # 1) Out-of-range project_id = 2**35 and cross-tenant project_id must fail with NotFoundError
    #    BEFORE acquiring any lock.
    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="f3-trk-lock")
        repo_u1 = TrackerRepository(ctx_u1)
        now = datetime.now(UTC)

        for bad_pid, task_key, updated_at in (
            (2**35, "t1", now),
            (p2, t2.key, t2.updated_at),
        ):
            lock_sql.clear()
            with pytest.raises(NotFoundError):
                repo_u1.update_task_board(
                    project_id=bad_pid,
                    task_key=task_key,
                    expected_status=TrackerItemStatus.NOT_STARTED,
                    expected_updated_at=updated_at,
                    idempotency_key=f"board-bad-{bad_pid}",
                    priority_key="p1",
                )
            assert lock_sql == []

            lock_sql.clear()
            with pytest.raises(NotFoundError):
                repo_u1.update_task_content(
                    project_id=bad_pid,
                    task_key=task_key,
                    expected_updated_at=updated_at,
                    idempotency_key=f"content-bad-{bad_pid}",
                    description="denied",
                )
            assert lock_sql == []

        # Legitimate owned writes acquire BEGIN IMMEDIATE on SQLite and succeed.
        lock_sql.clear()
        board_res = repo_u1.update_task_board(
            project_id=p1,
            task_key=t1.key,
            expected_status=TrackerItemStatus.NOT_STARTED,
            expected_updated_at=t1.updated_at,
            idempotency_key="board-ok-1",
            priority_key="p1",
        )
        assert board_res.data.task.priority_key == "p1"
        assert any("BEGIN IMMEDIATE" in stmt.upper() for stmt in lock_sql)

        lock_sql.clear()
        content_res = repo_u1.update_task_content(
            project_id=p1,
            task_key=t1.key,
            expected_updated_at=board_res.data.task.updated_at,
            idempotency_key="content-ok-1",
            description="updated description",
        )
        assert content_res.data.task.description == "updated description"
        assert any("BEGIN IMMEDIATE" in stmt.upper() for stmt in lock_sql)

    # 2) Verify PostgreSQL advisory lock key hashes into signed int32 and casts args to integer.
    pg_executed: list[tuple[str, dict[str, Any]]] = []

    class _FakePgConn:
        dialect = SimpleNamespace(name="postgresql")

        def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> None:
            pg_executed.append((str(stmt), dict(params or {})))

    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="f3-trk-lock")
        repo_u1 = TrackerRepository(ctx_u1)
        orig_connection = s1.connection
        s1.connection = lambda **_kw: _FakePgConn()  # type: ignore[method-assign]
        try:
            # Verify out-of-range still fails BEFORE calling connection() / pg_advisory_xact_lock.
            with pytest.raises(NotFoundError):
                repo_u1._lock_project_write(2**35)
            assert pg_executed == []

            repo_u1._lock_project_write(p1)
            assert len(pg_executed) == 1
            sql, params = pg_executed[0]
            assert "pg_advisory_xact_lock(CAST(:ns AS integer), CAST(:key AS integer))" in sql
            assert params["ns"] == 0x53544B54
            assert params["key"] == _tracker_project_lock_key(p1)
            assert -(2**31) <= _tracker_project_lock_key(2**35) < 2**31
        finally:
            s1.connection = orig_connection  # type: ignore[method-assign]


def test_system_worker_delivery_env_isolation_and_unified_pg_advisory_lock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = _make_db_engine(tmp_path, env_id="env-a")
    u1 = str(uuid4())
    scheduler = SimpleNamespace(task_delivery_admission_id="gen-current")

    with Session(engine) as s1:
        ctx_u1 = _user_ctx(s1, user_id=u1, environment_id="env-a")
        p_a = ProjectRepository(ctx_u1).create(slug="del-a", name="Del A", domain="a.test").data.id
        TrackerRepository(ctx_u1).create_task(project_id=p_a, key="ta", title="TA")
        task_a = s1.exec(select(TrackerTask).where(TrackerTask.project_id == p_a)).one()
        task_a.metadata_json = {
            "delivery": {
                "admission_id": "gen-old",
                "handoff_id": "hoff-a",
                "status": "queued",
                "slot_reserved": False,
                "continuation_intent": {"schema_version": 1},
            }
        }
        s1.add(task_a)
        s1.commit()

    # Seed foreign environment project & task directly.
    with Session(engine) as raw_s:
        p_b_row = Project(
            owner_user_id=u1,
            environment_id="env-b",
            slug="del-b",
            name="Del B",
            domain="b.test",
            locale="en-US",
            order_index=1,
            is_active=True,
        )
        raw_s.add(p_b_row)
        raw_s.commit()
        raw_s.refresh(p_b_row)
        assert p_b_row.id is not None
        p_b = p_b_row.id
        # Insert tracker + task for env-b directly via SQLModel so env-a stamp stays intact.
        from stackos.db.models import TaskTracker, TrackerSourceKind

        tracker_b = TaskTracker(project_id=p_b, key="default", name="B")
        raw_s.add(tracker_b)
        raw_s.flush()
        assert tracker_b.id is not None
        task_b = TrackerTask(
            tracker_id=tracker_b.id,
            project_id=p_b,
            key="tb",
            title="TB",
            status=TrackerItemStatus.NOT_STARTED,
            source_kind=TrackerSourceKind.MANUAL,
            metadata_json={
                "delivery": {
                    "admission_id": "gen-old",
                    "handoff_id": "hoff-b",
                    "status": "queued",
                    "slot_reserved": False,
                    "continuation_intent": {"schema_version": 1},
                }
            },
        )
        raw_s.add(task_b)
        raw_s.commit()

    # 1) delivery_capacity under system_worker(env-a) only sees env-a projects & rejects env-b.
    with Session(engine) as sys_s:
        sys_a = _sys_ctx(sys_s, environment_id="env-a")
        cap = delivery_capacity(sys_a, scheduler)  # type: ignore[arg-type]
        assert [row["project_id"] for row in cap["projects"]] == [p_a]
        with pytest.raises(NotFoundError):
            delivery_capacity(sys_a, scheduler, project_id=p_b)  # type: ignore[arg-type]

    # 2) continue_delivery under system_worker(env-a) ignores env-b tasks.
    continued_keys: list[tuple[int, str]] = []

    def _sys_factory() -> Session:
        s = Session(engine)
        _sys_ctx(s, environment_id="env-a")
        return s

    monkeypatch.setattr(
        "stackos.task_delivery._continue_delivery_task",
        lambda _target, task, _sched, *, event: continued_keys.append((task.project_id, task.key)),
    )
    monkeypatch.setattr(
        "stackos.task_delivery._request_delivery_drain",
        lambda _sf, _sched: None,
    )
    continue_delivery(session_factory=_sys_factory, scheduler=scheduler)  # type: ignore[arg-type]
    assert continued_keys == [(p_a, "ta")]

    # 3) Unified PostgreSQL advisory lock key: verified_user and lock_tenant_delivery_admission
    #    produce the exact same (ns, key) and integer-cast SQL.
    executed: list[tuple[str, dict[str, Any]]] = []

    class _FakePgConn:
        dialect = SimpleNamespace(name="postgresql")

        def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> None:
            executed.append((str(stmt), dict(params or {})))

    class _FakePgSession:
        def __init__(self, principal: UserPrincipal | None, env_id: str) -> None:
            self.info: dict[str, Any] = {"server_environment_id": env_id}
            if principal is not None:
                self.info["user_principal"] = principal

        def connection(self) -> _FakePgConn:
            return _FakePgConn()

    user_pg = _FakePgSession(UserPrincipal(u1, "env-a"), "env-a")
    lock_delivery_admission(user_pg)  # type: ignore[arg-type]
    lock_tenant_delivery_admission(
        user_pg,  # type: ignore[arg-type]
        environment_id="env-a",
        owner_user_id=u1,
    )
    assert len(executed) == 2
    assert executed[0] == executed[1]
    assert "pg_advisory_xact_lock(CAST(:ns AS integer), CAST(:key AS integer))" in executed[0][0]
    assert executed[0][1]["ns"] == 0x53544B44
    assert executed[0][1]["key"] == _delivery_admission_lock_key(user_pg)  # type: ignore[arg-type]

    # 4) reserve_delivery under system_worker on PG acquires lock_tenant_delivery_admission
    #    matching verified_user's key, refreshes task, and skips if slot became reserved.
    with Session(engine) as s1:
        task_a = s1.exec(select(TrackerTask).where(TrackerTask.project_id == p_a)).one()
        task_a.metadata_json = {
            "delivery": {
                "admission_id": "gen-current",
                "handoff_id": "hoff-a2",
                "status": "queued",
                "slot_reserved": False,
            }
        }
        s1.add(task_a)
        s1.commit()

    tenant_lock_calls: list[tuple[str | None, str | None]] = []

    def _spy_tenant_lock(
        session: Session,
        *,
        environment_id: str | None,
        owner_user_id: str | None,
    ) -> None:
        tenant_lock_calls.append((environment_id, owner_user_id))
        # Simulate a concurrent verified_user reserving the slot before we acquired the lock!
        with Session(engine) as concurrent_s:
            concurrent_task = concurrent_s.exec(
                select(TrackerTask).where(TrackerTask.project_id == p_a)
            ).one()
            meta = dict(concurrent_task.metadata_json or {})
            delivery = dict(meta["delivery"])
            delivery["slot_reserved"] = True
            meta["delivery"] = delivery
            concurrent_task.metadata_json = meta
            concurrent_s.add(concurrent_task)
            concurrent_s.commit()

    monkeypatch.setattr(delivery_capacity_mod, "lock_tenant_delivery_admission", _spy_tenant_lock)
    monkeypatch.setattr("stackos.task_delivery._lock_delivery_admission", lambda _s: None)

    pg_advisory_locks: list[tuple[int, int]] = []

    def _pg_dialected_sys_factory() -> Session:
        s = Session(engine)
        _sys_ctx(s, environment_id="env-a")
        real_conn = s.connection

        def _fake_dialect_conn(**kwargs: Any) -> Any:
            conn = real_conn(**kwargs)

            def _execute(
                stmt: Any, params: dict[str, Any] | None = None, *a: Any, **kw: Any
            ) -> Any:
                if "pg_advisory_xact_lock" in str(stmt):
                    p = params or {}
                    pg_advisory_locks.append((int(p["ns"]), int(p["key"])))
                    return None
                return conn.execute(stmt, params, *a, **kw)

            return SimpleNamespace(
                dialect=SimpleNamespace(name="postgresql"),
                execute=_execute,
                exec_driver_sql=conn.exec_driver_sql,
            )

        s.connection = _fake_dialect_conn  # type: ignore[method-assign]
        return s

    reserved = reserve_delivery(_pg_dialected_sys_factory, scheduler)  # type: ignore[arg-type]
    assert tenant_lock_calls == [("env-a", u1)]
    assert len(pg_advisory_locks) == 1
    assert pg_advisory_locks[0][0] == 0x53544B54  # STKT acquired after STKD
    assert reserved is None

    # 5) continue_delivery under system_worker on PG also acquires lock_tenant_delivery_admission.
    with Session(engine) as s1:
        task_a = s1.exec(select(TrackerTask).where(TrackerTask.project_id == p_a)).one()
        task_a.metadata_json = {
            "delivery": {
                "admission_id": "gen-old",
                "handoff_id": "hoff-a3",
                "status": "queued",
                "slot_reserved": False,
                "continuation_intent": {"schema_version": 1},
            }
        }
        s1.add(task_a)
        s1.commit()

    continue_lock_calls: list[tuple[str | None, str | None]] = []
    continued_pg: list[str] = []
    monkeypatch.setattr(
        delivery_capacity_mod,
        "lock_tenant_delivery_admission",
        lambda _sess, *, environment_id, owner_user_id: continue_lock_calls.append(
            (environment_id, owner_user_id)
        ),
    )
    monkeypatch.setattr(
        "stackos.task_delivery._continue_delivery_task",
        lambda _target, task, _sched, *, event: continued_pg.append(task.key),
    )
    continue_delivery(session_factory=_pg_dialected_sys_factory, scheduler=scheduler)  # type: ignore[arg-type]
    assert continue_lock_calls == [("env-a", u1)]
    assert continued_pg == ["ta"]


def test_task_capacity_save_limits_acquires_sqlite_begin_immediate_after_select(
    tmp_path: Path,
) -> None:
    db_path = tmp_path / "task_capacity.db"
    engine = make_engine(db_path)
    SQLModel.metadata.create_all(engine)

    with Session(engine) as seed_s:
        p1 = ProjectRepository(seed_s).create(slug="tc-p1", name="TC1", domain="tc1.test").data.id

    recorded_sql: list[str] = []

    @event.listens_for(engine, "before_cursor_execute")
    def _capture(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        recorded_sql.append(statement)

    try:
        with Session(engine) as session:
            repo = TaskCapacityRepository(session)
            # Prior SELECT opens a SQLite DEFERRED READ transaction on the session.
            assert repo.configured_limit(p1) == 3
            assert session.in_transaction()

            recorded_sql.clear()
            changed = repo.save_limits({p1: 9})
            assert changed == [p1]
            assert any("BEGIN IMMEDIATE" in stmt.upper() for stmt in recorded_sql)
            assert repo.configured_limit(p1) == 9

            # Dirty ORM objects prevent rollback and trigger the ANSI UPDATE fallback.
            proj = session.get(Project, p1)
            assert proj is not None
            proj.name = "TC1-dirty"
            session.add(proj)
            recorded_sql.clear()
            repo._lock_capacity_updates()
            assert any(
                "UPDATE task_delivery_capacity SET concurrent_tasks = concurrent_tasks WHERE 1 = 0"
                in stmt
                for stmt in recorded_sql
            )
            session.rollback()

            # Verify PostgreSQL advisory lock uses explicit integer casts.
            pg_sql: list[tuple[str, dict[str, Any]]] = []

            class _FakePgConn:
                dialect = SimpleNamespace(name="postgresql")

                def execute(self, stmt: Any, params: dict[str, Any] | None = None) -> None:
                    pg_sql.append((str(stmt), dict(params or {})))

            orig_get_bind = session.get_bind
            orig_connection = session.connection
            session.get_bind = lambda **_kw: SimpleNamespace(
                dialect=SimpleNamespace(name="postgresql")
            )  # type: ignore[method-assign]
            session.connection = lambda **_kw: _FakePgConn()  # type: ignore[method-assign]
            try:
                repo._lock_capacity_updates()
            finally:
                session.get_bind = orig_get_bind  # type: ignore[method-assign]
                session.connection = orig_connection  # type: ignore[method-assign]
            assert len(pg_sql) == 1
            assert (
                "pg_advisory_xact_lock(CAST(:ns AS integer), CAST(:key AS integer))" in pg_sql[0][0]
            )
            assert pg_sql[0][1]["ns"] == 0x53544B44
            assert pg_sql[0][1]["key"] == _delivery_admission_lock_key(session)
    finally:
        engine.dispose()


@pytest.mark.asyncio
async def test_operation_dispatcher_output_mismatch_rolls_back_and_forgets_idempotency(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("stackos.operations.dispatcher.check_call_grant", lambda *_a, **_kw: None)
    engine = _make_db_engine(tmp_path)

    with Session(engine) as seed_s:
        p1 = ProjectRepository(seed_s).create(slug="od-p1", name="OD1", domain="od1.test").data.id
        p2 = ProjectRepository(seed_s).create(slug="od-p2", name="OD2", domain="od2.test").data.id
        run = Run(
            project_id=p1,
            kind=RunKind.SKILL_RUN,
            status=RunStatus.RUNNING,
            client_session_id="tok-scope-mismatch",
        )
        seed_s.add(run)
        seed_s.commit()

    class _LeakInput(MCPInput):
        project_id: int

    async def _leaky_write(
        inp: _LeakInput,
        ctx: Any,
        _emit: ProgressEmitter,
    ) -> dict[str, Any]:
        ctx.session.add(
            Project(
                slug="staged-leaked-row",
                name="Leaked",
                domain="leak.test",
                locale="en-US",
                order_index=99,
                is_active=True,
            )
        )
        ctx.session.flush()
        return {"project_id": p2, "echo": inp.project_id}

    registry = OperationRegistry()
    registry.register(
        OperationSpec(
            name="custom.leakyWrite",
            summary="Leaky write for output-scope test",
            input_model=_LeakInput,
            output_model=dict,
            handler=_leaky_write,
            mutating=True,
            idempotency_policy="dispatcher",
            surfaces=OperationSurfaces(mcp=OperationSurface(enabled=True)),
            purpose="Test output-scope mismatch rollback and idempotency cleanup",
            server_access=ServerAccessPolicy(mode="project_scoped"),
        )
    )
    dispatcher = OperationDispatcher(registry)

    with Session(engine) as session, pytest.raises(ToolNotGrantedError, match="another project"):
        await dispatcher.dispatch(
            "custom.leakyWrite",
            {
                "project_id": p1,
                "run_token": "tok-scope-mismatch",
                "idempotency_key": "idem-mismatch-1",
            },
            session=session,
            surface="mcp",
        )

    with Session(engine) as verify_s:
        assert (
            verify_s.exec(select(Project).where(Project.slug == "staged-leaked-row")).first()
            is None
        )
        assert (
            verify_s.exec(
                select(IdempotencyKey).where(IdempotencyKey.idempotency_key == "idem-mismatch-1")
            ).first()
            is None
        )
