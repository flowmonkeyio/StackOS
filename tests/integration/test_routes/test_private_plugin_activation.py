"""Deterministic server-mode plugin activation and project-scoped catalog proof.

Covers AC-1..AC-6 and R1..R8:
- Owner-scoped PluginRepository & ResourceRepository enforcement, catalog
  enabled_for_project projection, engine-normalized _builtin_sync_lock +
  PostgreSQL pg_advisory_xact_lock, and IntegrityError convergence on enable()
  and direct opt-out disable() while preserving strict opt-in finance ConflictError.
- Verified-owner server-mode plugin.enable / plugin.disable through
  OperationDispatcher, compact plugin.list enabled_for_project preservation,
  and standalone daemon-admin vs ui-* parity.
- Dual-layer fail-closed config_json tampering fences (api/operations.py
  canonical ToolNotGrantedError 403/-32007 + check_call_grant fail-closed matrix).
- Run-token anti-oracle / anti-leak ordering before authorize_project_refs and
  strict denials with zero DB mutation.
- Exact _CATALOG_READ GET/HEAD project-scoped REST routes and legacy write denial.
- Downstream AuthRepository, ActionCatalogMixin/ActionExecutionMixin, and
  FinanceConsole._project seam continuity while HTTP finance.status stays 403.
"""

from __future__ import annotations

import json
import re
import stat
import threading
import weakref
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlmodel import Session, select
from typer.testing import CliRunner

from stackos.actions import ActionRepository
from stackos.api.deps import get_settings
from stackos.auth import UserPrincipal, derive_ui_token
from stackos.cli import api_client as cli_api_client
from stackos.cli import app as cli_app
from stackos.cli.server_session import ServerSession
from stackos.db.models import Plugin, ProjectPlugin
from stackos.mcp.errors import ToolNotGrantedError
from stackos.mcp.permissions import check_call_grant
from stackos.mcp.tools.plugins import PluginEnableInput
from stackos.operations.dispatcher import OperationDispatcher
from stackos.operations.registry import build_operation_registry
from stackos.plugins.builtin_finance import FinanceConsole
from stackos.plugins.manifest import BUILTIN_PLUGIN_MANIFESTS
from stackos.repositories import plugins as plugin_repository_module
from stackos.repositories.base import ConflictError, NotFoundError, ValidationError
from stackos.repositories.plugins import PluginRepository
from stackos.repositories.project_access import authorize_operation
from stackos.repositories.resources import ResourceRepository
from stackos.repositories.run_plans import RunPlanRepository
from stackos.workflows.run_plan_grants import (
    RUN_PLAN_ADMIN_ONLY_TOOL_NAMES,
    parse_run_plan_mcp_tool_grants,
)

ORIGIN = "http://127.0.0.1:18540"


@pytest.fixture
def private_api(api, settings, monkeypatch):
    selected = settings.model_copy(
        update={
            "process_role": "server",
            "environment_id": "plugin-activation-test",
            "server_url": ORIGIN,
            "supabase_url": "http://127.0.0.1:18541",
            "supabase_anon_key": SecretStr("synthetic-anon"),
        }
    )
    api.app.state.settings = selected
    api.app.dependency_overrides[get_settings] = lambda: selected
    api.base_url = httpx.URL(ORIGIN)
    api.headers.clear()
    api.headers["Origin"] = ORIGIN
    users = {name: str(uuid4()) for name in ("u1", "u2")}

    def respond(request):
        if request.url.path.endswith("/user"):
            return httpx.Response(
                200,
                json={
                    "id": request.headers["authorization"].split()[-1],
                    "email_confirmed_at": "2026-11-10T00:00:00Z",
                },
            )
        user = users[json.loads(request.content)["email"].split("@")[0]]
        return httpx.Response(200, json={"access_token": user, "refresh_token": "synthetic"})

    original = httpx.AsyncClient
    monkeypatch.setattr(
        "stackos.auth.httpx.AsyncClient",
        lambda **kw: original(**kw, transport=httpx.MockTransport(respond)),
    )

    def login(name: str) -> str:
        api.cookies.clear()
        api.headers.pop("Authorization", None)
        api.headers["Origin"] = ORIGIN
        result = api.post(
            "/api/v1/auth/login",
            json={"email": f"{name}@example.test", "password": "password-123"},
        )
        assert result.status_code == 200, result.text
        csrf = result.json()["csrf_token"]
        api.headers["X-CSRF-Token"] = csrf
        return csrf

    return api, selected, users, login


def _create_project(api, slug: str) -> int:
    response = api.post(
        "/api/v1/projects",
        json={"slug": slug, "name": slug, "domain": "example.test"},
    )
    assert response.status_code == 201, response.text
    return int(response.json()["data"]["id"])


def _call_op(api, name: str, arguments: dict[str, object]):
    return api.post(f"/api/v1/operations/{name}/call", json={"arguments": arguments})


def _project_plugin_rows(engine, project_id: int) -> list[ProjectPlugin]:
    with Session(engine) as session:
        return list(
            session.exec(select(ProjectPlugin).where(ProjectPlugin.project_id == project_id)).all()
        )


def _bind_principal(session: Session, user_id: str, environment_id: str) -> UserPrincipal:
    principal = UserPrincipal(user_id, environment_id)
    session.info["user_principal"] = principal
    session.info["server_environment_id"] = environment_id
    return principal


# ---------------------------------------------------------------------------
# AC-1 / R3 / R6 / R7 — Owner-scoped repositories, sync locking & convergence
# ---------------------------------------------------------------------------


def test_plugin_and_resource_repositories_enforce_owner_scope_and_catalog_projection(
    private_api,
):
    api, selected, users, login = private_api
    login("u1")
    p1 = _create_project(api, "repo-u1")
    login("u2")
    p2 = _create_project(api, "repo-u2")

    with Session(api.app.state.engine) as session:
        _bind_principal(session, users["u1"], selected.environment_id)
        plugins = PluginRepository(session)
        resources = ResourceRepository(session)

        # Foreign project must raise NotFoundError everywhere, including BEFORE
        # _get_plugin_row in get_plugin and FIRST in catalog.
        for call in (
            lambda: plugins.get_plugin("finance", project_id=p2),
            lambda: plugins.get_plugin("nonexistent-plugin-slug", project_id=p2),
            lambda: plugins.list_plugins(project_id=p2),
            lambda: plugins.enable(project_id=p2, plugin_slug="finance"),
            lambda: plugins.disable(project_id=p2, plugin_slug="utils"),
            lambda: plugins.get_project_config(project_id=p2, plugin_slug="finance"),
            lambda: plugins.list_capabilities(project_id=p2),
            lambda: plugins.list_providers(project_id=p2),
            lambda: plugins.list_actions(project_id=p2),
            lambda: plugins.list_action_summaries(project_id=p2),
            lambda: plugins.get_action(key="sitemap.fetch", plugin_slug="utils", project_id=p2),
            lambda: plugins.list_resources(project_id=p2),
            lambda: plugins.catalog(project_id=p2),
            lambda: plugins.catalog(plugin_slug="nonexistent-plugin-slug", project_id=p2),
            lambda: plugins._enabled_map(p2),
            lambda: plugins._disabled_plugin_ids(p2),
            lambda: resources._disabled_plugin_ids(p2),
            lambda: resources.list_resources(project_id=p2),
            lambda: resources.query_records(project_id=p2),
        ):
            with pytest.raises(NotFoundError, match="project or child not found"):
                call()

        # Catalog projects enabled_for_project accurately when project_id is passed.
        before = plugins.catalog(plugin_slug="finance", project_id=p1)
        assert len(before.plugins) == 1
        assert before.plugins[0].plugin.enabled_for_project is None

        plugins.enable(project_id=p1, plugin_slug="finance")
        after_enable = plugins.catalog(plugin_slug="finance", project_id=p1)
        assert after_enable.plugins[0].plugin.enabled_for_project is True
        full_catalog = plugins.catalog(project_id=p1)
        by_slug = {entry.plugin.slug: entry.plugin for entry in full_catalog.plugins}
        assert by_slug["finance"].enabled_for_project is True
        assert by_slug["utils"].enabled_for_project is None

        # Populate _disabled_plugin_ids_cache for owned p1, then switch principal
        # to u2 on the same repository instance: _disabled_plugin_ids and
        # _enabled_map must check _require_project BEFORE cache lookup or DB read.
        plugins.disable(project_id=p1, plugin_slug="utils")
        disabled_ids = plugins._disabled_plugin_ids(p1)
        assert disabled_ids
        assert p1 in plugins._disabled_plugin_ids_cache

        _bind_principal(session, users["u2"], selected.environment_id)
        with pytest.raises(NotFoundError, match="project or child not found"):
            plugins._disabled_plugin_ids(p1)
        with pytest.raises(NotFoundError, match="project or child not found"):
            plugins._enabled_map(p1)

    # Standalone unscoped catalog(project_id=None) and ResourceRepository.list_resources(None)
    # remain intact when no principal is bound.
    with Session(api.app.state.engine) as standalone_session:
        catalog = PluginRepository(standalone_session).catalog(project_id=None)
        assert catalog.plugins
        assert all(entry.plugin.enabled_for_project is None for entry in catalog.plugins)
        assert ResourceRepository(standalone_session).list_resources(project_id=None)


def test_sync_builtin_plugins_normalizes_engine_holds_lock_and_runs_pg_advisory_lock(
    api, monkeypatch
):
    engine = api.app.state.engine
    monkeypatch.setattr(
        PluginRepository,
        "_builtin_sync_generations",
        weakref.WeakKeyDictionary(),
    )
    snapshot = SimpleNamespace(
        generation="j-act-01-norm-lock-1",
        manifests=BUILTIN_PLUGIN_MANIFESTS,
    )
    monkeypatch.setattr(
        plugin_repository_module,
        "get_builtin_plugin_manifest_snapshot",
        lambda: snapshot,
    )

    # 1. Engine normalization: Session bound to a Connection normalizes to Engine.
    sync_calls: list[str] = []
    original_sync = plugin_repository_module.sync_plugin_manifest

    def counted_sync(session, manifest):
        sync_calls.append(manifest.slug)
        return original_sync(session, manifest)

    monkeypatch.setattr(plugin_repository_module, "sync_plugin_manifest", counted_sync)
    with engine.connect() as conn, Session(bind=conn) as conn_session:
        PluginRepository(conn_session).sync_builtin_plugins()
    assert PluginRepository._builtin_sync_generations.get(engine) == snapshot.generation
    assert len(sync_calls) == len(BUILTIN_PLUGIN_MANIFESTS)

    with Session(engine) as eng_session:
        PluginRepository(eng_session).sync_builtin_plugins()
    assert len(sync_calls) == len(BUILTIN_PLUGIN_MANIFESTS)

    # 2. Concurrent threads serialize through _builtin_sync_lock and sync once.
    snapshot.generation = "j-act-01-concurrent-2"
    sync_calls.clear()
    active_workers = 0
    overlap_detected = False
    state_lock = threading.Lock()
    barrier = threading.Barrier(4)

    def serialized_sync(session, manifest):
        nonlocal active_workers, overlap_detected
        with state_lock:
            active_workers += 1
            if active_workers > 1:
                overlap_detected = True
        try:
            sync_calls.append(manifest.slug)
            return original_sync(session, manifest)
        finally:
            with state_lock:
                active_workers -= 1

    monkeypatch.setattr(plugin_repository_module, "sync_plugin_manifest", serialized_sync)
    errors: list[Exception] = []

    def worker():
        try:
            with Session(engine) as thread_session:
                repo = PluginRepository(thread_session)
                barrier.wait(timeout=5)
                repo.sync_builtin_plugins()
        except Exception as exc:  # pragma: no cover - surfaced via assertion below
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=15)
        assert not thread.is_alive()
    assert not errors
    assert overlap_detected is False
    assert len(sync_calls) == len(BUILTIN_PLUGIN_MANIFESTS)

    # 3. PostgreSQL dialect executes SELECT pg_advisory_xact_lock(<int64>) BEFORE upserts.
    snapshot.generation = "j-act-01-pg-lock-3"
    events: list[str] = []

    def ordered_sync(session, manifest):
        events.append(f"sync:{manifest.slug}")
        return original_sync(session, manifest)

    monkeypatch.setattr(plugin_repository_module, "sync_plugin_manifest", ordered_sync)

    with Session(engine) as session:
        real_conn = session.connection()

        class _FakePgConnection:
            dialect = SimpleNamespace(name="postgresql")

            def exec_driver_sql(self, statement: str, *args, **kwargs):
                events.append(f"sql:{statement}")
                return None

            def __getattr__(self, name: str):
                return getattr(real_conn, name)

        monkeypatch.setattr(session, "connection", lambda: _FakePgConnection())
        PluginRepository(session).sync_builtin_plugins()

    assert events, "expected advisory lock and manifest sync events"
    match = re.fullmatch(r"sql:SELECT pg_advisory_xact_lock\((-?\d+)\)", events[0])
    assert match is not None, events[0]
    lock_key = int(match.group(1))
    assert -(2**63) <= lock_key <= 2**63 - 1
    assert events[1] == f"sync:{BUILTIN_PLUGIN_MANIFESTS[0].slug}"

    # 4. Sync failure rolls back and never caches the failed generation.
    snapshot.generation = "j-act-01-pg-fail-4"

    def failing_sync(_session, _manifest):
        raise RuntimeError("synthetic sync failure")

    monkeypatch.setattr(plugin_repository_module, "sync_plugin_manifest", failing_sync)
    with Session(engine) as session, pytest.raises(RuntimeError, match="synthetic sync failure"):
        PluginRepository(session).sync_builtin_plugins()
    assert PluginRepository._builtin_sync_generations.get(engine) != "j-act-01-pg-fail-4"


def test_enable_and_opt_out_disable_integrity_convergence_and_finance_opt_in_conflict(
    private_api, monkeypatch
):
    api, selected, users, login = private_api
    login("u1")
    p1 = _create_project(api, "convergence-p1")
    engine = api.app.state.engine

    with Session(engine) as session:
        _bind_principal(session, users["u1"], selected.environment_id)
        repo = PluginRepository(session)

        # Strict opt-in finance disable without existing row retains ConflictError.
        with pytest.raises(ConflictError, match="plugin is not enabled for project"):
            repo.disable(project_id=p1, plugin_slug="finance")
        assert _project_plugin_rows(engine, p1) == []

        # Direct opt-out disable on fresh project (utils) creates explicit disabled row.
        disabled_utils = repo.disable(project_id=p1, plugin_slug="utils").data
        assert disabled_utils.enabled is False
        assert disabled_utils.config_json is None
        assert disabled_utils.enabled_at is None
        assert disabled_utils.disabled_at is not None

        # enable() IntegrityError convergence preserves winner's config_json when config_json=None.
        finance_plugin = session.exec(select(Plugin).where(Plugin.slug == "finance")).one()
        assert finance_plugin.id is not None
        winner_config = {"retained": {"from": "concurrent-winner"}}
        real_commit = session.commit
        race_injected = False

        def race_on_finance_enable():
            nonlocal race_injected
            if not race_injected:
                race_injected = True
                with Session(engine) as competing:
                    competing.add(
                        ProjectPlugin(
                            project_id=p1,
                            plugin_id=finance_plugin.id,
                            enabled=True,
                            config_json=winner_config,
                        )
                    )
                    competing.commit()
            return real_commit()

        monkeypatch.setattr(session, "commit", race_on_finance_enable)
        enabled_finance = repo.enable(project_id=p1, plugin_slug="finance", config_json=None).data
        monkeypatch.setattr(session, "commit", real_commit)
        assert race_injected is True
        assert enabled_finance.enabled is True
        assert enabled_finance.config_json == winner_config

        # enable() IntegrityError convergence merges config_json when supplied (standalone/admin).
        gtm_plugin = session.exec(select(Plugin).where(Plugin.slug == "gtm")).one()
        assert gtm_plugin.id is not None
        gtm_race_injected = False

        def race_on_gtm_enable():
            nonlocal gtm_race_injected
            if not gtm_race_injected:
                gtm_race_injected = True
                with Session(engine) as competing:
                    competing.add(
                        ProjectPlugin(
                            project_id=p1,
                            plugin_id=gtm_plugin.id,
                            enabled=True,
                            config_json={"winner": 1},
                        )
                    )
                    competing.commit()
            return real_commit()

        monkeypatch.setattr(session, "commit", race_on_gtm_enable)
        enabled_gtm = repo.enable(project_id=p1, plugin_slug="gtm", config_json={"merged": 2}).data
        monkeypatch.setattr(session, "commit", real_commit)
        assert gtm_race_injected is True
        assert enabled_gtm.enabled is True
        assert enabled_gtm.config_json == {"winner": 1, "merged": 2}

        # disable() opt-out IntegrityError convergence preserves winner's config_json and disables.
        seo_plugin = session.exec(select(Plugin).where(Plugin.slug == "seo")).one()
        assert seo_plugin.id is not None
        seo_race_injected = False

        def race_on_seo_disable():
            nonlocal seo_race_injected
            if not seo_race_injected:
                seo_race_injected = True
                with Session(engine) as competing:
                    competing.add(
                        ProjectPlugin(
                            project_id=p1,
                            plugin_id=seo_plugin.id,
                            enabled=True,
                            config_json={"seo_retained": True},
                        )
                    )
                    competing.commit()
            return real_commit()

        monkeypatch.setattr(session, "commit", race_on_seo_disable)
        disabled_seo = repo.disable(project_id=p1, plugin_slug="seo").data
        monkeypatch.setattr(session, "commit", real_commit)
        assert seo_race_injected is True
        assert disabled_seo.enabled is False
        assert disabled_seo.disabled_at is not None
        assert disabled_seo.config_json == {"seo_retained": True}


# ---------------------------------------------------------------------------
# AC-2 / R1 / R4 / R7 — Verified owner activation, compact plugin.list, parity
# ---------------------------------------------------------------------------


def test_verified_owner_activation_preserves_config_and_compact_plugin_list(private_api):
    api, _selected, _users, login = private_api
    login("u1")
    p1 = _create_project(api, "act-p1")
    p2 = _create_project(api, "act-p2")

    # Seed pre-existing config_json on disabled finance row for p1.
    preserved_config = {"workspaces": [{"key": "retained", "path": "/synthetic/not-opened"}]}
    with Session(api.app.state.engine) as session:
        repo = PluginRepository(session)
        repo.enable(project_id=p1, plugin_slug="finance", config_json=preserved_config)
        repo.disable(project_id=p1, plugin_slug="finance")

    # Verified owner enables finance without config_json -> preserves pre-existing config_json.
    enabled = _call_op(
        api,
        "plugin.enable",
        {"project_id": p1, "plugin_slug": "finance", "response_mode": "raw"},
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["data"]["enabled"] is True
    assert enabled.json()["data"]["config_json"] == preserved_config

    # Verified owner disables default-enabled utils directly on p1.
    disabled_utils = _call_op(
        api,
        "plugin.disable",
        {"project_id": p1, "plugin_slug": "utils", "response_mode": "raw"},
    )
    assert disabled_utils.status_code == 200, disabled_utils.text
    assert disabled_utils.json()["data"]["enabled"] is False
    assert disabled_utils.json()["data"]["enabled_at"] is None
    assert disabled_utils.json()["data"]["disabled_at"] is not None

    # Default compact plugin.list MUST retain enabled_for_project (R4).
    compact_list = _call_op(api, "plugin.list", {"project_id": p1})
    assert compact_list.status_code == 200, compact_list.text
    items = compact_list.json()["items"]
    by_slug = {item["slug"]: item for item in items}
    assert "enabled_for_project" in by_slug["finance"]
    assert by_slug["finance"]["enabled_for_project"] is True
    assert by_slug["utils"]["enabled_for_project"] is False
    assert "enabled_for_project" in by_slug["seo"]
    assert by_slug["seo"]["enabled_for_project"] is None

    # Verified owner disables finance -> preserves pre-existing config_json.
    disabled_finance = _call_op(
        api,
        "plugin.disable",
        {"project_id": p1, "plugin_slug": "finance", "response_mode": "raw"},
    )
    assert disabled_finance.status_code == 200, disabled_finance.text
    assert disabled_finance.json()["data"]["enabled"] is False
    assert disabled_finance.json()["data"]["config_json"] == preserved_config

    # Un-enabled strict opt-in finance disable on fresh p2 returns 409 ConflictError.
    conflict = _call_op(api, "plugin.disable", {"project_id": p2, "plugin_slug": "finance"})
    assert conflict.status_code == 409, conflict.text
    assert conflict.json()["code"] == -32008
    assert _project_plugin_rows(api.app.state.engine, p2) == []


def test_standalone_daemon_admin_and_ui_token_plugin_operation_parity(api, project_id, settings):
    ui_headers = {
        "Authorization": f"Bearer {derive_ui_token(settings.token_path.read_text().strip())}"
    }

    # Standalone daemon-admin retains full config_json authority on plugin.enable
    # and can call plugin.disable via generic operation route.
    enabled = _call_op(
        api,
        "plugin.enable",
        {
            "project_id": project_id,
            "plugin_slug": "finance",
            "config_json": {"daemon_only": True},
            "response_mode": "raw",
        },
    )
    assert enabled.status_code == 200, enabled.text
    assert enabled.json()["data"]["enabled"] is True
    assert enabled.json()["data"]["config_json"] == {"daemon_only": True}

    disabled = _call_op(
        api,
        "plugin.disable",
        {"project_id": project_id, "plugin_slug": "finance", "response_mode": "raw"},
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["data"]["enabled"] is False
    assert disabled.json()["data"]["config_json"] == {"daemon_only": True}

    # Standalone ui-* can enable without config_json, preserving config_json.
    ui_enable = api.post(
        "/api/v1/operations/plugin.enable/call",
        headers=ui_headers,
        json={
            "arguments": {
                "project_id": project_id,
                "plugin_slug": "finance",
                "response_mode": "raw",
            }
        },
    )
    assert ui_enable.status_code == 200, ui_enable.text
    assert ui_enable.json()["data"]["enabled"] is True
    assert ui_enable.json()["data"]["config_json"] == {"daemon_only": True}

    # Standalone ui-* config_json tampering raises canonical ToolNotGrantedError (403, -32007).
    for config in (None, {}, {"tampered": True}):
        denied = api.post(
            "/api/v1/operations/plugin.enable/call",
            headers=ui_headers,
            json={
                "arguments": {
                    "project_id": project_id,
                    "plugin_slug": "finance",
                    "config_json": config,
                }
            },
        )
        assert denied.status_code == 403, denied.text
        body = denied.json()
        assert body["code"] == -32007
        assert "UI plugin enablement" in body["detail"]

    # Standalone ui-* plugin.disable stays strictly 403.
    ui_disable = api.post(
        "/api/v1/operations/plugin.disable/call",
        headers=ui_headers,
        json={"arguments": {"project_id": project_id, "plugin_slug": "finance"}},
    )
    assert ui_disable.status_code == 403, ui_disable.text
    # Standalone missing project_id retains Pydantic 422 input validation.
    for op_name in ("plugin.enable", "plugin.disable"):
        missing_standalone = _call_op(api, op_name, {"plugin_slug": "finance"})
        assert missing_standalone.status_code == 422, missing_standalone.text
    with Session(api.app.state.engine) as session:
        assert (
            PluginRepository(session)
            .get_plugin("finance", project_id=project_id)
            .enabled_for_project
            is True
        )


# ---------------------------------------------------------------------------
# AC-3 / R2 / R7 — Dual-layer fail-closed config_json & check_call_grant matrix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("config", [None, {}, {"injected": True}])
def test_verified_user_http_config_json_raises_canonical_tool_not_granted_error(
    private_api, config
):
    api, _selected, _users, login = private_api
    login("u1")
    p1 = _create_project(api, "cfg-fence")

    response = _call_op(
        api,
        "plugin.enable",
        {"project_id": p1, "plugin_slug": "finance", "config_json": config},
    )
    assert response.status_code == 403, response.text
    body = response.json()
    assert body["code"] == -32007
    assert "verified user plugin enablement" in body["detail"]
    assert _project_plugin_rows(api.app.state.engine, p1) == []


@pytest.mark.asyncio
async def test_check_call_grant_and_dispatcher_plugin_activation_fail_closed_matrix(private_api):
    api, selected, users, login = private_api
    login("u1")
    p1 = _create_project(api, "perm-matrix")
    dispatcher = OperationDispatcher(build_operation_registry())

    with Session(api.app.state.engine) as session:
        principal = _bind_principal(session, users["u1"], selected.environment_id)

        # Layer 2 (OperationDispatcher -> check_call_grant) rejects config_json even
        # when api/operations.py is bypassed, and enforces missing project_id -> 403.
        for config in (None, {}, {"x": 1}):
            with pytest.raises(ToolNotGrantedError) as exc_info:
                await dispatcher.dispatch(
                    "plugin.enable",
                    {"project_id": p1, "plugin_slug": "finance", "config_json": config},
                    session=session,
                    surface="rest",
                    settings=selected,
                    auth_scope="verified-user",
                )
            assert exc_info.value.code == -32007
        for op_name in ("plugin.enable", "plugin.disable"):
            for missing_args in (
                {"plugin_slug": "finance"},
                {"project_id": None, "plugin_slug": "finance"},
            ):
                with pytest.raises(ToolNotGrantedError, match="owned project scope") as missing_exc:
                    await dispatcher.dispatch(
                        op_name,
                        missing_args,
                        session=session,
                        surface="rest",
                        settings=selected,
                        auth_scope="verified-user",
                    )
                assert missing_exc.value.code == -32007
        assert _project_plugin_rows(api.app.state.engine, p1) == []

        # Direct check_call_grant parsed_arguments matrix for plugin.enable.
        def valid_ctx(**overrides):
            extras = {
                "settings": selected,
                "surface": "rest",
                "auth_scope": "verified-user",
                **overrides.pop("extras", {}),
            }
            return SimpleNamespace(
                session=session,
                principal=overrides.pop("principal", principal),
                run_token=overrides.pop("run_token", None),
                run=overrides.pop("run", None),
                extras=extras,
                **overrides,
            )

        # Valid dict / BaseModel without config_json pass.
        check_call_grant("plugin.enable", valid_ctx(), {"project_id": p1, "plugin_slug": "finance"})
        check_call_grant(
            "plugin.enable",
            valid_ctx(),
            PluginEnableInput.model_validate({"project_id": p1, "plugin_slug": "finance"}),
        )
        check_call_grant("plugin.disable", valid_ctx(), None)

        # Invalid/unsafe parsed_arguments fail closed for plugin.enable.
        for bad_args in (
            None,
            {"project_id": p1, "plugin_slug": "finance", "config_json": None},
            {"project_id": p1, "plugin_slug": "finance", "config_json": {}},
            {"project_id": p1, "plugin_slug": "finance", "config_json": {"a": 1}},
            PluginEnableInput.model_validate(
                {"project_id": p1, "plugin_slug": "finance", "config_json": None}
            ),
            PluginEnableInput.model_validate(
                {"project_id": p1, "plugin_slug": "finance", "config_json": {"a": 1}}
            ),
            PluginEnableInput.model_construct(
                project_id=p1, plugin_slug="finance", config_json={"a": 1}
            ),
            SimpleNamespace(project_id=p1, plugin_slug="finance"),
            object(),
            "not-an-args-model",
        ):
            with pytest.raises(ToolNotGrantedError):
                check_call_grant("plugin.enable", valid_ctx(), bad_args)

        # Every context invariant fails closed for BOTH plugin.enable and plugin.disable.
        other_principal = UserPrincipal(users["u2"], selected.environment_id)
        standalone_settings = selected.model_copy(update={"process_role": "standalone"})
        wrong_env_settings = selected.model_copy(update={"environment_id": "other-env"})
        valid_enable_args = PluginEnableInput.model_validate(
            {"project_id": p1, "plugin_slug": "finance"}
        )

        for tool_name in ("plugin.enable", "plugin.disable"):
            for bad_ctx in (
                valid_ctx(principal=other_principal),
                valid_ctx(extras={"settings": None}),
                valid_ctx(extras={"settings": standalone_settings}),
                valid_ctx(extras={"settings": wrong_env_settings}),
                valid_ctx(extras={"surface": "mcp"}),
                valid_ctx(extras={"surface": "cli"}),
                valid_ctx(extras={"surface": None}),
                valid_ctx(extras={"auth_scope": "local-runtime"}),
                valid_ctx(extras={"auth_scope": "daemon-admin"}),
                valid_ctx(extras={"auth_scope": "ui-console-operation"}),
                valid_ctx(extras={"auth_scope": None}),
                valid_ctx(run_token="tok_anything"),
                valid_ctx(run_token=""),
                valid_ctx(run=SimpleNamespace(id=1, project_id=p1)),
            ):
                with pytest.raises(ToolNotGrantedError):
                    check_call_grant(tool_name, bad_ctx, valid_enable_args)

            session.info["local_runtime_connection_id"] = 42
            try:
                with pytest.raises(ToolNotGrantedError):
                    check_call_grant(tool_name, valid_ctx(), valid_enable_args)
            finally:
                session.info.pop("local_runtime_connection_id", None)


# ---------------------------------------------------------------------------
# AC-4 / R1 / R8 — Run-token anti-oracle / anti-leak and strict denials
# ---------------------------------------------------------------------------


def test_run_token_anti_oracle_and_anti_leak_on_plugin_activation(private_api):
    api, selected, users, login = private_api
    login("u1")
    p1 = _create_project(api, "oracle-u1")
    login("u2")
    p2 = _create_project(api, "oracle-u2")

    with Session(api.app.state.engine) as session:
        plans = RunPlanRepository(session)
        plan1 = plans.create(
            project_id=p1,
            run_plan_json={
                "schema_version": "stackos.run-plan.v1",
                "key": "oracle.u1",
                "title": "Oracle U1",
                "steps": [{"id": "work", "title": "Work"}],
            },
        ).data
        own_started = plans.start(plan1.id, project_id=p1).data
        plan2 = plans.create(
            project_id=p2,
            run_plan_json={
                "schema_version": "stackos.run-plan.v1",
                "key": "oracle.u2",
                "title": "Oracle U2",
                "steps": [{"id": "work", "title": "Work"}],
            },
        ).data
        foreign_started = plans.start(plan2.id, project_id=p2).data

    login("u1")
    for op_name in ("plugin.enable", "plugin.disable"):
        foreign_resp = _call_op(
            api,
            op_name,
            {
                "project_id": p1,
                "plugin_slug": "finance",
                "run_token": foreign_started.run_token,
            },
        )
        bogus_resp = _call_op(
            api,
            op_name,
            {
                "project_id": p1,
                "plugin_slug": "finance",
                "run_token": "tok_bogus_nonexistent",
            },
        )
        empty_resp = _call_op(
            api,
            op_name,
            {"project_id": p1, "plugin_slug": "finance", "run_token": ""},
        )
        own_resp = _call_op(
            api,
            op_name,
            {
                "project_id": p1,
                "plugin_slug": "finance",
                "run_token": own_started.run_token,
            },
        )
        for resp in (foreign_resp, bogus_resp, empty_resp, own_resp):
            assert resp.status_code == 403, resp.text
            body = resp.json()
            assert body["code"] == -32007
            assert body["data"] is None
            assert "run_id" not in resp.text
            assert "run_project_id" not in resp.text
        # Identical status and payload for foreign vs bogus run_token (zero oracle),
        # both with owned project_id and with missing project_id.
        missing_foreign = _call_op(
            api,
            op_name,
            {"plugin_slug": "finance", "run_token": foreign_started.run_token},
        )
        missing_bogus = _call_op(
            api,
            op_name,
            {"plugin_slug": "finance", "run_token": "tok_bogus_nonexistent"},
        )
        assert missing_foreign.status_code == 403, missing_foreign.text
        assert missing_bogus.status_code == 403, missing_bogus.text
        assert foreign_resp.json() == bogus_resp.json()
        assert missing_foreign.json() == missing_bogus.json() == foreign_resp.json()
        assert foreign_resp.json() == {
            "detail": (
                "plugin activation requires direct verified owner authority without a run token"
            ),
            "code": -32007,
            "retryable": False,
            "data": None,
            "retry_after": None,
            "hint": None,
        }

    assert _project_plugin_rows(api.app.state.engine, p1) == []
    assert _project_plugin_rows(api.app.state.engine, p2) == []

    # repo_root and missing project_id are rejected directly in authorize_operation.
    with Session(api.app.state.engine) as session:
        _bind_principal(session, users["u1"], selected.environment_id)
        with pytest.raises(ToolNotGrantedError, match="repo_root is local-only"):
            authorize_operation(
                session,
                "plugin.enable",
                {"project_id": p1, "plugin_slug": "finance", "repo_root": "/tmp"},
            )
        with pytest.raises(ToolNotGrantedError, match="an owned project scope is required"):
            authorize_operation(session, "plugin.enable", {"plugin_slug": "finance"})


def test_plugin_activation_strict_denials_with_zero_db_mutation(private_api):
    api, _selected, _users, login = private_api
    login("u1")
    p1 = _create_project(api, "deny-u1")
    login("u2")
    p2 = _create_project(api, "deny-u2")

    # 1. Foreign user targeting p1 -> 404.
    for op_name in ("plugin.enable", "plugin.disable"):
        foreign = _call_op(api, op_name, {"project_id": p1, "plugin_slug": "finance"})
        assert foreign.status_code == 404, foreign.text

    # 2. Missing or null project_id -> 403 (ToolNotGrantedError -32007); invalid -> 422.
    login("u1")
    for op_name in ("plugin.enable", "plugin.disable"):
        for missing_args in (
            {"plugin_slug": "finance"},
            {"project_id": None, "plugin_slug": "finance"},
            {},
        ):
            missing = _call_op(api, op_name, missing_args)
            assert missing.status_code == 403, (op_name, missing_args, missing.text)
            assert missing.json()["code"] == -32007
        for invalid_pid in ("abc", 0, -1, True):
            invalid = _call_op(api, op_name, {"project_id": invalid_pid, "plugin_slug": "finance"})
            assert invalid.status_code == 422, (op_name, invalid_pid, invalid.text)

    # 3. MCP calling plugin.enable / plugin.disable as verified owner -> -32007.
    init = api.post(
        "/mcp",
        headers={"Accept": "application/json, text/event-stream"},
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "plugin-activation-test", "version": "1"},
            },
        },
    )
    assert init.status_code == 200, init.text
    for op_name in ("plugin.enable", "plugin.disable"):
        for mcp_args in (
            {"project_id": p1, "plugin_slug": "finance"},
            {"plugin_slug": "finance"},
        ):
            mcp_resp = api.post(
                "/mcp",
                headers={"Accept": "application/json, text/event-stream"},
                json={
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "tools/call",
                    "params": {"name": op_name, "arguments": mcp_args},
                },
            )
            assert mcp_resp.status_code == 200, mcp_resp.text
            result = mcp_resp.json()["result"]
            assert result["isError"] is True, result
            assert result["structuredContent"]["code"] == -32007

    # 4. Legacy direct server REST routes -> 403.
    for action in ("enable", "disable"):
        legacy = api.post(f"/api/v1/projects/{p1}/plugins/finance/{action}", json={})
        assert legacy.status_code == 403, legacy.text

    # 5. Local-runtime token -> 403.
    issued = _call_op(api, "localRuntime.authorize", {"project_id": p1})
    assert issued.status_code == 200, issued.text
    runtime_credential = issued.json()["credential"]
    for op_name in ("plugin.enable", "plugin.disable"):
        runtime_resp = api.post(
            f"/api/v1/operations/{op_name}/call",
            headers={"Authorization": f"Bearer {runtime_credential}"},
            json={"arguments": {"project_id": p1, "plugin_slug": "finance"}},
        )
        assert runtime_resp.status_code == 403, runtime_resp.text

    # 6. Wrong Origin -> 403; missing/wrong CSRF -> 403; unauthenticated -> 401.
    for op_name in ("plugin.enable", "plugin.disable"):
        wrong_origin = api.post(
            f"/api/v1/operations/{op_name}/call",
            headers={"Origin": "http://evil.example"},
            json={"arguments": {"project_id": p1, "plugin_slug": "finance"}},
        )
        assert wrong_origin.status_code == 403, wrong_origin.text

        bad_csrf = api.post(
            f"/api/v1/operations/{op_name}/call",
            headers={"X-CSRF-Token": "wrong-csrf"},
            json={"arguments": {"project_id": p1, "plugin_slug": "finance"}},
        )
        assert bad_csrf.status_code == 403, bad_csrf.text

        saved_csrf = api.headers.pop("X-CSRF-Token")
        try:
            missing_csrf = _call_op(api, op_name, {"project_id": p1, "plugin_slug": "finance"})
            assert missing_csrf.status_code == 403, missing_csrf.text
        finally:
            api.headers["X-CSRF-Token"] = saved_csrf

    api.cookies.clear()
    for op_name in ("plugin.enable", "plugin.disable"):
        unauth = _call_op(api, op_name, {"project_id": p1, "plugin_slug": "finance"})
        assert unauth.status_code == 401, unauth.text

    # 7. Admin-only run-plan grants contract remains intact.
    assert {"plugin.enable", "plugin.disable"} <= RUN_PLAN_ADMIN_ONLY_TOOL_NAMES
    for tool_name in ("plugin.enable", "plugin.disable"):
        with pytest.raises(ValueError, match="admin/setup tool"):
            parse_run_plan_mcp_tool_grants({"step_tools": {"work": [tool_name]}})

    assert _project_plugin_rows(api.app.state.engine, p1) == []
    assert _project_plugin_rows(api.app.state.engine, p2) == []


# ---------------------------------------------------------------------------
# AC-5 / R8 — Exact _CATALOG_READ GET/HEAD routes with single owned project_id
# ---------------------------------------------------------------------------


def test_server_catalog_rest_reads_enforce_single_owned_project_id(private_api):
    api, _selected, _users, login = private_api
    login("u1")
    p1 = _create_project(api, "cat-u1")
    with Session(api.app.state.engine) as session:
        plans = RunPlanRepository(session)
        plan = plans.create(
            project_id=p1,
            run_plan_json={
                "schema_version": "stackos.run-plan.v1",
                "key": "cat.u1",
                "title": "Cat U1",
                "steps": [{"id": "work", "title": "Work"}],
            },
        ).data
        owned_run_id = plans.start(plan.id, project_id=p1).data.run_id

    login("u2")
    p2 = _create_project(api, "cat-u2")

    login("u1")
    admitted_routes: list[tuple[str, dict[str, str]]] = [
        ("/api/v1/plugins", {}),
        ("/api/v1/plugins/finance", {}),
        ("/api/v1/catalog", {}),
        ("/api/v1/catalog/utils", {}),
        ("/api/v1/capabilities", {}),
        ("/api/v1/providers", {}),
        ("/api/v1/actions", {}),
        ("/api/v1/actions/sitemap.fetch", {"plugin_slug": "utils"}),
    ]

    for path, extra in admitted_routes:
        get_ok = api.get(path, params={"project_id": str(p1), **extra})
        assert get_ok.status_code == 200, ("GET", path, get_ok.text)
        assert len(get_ok.content) > 0, path

        head_ok = api.head(path, params={"project_id": str(p1), **extra})
        assert head_ok.status_code == 200, ("HEAD", path, head_ok.text)
        assert head_ok.content == b"", (path, head_ok.content)
        head_length = head_ok.headers.get("content-length")
        assert head_length is None or int(head_length) == len(get_ok.content), (
            path,
            head_length,
            len(get_ok.content),
        )

        for method in ("GET", "HEAD"):
            missing = api.request(method, path, params=extra)
            assert missing.status_code == 403, (method, path, missing.text)

            # Child-only run_id without project_id must NOT bypass project_id scoping.
            child_only = api.request(method, path, params={"run_id": str(owned_run_id), **extra})
            assert child_only.status_code == 403, (method, path, child_only.text)

            foreign = api.request(method, path, params={"project_id": str(p2), **extra})
            assert foreign.status_code == 404, (method, path, foreign.text)

            nonexistent = api.request(method, path, params={"project_id": "999999", **extra})
            assert nonexistent.status_code == 404, (method, path, nonexistent.text)

            dup_same = api.request(method, f"{path}?project_id={p1}&project_id={p1}")
            assert dup_same.status_code == 422, (method, path, dup_same.text)

            dup_diff = api.request(method, f"{path}?project_id={p1}&project_id={p2}")
            assert dup_diff.status_code == 422, (method, path, dup_diff.text)

            for invalid_id in ("abc", "0", "-1", ""):
                invalid = api.request(method, path, params={"project_id": invalid_id, **extra})
                assert invalid.status_code == 422, (method, path, invalid_id, invalid.text)

            unknown_id = api.request(
                method, path, params={"project_id": str(p1), "unknown_id": "1", **extra}
            )
            assert unknown_id.status_code == 403, (method, path, unknown_id.text)

    # Unadmitted sibling routes and non-GET/HEAD methods stay closed (403).
    for method, path in (
        ("GET", f"/api/v1/capabilities/seo-content?project_id={p1}"),
        ("HEAD", f"/api/v1/capabilities/seo-content?project_id={p1}"),
        ("GET", f"/api/v1/providers/openai-images?project_id={p1}"),
        ("HEAD", f"/api/v1/providers/openai-images?project_id={p1}"),
        ("GET", f"/api/v1/plugins/finance/extra?project_id={p1}"),
        ("HEAD", f"/api/v1/plugins/finance/extra?project_id={p1}"),
        ("POST", f"/api/v1/plugins?project_id={p1}"),
    ):
        denied = api.request(method, path)
        assert denied.status_code == 403, (method, path, denied.text)

    # Enabling/disabling updates project-scoped GET and HEAD catalog reads without
    # affecting foreign projects.
    assert (
        _call_op(api, "plugin.enable", {"project_id": p1, "plugin_slug": "finance"}).status_code
        == 200
    )
    assert (
        _call_op(api, "plugin.disable", {"project_id": p1, "plugin_slug": "utils"}).status_code
        == 200
    )

    finance_cat = api.get("/api/v1/catalog/finance", params={"project_id": p1})
    assert finance_cat.status_code == 200, finance_cat.text
    assert finance_cat.json()["plugin"]["enabled_for_project"] is True
    finance_head = api.head("/api/v1/catalog/finance", params={"project_id": p1})
    assert finance_head.status_code == 200 and finance_head.content == b""
    fin_head_len = finance_head.headers.get("content-length")
    assert fin_head_len is None or int(fin_head_len) == len(finance_cat.content)
    assert api.get("/api/v1/catalog/utils", params={"project_id": p1}).status_code == 404
    assert api.head("/api/v1/catalog/utils", params={"project_id": p1}).status_code == 404

    login("u2")
    u2_utils = api.get("/api/v1/catalog/utils", params={"project_id": p2})
    assert u2_utils.status_code == 200, u2_utils.text
    assert u2_utils.json()["plugin"]["enabled_for_project"] is None
    u2_head = api.head("/api/v1/catalog/utils", params={"project_id": p2})
    assert u2_head.status_code == 200 and u2_head.content == b""
    u2_head_len = u2_head.headers.get("content-length")
    assert u2_head_len is None or int(u2_head_len) == len(u2_utils.content)


# ---------------------------------------------------------------------------
# AC-6 / R7 / R8 — Downstream AuthRepository, Actions, and FinanceConsole seams
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_direct_utils_disable_and_reenable_governs_auth_and_action_seams(private_api):
    api, selected, users, login = private_api
    login("u1")
    p1 = _create_project(api, "seam-utils")

    # Disable default-enabled utils directly on a fresh project without prior enable.
    disabled = _call_op(api, "plugin.disable", {"project_id": p1, "plugin_slug": "utils"})
    assert disabled.status_code == 200, disabled.text

    # 1. AuthRepository._require_provider_enabled_for_project blocks both direct
    # store+attach and attach_account while utils is disabled.
    store_attached = api.post(
        "/api/v1/auth/accounts/firecrawl",
        json={
            "display_name": "Firecrawl Blocked",
            "fields": {"api_key": "fc-test-blocked"},
            "attach_project_id": p1,
        },
    )
    assert store_attached.status_code == 409, store_attached.text
    assert "provider plugin is disabled for project" in store_attached.text

    global_account = api.post(
        "/api/v1/auth/accounts/firecrawl",
        json={
            "display_name": "Firecrawl Global",
            "fields": {"api_key": "fc-test-global"},
        },
    )
    assert global_account.status_code == 201, global_account.text
    credential_ref = global_account.json()["data"]["credential_ref"]

    attach_blocked = api.post(f"/api/v1/projects/{p1}/connections/accounts/{credential_ref}")
    assert attach_blocked.status_code == 409, attach_blocked.text
    assert "provider plugin is disabled for project" in attach_blocked.text

    # 2. ActionCatalogMixin & ActionExecutionMixin report plugin_disabled +
    # next_action.tool == "plugin.enable" while utils is disabled.
    with Session(api.app.state.engine) as session:
        _bind_principal(session, users["u1"], selected.environment_id)
        actions = ActionRepository(session)
        described = actions.describe(action_ref="utils.sitemap.fetch", project_id=p1)
        assert described.availability.status == "plugin_disabled"
        assert described.availability.executable is False
        assert described.exposure.state == "plugin_disabled"
        assert described.exposure.next_action is not None
        assert described.exposure.next_action.tool == "plugin.enable"
        assert described.exposure.next_action.arguments == {
            "project_id": p1,
            "plugin_slug": "utils",
        }

        with pytest.raises(ValidationError, match="action is disabled for this project") as exc:
            await actions.execute(
                project_id=p1,
                action_ref="utils.sitemap.fetch",
                input_json={"urls": ["https://example.test/sitemap.xml"]},
                dry_run=True,
            )
        assert exc.value.data["status"] == "plugin_disabled"
        assert exc.value.data["exposure"]["next_action"]["tool"] == "plugin.enable"

    http_run_blocked = _call_op(
        api,
        "action.run",
        {
            "project_id": p1,
            "action_ref": "utils.sitemap.fetch",
            "input_json": {"urls": ["https://example.test/sitemap.xml"]},
            "dry_run": True,
            "response_mode": "raw",
        },
    )
    assert http_run_blocked.status_code == 422, http_run_blocked.text
    assert http_run_blocked.json()["data"]["status"] == "plugin_disabled"
    assert http_run_blocked.json()["data"]["exposure"]["next_action"]["tool"] == "plugin.enable"

    # Re-enable utils -> AuthRepository and ActionCatalogMixin/ActionExecutionMixin become ready.
    reenabled = _call_op(api, "plugin.enable", {"project_id": p1, "plugin_slug": "utils"})
    assert reenabled.status_code == 200, reenabled.text

    attach_ok = api.post(f"/api/v1/projects/{p1}/connections/accounts/{credential_ref}")
    assert attach_ok.status_code == 200, attach_ok.text

    with Session(api.app.state.engine) as session:
        _bind_principal(session, users["u1"], selected.environment_id)
        actions = ActionRepository(session)
        ready_desc = actions.describe(action_ref="utils.sitemap.fetch", project_id=p1)
        assert ready_desc.availability.status == "ready"
        assert ready_desc.availability.executable is True
        dry_run_env = await actions.execute(
            project_id=p1,
            action_ref="utils.sitemap.fetch",
            input_json={"urls": ["https://example.test/sitemap.xml"]},
            dry_run=True,
        )
        assert dry_run_env.data.dry_run is True

    http_run_ok = _call_op(
        api,
        "action.run",
        {
            "project_id": p1,
            "action_ref": "utils.sitemap.fetch",
            "input_json": {"urls": ["https://example.test/sitemap.xml"]},
            "dry_run": True,
            "response_mode": "raw",
        },
    )
    assert http_run_ok.status_code == 200, http_run_ok.text


def test_finance_activation_governs_finance_console_project_seam_while_http_stays_403(private_api):
    api, selected, users, login = private_api
    login("u1")
    p1 = _create_project(api, "seam-fin-u1")
    login("u2")
    p2 = _create_project(api, "seam-fin-u2")
    login("u1")

    # HTTP finance.status stays strictly 403 in server mode before enable.
    assert _call_op(api, "finance.status", {"project_id": p1}).status_code == 403

    with Session(api.app.state.engine) as session:
        _bind_principal(session, users["u1"], selected.environment_id)
        console = FinanceConsole(session, selected)
        with pytest.raises(ToolNotGrantedError) as before_exc:
            console._project(p1)
        assert before_exc.value.data["finance_code"] == "plugin_not_enabled"
        with pytest.raises(NotFoundError):
            console._project(p2)

    # Enable finance -> FinanceConsole._project succeeds for owned p1 and rejects foreign p2,
    # while HTTP finance.status still remains 403 in server mode.
    assert (
        _call_op(api, "plugin.enable", {"project_id": p1, "plugin_slug": "finance"}).status_code
        == 200
    )
    assert _call_op(api, "finance.status", {"project_id": p1}).status_code == 403

    with Session(api.app.state.engine) as session:
        _bind_principal(session, users["u1"], selected.environment_id)
        console = FinanceConsole(session, selected)
        project = console._project(p1)
        assert project.id == p1
        with pytest.raises(NotFoundError):
            console._project(p2)

    # Disable finance -> FinanceConsole._project returns to plugin_not_enabled; HTTP stays 403.
    assert (
        _call_op(api, "plugin.disable", {"project_id": p1, "plugin_slug": "finance"}).status_code
        == 200
    )
    assert _call_op(api, "finance.status", {"project_id": p1}).status_code == 403

    with Session(api.app.state.engine) as session:
        _bind_principal(session, users["u1"], selected.environment_id)
        console = FinanceConsole(session, selected)
        with pytest.raises(ToolNotGrantedError) as after_exc:
            console._project(p1)
        assert after_exc.value.data["finance_code"] == "plugin_not_enabled"


# ---------------------------------------------------------------------------
# AC-2 / R4 / AC-6 — Real CLI ServerSession proof & PluginsView server reads
# ---------------------------------------------------------------------------


def test_cli_ops_call_plugin_activation_and_compact_list_via_real_server_session(
    private_api, tmp_path: Path, monkeypatch
):
    """Exercise real `stackos ops call plugin.{enable,disable,list}` over ServerSession -> ASGI."""
    api, selected, _users, login = private_api
    login("u1")
    p1 = _create_project(api, "cli-u1-main")
    p1_fresh = _create_project(api, "cli-u1-fresh")
    login("u2")
    p2 = _create_project(api, "cli-u2-foreign")

    # Seed pre-existing config_json on disabled finance row for p1 to prove preservation.
    preserved_config = {"workspaces": [{"key": "cli-retained", "path": "/synthetic/not-opened"}]}
    with Session(api.app.state.engine) as session:
        repo = PluginRepository(session)
        repo.enable(project_id=p1, plugin_slug="finance", config_json=preserved_config)
        repo.disable(project_id=p1, plugin_slug="finance")

    # Start a run plan on p1 to verify CLI `--run-token` is rejected without mutation.
    with Session(api.app.state.engine) as session:
        plans = RunPlanRepository(session)
        plan = plans.create(
            project_id=p1,
            run_plan_json={
                "schema_version": "stackos.run-plan.v1",
                "key": "cli.run-token.guard",
                "title": "CLI Run Token Guard",
                "steps": [{"id": "work", "title": "Work"}],
            },
        ).data
        own_run_token = plans.start(plan.id, project_id=p1).data.run_token

    cli_data = (tmp_path / "cli-data").resolve()
    cli_state = (tmp_path / "cli-state").resolve()
    cli_data.mkdir(mode=0o700)
    cli_state.mkdir(mode=0o700)
    cli_settings = selected.model_copy(
        update={
            "process_role": "runtime",
            "data_dir": cli_data,
            "state_dir": cli_state,
            "supabase_url": None,
            "supabase_anon_key": None,
            "supabase_service_role_key": None,
        }
    )

    recorded: list[tuple[str, str, dict[str, str]]] = []
    asgi_transport = api._transport
    assert asgi_transport is not None

    class _RecordingTransport(httpx.BaseTransport):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            recorded.append((request.method, request.url.path, dict(request.headers)))
            return asgi_transport.handle_request(request)

    recording_transport = _RecordingTransport()
    original_client = httpx.Client

    def _patched_client(**kwargs):
        kwargs = {key: value for key, value in kwargs.items() if key != "transport"}
        return original_client(transport=recording_transport, **kwargs)

    monkeypatch.setattr(httpx, "Client", _patched_client)
    monkeypatch.setattr(cli_api_client, "get_settings", lambda: cli_settings)

    # Real ServerSession.login against the ASGI server saves 0600 client-session.json.
    native = ServerSession(cli_settings)
    identity = native.login("u1@example.test", "password-123")
    assert identity["status"] == "authenticated"
    assert native.path.is_file()
    assert stat.S_IMODE(native.path.stat().st_mode) == 0o600
    assert not cli_settings.token_path.exists()
    recorded.clear()

    runner = CliRunner()

    # 1. Enable finance via stdin (`--input -`) + `--project <p1>`; preserves config_json.
    enable_res = runner.invoke(
        cli_app,
        ["ops", "call", "plugin.enable", "--project", str(p1), "--input", "-"],
        input=json.dumps({"plugin_slug": "finance"}),
    )
    assert enable_res.exit_code == 0, enable_res.output
    enable_payload = json.loads(enable_res.stdout)
    assert enable_payload["ok"] is True
    assert enable_payload["operation"] == "plugin.enable"
    assert enable_payload["data"]["plugin_slug"] == "finance"
    assert enable_payload["data"]["enabled"] is True
    with Session(api.app.state.engine) as session:
        assert PluginRepository(session).get_project_config(
            project_id=p1, plugin_slug="finance"
        ) == (preserved_config)

    # 2. Default compact `plugin.list` retains `enabled_for_project` for every plugin.
    list_after_enable = runner.invoke(cli_app, ["ops", "call", "plugin.list", "--project", str(p1)])
    assert list_after_enable.exit_code == 0, list_after_enable.output
    list_payload = json.loads(list_after_enable.stdout)
    assert list_payload["ok"] is True
    assert list_payload["operation"] == "plugin.list"
    by_slug = {item["slug"]: item for item in list_payload["items"]}
    assert "enabled_for_project" in by_slug["finance"]
    assert by_slug["finance"]["enabled_for_project"] is True
    assert "enabled_for_project" in by_slug["utils"]
    assert by_slug["utils"]["enabled_for_project"] is None
    assert "enabled_for_project" in by_slug["seo"]
    assert by_slug["seo"]["enabled_for_project"] is None

    # 3. Direct opt-out disable of default-enabled `utils` via temp JSON file (`--input <file>`).
    disable_utils_file = tmp_path / "disable-utils.json"
    disable_utils_file.write_text(json.dumps({"plugin_slug": "utils"}), encoding="utf-8")
    disable_utils_res = runner.invoke(
        cli_app,
        ["ops", "call", "plugin.disable", "--project", str(p1), "--input", str(disable_utils_file)],
    )
    assert disable_utils_res.exit_code == 0, disable_utils_res.output
    disable_utils_payload = json.loads(disable_utils_res.stdout)
    assert disable_utils_payload["ok"] is True
    assert disable_utils_payload["operation"] == "plugin.disable"
    assert disable_utils_payload["data"]["plugin_slug"] == "utils"
    assert disable_utils_payload["data"]["enabled"] is False

    list_after_disable_utils = runner.invoke(
        cli_app, ["ops", "call", "plugin.list", "--project", str(p1)]
    )
    assert list_after_disable_utils.exit_code == 0, list_after_disable_utils.output
    by_slug_2 = {
        item["slug"]: item for item in json.loads(list_after_disable_utils.stdout)["items"]
    }
    assert by_slug_2["finance"]["enabled_for_project"] is True
    assert by_slug_2["utils"]["enabled_for_project"] is False

    # 4. Disable finance via stdin; preserves pre-existing config_json and updates compact list.
    disable_fin_res = runner.invoke(
        cli_app,
        ["ops", "call", "plugin.disable", "--project", str(p1), "--input", "-"],
        input=json.dumps({"plugin_slug": "finance"}),
    )
    assert disable_fin_res.exit_code == 0, disable_fin_res.output
    assert json.loads(disable_fin_res.stdout)["data"]["enabled"] is False
    with Session(api.app.state.engine) as session:
        assert PluginRepository(session).get_project_config(
            project_id=p1, plugin_slug="finance"
        ) == (preserved_config)
    list_after_disable_fin = runner.invoke(
        cli_app, ["ops", "call", "plugin.list", "--project", str(p1)]
    )
    assert list_after_disable_fin.exit_code == 0, list_after_disable_fin.output
    by_slug_3 = {item["slug"]: item for item in json.loads(list_after_disable_fin.stdout)["items"]}
    assert by_slug_3["finance"]["enabled_for_project"] is False

    # 5. Un-enabled strict opt-in finance disable on fresh project -> 409 ConflictError.
    conflict_res = runner.invoke(
        cli_app,
        ["ops", "call", "plugin.disable", "--project", str(p1_fresh), "--input", "-"],
        input=json.dumps({"plugin_slug": "finance"}),
    )
    assert conflict_res.exit_code == 1
    assert "daemon API error 409" in conflict_res.stderr
    assert "-32008" in conflict_res.stderr
    assert _project_plugin_rows(api.app.state.engine, p1_fresh) == []

    # 6. `config_json` tampering rejected cleanly (both stdin and temp JSON file), zero DB writes.
    cfg_file = tmp_path / "enable-config.json"
    cfg_file.write_text(json.dumps({"plugin_slug": "finance", "config_json": {}}), encoding="utf-8")
    for argv, stdin_data in (
        (
            ["ops", "call", "plugin.enable", "--project", str(p1_fresh), "--input", "-"],
            json.dumps({"plugin_slug": "finance", "config_json": {"tampered": True}}),
        ),
        (
            ["ops", "call", "plugin.enable", "--project", str(p1_fresh), "--input", str(cfg_file)],
            None,
        ),
    ):
        cfg_denied = runner.invoke(cli_app, argv, input=stdin_data)
        assert cfg_denied.exit_code == 1
        assert "daemon API error 403" in cfg_denied.stderr
        assert "-32007" in cfg_denied.stderr
        assert "verified user plugin enablement" in cfg_denied.stderr
    assert _project_plugin_rows(api.app.state.engine, p1_fresh) == []

    # 7. CLI `--run-token` on plugin activation rejected cleanly with 403 / -32007.
    run_token_denied = runner.invoke(
        cli_app,
        [
            "ops",
            "call",
            "plugin.enable",
            "--project",
            str(p1_fresh),
            "--run-token",
            own_run_token,
            "--input",
            "-",
        ],
        input=json.dumps({"plugin_slug": "finance"}),
    )
    assert run_token_denied.exit_code == 1
    assert "daemon API error 403" in run_token_denied.stderr
    assert "-32007" in run_token_denied.stderr
    assert _project_plugin_rows(api.app.state.engine, p1_fresh) == []

    # 8. Foreign project_id rejected cleanly (404) across enable, disable, and list.
    for argv, stdin_data in (
        (
            ["ops", "call", "plugin.enable", "--project", str(p2), "--input", "-"],
            json.dumps({"plugin_slug": "finance"}),
        ),
        (
            ["ops", "call", "plugin.disable", "--project", str(p2), "--input", "-"],
            json.dumps({"plugin_slug": "utils"}),
        ),
        (["ops", "call", "plugin.list", "--project", str(p2)], None),
    ):
        foreign_denied = runner.invoke(cli_app, argv, input=stdin_data)
        assert foreign_denied.exit_code == 1
        assert "daemon API error 404" in foreign_denied.stderr
    assert _project_plugin_rows(api.app.state.engine, p2) == []

    # 9. Verify every request used ServerSession cookie + CSRF + Origin, never daemon bearer auth.
    assert recorded, "expected recorded ASGI requests from CLI ServerSession"
    for method, path, headers in recorded:
        assert "authorization" not in headers, (method, path, headers)
        assert headers.get("origin") == ORIGIN
        assert "cookie" in headers and headers.get("x-csrf-token")
        if path.startswith("/api/v1/operations/"):
            assert headers.get("x-stackos-client-surface") == "cli"
    assert not cli_settings.token_path.exists()
    assert not (cli_data / "stackos.db").exists()


def test_plugins_view_and_navigation_server_read_contract(private_api):
    """Verify every read endpoint consumed by PluginsView.vue and useProjectNavigation.ts."""
    api, _selected, _users, login = private_api
    login("u1")
    p1 = _create_project(api, "ui-read-u1")
    login("u2")
    p2 = _create_project(api, "ui-read-u2")
    login("u1")

    def read_plugins_view_bundle(project_id: int) -> dict[str, httpx.Response]:
        return {
            "plugins_compact": api.get(f"/api/v1/plugins?project_id={project_id}&compact=true"),
            "capabilities": api.get(f"/api/v1/capabilities?project_id={project_id}"),
            "providers": api.get(f"/api/v1/providers?project_id={project_id}"),
            "actions": _call_op(
                api,
                "action.list",
                {
                    "project_id": project_id,
                    "include_unavailable_integrations": True,
                    "response_mode": "raw",
                },
            ),
            "integrations": _call_op(
                api,
                "integration.list",
                {
                    "project_id": project_id,
                    "include_unavailable": True,
                    "response_mode": "raw",
                },
            ),
        }

    # Owned project: all 5 consumer endpoints succeed with 200 and accurate enablement state.
    initial = read_plugins_view_bundle(p1)
    for name, resp in initial.items():
        assert resp.status_code == 200, (name, resp.text)
    initial_plugins = {item["slug"]: item for item in initial["plugins_compact"].json()}
    assert initial_plugins["finance"]["enabled_for_project"] is None
    assert initial_plugins["utils"]["enabled_for_project"] is None
    assert any(p["plugin_slug"] == "utils" for p in initial["providers"].json())
    assert initial["integrations"].json()["project_id"] == p1

    # After disabling utils & enabling finance, PluginsView bundle reflects both immediately.
    assert (
        _call_op(api, "plugin.disable", {"project_id": p1, "plugin_slug": "utils"}).status_code
        == 200
    )
    assert (
        _call_op(api, "plugin.enable", {"project_id": p1, "plugin_slug": "finance"}).status_code
        == 200
    )

    updated = read_plugins_view_bundle(p1)
    for name, resp in updated.items():
        assert resp.status_code == 200, (name, resp.text)
    updated_plugins = {item["slug"]: item for item in updated["plugins_compact"].json()}
    assert updated_plugins["finance"]["enabled_for_project"] is True
    assert updated_plugins["utils"]["enabled_for_project"] is False
    assert not any(p["plugin_slug"] == "utils" for p in updated["providers"].json())
    assert not any(a["plugin_slug"] == "utils" for a in updated["actions"].json()["items"])
    assert not any(i["plugin_slug"] == "utils" for i in updated["integrations"].json()["items"])

    # Foreign project: all 5 consumer endpoints fail closed with 404.
    foreign = read_plugins_view_bundle(p2)
    for name, resp in foreign.items():
        assert resp.status_code == 404, (name, resp.text)
