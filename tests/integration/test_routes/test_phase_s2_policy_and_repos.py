"""Phase S2 integration & unit verification suite.

Covers:
1. One-brain declarative ServerAccessPolicy / OperationAccessEvaluator (all 21
   previously blocked REST operations, registry completeness, standalone-only
   denial + BackupError preservation, missing REST read routes).
2. Active-content XSS download hardening on ``server.py:download_project_file``.
3. Per-owner ``Project.slug`` & ``order_index`` scoping, migration ``0055``
   upgrade/downgrade, PostgreSQL advisory locking, and server
   ``_workspace_binding_index`` short-circuit.
4. All 15 repository tenant-isolation checks rejecting cross-tenant access.
5. Transaction & idempotency safety: ``OperationDispatcher`` rollback before
   ``_idempotency_forget``, ``IdempotencyKeyRepository`` request-digest mismatch
   and concurrent ``IntegrityError`` -> ``409 ConflictError``,
   ``PluginRepository.sync_builtin_plugins()`` preserving uncommitted caller
   writes, and ``UserSessionRepository`` + principal verification cache.
6. Boot/CLI/Bridge/Transport hardening: ``PatternRepository`` dialect inserts,
   server boot skipping standalone backup/TDLib, CLI ``db_path`` role guards,
   ``_bridge_context`` ``--env-file`` support, ``security_files`` atomic ``0600``
   writers, and ``ServerSession`` relocation + controlled ``403``/``404``/``422``
   middleware error mapping.
"""

from __future__ import annotations

import asyncio
import importlib
import json
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
from alembic import command as alembic_command
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.dialects.postgresql.dml import Insert as PgInsert
from sqlalchemy.dialects.sqlite.dml import Insert as SqliteInsert
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, create_engine, select
from typer.testing import CliRunner

from stackos.actions import ActionRepository
from stackos.api.deps import get_settings
from stackos.artifacts import download_headers as download_headers_mod
from stackos.artifacts.files import (
    safe_download_headers,
    sanitize_download_disposition,
    sanitize_download_media_type,
)
from stackos.auth import ServerAuth, UserPrincipal, clear_principal_verify_cache
from stackos.cli import app as cli_app
from stackos.cli import server_session as cli_server_session
from stackos.config import Settings
from stackos.context import ContextRepository
from stackos.crypto.aes_gcm import configure_seed_path
from stackos.crypto.seed import ensure_seed_file
from stackos.db.connection import make_engine, make_memory_engine, stamp_server_engine
from stackos.db.migrate import alembic_config
from stackos.db.models import (
    ActionCall,
    ActionCallStatus,
    Artifact,
    IdempotencyKey,
    Plugin,
    Project,
    RunKind,
    RunStepStatus,
    TrackerItemStatus,
)
from stackos.execution_context import ExecutionContext
from stackos.host_mcp.bridge import _bridge_context, command_matches
from stackos.local_runtime import server_session as runtime_server_session
from stackos.local_runtime.server_session import NativeSession, ServerSession, SessionFailure
from stackos.mcp.context import build_context
from stackos.mcp.contract import MCPInput
from stackos.mcp.dispatcher import MCPDispatcher
from stackos.mcp.errors import ToolNotGrantedError
from stackos.mcp.permissions import check_call_grant
from stackos.mcp.tool_registry import ToolRegistry, ToolSpec
from stackos.operations.access_policy import (
    SERVER_ACCESS_POLICIES,
    ServerAccessPolicy,
    resolve_server_access_policy,
    validate_registry_server_access_policies,
)
from stackos.operations.dispatcher import OperationDispatcher
from stackos.operations.registry import OperationRegistry, build_operation_registry
from stackos.operations.spec import OperationSpec, OperationSurface, OperationSurfaces
from stackos.project_cleanup import ProjectCleanupService
from stackos.repositories.base import ConflictError, NotFoundError, ValidationError
from stackos.repositories.browser import BrowserRepository
from stackos.repositories.execution_contexts import ExecutionContextRepository
from stackos.repositories.patterns import BundledPattern, PatternBundle, PatternRepository
from stackos.repositories.plugins import PluginRepository
from stackos.repositories.project_access import authorize_operation
from stackos.repositories.projects import (
    IntegrationBudgetRepository,
    ProjectRepository,
    ScheduledJobRepository,
)
from stackos.repositories.resources import ResourceRepository
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.runs import (
    IdempotencyKeyRepository,
    RunRepository,
    RunStepCallRepository,
    RunStepRepository,
)
from stackos.repositories.secrets import PayloadSecretRepository
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.tracker.counts import query_ticket_counts
from stackos.repositories.user_sessions import UserSessionRepository
from stackos.repositories.workspaces import WorkspaceRepository
from stackos.security_files import write_private_bytes, write_private_text
from stackos.server import BACKUP_MAINTENANCE_JOB_ID, create_app
from stackos.task_delivery import delivery_capacity
from stackos.workflows.template_loader import WorkflowTemplateLoader

ORIGIN = "http://127.0.0.1:18610"


@pytest.fixture
def s2_server_api(
    api: TestClient,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[TestClient, Settings, dict[str, str], Callable[[str], None]]:
    selected = settings.model_copy(
        update={
            "process_role": "server",
            "environment_id": "s2-test-env",
            "server_url": ORIGIN,
            "supabase_url": "http://127.0.0.1:18621",
            "supabase_anon_key": SecretStr("synthetic-anon"),
        }
    )
    api.app.state.settings = selected  # type: ignore[attr-defined]
    api.app.dependency_overrides[get_settings] = lambda: selected  # type: ignore[attr-defined]
    api.base_url = httpx.URL(ORIGIN)
    api.headers.clear()
    api.headers["Origin"] = ORIGIN
    users = {name: str(uuid4()) for name in ("u1", "u2")}

    def respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/user"):
            return httpx.Response(
                200,
                json={
                    "id": request.headers["authorization"].split()[-1],
                    "email_confirmed_at": "2026-12-01T00:00:00Z",
                },
            )
        if request.url.path.endswith("/logout"):
            return httpx.Response(200, json={})
        body = json.loads(request.content)
        email = body.get("email", "u1@example.test")
        user_id = users[email.split("@")[0]]
        return httpx.Response(
            200,
            json={"access_token": user_id, "refresh_token": f"refresh-{user_id}"},
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        "stackos.auth.httpx.AsyncClient",
        lambda **kw: original(**kw, transport=httpx.MockTransport(respond)),
    )

    def login(name: str) -> None:
        api.cookies.clear()
        res = api.post(
            "/api/v1/auth/login",
            json={"email": f"{name}@example.test", "password": "password-123"},
        )
        assert res.status_code == 200, res.text
        api.headers["X-CSRF-Token"] = res.json()["csrf_token"]

    return api, selected, users, login


def _call_op(api: TestClient, name: str, arguments: dict[str, Any]) -> httpx.Response:
    return api.post(f"/api/v1/operations/{name}/call", json={"arguments": arguments})


def _make_user_ctx(
    session: Session,
    *,
    user_id: str,
    environment_id: str = "s2-tenant-env",
) -> ExecutionContext:
    return ExecutionContext.for_verified_user(
        user_id=user_id,
        environment_id=environment_id,
        surface="rest",
    ).with_session(session)


# ---------------------------------------------------------------------------
# 1. One-Brain Declarative Policy & Unblocked 21 REST Operations + Read Routes
# ---------------------------------------------------------------------------


def test_registry_policy_completeness_and_unknown_rejection() -> None:
    registry = build_operation_registry()
    validate_registry_server_access_policies(registry)
    assert "tracker.stopDelivery" not in SERVER_ACCESS_POLICIES
    assert resolve_server_access_policy("unregistered.custom.op").mode == "standalone_only"

    class _DummyInput(MCPInput):
        pass

    async def _noop(_inp: Any, _ctx: Any, _emit: Any) -> dict[str, Any]:
        return {}

    bad_registry = OperationRegistry()
    bad_registry.register(
        OperationSpec(
            name="custom.missing.policy",
            summary="Missing policy",
            input_model=_DummyInput,
            output_model=dict,
            handler=_noop,
            surfaces=OperationSurfaces(rest=OperationSurface(enabled=True)),
            purpose="Test completeness check",
        )
    )
    with pytest.raises(RuntimeError, match="missing explicit ServerAccessPolicy"):
        validate_registry_server_access_policies(bad_registry)


def test_all_21_previously_blocked_operations_admitted_and_isolated(
    s2_server_api: tuple[TestClient, Settings, dict[str, str], Callable[[str], None]],
) -> None:
    api, _selected, _users, login = s2_server_api
    login("u1")

    # 1) project.create via generic REST operation call
    created_project = _call_op(
        api,
        "project.create",
        {"slug": "s2-ops-proj", "name": "S2 Ops", "domain": "s2.example.test"},
    )
    assert created_project.status_code == 200, created_project.text
    p1 = created_project.json()["data"]["id"]

    # Create a granted run plan with active step covering all workflow write ops.
    step_tools = [
        {
            "step_id": "step-1",
            "tool": "resource.upsert",
            "plugin_slug": "core",
            "resource_key": "learning",
        },
        {"step_id": "step-1", "tool": "artifact.create"},
        {"step_id": "step-1", "tool": "artifact.update"},
        {"step_id": "step-1", "tool": "artifact.archive"},
        {"step_id": "step-1", "tool": "artifact.supersede"},
        {"step_id": "step-1", "tool": "context.snapshot"},
        {"step_id": "step-1", "tool": "learning.create"},
        {"step_id": "step-1", "tool": "learning.update"},
        {"step_id": "step-1", "tool": "experiment.create"},
        {"step_id": "step-1", "tool": "experiment.recordObservation"},
        {"step_id": "step-1", "tool": "experiment.recordDecision"},
        {"step_id": "step-1", "tool": "decision.record"},
    ]
    plan_res = _call_op(
        api,
        "runPlan.create",
        {
            "project_id": p1,
            "run_plan_json": {
                "schema_version": "stackos.run-plan.v1",
                "key": "s2-all-writes",
                "title": "S2 All Writes",
                "grants": {"mcp_tool_grants": step_tools},
                "steps": [{"id": "step-1", "title": "Execute writes"}],
            },
        },
    )
    assert plan_res.status_code == 200, plan_res.text
    plan_id = plan_res.json()["data"]["id"]
    start_res = _call_op(
        api,
        "runPlan.start",
        {"project_id": p1, "run_plan_id": plan_id, "response_mode": "raw"},
    )
    assert start_res.status_code == 200, start_res.text
    run_token = start_res.json()["data"]["run_token"]
    run_id = start_res.json()["data"]["run_id"]
    claim_res = _call_op(
        api,
        "runPlan.claimStep",
        {"project_id": p1, "run_plan_id": plan_id, "step_id": "step-1", "run_token": run_token},
    )
    assert claim_res.status_code == 200, claim_res.text

    # project.create must forbid run_token
    assert (
        _call_op(
            api,
            "project.create",
            {
                "slug": "with-token",
                "name": "Bad",
                "domain": "bad.example.test",
                "run_token": run_token,
            },
        ).status_code
        == 403
    )

    # 2) resource.upsert
    res_upsert = _call_op(
        api,
        "resource.upsert",
        {
            "project_id": p1,
            "plugin_slug": "core",
            "resource_key": "learning",
            "title": "S2 Resource",
            "data_json": {"body": "verified"},
            "run_token": run_token,
        },
    )
    assert res_upsert.status_code == 200, res_upsert.text

    # 3-6) artifact.{create, update, archive, supersede}
    art1 = _call_op(
        api,
        "artifact.create",
        {
            "project_id": p1,
            "kind": "document",
            "uri": f"/generated-assets/projects/{p1}/a1.txt",
            "name": "a1",
            "run_token": run_token,
        },
    )
    assert art1.status_code == 200, art1.text
    art1_id = art1.json()["data"]["id"]

    art2 = _call_op(
        api,
        "artifact.create",
        {
            "project_id": p1,
            "kind": "document",
            "uri": f"/generated-assets/projects/{p1}/a2.txt",
            "name": "a2",
            "run_token": run_token,
        },
    )
    assert art2.status_code == 200, art2.text
    art2_id = art2.json()["data"]["id"]

    art3 = _call_op(
        api,
        "artifact.create",
        {
            "project_id": p1,
            "kind": "document",
            "uri": f"/generated-assets/projects/{p1}/a3.txt",
            "name": "a3",
            "run_token": run_token,
        },
    )
    assert art3.status_code == 200, art3.text
    art3_id = art3.json()["data"]["id"]

    assert (
        _call_op(
            api,
            "artifact.update",
            {
                "project_id": p1,
                "artifact_id": art1_id,
                "status": "approved",
                "run_token": run_token,
            },
        ).status_code
        == 200
    )
    assert (
        _call_op(
            api,
            "artifact.archive",
            {"project_id": p1, "artifact_id": art1_id, "run_token": run_token},
        ).status_code
        == 200
    )
    assert (
        _call_op(
            api,
            "artifact.supersede",
            {
                "project_id": p1,
                "artifact_id": art2_id,
                "replacement_artifact_id": art3_id,
                "run_token": run_token,
            },
        ).status_code
        == 200
    )

    # 7) context.snapshot
    snap = _call_op(
        api,
        "context.snapshot",
        {"project_id": p1, "name": "s2-snap", "run_token": run_token},
    )
    assert snap.status_code == 200, snap.text

    # 8-9) learning.{create, update}
    learn = _call_op(
        api,
        "learning.create",
        {
            "project_id": p1,
            "statement": "One-brain policy prevents drift",
            "domain": "engineering",
            "run_token": run_token,
        },
    )
    assert learn.status_code == 200, learn.text
    learning_id = learn.json()["data"]["id"]
    assert (
        _call_op(
            api,
            "learning.update",
            {
                "project_id": p1,
                "learning_id": learning_id,
                "confidence": "high",
                "run_token": run_token,
            },
        ).status_code
        == 200
    )

    # 10-12) experiment.{create, recordObservation, recordDecision}
    exp = _call_op(
        api,
        "experiment.create",
        {
            "project_id": p1,
            "name": "s2-exp",
            "domain": "engineering",
            "hypothesis": "Unified policy works",
            "run_token": run_token,
        },
    )
    assert exp.status_code == 200, exp.text
    exp_id = exp.json()["data"]["id"]
    assert (
        _call_op(
            api,
            "experiment.recordObservation",
            {
                "project_id": p1,
                "experiment_id": exp_id,
                "metrics_json": {"pass_rate": 1.0},
                "summary": "All checks green",
                "run_token": run_token,
            },
        ).status_code
        == 200
    )
    assert (
        _call_op(
            api,
            "experiment.recordDecision",
            {
                "project_id": p1,
                "experiment_id": exp_id,
                "title": "Adopt policy",
                "decision": "Ship Phase S2",
                "status": "decided",
                "run_token": run_token,
            },
        ).status_code
        == 200
    )

    # 13) decision.record
    dec = _call_op(
        api,
        "decision.record",
        {
            "project_id": p1,
            "title": "Keep one brain",
            "decision": "Use OperationAccessEvaluator everywhere",
            "run_token": run_token,
        },
    )
    assert dec.status_code == 200, dec.text

    # 14) run.abort
    abort_res = _call_op(api, "run.abort", {"project_id": p1, "run_id": run_id})
    assert abort_res.status_code == 200, abort_res.text

    # 15-21) account.{create, update, start, test, revoke} + connection.{attach, detach}
    acc_create = _call_op(
        api,
        "account.create",
        {
            "provider_key": "openrouter",
            "display_name": "S2 OpenRouter",
            "fields": {"api_key": "sk-s2-synthetic-key"},
            "response_mode": "raw",
        },
    )
    assert acc_create.status_code == 200, acc_create.text
    cred_ref = acc_create.json()["data"]["credential_ref"]

    assert (
        _call_op(
            api,
            "account.update",
            {"credential_ref": cred_ref, "display_name": "S2 OpenRouter Renamed"},
        ).status_code
        == 200
    )
    assert (
        _call_op(
            api,
            "connection.attach",
            {"project_id": p1, "credential_ref": cred_ref},
        ).status_code
        == 200
    )
    # account.start and account.test pass the HTTP perimeter (never owner_boundary_required 403)
    start_acc = _call_op(
        api,
        "account.start",
        {"provider_key": "openrouter", "credential_ref": cred_ref},
    )
    assert start_acc.status_code != 403 or start_acc.json().get("detail", {}).get("code") != (
        "owner_boundary_required"
    )
    test_acc = _call_op(api, "account.test", {"credential_ref": cred_ref, "project_id": p1})
    assert test_acc.status_code != 403 or test_acc.json().get("detail", {}).get("code") != (
        "owner_boundary_required"
    )
    assert (
        _call_op(
            api,
            "connection.detach",
            {"project_id": p1, "credential_ref": cred_ref},
        ).status_code
        == 200
    )
    assert _call_op(api, "account.revoke", {"credential_ref": cred_ref}).status_code == 200

    # Unadapted standalone-only ops fail closed; backup.* preserves structured BackupError dict.
    backup_res = _call_op(api, "backup.status", {})
    assert backup_res.status_code == 403
    assert backup_res.json()["detail"]["code"] == "unsupported_backup_backend"

    for standalone_op in (
        "maintenance.upgradeStatus",
        "pattern.list",
        "finance.status",
        "communication.send",
        "tracker.configureDelivery",
        "projectSetup.get",
        "projectAgent.list",
    ):
        denied = _call_op(api, standalone_op, {})
        assert denied.status_code == 403, f"{standalone_op} should fail closed: {denied.text}"
        assert denied.json()["detail"]["code"] == "owner_boundary_required"

    # Foreign user u2 is denied access to u1's project & account operations.
    login("u2")
    assert _call_op(api, "run.abort", {"project_id": p1, "run_id": run_id}).status_code == 404
    assert (
        _call_op(
            api,
            "connection.attach",
            {"project_id": p1, "credential_ref": cred_ref},
        ).status_code
        == 404
    )
    assert _call_op(api, "account.revoke", {"credential_ref": cred_ref}).status_code == 404


def test_rest_read_perimeter_admits_project_artifacts_and_resources(
    s2_server_api: tuple[TestClient, Settings, dict[str, str], Callable[[str], None]],
) -> None:
    api, _selected, _users, login = s2_server_api
    login("u1")
    p1 = _call_op(
        api,
        "project.create",
        {"slug": "read-routes", "name": "Read Routes", "domain": "read.example.test"},
    ).json()["data"]["id"]

    # Missing project_id on /api/v1/resources -> 403 project_access_denied
    missing_pid = api.get("/api/v1/resources")
    assert missing_pid.status_code == 403
    assert missing_pid.json()["detail"]["code"] == "project_access_denied"

    # Owner gets 200 on both newly admitted routes
    assert api.get(f"/api/v1/projects/{p1}/artifacts").status_code == 200
    assert api.get(f"/api/v1/resources?project_id={p1}").status_code == 200

    # Foreign user gets 404 on both routes
    login("u2")
    assert api.get(f"/api/v1/projects/{p1}/artifacts").status_code == 404
    assert api.get(f"/api/v1/resources?project_id={p1}").status_code == 404


# ---------------------------------------------------------------------------
# 2. Active-Content XSS Download Hardening on server.py & artifacts/files.py
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("raw_mime", "expected_mime"),
    [
        ("text/html", "application/octet-stream"),
        ("text/html; charset=utf-8", "application/octet-stream"),
        ("image/svg+xml", "application/octet-stream"),
        ("application/xhtml+xml", "application/octet-stream"),
        ("application/javascript", "application/octet-stream"),
        ("text/javascript", "application/octet-stream"),
        ("application/xml", "application/octet-stream"),
        ("text/xml", "application/octet-stream"),
        ("application/rss+xml", "application/octet-stream"),
        ("application/pdf", "application/pdf"),
        ("text/plain; charset=utf-8", "text/plain"),
    ],
)
def test_active_content_download_sanitization_and_server_headers(
    s2_server_api: tuple[TestClient, Settings, dict[str, str], Callable[[str], None]],
    raw_mime: str,
    expected_mime: str,
) -> None:
    assert sanitize_download_media_type(raw_mime) == expected_mime
    assert sanitize_download_disposition(filename="../evil.html") == "attachment"
    headers = safe_download_headers(filename="report.html")
    assert headers["Content-Security-Policy"] == "sandbox"
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["Referrer-Policy"] == "no-referrer"
    assert headers["Content-Disposition"] == 'attachment; filename="report.html"'

    api, selected, _users, login = s2_server_api
    login("u1")
    p1 = _call_op(
        api,
        "project.create",
        {
            "slug": f"xss-{uuid4().hex[:8]}",
            "name": "XSS Check",
            "domain": "xss.example.test",
        },
    ).json()["data"]["id"]

    file_dir = selected.generated_assets_dir / "projects" / str(p1)
    file_dir.mkdir(parents=True, exist_ok=True)
    file_path = file_dir / "payload.bin"
    file_path.write_bytes(b"<svg onload=alert(1)></svg>")

    with Session(api.app.state.engine) as session:  # type: ignore[attr-defined]
        art = Artifact(
            project_id=p1,
            kind="document",
            uri=f"/generated-assets/projects/{p1}/payload.bin",
            name="payload.bin",
            mime_type=raw_mime,
        )
        session.add(art)
        session.commit()
        session.refresh(art)
        assert art.id is not None
        art_id = art.id

    dl = api.get(f"/api/v1/projects/{p1}/files/artifact/{art_id}")
    assert dl.status_code == 200, dl.text
    assert dl.headers["content-type"].split(";")[0].strip().lower() == expected_mime
    assert dl.headers["content-security-policy"] == "sandbox"
    assert dl.headers["x-content-type-options"] == "nosniff"
    assert dl.headers["cache-control"] == "no-store"
    assert dl.headers["content-disposition"].startswith("attachment")


# ---------------------------------------------------------------------------
# 3. Per-Owner Project.slug & order_index + Migration 0055 + PG Lock + Bindings
# ---------------------------------------------------------------------------


def test_per_owner_project_slug_order_index_and_binding_short_circuit(
    s2_server_api: tuple[TestClient, Settings, dict[str, str], Callable[[str], None]],
) -> None:
    api, _selected, _users, login = s2_server_api

    login("u1")
    u1_p1 = _call_op(
        api,
        "project.create",
        {
            "slug": "app",
            "name": "U1 App",
            "domain": "u1.example.test",
            "response_mode": "raw",
        },
    )
    assert u1_p1.status_code == 200, u1_p1.text
    assert u1_p1.json()["data"]["order_index"] == 1

    # Same user duplicate slug -> 409 Conflict
    u1_dup = _call_op(
        api,
        "project.create",
        {"slug": "app", "name": "U1 App Dup", "domain": "u1-dup.example.test"},
    )
    assert u1_dup.status_code == 409

    # Different user creates same slug="app" cleanly with independent order_index == 1!
    login("u2")
    u2_p1 = _call_op(
        api,
        "project.create",
        {
            "slug": "app",
            "name": "U2 App",
            "domain": "u2.example.test",
            "response_mode": "raw",
        },
    )
    assert u2_p1.status_code == 200, u2_p1.text
    assert u2_p1.json()["data"]["order_index"] == 1
    assert u2_p1.json()["data"]["project_folder_status"] == "directoryless"

    # Standalone NULL-owner duplicate slug still blocked
    standalone_engine = make_memory_engine()
    SQLModel.metadata.create_all(standalone_engine)
    with Session(standalone_engine) as session:
        repo = ProjectRepository(session)
        first = repo.create(slug="local-app", name="Local 1", domain="local1.test")
        assert first.data.order_index == 1
        with pytest.raises(ConflictError):
            repo.create(slug="local-app", name="Local 2", domain="local2.test")


def test_project_lock_order_uses_pg_advisory_lock_not_table_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    executed: list[tuple[str, dict[str, Any] | None]] = []

    class _FakePgConnection:
        dialect = SimpleNamespace(name="postgresql")

        def execute(self, statement: Any, params: dict[str, Any] | None = None) -> None:
            executed.append((str(statement), params))

        def exec_driver_sql(self, sql: str) -> None:
            raise AssertionError(f"must not execute global table lock: {sql}")

    with Session(engine) as session:
        ctx = _make_user_ctx(session, user_id=str(uuid4()), environment_id="pg-env")
        repo = ProjectRepository(ctx)
        monkeypatch.setattr(session, "connection", lambda: _FakePgConnection())
        repo._lock_order()
        assert repo._workspace_binding_index() == ({}, set(), {})

    assert len(executed) == 1
    sql_text, params = executed[0]
    assert "pg_advisory_xact_lock(hashtext(:lock_key))" in sql_text
    assert params is not None and params["lock_key"].startswith("projects:order:pg-env:")


def test_alembic_migration_0055_upgrade_and_downgrade(settings: Settings) -> None:
    cfg = alembic_config(settings)
    db_file = settings.db_path

    alembic_command.upgrade(cfg, "0054_online_current_merge")
    alembic_command.upgrade(cfg, "0055_project_owner_slug_and_order_scope")

    engine = create_engine(f"sqlite:///{db_file}")
    index_names = {idx["name"] for idx in sa_inspect(engine).get_indexes("projects")}
    assert "uq_projects_owner_env_slug" in index_names
    assert "uq_projects_standalone_slug" in index_names
    assert "ix_projects_slug" in index_names

    u1, u2 = str(uuid4()), str(uuid4())
    with Session(engine) as session:
        p1 = Project(
            environment_id="mig-env",
            owner_user_id=u1,
            slug="shared-slug",
            name="P1",
            domain="p1.test",
            locale="en-US",
        )
        p2 = Project(
            environment_id="mig-env",
            owner_user_id=u2,
            slug="shared-slug",
            name="P2",
            domain="p2.test",
            locale="en-US",
        )
        session.add(p1)
        session.add(p2)
        session.commit()

        # Same owner duplicate slug must fail at DB index level
        session.add(
            Project(
                environment_id="mig-env",
                owner_user_id=u1,
                slug="shared-slug",
                name="P1 Dup",
                domain="p1dup.test",
                locale="en-US",
            )
        )
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()

    # Downgrade refuses while duplicate slugs exist across owners
    with pytest.raises(RuntimeError, match="duplicate slugs exist"):
        alembic_command.downgrade(cfg, "0054_online_current_merge")

    # Remove duplicate and verify clean downgrade back to global unique index
    with Session(engine) as session:
        row = session.exec(select(Project).where(Project.owner_user_id == u2)).one()
        session.delete(row)
        session.commit()
    engine.dispose()

    alembic_command.downgrade(cfg, "0054_online_current_merge")
    engine_after = create_engine(f"sqlite:///{db_file}")
    indexes_after = sa_inspect(engine_after).get_indexes("projects")
    assert any(idx["name"] == "ix_projects_slug" and idx["unique"] for idx in indexes_after)
    engine_after.dispose()


# ---------------------------------------------------------------------------
# 4. All 15 Repository Tenant-Isolation Checks
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_all_15_repository_tenant_isolation_guards(settings: Settings) -> None:
    ensure_seed_file(settings.seed_path)
    configure_seed_path(settings.seed_path)
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    stamp_server_engine(engine, "tenant-env")
    u1, u2 = str(uuid4()), str(uuid4())

    with Session(engine) as s1:
        c1 = _make_user_ctx(s1, user_id=u1, environment_id="tenant-env")
        p1 = ProjectRepository(c1).create(slug="u1-proj", name="U1", domain="u1.test").data.id
        secret_ref = PayloadSecretRepository(c1).set(project_id=p1, value="secret-u1").secret_ref
        ec = ExecutionContextRepository(c1).create(
            project_id=p1, name="U1 Context", context_ref="u1_ctx"
        )
        ec_ref = ec.data.context_ref
        TrackerRepository(c1).create_task(project_id=p1, key="u1-task", title="U1 Task")
        TrackerRepository(c1).create_ticket(project_id=p1, task_key="u1-task", key="t1", title="T1")
        binding = WorkspaceRepository(c1).connect(project_id=p1, workspace_alias="u1-alias").data
        rec = (
            ResourceRepository(c1)
            .upsert_record(
                project_id=p1,
                plugin_slug="core",
                resource_key="learning",
                title="U1 Rec",
                data_json={"body": "private"},
            )
            .data
        )
        run = RunRepository(c1).start(project_id=p1, kind=RunKind.RUN_PLAN).data
        step = (
            RunStepRepository(c1).insert_step(run_id=run.id, step_index=0, skill_name="test").data
        )
        RunStepCallRepository(c1).record_call(run_step_id=step.id, mcp_tool="resource.query")
        plan = (
            RunPlanRepository(c1)
            .create(
                project_id=p1,
                run_plan_json={
                    "schema_version": "stackos.run-plan.v1",
                    "key": "u1-plan",
                    "title": "U1 Plan",
                    "steps": [{"id": "s1", "title": "S1"}],
                },
            )
            .data
        )
        IntegrationBudgetRepository(c1).set(project_id=p1, kind="openai", monthly_budget_usd=25.0)
        job = (
            ScheduledJobRepository(c1)
            .set(project_id=p1, kind="daily", cron_expr="0 9 * * *", enabled=False)
            .data
        )
        profile = (
            BrowserRepository(c1)
            .create_profile(
                project_id=p1, profile_key="default", name="Default", metadata_json=None
            )
            .data
        )
        profile_row = BrowserRepository(c1).get_profile(
            project_id=p1, profile_ref=profile.profile_ref
        )
        session_out = (
            BrowserRepository(c1)
            .create_or_update_session(
                project_id=p1,
                profile=profile_row,
                session_ref=BrowserRepository(c1).session_ref(
                    project_id=p1, profile_key="default", session_key="main"
                ),
                metadata_json=None,
            )
            .data
        )
        s1.add(
            ActionCall(
                project_id=p1,
                plugin_slug="utils",
                action_key="sitemap.fetch",
                connector_key="sitemap",
                operation="fetch",
                status=ActionCallStatus.SUCCESS,
                dry_run=True,
                request_json={},
                response_json={},
            )
        )
        s1.commit()

    with Session(engine) as s2:
        c2 = _make_user_ctx(s2, user_id=u2, environment_id="tenant-env")
        p2 = ProjectRepository(c2).create(slug="u2-proj", name="U2", domain="u2.test").data.id

        # 1. WorkflowTemplateLoader
        with pytest.raises(NotFoundError):
            WorkflowTemplateLoader(c2)._require_project(p1)

        # 2. ContextRepositoryBase
        with pytest.raises(NotFoundError):
            ContextRepository(c2)._require_project(p1)

        # 3. ProjectCleanupService
        cleanup_res = await ProjectCleanupService(s2, settings).delete(
            p1,
            confirmation={"permanent": True, "project_id": p1, "project_slug": "u1-proj"},
        )
        assert cleanup_res.status == "missing"

        # 4. PayloadSecretRepository
        with pytest.raises(NotFoundError):
            PayloadSecretRepository(c2).set(project_id=p1, value="steal")
        with pytest.raises(NotFoundError):
            PayloadSecretRepository(c2).is_available(project_id=p1, secret_ref=secret_ref)
        with pytest.raises(NotFoundError):
            PayloadSecretRepository(c2).resolve(project_id=p1, secret_ref=secret_ref)

        # 5. ExecutionContextRepository
        with pytest.raises(NotFoundError):
            ExecutionContextRepository(c2).list(project_id=p1)
        with pytest.raises(NotFoundError):
            ExecutionContextRepository(c2).get(project_id=p1, context_ref=ec_ref)

        # 6. TrackerSetupMixin
        with pytest.raises(NotFoundError):
            TrackerRepository(c2)._require_project(p1)

        # 7. WorkspaceRepository
        with pytest.raises(NotFoundError):
            WorkspaceRepository(c2).connect(project_id=p1, workspace_alias="hijack")
        # Attempting to connect or rebind an existing foreign alias onto own project p2 must fail
        # closed with NotFoundError (never leaking binding_id/current_project_id or stealing row).
        with pytest.raises(NotFoundError):
            WorkspaceRepository(c2).connect(
                project_id=p2, workspace_alias="u1-alias", rebind_existing=False
            )
        with pytest.raises(NotFoundError):
            WorkspaceRepository(c2).connect(
                project_id=p2, workspace_alias="u1-alias", rebind_existing=True
            )
        with pytest.raises(NotFoundError):
            WorkspaceRepository(c2).list_bindings(project_id=p1)
        assert WorkspaceRepository(c2).list_bindings() == []
        with pytest.raises(NotFoundError):
            WorkspaceRepository(c2).update_profile(binding.id, framework="nextjs")

        # 8. ResourceRepository.get_record
        with pytest.raises(NotFoundError):
            ResourceRepository(c2).get_record(rec.id)

        # 9. RunRepository / RunStepRepository / RunStepCallRepository
        with pytest.raises(NotFoundError):
            RunRepository(c2).get(run.id)
        with pytest.raises(NotFoundError):
            RunRepository(c2).list(project_id=p1)
        assert RunRepository(c2).list().items == []
        with pytest.raises(NotFoundError):
            RunRepository(c2).children(run.id)
        with pytest.raises(NotFoundError):
            RunRepository(c2).cost(p1)
        with pytest.raises(NotFoundError):
            RunRepository(c2).abort(run.id)
        with pytest.raises(NotFoundError):
            RunRepository(c2).heartbeat(run.id)
        with pytest.raises(NotFoundError):
            RunStepRepository(c2).list_steps(run.id)
        with pytest.raises(NotFoundError):
            RunStepRepository(c2).advance_step(step.id, status=RunStepStatus.SUCCESS)
        with pytest.raises(NotFoundError):
            RunStepCallRepository(c2).list(step.id)

        # 10. RunPlanRepository
        with pytest.raises(NotFoundError):
            RunPlanRepository(c2).get(plan.id)
        with pytest.raises(NotFoundError):
            RunPlanRepository(c2).get_step(plan.id, "s1")
        with pytest.raises(NotFoundError):
            RunPlanRepository(c2).list(project_id=p1)
        assert RunPlanRepository(c2).list().items == []

        # 11. IntegrationBudgetRepository
        with pytest.raises(NotFoundError):
            IntegrationBudgetRepository(c2).list(p1)
        with pytest.raises(NotFoundError):
            IntegrationBudgetRepository(c2).get(p1, "openai")
        with pytest.raises(NotFoundError):
            IntegrationBudgetRepository(c2).set(
                project_id=p1, kind="openai", monthly_budget_usd=99.0
            )

        # 12. ScheduledJobRepository
        with pytest.raises(NotFoundError):
            ScheduledJobRepository(c2).list(p1)
        with pytest.raises(NotFoundError):
            ScheduledJobRepository(c2).remove(job.id, project_id=p1)

        # 13. BrowserRepository
        with pytest.raises(NotFoundError):
            BrowserRepository(c2).get_profile(project_id=p1, profile_ref=profile.profile_ref)
        with pytest.raises(NotFoundError):
            BrowserRepository(c2).get_session(project_id=p1, session_ref=session_out.session_ref)

        # 14. ActionAuditMixin._query_audit_calls
        with pytest.raises(NotFoundError):
            ActionRepository(c2)._query_audit_calls(project_id=p1)
        assert ActionRepository(c2)._query_audit_calls(project_id=None).items == []

        # 15. query_ticket_counts & delivery_capacity
        with pytest.raises(NotFoundError):
            query_ticket_counts(s2, project_id=p1)
        counts_all = query_ticket_counts(s2)
        assert counts_all.total_count == 0
        assert counts_all.ticket_counts[TrackerItemStatus.NOT_STARTED.value] == 0

        fake_scheduler = SimpleNamespace()
        with pytest.raises(NotFoundError):
            delivery_capacity(s2, fake_scheduler, project_id=p1)
        cap_all = delivery_capacity(s2, fake_scheduler)
        assert [row["project_id"] for row in cap_all["projects"]] == [p2]

    # Confirm U1's workspace binding was not modified or reassigned by U2's rebind attempt.
    with Session(engine) as s1_check:
        c1_check = _make_user_ctx(s1_check, user_id=u1, environment_id="tenant-env")
        u1_bindings = WorkspaceRepository(c1_check).list_bindings(project_id=p1)
        assert len(u1_bindings) == 1
        assert u1_bindings[0].id == binding.id
        assert u1_bindings[0].project_id == p1


# ---------------------------------------------------------------------------
# 5. Transaction Safety, Idempotency Digest/Conflict, UserSession & Auth Cache
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dispatcher_rolls_back_staged_writes_on_failure_and_cancellation() -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)

    class _WriteInput(MCPInput):
        project_id: int
        mode: str

    async def _failing_handler(inp: _WriteInput, ctx: Any, _emit: Any) -> dict[str, Any]:
        ctx.session.add(
            Project(
                slug=f"uncommitted-{inp.mode}",
                name="Should Roll Back",
                domain="rollback.test",
                locale="en-US",
            )
        )
        ctx.session.flush()
        if inp.mode == "repo_error":
            raise ValidationError("intentional failure")
        if inp.mode == "cancel":
            raise asyncio.CancelledError()
        return {"ok": True, "mode": inp.mode}

    registry = OperationRegistry()
    registry.register(
        OperationSpec(
            name="test.stagedWrite",
            summary="Test rollback on handler error",
            input_model=_WriteInput,
            output_model=dict,
            handler=_failing_handler,
            surfaces=OperationSurfaces(rest=OperationSurface(enabled=True)),
            purpose="Verify rollback before idempotency cleanup",
            mutating=True,
        )
    )
    dispatcher = OperationDispatcher(registry)

    with Session(engine) as session:
        p = ProjectRepository(session).create(slug="base", name="Base", domain="base.test").data

        # 1. Handler raises RepositoryError: staged row MUST roll back, key forgotten!
        with pytest.raises(ValidationError):
            await dispatcher.dispatch(
                "test.stagedWrite",
                {"project_id": p.id, "mode": "repo_error", "idempotency_key": "k-fail"},
                session=session,
                surface="rest",
                trusted_local_admin=True,
            )
        assert (
            session.exec(select(Project).where(Project.slug == "uncommitted-repo_error")).first()
            is None
        )
        assert session.exec(select(IdempotencyKey)).all() == []

        # 2. Handler cancelled: staged row MUST roll back, in-flight marker retained!
        with pytest.raises(asyncio.CancelledError):
            await dispatcher.dispatch(
                "test.stagedWrite",
                {"project_id": p.id, "mode": "cancel", "idempotency_key": "k-cancel"},
                session=session,
                surface="rest",
                trusted_local_admin=True,
            )
        assert (
            session.exec(select(Project).where(Project.slug == "uncommitted-cancel")).first()
            is None
        )
        keys = session.exec(
            select(IdempotencyKey).where(IdempotencyKey.idempotency_key == "k-cancel")
        ).all()
        assert len(keys) == 1 and keys[0].response_json is None

        # 3. Payload-mismatched replay -> 409 ConflictError; same payload -> clean replay
        ok = await dispatcher.dispatch(
            "test.stagedWrite",
            {"project_id": p.id, "mode": "ok-a", "idempotency_key": "k-digest"},
            session=session,
            surface="rest",
            trusted_local_admin=True,
        )
        assert ok.payload["ok"] is True
        replay = await dispatcher.dispatch(
            "test.stagedWrite",
            {
                "project_id": p.id,
                "mode": "ok-a",
                "idempotency_key": "k-digest",
                "response_mode": "raw",
            },
            session=session,
            surface="rest",
            trusted_local_admin=True,
        )
        assert replay.payload["idempotency_replay"] is True
        assert "_stackos_idempotency_request_sha256" not in replay.payload
        with pytest.raises(ConflictError, match="different request payload"):
            await dispatcher.dispatch(
                "test.stagedWrite",
                {"project_id": p.id, "mode": "ok-b", "idempotency_key": "k-digest"},
                session=session,
                surface="rest",
                trusted_local_admin=True,
            )


def test_idempotency_repository_converts_concurrent_integrity_error_to_conflict(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        p = ProjectRepository(session).create(slug="idem", name="Idem", domain="idem.test").data
        repo = IdempotencyKeyRepository(session)
        original_commit = session.commit

        def raise_race() -> None:
            raise IntegrityError("INSERT INTO idempotency_keys", {}, Exception("UNIQUE"))

        monkeypatch.setattr(session, "commit", raise_race)
        with pytest.raises(ConflictError, match="idempotency key conflict"):
            repo.check_or_create(
                project_id=p.id,
                tool_name="resource.upsert",
                idempotency_key="race-key",
            )
        monkeypatch.setattr(session, "commit", original_commit)


def test_plugin_sync_builtin_preserves_uncommitted_caller_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    PluginRepository._builtin_sync_generations.pop(engine, None)

    with Session(engine) as session:
        staged = Project(
            slug="staged-not-committed",
            name="Staged",
            domain="staged.test",
            locale="en-US",
        )
        session.add(staged)

        # 1) Sync while caller has staged uncommitted writes must NOT commit outer tx.
        PluginRepository(session).sync_builtin_plugins()
        assert session.exec(select(Plugin)).all()
        session.rollback()
        assert (
            session.exec(select(Project).where(Project.slug == "staged-not-committed")).first()
            is None
        )

    # 2) If plugin sync raises inside savepoint, caller's staged write survives!
    PluginRepository._builtin_sync_generations.pop(engine, None)
    with Session(engine) as session:
        staged2 = Project(
            slug="staged-survives-error",
            name="Staged 2",
            domain="staged2.test",
            locale="en-US",
        )
        session.add(staged2)
        repo = PluginRepository(session)
        monkeypatch.setattr(
            repo,
            "_sync_manifest",
            lambda _manifest: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        with pytest.raises(RuntimeError, match="boom"):
            repo.sync_builtin_plugins()
        session.commit()
        assert (
            session.exec(select(Project).where(Project.slug == "staged-survives-error")).first()
            is not None
        )


@pytest.mark.asyncio
async def test_user_session_repository_and_principal_verify_cache(
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clear_principal_verify_cache()
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    user_id = str(uuid4())
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(
            200,
            json={"id": user_id, "email_confirmed_at": "2026-12-01T00:00:00Z"},
        )

    original = httpx.AsyncClient
    monkeypatch.setattr(
        "stackos.auth.httpx.AsyncClient",
        lambda **kw: original(**kw, transport=httpx.MockTransport(respond)),
    )
    server_settings = settings.model_copy(
        update={
            "process_role": "server",
            "environment_id": "cache-env",
            "server_url": ORIGIN,
            "supabase_url": "http://127.0.0.1:18622",
            "supabase_anon_key": SecretStr("synthetic-anon"),
            "auth_verify_cache_ttl_seconds": 10.0,
        }
    )

    with Session(engine) as session:
        repo = UserSessionRepository(session)
        created = repo.create(
            token_digest="d1",
            environment_id="cache-env",
            server_origin=ORIGIN,
            user_id=user_id,
            csrf_digest="c1",
            encrypted_payload=b"enc",
            nonce=b"123456789012",
            expires_at=100,
        )
        assert repo.get_by_digest("d1") is not None
        repo.update_tokens(created, encrypted_payload=b"enc2", nonce=b"123456789013")
        assert repo.delete_expired(now=200) == 1
        assert repo.get_by_digest("d1") is None

        auth = ServerAuth(server_settings, session)
        p1 = await auth.principal("tok-cached")
        p2 = await auth.principal("tok-cached")
        assert p1 == p2 == UserPrincipal(user_id, "cache-env")
        assert calls == 1

        auth.invalidate_principal_token("tok-cached")
        await auth.principal("tok-cached")
        assert calls == 2

        auth.invalidate_principal_user(user_id)
        await auth.principal("tok-cached")
        assert calls == 3
    clear_principal_verify_cache()


# ---------------------------------------------------------------------------
# 6. Patterns Dialect, Server Boot, CLI db_path Guards, Bridge, Private Files,
#    & ServerSession Relocation + Middleware Error Mapping
# ---------------------------------------------------------------------------


def test_pattern_repository_dialect_insert_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        repo = PatternRepository(session)
        assert isinstance(repo._dialect_insert(Project), SqliteInsert)
        monkeypatch.setattr(
            session,
            "get_bind",
            lambda: SimpleNamespace(dialect=SimpleNamespace(name="postgresql")),
        )
        assert isinstance(repo._dialect_insert(Project), PgInsert)


def test_server_boot_skips_standalone_backup_and_telegram_restore(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    data_dir = tmp_path / "srv-data"
    state_dir = tmp_path / "srv-state"
    server_settings = Settings.model_construct(
        host="127.0.0.1",
        port=18680,
        data_dir=data_dir,
        state_dir=state_dir,
        log_level="INFO",
        process_role="server",
        environment_id="boot-env",
        server_url="http://127.0.0.1:18680",
        supabase_workdir=tmp_path,
        supabase_url="http://127.0.0.1:18681",
        database_url=SecretStr("postgresql://user:pass@127.0.0.1:5432/db"),
        supabase_anon_key=SecretStr("anon"),
        supabase_service_role_key=SecretStr("service"),
    )
    mem_engine = make_engine(tmp_path / "boot.db")
    SQLModel.metadata.create_all(mem_engine)
    stamp_server_engine(mem_engine, "boot-env")

    telegram_called = False

    async def _fail_telegram(*_args: Any, **_kwargs: Any) -> None:
        nonlocal telegram_called
        telegram_called = True

    monkeypatch.setattr("stackos.server.upgrade_to_head", lambda _s: SimpleNamespace())
    monkeypatch.setattr("stackos.server.make_settings_engine", lambda _s: mem_engine)
    monkeypatch.setattr("stackos.server.restore_telegram_accounts", _fail_telegram)
    monkeypatch.setattr(
        "stackos.task_delivery.mark_interrupted_connected_deliveries",
        lambda _ctx: None,
    )

    app = create_app(server_settings)
    with TestClient(app):
        job_ids = {job.id for job in app.state.scheduler.get_jobs()}
        assert BACKUP_MAINTENANCE_JOB_ID not in job_ids
        assert telegram_called is False


def test_cli_db_path_role_guards_do_not_crash(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runner = CliRunner()
    server_settings = Settings.model_construct(
        host="127.0.0.1",
        port=18690,
        data_dir=tmp_path / "data",
        state_dir=tmp_path / "state",
        process_role="server",
        environment_id="cli-srv",
        server_url="http://127.0.0.1:18690",
        supabase_workdir=tmp_path,
        supabase_url="http://127.0.0.1:18691",
        database_url=SecretStr("postgresql://u:p@127.0.0.1:5432/db"),
        supabase_anon_key=SecretStr("anon"),
        supabase_service_role_key=SecretStr("service"),
    )
    runtime_settings = Settings.model_construct(
        host="127.0.0.1",
        port=18692,
        data_dir=tmp_path / "rt-data",
        state_dir=tmp_path / "rt-state",
        process_role="runtime",
        environment_id="cli-rt",
        server_url="http://127.0.0.1:18690",
    )

    monkeypatch.setattr("stackos.cli.doctor_commands.get_settings", lambda: server_settings)
    doc_res = runner.invoke(cli_app, ["doctor", "--json"])
    assert doc_res.exception is None or isinstance(doc_res.exception, SystemExit)
    doc_payload = json.loads(doc_res.stdout)
    assert doc_payload["info"]["process_role"] == "server"
    assert doc_payload["info"]["database_backend"] == "postgresql"

    monkeypatch.setattr("stackos.cli.local_commands.get_settings", lambda: server_settings)
    rot_res = runner.invoke(cli_app, ["rotate-seed", "--reencrypt"])
    assert rot_res.exit_code == 2
    assert "PostgreSQL" in rot_res.output

    monkeypatch.setattr("stackos.cli.local_commands.get_settings", lambda: runtime_settings)
    mig_res = runner.invoke(cli_app, ["migrate"])
    assert mig_res.exit_code == 2
    assert "runtime" in mig_res.output


def test_bridge_context_supports_env_file_and_security_files_0600(tmp_path: Path) -> None:
    env_a = str(tmp_path / "a.env")
    env_b = str(tmp_path / "b.env")
    cmd_split = ["stackos", "mcp-bridge", "--env-file", env_a, "--runtime", "codex"]
    cmd_eq = ["stackos", "mcp-bridge", f"--env-file={env_a}", "--runtime", "codex"]
    cmd_other = ["stackos", "mcp-bridge", "--env-file", env_b, "--runtime", "codex"]

    parsed = _bridge_context(cmd_split)
    assert parsed is not None
    assert parsed[1]["--env-file"] == env_a
    assert command_matches(cmd_split, cmd_eq)
    assert not command_matches(cmd_split, cmd_other)

    secret_file = tmp_path / "private_dir" / "token.txt"
    write_private_text(secret_file, "top-secret\n")
    assert secret_file.read_text(encoding="utf-8") == "top-secret\n"
    assert stat.S_IMODE(secret_file.stat().st_mode) == 0o600
    assert stat.S_IMODE(secret_file.parent.stat().st_mode) == 0o700
    assert list(secret_file.parent.glob("*.tmp")) == []

    bin_file = tmp_path / "private_dir" / "key.bin"
    write_private_bytes(bin_file, b"\x00\x01\x02")
    assert bin_file.read_bytes() == b"\x00\x01\x02"
    assert stat.S_IMODE(bin_file.stat().st_mode) == 0o600


@pytest.mark.parametrize(
    ("status_code", "code", "expected_status", "expected_code"),
    [
        (403, "project_access_denied", 403, "project_access_denied"),
        (404, "project_access_denied", 404, "project_access_denied"),
        (403, "owner_boundary_required", 403, "owner_boundary_required"),
        (403, "csrf_failed", 403, "csrf_failed"),
        (403, "origin_failed", 403, "origin_failed"),
        (403, "runtime_scope_denied", 403, "runtime_scope_denied"),
        (403, "password_reset_required", 403, "password_reset_required"),
        (422, "ambiguous_identifier", 422, "ambiguous_identifier"),
        (403, "unknown_internal_code", 503, "server_unavailable"),
        (409, "project_access_denied", 503, "server_unavailable"),
    ],
)
def test_server_session_relocation_and_middleware_error_mapping(
    tmp_path: Path,
    status_code: int,
    code: str,
    expected_status: int,
    expected_code: str,
) -> None:
    assert cli_server_session is runtime_server_session
    assert cli_server_session.ServerSession is ServerSession

    rt_settings = Settings.model_construct(
        host="127.0.0.1",
        port=18695,
        data_dir=tmp_path / "data",
        state_dir=tmp_path / "state",
        process_role="runtime",
        environment_id="rt-env",
        server_url=ORIGIN,
    )
    session = ServerSession(rt_settings)
    saved = NativeSession(
        server_url=ORIGIN,
        environment_id="rt-env",
        user_id=str(uuid4()),
        cookie=SecretStr("stackos_session_x=abc"),
        csrf_token=SecretStr("csrf-token"),
    )
    response = httpx.Response(status_code, json={"detail": {"code": code}})
    with pytest.raises(SessionFailure) as exc_info:
        session._data_response(response, saved, "/api/v1/projects")
    assert exc_info.value.status == expected_status
    assert exc_info.value.code == expected_code


# ---------------------------------------------------------------------------
# 7. Astra Review Regression Coverage (Cold Imports, Tx/Cache, 0055 TextClause,
#    Custom ServerAccessPolicy across REST & MCP, Pattern RETURNING)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "module_name",
    [
        "stackos.local_runtime.service",
        "stackos.repositories.project_access",
        "stackos.cli.server_session",
    ],
)
def test_cold_subprocess_imports_have_no_cycles(module_name: str) -> None:
    repo_root = Path(__file__).resolve().parents[3]
    completed = subprocess.run(
        [sys.executable, "-c", f"import {module_name}"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert completed.returncode == 0, f"{module_name} failed cold import:\n{completed.stderr}"
    assert safe_download_headers is download_headers_mod.safe_download_headers
    assert sanitize_download_disposition is download_headers_mod.sanitize_download_disposition
    assert sanitize_download_media_type is download_headers_mod.sanitize_download_media_type

    import stackos.repositories.project_access as pa_mod

    assert "plugin.enable" in pa_mod.PLUGIN_ACTIVATION_OPERATIONS
    assert "runPlan.create" in pa_mod.PROJECT_PREPARATION_OPERATIONS
    assert "project.list" in pa_mod._PROJECT_DISCOVERY
    assert "tracker.startDelivery" in pa_mod._PROJECT_OPERATIONS


def test_plugin_sync_builtin_flushed_outer_tx_and_rollback_cache_invalidation() -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    PluginRepository._builtin_sync_generations.pop(engine, None)

    with Session(engine) as session:
        flushed = Project(
            slug="flushed-before-plugin-sync",
            name="Flushed Project",
            domain="flushed.test",
            locale="en-US",
        )
        session.add(flushed)
        # Flush empties session.new/dirty/deleted while keeping an open outer transaction.
        session.flush()
        assert not (session.new or session.dirty or session.deleted)
        assert session.in_transaction()

        repo = PluginRepository(session)
        plugins_in_tx = repo.list_plugins()
        assert plugins_in_tx

        # Nested savepoint commit inside outer tx must NOT prematurely publish process-wide cache.
        with session.begin_nested():
            session.flush()
        assert engine not in PluginRepository._builtin_sync_generations

        # Rolling back the outer transaction MUST discard the flushed project (never committed!)
        # AND invalidate repo's per-instance sync generation cache.
        session.rollback()
        assert not session.in_transaction()
        with Session(engine) as verify_session:
            assert (
                verify_session.exec(
                    select(Project).where(Project.slug == "flushed-before-plugin-sync")
                ).first()
                is None
            )
            assert verify_session.exec(select(Plugin)).all() == []
        assert engine not in PluginRepository._builtin_sync_generations

        # Calling list_plugins() on the SAME repo instance after rollback MUST re-sync cleanly!
        plugins_after_rollback = repo.list_plugins()
        assert plugins_after_rollback
        assert len(plugins_after_rollback) == len(plugins_in_tx)
        assert engine in PluginRepository._builtin_sync_generations

    # Verify outer commit publishes generation to the process-wide cache.
    PluginRepository._builtin_sync_generations.pop(engine, None)
    with Session(engine) as session:
        kept = Project(
            slug="flushed-and-committed",
            name="Kept Project",
            domain="kept.test",
            locale="en-US",
        )
        session.add(kept)
        session.flush()
        repo2 = PluginRepository(session)
        assert repo2.list_plugins()
        assert engine not in PluginRepository._builtin_sync_generations
        session.commit()
        assert engine in PluginRepository._builtin_sync_generations
        assert (
            session.exec(select(Project).where(Project.slug == "flushed-and-committed")).first()
            is not None
        )


def test_alembic_migration_0055_create_all_adoption_handles_reflected_textclause(
    settings: Settings,
) -> None:
    cfg = alembic_config(settings)
    engine = make_engine(settings.db_path)
    SQLModel.metadata.create_all(engine)

    mig_0055 = importlib.import_module(
        "stackos.db.migrations.versions.0055_project_owner_slug_and_order_scope"
    )
    reflected = sa_inspect(engine).get_indexes("projects")
    # Directly verify reflected SQLite partial indexes (TextClause sqlite_where)
    # never raise TypeError.
    for idx in reflected:
        assert mig_0055._is_global_slug_index(idx) is False
    engine.dispose()

    # Simulate lost-stamp / create_all adoption running migration 0055 over partial indexes.
    alembic_command.stamp(cfg, "0054_online_current_merge")
    alembic_command.upgrade(cfg, "0055_project_owner_slug_and_order_scope")
    alembic_command.upgrade(cfg, "0055_project_owner_slug_and_order_scope")

    engine_after = make_engine(settings.db_path)
    index_names = {idx["name"] for idx in sa_inspect(engine_after).get_indexes("projects")}
    assert {"ix_projects_slug", "uq_projects_owner_env_slug", "uq_projects_standalone_slug"} <= (
        index_names
    )
    engine_after.dispose()


@pytest.mark.asyncio
async def test_custom_operation_spec_server_access_honored_across_rest_and_mcp(
    s2_server_api: tuple[TestClient, Settings, dict[str, str], Callable[[str], None]],
) -> None:
    api, selected, users, login = s2_server_api
    login("u1")

    class _EmptyInput(MCPInput):
        pass

    async def _handler(_inp: _EmptyInput, _ctx: Any, _emit: Any) -> dict[str, Any]:
        return {"ok": True}

    custom_registry = OperationRegistry()
    # Override an operation name ("project.list") that SERVER_ACCESS_POLICIES normally admits
    # in server mode, tightening it to standalone_only via OperationSpec.server_access!
    custom_spec = OperationSpec(
        name="project.list",
        summary="Custom standalone-only override of project.list",
        input_model=_EmptyInput,
        output_model=dict,
        handler=_handler,
        surfaces=OperationSurfaces(
            mcp=OperationSurface(enabled=True),
            rest=OperationSurface(enabled=True, path="/api/v1/operations/project.list/call"),
        ),
        purpose="Verify custom OperationSpec.server_access override on REST and MCP",
        server_access=ServerAccessPolicy(mode="standalone_only"),
    )
    custom_registry.register(custom_spec)

    # 1) REST perimeter & route must honor custom OperationSpec.server_access -> 403
    original_registry = getattr(api.app.state, "operation_registry", None)  # type: ignore[attr-defined]
    api.app.state.operation_registry = custom_registry  # type: ignore[attr-defined]
    try:
        rest_res = _call_op(api, "project.list", {})
        assert rest_res.status_code == 403, rest_res.text
        assert rest_res.json()["detail"]["code"] == "owner_boundary_required"
    finally:
        api.app.state.operation_registry = original_registry  # type: ignore[attr-defined]

    # 2) authorize_operation, MCPDispatcher, OperationDispatcher(surface="mcp"), and direct
    #    check_call_grant must ALL honor the custom OperationSpec.server_access in server mode.
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)
    stamp_server_engine(engine, selected.environment_id or "s2-test-env")
    principal = UserPrincipal(users["u1"], selected.environment_id or "s2-test-env")

    with Session(engine) as session:
        session.info["operation_registry"] = custom_registry
        user_ctx = _make_user_ctx(
            session, user_id=principal.user_id, environment_id=principal.environment_id
        )

        with pytest.raises(ToolNotGrantedError, match="adapted owner boundary"):
            authorize_operation(user_ctx, "project.list", {})

        with pytest.raises(ToolNotGrantedError, match="adapted owner boundary"):
            await OperationDispatcher(custom_registry).dispatch(
                "project.list",
                {},
                session=user_ctx,
                surface="mcp",
                settings=selected,
            )

        mcp_ctx = build_context({}, user_ctx)
        mcp_ctx.extras["surface"] = "mcp"
        mcp_ctx.extras["settings"] = selected
        with pytest.raises(ToolNotGrantedError, match="adapted owner boundary"):
            check_call_grant("project.list", mcp_ctx, {})

    # 3) Full MCPDispatcher path with custom operation_registry in server mode
    tool_registry = ToolRegistry()
    tool_registry.register(
        ToolSpec(
            name="project.list",
            description="Custom overridden MCP tool",
            input_model=_EmptyInput,
            output_model=dict,
            handler=_handler,
            operation_name="project.list",
        )
    )
    mcp_dispatcher = MCPDispatcher(
        tool_registry,
        engine_resolver=lambda: engine,
        settings_resolver=lambda: selected,
        operation_registry=custom_registry,
    )
    fake_request = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(settings=selected)),
        headers={},
        url=SimpleNamespace(path="/mcp"),
        state=SimpleNamespace(
            principal=principal,
            local_runtime_connection_id=None,
            auth_scope="verified-user",
        ),
    )
    fake_req_ctx = SimpleNamespace(request=fake_request, meta=None, session=None, request_id="r1")
    mcp_res = await mcp_dispatcher.dispatch("project.list", {}, request_context=fake_req_ctx)  # type: ignore[arg-type]
    assert mcp_res.is_error is True
    assert mcp_res.payload["error"]["message"] == "ToolNotGrantedError"


def test_pattern_repository_refresh_entry_uses_returning_not_rowcount(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = make_memory_engine()
    SQLModel.metadata.create_all(engine)

    class _PsycopgRowcountMinusOneResult:
        """Emulate psycopg returning rowcount=-1 on INSERT ... SELECT ... ON CONFLICT."""

        def __init__(self, inner: Any) -> None:
            self._inner = inner
            self.rowcount = -1

        def first(self) -> Any:
            return self._inner.first()

    with Session(engine) as session:
        repo = PatternRepository(session)
        real_execute = session.execute

        def wrapped_execute(statement: Any, *args: Any, **kwargs: Any) -> Any:
            result = real_execute(statement, *args, **kwargs)
            if "ON CONFLICT" in str(statement).upper():
                return _PsycopgRowcountMinusOneResult(result)
            return result

        monkeypatch.setattr(session, "execute", wrapped_execute)

        bundle = PatternBundle(
            version="2026.12.1",
            entries=[
                BundledPattern(
                    bundled_id="bundle.pg-return-1",
                    key="pg-return-1",
                    title="PG Returning Insert",
                    summary="Inserted via RETURNING",
                    body="# Heading\nBody",
                    tags=["pg"],
                )
            ],
        )
        # Newly inserted row MUST be counted as inserted (NOT collision) despite rowcount == -1.
        first_res = repo.refresh_bundle(bundle.model_dump_json())
        assert first_res["inserted"] == 1
        assert first_res["collisions"] == 0

        # Custom pattern colliding by key MUST still be counted as collision.
        repo.upsert(
            key="pg-collide",
            title="Existing Custom",
            summary="Owner pattern",
            body="Custom body",
            tags=[],
        )
        collide_bundle = PatternBundle(
            version="2026.12.1",
            entries=[
                BundledPattern(
                    bundled_id="bundle.pg-collide",
                    key="pg-collide",
                    title="Bundled Colliding",
                    summary="Should collide",
                    body="Bundled body",
                    tags=[],
                )
            ],
        )
        collide_res = repo.refresh_bundle(collide_bundle.model_dump_json())
        assert collide_res["inserted"] == 0
        assert collide_res["collisions"] == 1

        # Deleted bundled pattern MUST be counted as deleted.
        inserted_detail = repo.get(key="pg-return-1")
        repo.delete(inserted_detail.id, expected_etag=inserted_detail.etag)
        deleted_res = repo.refresh_bundle(bundle.model_dump_json())
        assert deleted_res["deleted"] == 1
        assert deleted_res["inserted"] == 0
