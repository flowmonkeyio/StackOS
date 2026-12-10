"""Integration tests for the clean StackOS schema."""

from __future__ import annotations

import importlib
import json
import os
import secrets
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import SecretStr
from sqlmodel import Session

from stackos.browser.runtime import BROWSER_PROFILE_DIRNAME, browser_profile_dir
from stackos.communication_surface_bindings import communication_surface_binding_external_id
from stackos.config import Settings
from stackos.db.connection import database_url, make_engine, make_settings_engine
from stackos.db.migrate import alembic_config, current_alembic_version, upgrade_to_head
from tests.helpers.sqlite_schema import (
    SQLiteSnapshot,
    capture_database_snapshot,
    restore_database_snapshot,
)


def test_account_owner_migration_preserves_legacy_custody(isolated_alembic: Path) -> None:
    _run_alembic(["upgrade", "0040_local_runtime_connections"])
    with sqlite3.connect(isolated_alembic) as connection:
        connection.execute(
            "INSERT INTO integration_credentials "
            "(id, encrypted_payload, nonce, created_at, updated_at) "
            "VALUES (1, ?, ?, '2026-11-10', '2026-11-10')",
            (b"preserved-ciphertext", b"nonce"),
        )
        connection.execute(
            "INSERT INTO credentials (id, integration_credential_id, credential_ref, provider_key, "
            "display_name, display_name_key, auth_type, auth_method_key, status, "
            "created_at, updated_at) "
            "VALUES (1, 1, 'cred_legacy', 'openrouter', 'Legacy', 'legacy', 'api_key', 'api_key', "
            "'connected', '2026-11-10', '2026-11-10')"
        )
    _run_alembic(["upgrade", "head"])
    with sqlite3.connect(isolated_alembic) as connection:
        assert connection.execute(
            "SELECT owner_user_id, environment_id FROM credentials"
        ).fetchone() == (None, None)
        assert connection.execute(
            "SELECT encrypted_payload, nonce FROM integration_credentials"
        ).fetchone() == (b"preserved-ciphertext", b"nonce")
        connection.execute(
            "UPDATE credentials SET owner_user_id='synthetic-user', environment_id='synthetic-env'"
        )
    with pytest.raises(subprocess.CalledProcessError) as refused:
        _run_alembic(["downgrade", "0040_local_runtime_connections"])
    assert "Refusing to discard private Account ownership" in refused.value.stderr
    with sqlite3.connect(isolated_alembic) as connection:
        assert connection.execute("SELECT owner_user_id FROM credentials").fetchone() == (
            "synthetic-user",
        )


def test_database_target_refuses_runtime_and_preserves_url_escaping(tmp_path: Path) -> None:
    """Target selection is shared by sessions, startup and ConfigParser/Alembic."""
    standalone = Settings(data_dir=tmp_path / "data", state_dir=tmp_path / "state")
    assert database_url(standalone) == f"sqlite:///{standalone.db_path}"
    # URL handling only; real role/target validation has separate coverage.
    selected = standalone.model_copy(
        update={
            "process_role": "server",
            "database_url": SecretStr(
                "postgresql://postgres:fixture%25password@127.0.0.1:18922/postgres"
            ),
        }
    )
    expected = "postgresql+psycopg://postgres:fixture%25password@127.0.0.1:18922/postgres"
    assert database_url(selected) == expected
    assert alembic_config(selected).get_main_option("sqlalchemy.url") == expected
    with pytest.raises(ValueError, match="runtime has no application database"):
        make_settings_engine(standalone.model_copy(update={"process_role": "runtime"}))


@pytest.fixture
def postgres_settings(monkeypatch: pytest.MonkeyPatch) -> Settings:
    """Opt in with a prepared disposable Supabase server.env; never use defaults."""
    env_file = os.environ.get("STACKOS_TEST_POSTGRES_ENV_FILE")
    if not env_file:
        pytest.skip("real Postgres requires explicit STACKOS_TEST_POSTGRES_ENV_FILE")
    from stackos.config import get_settings

    monkeypatch.setenv("STACKOS_ENV_FILE", env_file)
    selected = get_settings()
    assert selected.process_role == "server"
    return selected


def test_postgres_migrate_cli_reports_safe_success(postgres_settings: Settings) -> None:
    """The real migration command must succeed after its database mutation."""
    result = subprocess.run(
        [sys.executable, "-m", "stackos", "migrate"],
        cwd=Path(__file__).resolve().parents[2],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "migrate: alembic upgraded to head (Postgres)."
    assert current_alembic_version(postgres_settings) == "0055_project_owner_slug_and_order_scope"
    assert postgres_settings.database_url is not None
    url = postgres_settings.database_url.get_secret_value()
    password = sa.engine.make_url(url).password
    assert password
    output = result.stdout + result.stderr
    assert url not in output
    assert password not in output


def test_postgres_migration_repositories_and_private_schema(postgres_settings: Settings) -> None:
    """Real driver, Alembic chain, repositories, reconnect, FKs and client denial."""
    import httpx
    from sqlmodel import Session, SQLModel

    from stackos.db.models import Project, Run, RunKind
    from stackos.execution_context import ExecutionContext
    from stackos.repositories.projects import ProjectRepository
    from stackos.repositories.runs import RunRepository

    selected = postgres_settings
    assert upgrade_to_head(selected).stamped_existing_schema is False
    assert current_alembic_version(selected) == "0055_project_owner_slug_and_order_scope"
    engine = make_settings_engine(selected)
    assert engine.dialect.name == "postgresql"
    try:
        with engine.connect() as connection:
            assert set(sa.inspect(connection).get_table_names()) >= EXPECTED_TABLES
            assert set(SQLModel.metadata.tables) <= set(sa.inspect(connection).get_table_names())
            assert connection.exec_driver_sql("SELECT current_schema()").scalar_one() == "stackos"
        SQLModel.metadata.create_all(engine)
        payload = {"nested": {"unicode": "持久化", "values": [None, True, 1, 1.25]}, "empty": {}}
        slug = f"pg-{uuid4().hex[:16]}"
        owner_env = selected.environment_id or "pg-schema"
        with Session(engine) as session:
            ExecutionContext.for_verified_user(
                user_id="pg-schema-owner",
                environment_id=owner_env,
                session=session,
            )
            project = (
                ProjectRepository(session)
                .create(
                    slug=slug, name="Postgres proof", domain="example.test", schedule_json=payload
                )
                .data
            )
            from stackos.repositories.tracker import TrackerRepository

            tracker = TrackerRepository(session)
            tracker.create_task(project_id=project.id, key="proof", title="Revision proof")
            tracker.update_task(
                project_id=project.id, task_key="proof", patch_json={"status": "in-progress"}
            )
            tracker.create_ticket(
                project_id=project.id, task_key="proof", key="proof-ticket", title="Ticket"
            )
            tracker.update_ticket(
                project_id=project.id,
                ticket_key="proof-ticket",
                patch_json={"status": "in-progress"},
            )
            completion = {"status": "complete", "completion_evidence_json": {"summary": "proof"}}
            tracker.update_ticket(
                project_id=project.id, ticket_key="proof-ticket", patch_json=completion
            )
            # Completing the sole child also completes its parent. Keep a
            # separate task for the uncommitted revision/rollback proof.
            tracker.create_task(project_id=project.id, key="writer", title="Writer")
            tracker.update_task(
                project_id=project.id, task_key="writer", patch_json={"status": "in-progress"}
            )
            tracker.update_task(
                project_id=project.id, task_key="writer", patch_json=completion, commit=False
            )
            assert (
                tracker.agent_stats(
                    project_id=project.id
                ).delivery_trends.totals.completed_tasks.total
                == 2
            )
            session.rollback()
            assert (
                tracker.agent_stats(
                    project_id=project.id
                ).delivery_trends.totals.completed_tasks.total
                == 1
            )
            tracker.update_task(project_id=project.id, task_key="writer", patch_json=completion)
            for delivery_status in ("running", "stopped", "stopped"):
                tracker.update_task(
                    project_id=project.id,
                    task_key="proof",
                    patch_json={"metadata_json": {"delivery": {"status": delivery_status}}},
                )
            trends = tracker.agent_stats(project_id=project.id).delivery_trends.totals
            assert trends.completed_tasks.total == 2
            assert trends.completed_tickets.total == 1
            assert trends.stops.total == 1
            run = (
                RunRepository(session)
                .start(project_id=project.id, kind=RunKind.ACTION, metadata_json=payload)
                .data
            )
            assert project.id and run.id
        engine.dispose()
        # New engine/session, persisted repository values and exact timestamps.
        engine = make_settings_engine(selected)
        assert upgrade_to_head(selected).stamped_existing_schema is False
        with Session(engine) as session:
            ExecutionContext.for_verified_user(
                user_id="pg-schema-owner",
                environment_id=owner_env,
                session=session,
            )
            loaded = ProjectRepository(session).get(project.id)
            assert loaded.schedule_json == payload
            assert loaded.created_at == project.created_at
            assert loaded.updated_at == project.updated_at
            loaded_run = RunRepository(session).get(run_id=run.id)
            assert loaded_run.metadata_json == payload
            assert loaded_run.started_at == run.started_at
            assert loaded_run.started_at.tzinfo is None
            session.add(Run(project_id=-1, kind=RunKind.ACTION))
            with pytest.raises(sa.exc.IntegrityError):
                session.commit()
            session.rollback()
            session.delete(session.get(Run, run.id))
            session.delete(session.get(Project, project.id))
            session.commit()
            replacement = (
                ProjectRepository(session)
                .create(slug=slug, name="Replacement", domain="example.test")
                .data
            )
            assert replacement.id > project.id
            session.delete(session.get(Project, replacement.id))
            session.commit()
        with engine.begin() as connection:
            for role in ("anon", "authenticated", "service_role"):
                with connection.begin_nested():
                    connection.exec_driver_sql(f'SET LOCAL ROLE "{role}"')
                    with (
                        pytest.raises(sa.exc.ProgrammingError, match="permission denied"),
                        connection.begin_nested(),
                    ):
                        connection.exec_driver_sql("SELECT id FROM stackos.projects LIMIT 1")
                    connection.exec_driver_sql("RESET ROLE")
        assert selected.supabase_anon_key and selected.supabase_service_role_key
        service_key = selected.supabase_service_role_key.get_secret_value()
        admin_headers = {"apikey": service_key, "Authorization": f"Bearer {service_key}"}
        credentials = {"email": f"{slug}@example.test", "password": secrets.token_urlsafe(24)}
        with httpx.Client(timeout=10, trust_env=False) as client:
            # A real valid Auth session ensures the Data API denies the schema,
            # rather than merely rejecting an invalid bearer before authorization.
            created = client.post(
                f"{selected.supabase_url}/auth/v1/admin/users",
                headers=admin_headers,
                json=credentials | {"email_confirm": True},
            )
            assert created.status_code == 200
            user_id = created.json()["id"]
            try:
                anon_key = selected.supabase_anon_key.get_secret_value()
                login = client.post(
                    f"{selected.supabase_url}/auth/v1/token?grant_type=password",
                    headers={"apikey": anon_key},
                    json=credentials,
                )
                assert login.status_code == 200
                token = login.json()["access_token"]
                response = client.get(
                    f"{selected.supabase_url}/rest/v1/projects?select=id",
                    headers={
                        "apikey": anon_key,
                        "Authorization": f"Bearer {token}",
                        "Accept-Profile": "stackos",
                    },
                )
                assert response.status_code == 406
                assert response.json()["code"] == "PGRST106"
            finally:
                deleted = client.delete(
                    f"{selected.supabase_url}/auth/v1/admin/users/{user_id}",
                    headers=admin_headers,
                )
                assert deleted.status_code == 200
        assert not (selected.data_dir / "stackos.db").exists()
    finally:
        engine.dispose()


def test_postgres_application_restart_reads_persisted_data(postgres_settings: Settings) -> None:
    """Exercise the real application lifespan and session dependency on Postgres."""
    from fastapi.testclient import TestClient
    from sqlmodel import Session

    from stackos.db.models import Project
    from stackos.execution_context import ExecutionContext
    from stackos.repositories.projects import ProjectRepository
    from stackos.server import create_app

    selected = postgres_settings
    slug = f"restart-{uuid4().hex[:16]}"
    owner_env = selected.environment_id or "pg-restart"
    for attempt in range(2):
        app = create_app(selected)
        with TestClient(app, base_url=selected.server_url) as client:
            health = client.get("/api/v1/health")
            assert health.status_code == 200
            assert health.json()["db_status"] == "ok"
            assert health.json()["scheduler_running"] is True
            assert app.state.engine.dialect.name == "postgresql"
            with Session(app.state.engine) as session:
                ExecutionContext.for_verified_user(
                    user_id="pg-restart-owner",
                    environment_id=owner_env,
                    session=session,
                )
                repository = ProjectRepository(session)
                if attempt == 0:
                    project = repository.create(
                        slug=slug,
                        name="Restart persistence",
                        domain="example.test",
                        schedule_json={"persisted": True},
                    ).data
                else:
                    loaded = repository.get(slug)
                    assert loaded.id == project.id
                    assert loaded.schedule_json == {"persisted": True}
                    assert loaded.created_at == project.created_at
                    session.delete(session.get(Project, loaded.id))
                    session.commit()
        assert not app.state.scheduler_running
    assert not (selected.data_dir / "stackos.db").exists()


@pytest.fixture(params=["standalone", "explicit-settings"])
def migration_upgrade(
    request,
    isolated_alembic: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Callable[[], None]:
    """Exercise legacy ciphertext with CLI settings and a conflicting ambient install."""

    def upgrade() -> None:
        if request.param == "standalone":
            _run_alembic(["upgrade", "head"])
            return
        from stackos.crypto.seed import ensure_seed_file

        selected = Settings()
        assert selected.db_path == isolated_alembic
        ambient = isolated_alembic.parent.parent / "ambient-state"
        ambient_seed = ensure_seed_file(ambient / "seed.bin")
        with monkeypatch.context() as patch:
            patch.setenv("STACKOS_STATE_DIR", str(ambient))
            patch.setenv("STACKOS_DATA_DIR", str(ambient / "data"))
            command.upgrade(alembic_config(selected), "head")
        assert (ambient / "seed.bin").read_bytes() == ambient_seed
        assert not (ambient / "data").exists()

    return upgrade


def test_programmatic_migration_preserves_selected_seed_for_subsequent_requests(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from stackos.crypto.aes_gcm import configure_seed_path, decrypt, encrypt
    from stackos.crypto.seed import ensure_seed_file

    selected = Settings(data_dir=tmp_path / "selected-data", state_dir=tmp_path / "selected-state")
    selected.ensure_dirs()
    seed = ensure_seed_file(selected.seed_path)
    configure_seed_path(selected.seed_path)
    ambient = tmp_path / "unrelated-missing-state"
    monkeypatch.setenv("STACKOS_STATE_DIR", str(ambient))
    for _ in range(2):
        upgrade_to_head(selected)
        ciphertext, nonce = encrypt(b"fixture secret", project_id=1, kind="fixture")
        assert (
            decrypt(ciphertext, nonce=nonce, project_id=1, kind="fixture", seed=seed)
            == b"fixture secret"
        )
    assert selected.seed_path.read_bytes() == seed
    assert not ambient.exists()


EXPECTED_TABLES: frozenset[str] = frozenset(
    {
        "tracker_receipt_projections",
        "action_calls",
        "action_delivery_admissions",
        "action_versions",
        "actions",
        "agent_requests",
        "agent_sessions",
        "approval_requests",
        "artifacts",
        "auth_providers",
        "user_sessions",
        "local_runtime_connections",
        "browser_action_receipts",
        "browser_profiles",
        "browser_sessions",
        "capabilities",
        "context_index_entries",
        "context_snapshots",
        "credential_accounts",
        "credential_refresh_events",
        "credential_scopes",
        "credential_usage_events",
        "credentials",
        "decisions",
        "durable_action_artifacts",
        "durable_action_attempts",
        "durable_action_items",
        "durable_action_jobs",
        "execution_context_artifacts",
        "execution_context_links",
        "execution_contexts",
        "experiment_observations",
        "experiment_variants",
        "experiments",
        "idempotency_keys",
        "integration_budgets",
        "integration_credentials",
        "learnings",
        "metric_snapshots",
        "oauth_states",
        "payload_secrets",
        "pattern_deletions",
        "patterns",
        "plugins",
        "project_events",
        "project_plugins",
        "project_setup_receipts",
        "project_workflow_templates",
        "projects",
        "provider_object_references",
        "project_credentials",
        "providers",
        "resource_records",
        "resources",
        "run_plan_steps",
        "run_plans",
        "run_step_calls",
        "run_steps",
        "runs",
        "scheduled_jobs",
        "task_tracker_lanes",
        "task_tracker_priorities",
        "task_trackers",
        "task_delivery_capacity",
        "managed_upgrades",
        "telegram_application",
        "tracker_revisions",
        "tracker_tasks",
        "tracker_ticket_dependencies",
        "tracker_ticket_links",
        "tracker_ticket_references",
        "tracker_tickets",
        "tracker_tombstones",
        "workflow_template_versions",
        "workflow_template_extensions",
        "workflow_templates",
        "workspace_bindings",
        "work_item_ownership",
    }
)

LEGACY_TABLES: frozenset[str] = frozenset(
    {
        "article_assets",
        "article_publishes",
        "article_versions",
        "articles",
        "authors",
        "clusters",
        "compliance_rules",
        "drift_baselines",
        "eeat_criteria",
        "eeat_evaluations",
        "gsc_metrics",
        "gsc_metrics_daily",
        "internal_links",
        "publish_targets",
        "redirects",
        "research_sources",
        "schema_emits",
        "topics",
        "voice_profiles",
    }
)

REJECTED_FINANCE_TABLES: frozenset[str] = frozenset(
    {
        "finance_books",
        "finance_journal_entries",
        "finance_journal_lines",
        "finance_period_events",
        "finance_periods",
    }
)


@pytest.fixture
def isolated_alembic(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    data_dir = tmp_path / "data"
    state_dir = tmp_path / "state"
    monkeypatch.setenv("STACKOS_DATA_DIR", str(data_dir))
    monkeypatch.setenv("STACKOS_STATE_DIR", str(state_dir))
    yield data_dir / "stackos.db"


@pytest.fixture(scope="module")
def empty_0025_schema(tmp_path_factory: pytest.TempPathFactory) -> SQLiteSnapshot:
    """Run legacy setup once; no tested migration or seeded data is cached."""
    root = tmp_path_factory.mktemp("empty-0025-schema")
    settings = Settings(data_dir=root / "data", state_dir=root / "state")
    _run_alembic(
        ["upgrade", "0025_visible_chromium_profiles"],
        env={
            **os.environ,
            "STACKOS_DATA_DIR": str(settings.data_dir),
            "STACKOS_STATE_DIR": str(settings.state_dir),
        },
    )
    with sqlite3.connect(settings.db_path) as connection:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchall() == [
            ("0025_visible_chromium_profiles",)
        ]
        tables = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        for (table,) in tables:
            if table != "alembic_version":
                quoted = table.replace('"', '""')
                assert connection.execute(f'SELECT COUNT(*) FROM "{quoted}"').fetchone() == (0,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    assert not settings.seed_path.exists()
    engine = make_engine(settings.db_path)
    try:
        return capture_database_snapshot(engine)
    finally:
        engine.dispose()


@pytest.fixture
def legacy_0025_database(isolated_alembic: Path, empty_0025_schema: SQLiteSnapshot) -> None:
    """Copy a pristine starting revision into this test's independent file."""
    assert not isolated_alembic.exists()
    settings = Settings()
    assert settings.db_path == isolated_alembic
    settings.ensure_dirs()
    engine = make_engine(isolated_alembic)
    try:
        restore_database_snapshot(engine, empty_0025_schema)
    finally:
        engine.dispose()


def _run_alembic(
    args: list[str], cwd: Path | None = None, *, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    repo_root = Path(__file__).resolve().parents[2]
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=cwd or repo_root,
        check=True,
        capture_output=True,
        text=True,
        env=os.environ.copy() if env is None else env,
    )


@contextmanager
def _legacy_project_session(engine):
    """Use the historical Project projection while preparing pre-0039 fixtures.

    These fixtures deliberately execute current unchanged repositories against
    older schemas. Ownership did not exist there. Defer only those two new
    fields in this session; retain real rows, FKs and all migration assertions.
    This is test setup, never a production legacy-schema fallback.
    """
    from sqlalchemy.orm import defer
    from sqlmodel import Session

    from stackos.db.models import Project

    with Session(engine) as session:

        @sa.event.listens_for(session, "do_orm_execute")
        def historical_projection(state):
            if state.is_select and any(
                item.get("expr") is Project for item in state.statement.column_descriptions
            ):
                state.statement = state.statement.options(
                    defer(Project.environment_id), defer(Project.owner_user_id)
                )

        yield session


def _insert_legacy_project(
    conn: sqlite3.Connection,
    *,
    project_id: int,
    now: str,
) -> None:
    conn.execute(
        """
        INSERT INTO projects
        (id, slug, name, domain, locale, is_active, created_at, updated_at)
        VALUES (?, ?, ?, ?, 'en-US', 1, ?, ?)
        """,
        (
            project_id,
            f"legacy-project-{project_id}",
            f"Legacy Project {project_id}",
            f"legacy-{project_id}.example.test",
            now,
            now,
        ),
    )


def _insert_legacy_account(
    conn: sqlite3.Connection,
    *,
    integration_id: int,
    credential_id: int,
    project_id: int,
    credential_ref: str,
    ciphertext: bytes,
    nonce: bytes,
    label: str,
    now: str,
) -> None:
    config_json = json.dumps(
        {
            "auth_method_key": "api_key",
            "profile_key": "default",
            "label": label,
        }
    )
    conn.execute(
        """
        INSERT INTO integration_credentials
        (id, project_id, kind, profile_key, encrypted_payload, nonce,
         config_json, created_at, updated_at)
        VALUES (?, ?, 'openrouter', 'default', ?, ?, ?, ?, ?)
        """,
        (integration_id, project_id, ciphertext, nonce, config_json, now, now),
    )
    conn.execute(
        """
        INSERT INTO credentials
        (id, project_id, integration_credential_id, credential_ref, provider_key,
         auth_type, auth_method_key, profile_key, status, config_json,
         created_at, updated_at)
        VALUES (?, ?, ?, ?, 'openrouter', 'api-key', 'api_key', 'default',
                'connected', ?, ?, ?)
        """,
        (credential_id, project_id, integration_id, credential_ref, config_json, now, now),
    )


def _list_tables(db_path: Path) -> set[str]:
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%' "
            "AND name NOT LIKE 'alembic_%'"
        )
        return {row[0] for row in cur.fetchall()}
    finally:
        conn.close()


def _table_columns(db_path: Path, table_name: str) -> set[str]:
    conn = sqlite3.connect(db_path)
    try:
        cur = conn.execute(f"PRAGMA table_info({table_name})")
        return {row[1] for row in cur.fetchall()}
    finally:
        conn.close()


@pytest.mark.usefixtures("legacy_0025_database")
def test_global_account_migration_preserves_and_reencrypts_legacy_credentials(
    isolated_alembic: Path,
    migration_upgrade: Callable[[], None],
) -> None:
    from stackos.crypto.aes_gcm import decrypt_account, encrypt
    from stackos.crypto.seed import ensure_seed_file

    seed_path = isolated_alembic.parent.parent / "state" / "seed.bin"
    seed = ensure_seed_file(seed_path)
    ciphertext, nonce = encrypt(
        b'{"api_key":"legacy-secret"}',
        project_id=1,
        kind="openrouter",
        seed=seed,
    )
    now = "2026-07-24 00:00:00"

    conn = sqlite3.connect(isolated_alembic)
    try:
        conn.execute(
            """
            INSERT INTO projects
            (id, slug, name, domain, locale, is_active, created_at, updated_at)
            VALUES
            (1, 'legacy-project', 'Legacy Project', 'example.com', 'en-US', 1, ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO integration_credentials
            (id, project_id, kind, profile_key, encrypted_payload, nonce,
            config_json, created_at, updated_at)
            VALUES
            (1, 1, 'openrouter', 'default', ?, ?,
             '{"auth_method_key":"api_key","profile_key":"default","label":"Openrouter - Default"}',
             ?, ?)
            """,
            (ciphertext, nonce, now, now),
        )
        conn.execute(
            """
            INSERT INTO credentials
            (id, project_id, integration_credential_id, credential_ref, provider_key,
             auth_type, auth_method_key, profile_key, status, config_json,
             created_at, updated_at)
            VALUES
            (1, 1, 1, 'cred_legacy', 'openrouter',
             'api-key', 'api_key', 'default', 'connected',
             '{"auth_method_key":"api_key","profile_key":"default","label":"Openrouter - Default"}',
             ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO credentials
            (id, project_id, integration_credential_id, credential_ref, provider_key,
             auth_type, auth_method_key, profile_key, status, revoked_at, config_json,
             created_at, updated_at)
            VALUES
            (2, 1, NULL, 'cred_revoked', 'openrouter',
             'api-key', 'api_key', 'retired', 'revoked', ?,
             '{"auth_method_key":"api_key","label":"Retired"}', ?, ?)
            """,
            (now, now, now),
        )
        conn.commit()
    finally:
        conn.close()

    migration_upgrade()

    conn = sqlite3.connect(isolated_alembic)
    try:
        account = conn.execute(
            """
            SELECT credential_ref, provider_key, display_name, display_name_key,
                   integration_credential_id, config_json
            FROM credentials WHERE id = 1
            """
        ).fetchone()
        assert account is not None
        assert account[:4] == (
            "cred_legacy",
            "openrouter",
            "Openrouter - Default",
            "openrouter - default",
        )
        assert account[4] == 1
        assert conn.execute(
            "SELECT COUNT(*) FROM credentials WHERE credential_ref = 'cred_revoked'"
        ).fetchone() == (0,)
        assert "profile_key" not in json.loads(account[5])
        assert conn.execute(
            "SELECT project_id, credential_id FROM project_credentials"
        ).fetchall() == [(1, 1)]
        encrypted = conn.execute(
            "SELECT encrypted_payload, nonce FROM integration_credentials WHERE id = 1"
        ).fetchone()
        assert encrypted is not None
        assert (
            decrypt_account(
                encrypted[0],
                nonce=encrypted[1],
                credential_ref="cred_legacy",
                provider_key="openrouter",
                seed=seed,
            )
            == b'{"api_key":"legacy-secret"}'
        )
    finally:
        conn.close()


@pytest.mark.usefixtures("legacy_0025_database")
def test_global_account_migration_preserves_credential_foreign_key_children(
    isolated_alembic: Path,
) -> None:
    from stackos.crypto.aes_gcm import decrypt_account, encrypt
    from stackos.crypto.seed import ensure_seed_file

    seed = ensure_seed_file(isolated_alembic.parent.parent / "state" / "seed.bin")
    legacy_secret = b'{"api_key":"legacy-child-secret"}'
    ciphertext, nonce = encrypt(
        legacy_secret,
        project_id=1,
        kind="openrouter",
        seed=seed,
    )
    now = "2026-07-24 00:00:00"

    conn = sqlite3.connect(isolated_alembic)
    try:
        _insert_legacy_project(conn, project_id=1, now=now)
        _insert_legacy_account(
            conn,
            integration_id=1,
            credential_id=1,
            project_id=1,
            credential_ref="cred_children",
            ciphertext=ciphertext,
            nonce=nonce,
            label="Children",
            now=now,
        )
        conn.execute(
            """
            INSERT INTO credential_scopes (id, credential_id, scope, created_at)
            VALUES (11, 1, 'read:models', ?)
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO credential_accounts
            (id, credential_id, provider_account_id, display_name, metadata_json,
             created_at, updated_at)
            VALUES (12, 1, 'provider-account', 'Provider Account', '{"tier":"pro"}', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO provider_object_references
            (id, project_id, credential_id, provider_key, provider_account_id, object_type,
             provider_object_id, safe_ref, display_name, metadata_json, stale_at,
             created_at, updated_at)
            VALUES (13, 1, 1, 'openrouter', 'provider-account', 'model', 'model-1',
                    'safe_model_1', 'Model One', '{"source":"legacy"}', NULL, ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO action_calls
            (id, project_id, credential_id, action_key, plugin_slug, provider_key, operation,
             status, dry_run, idempotency_key, credential_ref, cost_cents, created_at)
            VALUES (14, 1, 1, 'openrouter.models.list', 'test-plugin', 'openrouter', 'list',
                    'success', 0, 'legacy-child-action', 'cred_children', 0, ?)
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO credential_usage_events
            (id, credential_id, project_id, provider_key, operation, status,
             metadata_json, created_at)
            VALUES (15, 1, 1, 'openrouter', 'list', 'success', '{"source":"legacy"}', ?)
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO credential_refresh_events
            (id, credential_id, project_id, provider_key, status, metadata_json, created_at)
            VALUES (16, 1, 1, 'openrouter', 'success', '{"source":"legacy"}', ?)
            """,
            (now,),
        )
        conn.execute(
            """
            INSERT INTO oauth_states
            (id, project_id, provider_key, credential_id, integration_credential_id, state,
             redirect_uri, expires_at, consumed_at, created_at)
            VALUES (17, 1, 'openrouter', 1, 1, 'legacy-child-state',
                    'https://example.test/callback', NULL, NULL, ?)
            """,
            (now,),
        )
        conn.commit()
    finally:
        conn.close()

    _run_alembic(["upgrade", "head"])

    conn = sqlite3.connect(isolated_alembic)
    try:
        assert conn.execute(
            "SELECT id, credential_id, scope FROM credential_scopes"
        ).fetchall() == [(11, 1, "read:models")]
        assert conn.execute(
            "SELECT id, credential_id, provider_account_id FROM credential_accounts"
        ).fetchall() == [(12, 1, "provider-account")]
        assert conn.execute(
            """
            SELECT id, project_id, credential_id, safe_ref
            FROM provider_object_references
            """
        ).fetchall() == [(13, 1, 1, "safe_model_1")]
        assert conn.execute(
            "SELECT id, credential_id, credential_ref FROM action_calls"
        ).fetchall() == [(14, 1, "cred_children")]
        assert conn.execute("SELECT id, credential_id FROM credential_usage_events").fetchall() == [
            (15, 1)
        ]
        assert conn.execute(
            "SELECT id, credential_id FROM credential_refresh_events"
        ).fetchall() == [(16, 1)]
        oauth_state = conn.execute(
            """
            SELECT id, attach_project_id, credential_id, integration_credential_id, consumed_at
            FROM oauth_states
            """
        ).fetchone()
        assert oauth_state is not None
        assert oauth_state[:4] == (17, 1, 1, 1)
        assert oauth_state[4] is not None
        encrypted = conn.execute(
            "SELECT encrypted_payload, nonce FROM integration_credentials WHERE id = 1"
        ).fetchone()
        assert encrypted is not None
        assert (
            decrypt_account(
                encrypted[0],
                nonce=encrypted[1],
                credential_ref="cred_children",
                provider_key="openrouter",
                seed=seed,
            )
            == legacy_secret
        )
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()


@pytest.mark.usefixtures("legacy_0025_database")
def test_global_account_backing_repair_is_a_healthy_noop(
    isolated_alembic: Path,
    migration_upgrade: Callable[[], None],
) -> None:
    from stackos.crypto.aes_gcm import encrypt
    from stackos.crypto.seed import ensure_seed_file

    seed = ensure_seed_file(isolated_alembic.parent.parent / "state" / "seed.bin")
    ciphertext, nonce = encrypt(
        b'{"api_key":"healthy"}',
        project_id=1,
        kind="openrouter",
        seed=seed,
    )
    now = "2026-07-24 00:00:00"
    conn = sqlite3.connect(isolated_alembic)
    try:
        _insert_legacy_project(conn, project_id=1, now=now)
        _insert_legacy_account(
            conn,
            integration_id=1,
            credential_id=1,
            project_id=1,
            credential_ref="cred_healthy",
            ciphertext=ciphertext,
            nonce=nonce,
            label="Healthy",
            now=now,
        )
        conn.commit()
    finally:
        conn.close()

    _run_alembic(["upgrade", "0026_global_reusable_accounts"])

    conn = sqlite3.connect(isolated_alembic)
    try:
        before = conn.execute(
            """
            SELECT integration_credential_id, status, updated_at
            FROM credentials WHERE id = 1
            """
        ).fetchone()
        assert before is not None
    finally:
        conn.close()

    migration_upgrade()

    conn = sqlite3.connect(isolated_alembic)
    try:
        assert (
            conn.execute(
                """
            SELECT integration_credential_id, status, updated_at
            FROM credentials WHERE id = 1
            """
            ).fetchone()
            == before
        )
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0055_project_owner_slug_and_order_scope",
        )
    finally:
        conn.close()


def test_telegram_application_migration_preserves_matching_sessions_and_flags_conflicts(
    isolated_alembic: Path,
    migration_upgrade: Callable[[], None],
) -> None:
    from stackos.crypto.aes_gcm import decrypt, decrypt_account, encrypt_account
    from stackos.crypto.seed import ensure_seed_file

    _run_alembic(["upgrade", "0031_retire_telegram_bot_api"])
    seed = ensure_seed_file(isolated_alembic.parent.parent / "state" / "seed.bin")
    native_database = isolated_alembic.parent / "telegram-tdlib" / "cred_telegram_2" / "database"
    native_database.mkdir(parents=True)
    (native_database / "tdlib-state").write_bytes(b"saved-native-session")
    now = "2026-09-22 00:00:00"
    conn = sqlite3.connect(isolated_alembic)
    try:
        for account_id, app_id, app_hash in (
            (1, 12345, "shared-app-hash"),
            (2, 12345, "shared-app-hash"),
            (3, 67890, "different-app-hash"),
        ):
            ref = f"cred_telegram_{account_id}"
            payload = json.dumps(
                {
                    "api_hash": app_hash,
                    "bot_token": f"{account_id}:test-token",
                    "_tdlib_database_encryption_key": f"saved-key-{account_id}",
                }
            ).encode()
            ciphertext, nonce = encrypt_account(
                payload, credential_ref=ref, provider_key="telegram", seed=seed
            )
            conn.execute(
                """
                INSERT INTO integration_credentials
                (id, encrypted_payload, nonce, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (account_id, ciphertext, nonce, now, now),
            )
            config = {
                "auth_method_key": "tdlib-bot-token",
                "api_id": app_id,
                "telegram_desired_connected": account_id >= 2,
                "telegram_auth": {
                    "generation": 1,
                    "state": "disconnected",
                    "updated_at": "2026-09-22T00:00:00",
                },
            }
            conn.execute(
                """
                INSERT INTO credentials
                (id, integration_credential_id, credential_ref, provider_key,
                 display_name, display_name_key, auth_type, auth_method_key,
                 status, config_json, created_at, updated_at)
                VALUES (?, ?, ?, 'telegram', ?, ?, 'tdlib-bot-token',
                        'tdlib-bot-token', 'disconnected', ?, ?, ?)
                """,
                (
                    account_id,
                    account_id,
                    ref,
                    ref,
                    ref,
                    json.dumps(config),
                    now,
                    now,
                ),
            )
            if account_id == 2:
                conn.execute(
                    "UPDATE credentials SET auth_type = 'tdlib-user-session', "
                    "auth_method_key = 'tdlib-user-session' WHERE id = 2"
                )
        conn.commit()
    finally:
        conn.close()

    migration_upgrade()
    conn = sqlite3.connect(isolated_alembic)
    try:
        app_ciphertext, app_nonce = conn.execute(
            "SELECT encrypted_payload, nonce FROM telegram_application WHERE id = 1"
        ).fetchone()
        application = json.loads(
            decrypt(
                app_ciphertext,
                nonce=app_nonce,
                project_id=None,
                kind="telegram-application",
                seed=seed,
            )
        )
        assert application == {"api_id": 12345, "api_hash": "shared-app-hash"}
        for account_id in (1, 2):
            ref = f"cred_telegram_{account_id}"
            config_raw, ciphertext, nonce = conn.execute(
                """
                SELECT c.config_json, i.encrypted_payload, i.nonce
                FROM credentials c JOIN integration_credentials i
                ON i.id = c.integration_credential_id WHERE c.id = ?
                """,
                (account_id,),
            ).fetchone()
            config = json.loads(config_raw)
            payload = json.loads(
                decrypt_account(
                    ciphertext,
                    nonce=nonce,
                    credential_ref=ref,
                    provider_key="telegram",
                    seed=seed,
                )
            )
            assert "api_id" not in config
            assert "api_hash" not in payload
            assert payload["_tdlib_database_encryption_key"] == f"saved-key-{account_id}"
            if account_id == 2:
                assert config["telegram_desired_connected"] is True
        assert (native_database / "tdlib-state").read_bytes() == b"saved-native-session"
        config_raw, ciphertext, nonce = conn.execute(
            """
            SELECT c.config_json, i.encrypted_payload, i.nonce
            FROM credentials c JOIN integration_credentials i
            ON i.id = c.integration_credential_id WHERE c.id = 3
            """
        ).fetchone()
        config = json.loads(config_raw)
        payload = json.loads(
            decrypt_account(
                ciphertext,
                nonce=nonce,
                credential_ref="cred_telegram_3",
                provider_key="telegram",
                seed=seed,
            )
        )
        assert config["telegram_application_conflict"] is True
        assert config["telegram_desired_connected"] is False
        assert config["telegram_auth"]["state"] == "repair-required"
        assert payload["api_hash"] == "different-app-hash"
    finally:
        conn.close()
    from sqlmodel import Session

    from stackos.auth_providers import AuthRepository
    from stackos.db.connection import make_engine

    engine = make_engine(isolated_alembic)
    try:
        with Session(engine) as session:
            account = AuthRepository(session).get_account(credential_ref="cred_telegram_3")
            assert account.status == "repair-required"
            assert account.setup_required is True
    finally:
        engine.dispose()


@pytest.mark.usefixtures("legacy_0025_database")
def test_global_account_backing_repair_restores_only_the_missing_backing_link(
    isolated_alembic: Path,
    migration_upgrade: Callable[[], None],
) -> None:
    from stackos.crypto.aes_gcm import decrypt_account, encrypt
    from stackos.crypto.seed import ensure_seed_file

    seed = ensure_seed_file(isolated_alembic.parent.parent / "state" / "seed.bin")
    legacy_secret = b'{"api_key":"repair-me"}'
    ciphertext, nonce = encrypt(
        legacy_secret,
        project_id=1,
        kind="openrouter",
        seed=seed,
    )
    now = "2026-07-24 00:00:00"
    conn = sqlite3.connect(isolated_alembic)
    try:
        _insert_legacy_project(conn, project_id=1, now=now)
        _insert_legacy_account(
            conn,
            integration_id=1,
            credential_id=1,
            project_id=1,
            credential_ref="cred_repair",
            ciphertext=ciphertext,
            nonce=nonce,
            label="Repair",
            now=now,
        )
        conn.commit()
    finally:
        conn.close()

    _run_alembic(["upgrade", "0026_global_reusable_accounts"])

    conn = sqlite3.connect(isolated_alembic)
    try:
        conn.execute(
            """
            INSERT INTO action_calls
            (id, project_id, credential_id, action_key, plugin_slug, provider_key, operation,
             status, dry_run, idempotency_key, credential_ref, cost_cents, created_at)
            VALUES (21, 1, NULL, 'openrouter.models.list', 'test-plugin', 'openrouter', 'list',
                    'success', 0, 'null-audit-link', 'cred_repair', 0, ?)
            """,
            (now,),
        )
        conn.executemany(
            """
            INSERT INTO action_calls
            (id, project_id, credential_id, action_key, plugin_slug, provider_key, operation,
             status, dry_run, idempotency_key, credential_ref, cost_cents, created_at)
            VALUES (?, 1, NULL, 'test.action', 'test-plugin', ?, 'test',
                    'success', 0, ?, ?, 0, ?)
            """,
            [
                (22, "different-provider", "unknown-audit-link", "cred_unknown", now),
                (23, "different-provider", "mismatch-audit-link", "cred_repair", now),
            ],
        )
        before = conn.execute("SELECT status, updated_at FROM credentials WHERE id = 1").fetchone()
        conn.execute("UPDATE credentials SET integration_credential_id = NULL WHERE id = 1")
        conn.commit()
    finally:
        conn.close()

    migration_upgrade()

    conn = sqlite3.connect(isolated_alembic)
    try:
        assert conn.execute(
            """
            SELECT integration_credential_id, status, updated_at
            FROM credentials WHERE id = 1
            """
        ).fetchone() == (1, *before)
        assert conn.execute(
            "SELECT credential_id, credential_ref FROM action_calls WHERE id = 21"
        ).fetchone() == (1, "cred_repair")
        unmatched = conn.execute(
            """
            SELECT id, credential_id, metadata_json
            FROM action_calls WHERE id IN (22, 23) ORDER BY id
            """
        ).fetchall()
        assert [row[:2] for row in unmatched] == [(22, None), (23, None)]
        assert all(
            json.loads(row[2])["credential_identity_status"]
            == "removed-before-account-tombstone-retention"
            for row in unmatched
        )
        encrypted = conn.execute(
            "SELECT encrypted_payload, nonce FROM integration_credentials WHERE id = 1"
        ).fetchone()
        assert encrypted is not None
        assert (
            decrypt_account(
                encrypted[0],
                nonce=encrypted[1],
                credential_ref="cred_repair",
                provider_key="openrouter",
                seed=seed,
            )
            == legacy_secret
        )
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()


def test_communication_binding_cleanup_removes_aliases_without_inventing_an_account(
    isolated_alembic: Path,
) -> None:
    _run_alembic(["upgrade", "0027_repair_global_account_backings"])
    now = "2026-07-25 00:00:00"
    profile = {
        "key": "support",
        "profile_ref": "communication-profile:support",
        "enabled": True,
        "identity": {"display_name": "Support"},
        "provider_facets": {
            "slack-bot": {
                "auth_profile_key": "default",
                "team_id": "T123",
                "ingress_url": "https://stale.example/ingress",
                "manual_ingress_confirmation": {
                    "ingress_url": "https://stale.example/ingress",
                    "source": "legacy-local-state",
                },
            }
        },
        "access_policy": {"allowed_user_refs": ["slack-user:U123"]},
    }
    conn = sqlite3.connect(isolated_alembic)
    try:
        _insert_legacy_project(conn, project_id=1, now=now)
        conn.execute(
            """
            INSERT INTO plugins
            (id, slug, name, version, description, source, manifest_json, created_at, updated_at)
            VALUES (1, 'communications', 'Communications', '1.0.0', '', 'builtin', '{}', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO resources
            (id, plugin_id, key, name, description, schema_json, created_at, updated_at)
            VALUES (1, 1, 'communication-profile', 'Profile', '', '{}', ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO resource_records
            (id, project_id, resource_id, external_id, title, data_json,
             provenance_json, created_at, updated_at)
            VALUES (1, 1, 1, 'communication-profile:support', 'Support', ?, '{}', ?, ?)
            """,
            (json.dumps(profile), now, now),
        )
        conn.commit()
    finally:
        conn.close()

    _run_alembic(["upgrade", "head"])

    conn = sqlite3.connect(isolated_alembic)
    try:
        cleaned = json.loads(
            conn.execute("SELECT data_json FROM resource_records WHERE id = 1").fetchone()[0]
        )
        facet = cleaned["provider_facets"]["slack-bot"]
        assert "auth_profile_key" not in facet
        assert "credential_ref" not in facet
        assert facet["ingress_enabled"] is True
        assert "ingress_url" not in facet
        assert "manual_ingress_confirmation" not in facet
        assert facet["team_id"] == "T123"
        assert cleaned["access_policy"] == {"allowed_user_refs": ["slack-user:U123"]}
    finally:
        conn.close()


@pytest.mark.parametrize("canonical_last", [False, True])
def test_communication_surface_binding_migration_scopes_legacy_surfaces_to_one_profile(
    isolated_alembic: Path,
    canonical_last: bool,
) -> None:
    _run_alembic(["upgrade", "0028_cleanup_communication_account_bindings"])
    now = "2026-09-22 00:00:00"
    support_profile = {
        "key": "support",
        "profile_ref": "communication-profile:support",
        "provider_facets": {"slack-bot": {"credential_ref": "cred_support"}},
    }
    sales_profile = {
        "key": "sales",
        "profile_ref": "communication-profile:sales",
        "provider_facets": {"slack-bot": {"credential_ref": "cred_sales"}},
    }
    generic_surface = {
        "provider_key": "slack-bot",
        "credential_ref": "cred_support",
        "surface_ref": "slack-channel:C123",
        "channel_ref": "slack-channel:C123",
        "kind": "slack-channel",
    }
    slack_surface = {
        "provider_key": "slack-bot",
        "profile_key": "support",
        "credential_ref": "cred_support",
        "surface_ref": "slack-channel:C456",
        "channel_ref": "slack-channel:C456",
        "kind": "slack-channel",
    }
    ambiguous_surface = {
        "provider_key": "slack-bot",
        "surface_ref": "slack-channel:C999",
        "channel_ref": "slack-channel:C999",
        "kind": "slack-channel",
    }
    direct_conflict_surface = {
        "provider_key": "slack-bot",
        "profile_key": "support",
        "credential_ref": "cred_support",
        "surface_ref": "slack-channel:C777",
        "channel_ref": "slack-channel:C777",
        "kind": "slack-channel",
        "audience": "internal",
    }
    generic_conflict_surface = {
        "provider_key": "slack-bot",
        "credential_ref": "cred_support",
        "surface_ref": "slack-channel:C777",
        "channel_ref": "slack-channel:C777",
        "kind": "slack-channel",
        "audience": "customer",
    }
    conn = sqlite3.connect(isolated_alembic)
    try:
        _insert_legacy_project(conn, project_id=1, now=now)
        conn.execute(
            """
            INSERT INTO plugins
            (id, slug, name, version, description, source, manifest_json, created_at, updated_at)
            VALUES (1, 'communications', 'Communications', '1.0.0', '', 'builtin', '{}', ?, ?)
            """,
            (now, now),
        )
        conn.executemany(
            """
            INSERT INTO resources
            (id, plugin_id, key, name, description, schema_json, created_at, updated_at)
            VALUES (?, 1, ?, ?, '', '{}', ?, ?)
            """,
            [
                (1, "communication-profile", "Profile", now, now),
                (2, "communication-channel", "Channel", now, now),
            ],
        )
        conn.executemany(
            """
            INSERT INTO resource_records
            (id, project_id, resource_id, external_id, title, data_json,
             provenance_json, created_at, updated_at)
            VALUES (?, 1, ?, ?, ?, ?, '{}', ?, ?)
            """,
            [
                (
                    1,
                    1,
                    "communication-profile:support",
                    "Support",
                    json.dumps(support_profile),
                    now,
                    now,
                ),
                (
                    2,
                    1,
                    "communication-profile:sales",
                    "Sales",
                    json.dumps(sales_profile),
                    now,
                    now,
                ),
                (
                    3,
                    2,
                    "communication-surface:slack-channel:C123",
                    "Support",
                    json.dumps(generic_surface),
                    now,
                    now,
                ),
                (
                    4,
                    2,
                    "slack-channel:support:C456",
                    "Support",
                    json.dumps(slack_surface),
                    now,
                    now,
                ),
                (
                    5,
                    2,
                    "communication-surface:slack-channel:C999",
                    "Ambiguous",
                    json.dumps(ambiguous_surface),
                    now,
                    now,
                ),
                (
                    6,
                    2,
                    "slack-channel:support:C777",
                    "Conflicting direct",
                    json.dumps(direct_conflict_surface),
                    now,
                    now,
                ),
                (
                    7,
                    2,
                    "communication-surface:slack-channel:C777",
                    "Conflicting generic",
                    json.dumps(generic_conflict_surface),
                    now,
                    now,
                ),
            ],
        )
        if canonical_last:
            # A pre-existing canonical record can follow a legacy conflicting
            # record in id order; its later visit must not erase the repair flag.
            conn.execute(
                "UPDATE resource_records SET external_id = ? WHERE id = 7",
                (
                    communication_surface_binding_external_id(
                        provider_key="slack-bot",
                        profile_ref="communication-profile:support",
                        surface_ref="slack-channel:C777",
                    ),
                ),
            )
        conn.commit()
    finally:
        conn.close()

    _run_alembic(["upgrade", "head"])

    conn = sqlite3.connect(isolated_alembic)
    try:
        migrated = conn.execute(
            "SELECT external_id, data_json FROM resource_records WHERE id IN (3, 4) ORDER BY id"
        ).fetchall()
        assert [row[0] for row in migrated] == [
            communication_surface_binding_external_id(
                provider_key="slack-bot",
                profile_ref="communication-profile:support",
                surface_ref="slack-channel:C123",
            ),
            communication_surface_binding_external_id(
                provider_key="slack-bot",
                profile_ref="communication-profile:support",
                surface_ref="slack-channel:C456",
            ),
        ]
        assert all(
            json.loads(row[1])["profile_ref"] == "communication-profile:support" for row in migrated
        )

        external_id, data_json = conn.execute(
            "SELECT external_id, data_json FROM resource_records WHERE id = 5"
        ).fetchone()
        assert external_id == "communication-surface:slack-channel:C999"
        assert json.loads(data_json)["surface_binding_state"] == "repair-required"
        assert json.loads(data_json)["surface_binding_issue"] == "ambiguous_profile_binding"

        conflict_rows = conn.execute(
            "SELECT external_id, data_json FROM resource_records WHERE id IN (6, 7) ORDER BY id"
        ).fetchall()
        canonical_index = 1 if canonical_last else 0
        assert conflict_rows[canonical_index][0] == communication_surface_binding_external_id(
            provider_key="slack-bot",
            profile_ref="communication-profile:support",
            surface_ref="slack-channel:C777",
        )
        assert conflict_rows[1 - canonical_index][0] == (
            "slack-channel:support:C777"
            if canonical_last
            else "communication-surface:slack-channel:C777"
        )
        assert all(
            json.loads(row[1])["surface_binding_state"] == "repair-required"
            for row in conflict_rows
        )
        assert all(
            json.loads(row[1])["surface_binding_issue"] == "conflicting_duplicate_binding_metadata"
            for row in conflict_rows
        )
    finally:
        conn.close()


@pytest.mark.parametrize("failure_mode", ["zero-match", "ambiguous-match"])
@pytest.mark.usefixtures("legacy_0025_database")
def test_global_account_backing_repair_fails_closed_without_partial_writes(
    isolated_alembic: Path,
    failure_mode: str,
) -> None:
    from stackos.crypto.aes_gcm import encrypt
    from stackos.crypto.seed import ensure_seed_file

    seed = ensure_seed_file(isolated_alembic.parent.parent / "state" / "seed.bin")
    first_ciphertext, first_nonce = encrypt(
        b'{"api_key":"uniquely-valid"}',
        project_id=1,
        kind="openrouter",
        seed=seed,
    )
    second_ciphertext, second_nonce = encrypt(
        b'{"api_key":"fail-closed"}',
        project_id=2,
        kind="openrouter",
        seed=seed,
    )
    now = "2026-07-24 00:00:00"
    conn = sqlite3.connect(isolated_alembic)
    try:
        _insert_legacy_project(conn, project_id=1, now=now)
        _insert_legacy_project(conn, project_id=2, now=now)
        _insert_legacy_account(
            conn,
            integration_id=1,
            credential_id=1,
            project_id=1,
            credential_ref="cred_uniquely_valid",
            ciphertext=first_ciphertext,
            nonce=first_nonce,
            label="Uniquely Valid",
            now=now,
        )
        _insert_legacy_account(
            conn,
            integration_id=2,
            credential_id=2,
            project_id=2,
            credential_ref="cred_fail_closed",
            ciphertext=second_ciphertext,
            nonce=second_nonce,
            label="Fail Closed",
            now=now,
        )
        conn.commit()
    finally:
        conn.close()

    _run_alembic(["upgrade", "0026_global_reusable_accounts"])

    conn = sqlite3.connect(isolated_alembic)
    try:
        if failure_mode == "zero-match":
            conn.execute("DELETE FROM integration_credentials WHERE id = 2")
        else:
            encrypted = conn.execute(
                "SELECT encrypted_payload, nonce, created_at, updated_at "
                "FROM integration_credentials WHERE id = 2"
            ).fetchone()
            assert encrypted is not None
            conn.execute(
                """
                INSERT INTO integration_credentials
                (id, encrypted_payload, nonce, created_at, updated_at)
                VALUES (3, ?, ?, ?, ?)
                """,
                encrypted,
            )
        conn.execute("UPDATE credentials SET integration_credential_id = NULL WHERE id IN (1, 2)")
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(subprocess.CalledProcessError) as error:
        _run_alembic(["upgrade", "head"])
    assert "restore the pre-0026 backup or contact support" in error.value.stderr
    assert "No changes were applied." in error.value.stderr

    conn = sqlite3.connect(isolated_alembic)
    try:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0026_global_reusable_accounts",
        )
        assert conn.execute(
            """
            SELECT id, integration_credential_id, status
            FROM credentials
            WHERE id IN (1, 2)
            ORDER BY id
            """
        ).fetchall() == [(1, None, "connected"), (2, None, "connected")]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()


@pytest.mark.parametrize("failure_mode", ["missing-seed", "corrupt-ciphertext"])
@pytest.mark.usefixtures("legacy_0025_database")
def test_global_account_migration_preflight_failure_leaves_0025_untouched(
    isolated_alembic: Path,
    failure_mode: str,
) -> None:
    from stackos.crypto.seed import ensure_seed_file

    seed_path = isolated_alembic.parent.parent / "state" / "seed.bin"
    if failure_mode == "corrupt-ciphertext":
        ensure_seed_file(seed_path)
    else:
        assert not seed_path.exists()
    now = "2026-07-24 00:00:00"
    ciphertext = b"not-a-valid-aes-gcm-payload"
    nonce = b"0" * 12

    conn = sqlite3.connect(isolated_alembic)
    try:
        _insert_legacy_project(conn, project_id=1, now=now)
        _insert_legacy_account(
            conn,
            integration_id=1,
            credential_id=1,
            project_id=1,
            credential_ref="cred_preflight",
            ciphertext=ciphertext,
            nonce=nonce,
            label="Preflight",
            now=now,
        )
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(subprocess.CalledProcessError):
        _run_alembic(["upgrade", "head"])

    conn = sqlite3.connect(isolated_alembic)
    try:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0025_visible_chromium_profiles",
        )
        assert "display_name" not in _table_columns(isolated_alembic, "credentials")
        assert "project_id" in _table_columns(isolated_alembic, "integration_credentials")
        assert conn.execute("SELECT credential_ref, project_id FROM credentials").fetchall() == [
            ("cred_preflight", 1)
        ]
        assert conn.execute(
            "SELECT encrypted_payload, nonce FROM integration_credentials"
        ).fetchone() == (ciphertext, nonce)
        assert "project_credentials" not in _list_tables(isolated_alembic)
    finally:
        conn.close()


@pytest.mark.usefixtures("legacy_0025_database")
def test_global_account_migration_rejects_active_orphan_without_mutation(
    isolated_alembic: Path,
) -> None:
    now = "2026-07-24 00:00:00"
    conn = sqlite3.connect(isolated_alembic)
    try:
        _insert_legacy_project(conn, project_id=1, now=now)
        conn.execute(
            """
            INSERT INTO credentials
            (id, project_id, integration_credential_id, credential_ref, provider_key,
             auth_type, auth_method_key, profile_key, status, config_json,
             created_at, updated_at)
            VALUES
            (1, 1, NULL, 'cred_active_orphan', 'openrouter',
             'api-key', 'api_key', 'default', 'connected',
             '{"auth_method_key":"api_key"}', ?, ?)
            """,
            (now, now),
        )
        conn.commit()
    finally:
        conn.close()

    with pytest.raises(subprocess.CalledProcessError):
        _run_alembic(["upgrade", "head"])

    conn = sqlite3.connect(isolated_alembic)
    try:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0025_visible_chromium_profiles",
        )
        assert conn.execute("SELECT credential_ref, status FROM credentials").fetchall() == [
            ("cred_active_orphan", "connected")
        ]
        assert "display_name" not in _table_columns(isolated_alembic, "credentials")
        assert "project_credentials" not in _list_tables(isolated_alembic)
    finally:
        conn.close()


@pytest.mark.usefixtures("legacy_0025_database")
def test_global_account_migration_resolves_name_collisions_and_preserves_attachments(
    isolated_alembic: Path,
) -> None:
    from stackos.crypto.aes_gcm import encrypt
    from stackos.crypto.seed import ensure_seed_file

    seed_path = isolated_alembic.parent.parent / "state" / "seed.bin"
    seed = ensure_seed_file(seed_path)
    now = "2026-07-24 00:00:00"
    conn = sqlite3.connect(isolated_alembic)
    try:
        for project_id in (1, 2):
            _insert_legacy_project(conn, project_id=project_id, now=now)
            ciphertext, nonce = encrypt(
                f'{{"api_key":"legacy-{project_id}"}}'.encode(),
                project_id=project_id,
                kind="openrouter",
                seed=seed,
            )
            _insert_legacy_account(
                conn,
                integration_id=project_id,
                credential_id=project_id,
                project_id=project_id,
                credential_ref=f"cred_collision_{project_id}",
                ciphertext=ciphertext,
                nonce=nonce,
                label="Shared",
                now=now,
            )
        conn.commit()
    finally:
        conn.close()

    _run_alembic(["upgrade", "head"])

    conn = sqlite3.connect(isolated_alembic)
    try:
        assert conn.execute(
            "SELECT credential_ref, display_name, display_name_key FROM credentials ORDER BY id"
        ).fetchall() == [
            ("cred_collision_1", "Shared", "shared"),
            ("cred_collision_2", "Shared (2)", "shared (2)"),
        ]
        assert conn.execute(
            "SELECT project_id, credential_id FROM project_credentials ORDER BY project_id"
        ).fetchall() == [(1, 1), (2, 2)]
    finally:
        conn.close()


@pytest.mark.usefixtures("legacy_0025_database")
def test_global_account_migration_refuses_data_collapsing_downgrade(
    isolated_alembic: Path,
) -> None:
    from stackos.crypto.aes_gcm import encrypt
    from stackos.crypto.seed import ensure_seed_file

    seed = ensure_seed_file(isolated_alembic.parent.parent / "state" / "seed.bin")
    ciphertext, nonce = encrypt(
        b'{"api_key":"legacy"}',
        project_id=1,
        kind="openrouter",
        seed=seed,
    )
    now = "2026-07-24 00:00:00"
    conn = sqlite3.connect(isolated_alembic)
    try:
        _insert_legacy_project(conn, project_id=1, now=now)
        _insert_legacy_account(
            conn,
            integration_id=1,
            credential_id=1,
            project_id=1,
            credential_ref="cred_no_downgrade",
            ciphertext=ciphertext,
            nonce=nonce,
            label="No Downgrade",
            now=now,
        )
        conn.commit()
    finally:
        conn.close()
    _run_alembic(["upgrade", "head"])

    with pytest.raises(subprocess.CalledProcessError):
        _run_alembic(["downgrade", "0025_visible_chromium_profiles"])

    conn = sqlite3.connect(isolated_alembic)
    try:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0026_global_reusable_accounts",
        )
        assert conn.execute("SELECT credential_ref, display_name FROM credentials").fetchall() == [
            ("cred_no_downgrade", "No Downgrade")
        ]
        assert conn.execute(
            "SELECT project_id, credential_id FROM project_credentials"
        ).fetchall() == [(1, 1)]
    finally:
        conn.close()


@contextmanager
def _historical_project_fixture_session(engine) -> Iterator[Session]:
    """Use current ORM fixture builders, restoring historical DDL before upgrade.

    These tests exercise earlier migrations. Only fixture setup needs the later
    project fields; the real upgrade must still add them to the old table.
    Project-order proof seeds its old database in SQL.
    """
    with engine.begin() as connection:
        from stackos.db.models import TrackerReceiptProjection

        # Current repository fixture builders use the derived statistics input
        # table. Restore its absence before the real historical upgrade/backfill.
        projection_table = TrackerReceiptProjection.__table__
        add_projection = not sa.inspect(connection).has_table(projection_table.name)
        if add_projection:
            projection_table.create(connection)
        before = connection.exec_driver_sql("PRAGMA table_info(projects)").all()
        schedule_columns = connection.exec_driver_sql("PRAGMA table_info(scheduled_jobs)").all()
        add_goal = "goal" not in {column[1] for column in schedule_columns}
        if add_goal:
            connection.exec_driver_sql("ALTER TABLE scheduled_jobs ADD COLUMN goal VARCHAR")
        additions = [
            (name, ddl)
            for name, ddl in (
                ("environment_id", "VARCHAR(63)"),
                ("owner_user_id", "VARCHAR(36)"),
                ("order_index", "INTEGER DEFAULT 0"),
                ("cleanup_json", "JSON"),
                ("setup_reminder_dismissed_at", "DATETIME"),
                ("update_reminder_dismissed_at", "DATETIME"),
                (
                    "primary_workspace_binding_id",
                    "INTEGER REFERENCES workspace_bindings(id) ON DELETE SET NULL",
                ),
            )
            if name not in {column[1] for column in before}
        ]
        for name, ddl in additions:
            connection.exec_driver_sql(f"ALTER TABLE projects ADD COLUMN {name} {ddl}")
    try:
        with _legacy_project_session(engine) as session:
            yield session
    finally:
        with engine.begin() as connection:
            if add_projection:
                projection_table.drop(connection)
            if add_goal:
                connection.exec_driver_sql("ALTER TABLE scheduled_jobs DROP COLUMN goal")
            for name, _ in reversed(additions):
                connection.exec_driver_sql(f"ALTER TABLE projects DROP COLUMN {name}")
            assert connection.exec_driver_sql("PRAGMA table_info(projects)").all() == before


def test_telegram_cutover_retires_active_bindings_preserves_history(isolated_alembic: Path) -> None:

    from stackos.db.connection import make_engine
    from stackos.db.models import (
        Action,
        ActionCall,
        Plugin,
        ProjectCredential,
        Provider,
        Resource,
        ResourceRecord,
    )

    _run_alembic(["upgrade", "0030_durable_action_runtime"])
    with sqlite3.connect(isolated_alembic) as connection:
        _insert_legacy_project(connection, project_id=1, now="2026-11-10 00:00:00")
        connection.execute("UPDATE projects SET slug='cutover', name='Cutover' WHERE id=1")
    engine = make_engine(isolated_alembic)
    with Session(engine) as session:
        session.add(Plugin(id=1, slug="communications", name="Communications", source="builtin"))
        session.commit()
        session.add(Provider(id=1, plugin_id=1, key="telegram-bot", name="Old Telegram"))
        session.add(Provider(id=2, plugin_id=1, key="slack-bot", name="Slack"))
        # This fixture intentionally targets the pre-ownership credential schema.
        legacy_credentials = sa.Table("credentials", sa.MetaData(), autoload_with=engine)
        session.execute(
            legacy_credentials.insert().values(
                id=1,
                provider_key="telegram-bot",
                credential_ref="cred_old_bot",
                display_name="Old bot",
                display_name_key="old bot",
                auth_type="none",
                auth_method_key="default",
                status="connected",
                created_at=sa.func.current_timestamp(),
                updated_at=sa.func.current_timestamp(),
            )
        )
        session.commit()
        session.add(ProjectCredential(project_id=1, credential_id=1))
        session.add(
            Action(
                id=1, plugin_id=1, provider_id=1, key="telegram-bot.message.send", name="Old send"
            )
        )
        session.commit()
        session.add(
            ActionCall(
                id=1,
                project_id=1,
                action_id=1,
                plugin_slug="communications",
                action_key="telegram-bot.message.send",
                provider_key="telegram-bot",
                connector_key="telegram-bot",
                operation="message.send",
                status="success",
                request_json={"text": "historic"},
                response_json={"message_ref": "telegram-message:1:2"},
            )
        )
        for index, key in enumerate(
            [
                "communication-profile",
                "communication-target",
                "communication-message",
                "communication-channel",
            ],
            1,
        ):
            session.add(Resource(id=index, plugin_id=1, key=key, name=key))
        session.commit()
        records = [
            (
                1,
                "mixed",
                {
                    "enabled": True,
                    "provider_facets": {
                        "telegram-bot": {
                            "credential_ref": "cred_old_bot",
                            "webhook_base_url": "https://old.test",
                        },
                        "slack-bot": {"credential_ref": "cred_slack"},
                    },
                },
            ),
            (
                1,
                "old-only",
                {
                    "enabled": True,
                    "provider_facets": {"telegram-bot": {"credential_ref": "cred_old_bot"}},
                },
            ),
            (
                2,
                "destination",
                {
                    "enabled": True,
                    "provider_key": "telegram-bot",
                    "send_policy": {"mode": "explicit-target"},
                },
            ),
            (
                4,
                "old-channel",
                {
                    "provider_key": "telegram-bot",
                    "surface_ref": "telegram-chat:-100123",
                    "profile_ref": "communication-profile:old-only",
                    "kind": "channel",
                    "ingest_enabled": True,
                    "send_enabled": True,
                },
            ),
            (3, "historic", {"provider_key": "telegram-bot", "text_preview": "Historic receipt"}),
        ]
        for resource_id, external_id, data in records:
            session.add(
                ResourceRecord(
                    project_id=1, resource_id=resource_id, external_id=external_id, data_json=data
                )
            )
        session.commit()
    engine.dispose()
    _run_alembic(["upgrade", "head"])
    _run_alembic(["upgrade", "head"])
    with sqlite3.connect(isolated_alembic) as conn:
        assert conn.execute("SELECT status FROM credentials WHERE id=1").fetchone() == ("revoked",)
        assert conn.execute("SELECT COUNT(*) FROM project_credentials").fetchone() == (0,)
        assert conn.execute("SELECT key FROM providers").fetchall() == [("slack-bot",)]
        assert conn.execute("SELECT COUNT(*) FROM actions").fetchone() == (0,)
        assert conn.execute(
            "SELECT action_key, status FROM action_calls WHERE id=1"
        ).fetchone() == ("telegram-bot.message.send", "success")
        data = {
            key: json.loads(raw)
            for key, raw in conn.execute("SELECT external_id, data_json FROM resource_records")
        }
        assert data["mixed"]["enabled"] is True
        assert data["mixed"]["provider_facets"] == {"slack-bot": {"credential_ref": "cred_slack"}}
        assert data["old-only"]["enabled"] is False
        assert data["destination"]["send_policy"]["mode"] == "deny"
        from stackos.operations.communication_platform.utils import _communication_surface_out

        surface = _communication_surface_out(None, 1, data["old-channel"])
        assert surface.binding_state == "repair-required"
        assert surface.binding_issues == [{"code": "telegram_bot_api_retired"}]
        assert surface.send_enabled is False
        assert surface.ingest_enabled is False
        assert data["historic"] == records[-1][2]


def test_tracker_stream_cursor_migration_preserves_history(isolated_alembic: Path) -> None:
    _run_alembic(["upgrade", "0044_receipt_statistics_index"])
    with sqlite3.connect(isolated_alembic) as conn:
        conn.execute(
            "INSERT INTO projects "
            "(id, slug, name, domain, locale, is_active, created_at, updated_at) "
            "VALUES (1, 'cursor', 'Cursor', 'fixture.test', 'en-US', 1, '2026-11-01', '2026-11-01')"
        )
        conn.execute(
            "INSERT INTO project_events (id, project_id, source_type, event_type, metadata_json, "
            "occurred_at, created_at) VALUES (7, 1, 'tracker_ticket', 'tracker.usage.changed', "
            "'{\"task_key\":\"retained\"}', '2026-11-01', '2026-11-01')"
        )
        before = conn.execute("SELECT * FROM project_events").fetchall()
    for target in ("head", "0044_receipt_statistics_index", "head"):
        _run_alembic(
            ["downgrade" if target == "0044_receipt_statistics_index" else "upgrade", target]
        )
        with sqlite3.connect(isolated_alembic) as conn:
            assert conn.execute("SELECT * FROM project_events").fetchall() == before
            columns = conn.execute("PRAGMA index_info(ix_project_events_project_cursor)").fetchall()
            assert [row[2] for row in columns] == (["project_id", "id"] if target == "head" else [])
            assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_alembic_upgrade_creates_expected_stackos_tables(isolated_alembic: Path) -> None:
    """One fresh migration proves the table inventory and global Account layout."""
    _run_alembic(["upgrade", "head"])
    tables = _list_tables(isolated_alembic)

    assert not (tables & REJECTED_FINANCE_TABLES)
    assert tables == EXPECTED_TABLES, (
        f"Missing: {EXPECTED_TABLES - tables}; Extra: {tables - EXPECTED_TABLES}"
    )
    assert not (tables & LEGACY_TABLES)
    with sqlite3.connect(isolated_alembic) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [
            ("0055_project_owner_slug_and_order_scope",)
        ]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert {"order_index", "cleanup_json", "primary_workspace_binding_id"} <= _table_columns(
        isolated_alembic, "projects"
    )
    assert "managed_file_json" in _table_columns(isolated_alembic, "artifacts")

    credential_columns = _table_columns(isolated_alembic, "credentials")
    integration_columns = _table_columns(isolated_alembic, "integration_credentials")
    attachment_columns = _table_columns(isolated_alembic, "project_credentials")

    assert "display_name" in credential_columns
    assert "project_id" not in credential_columns
    assert "profile_key" not in credential_columns
    assert integration_columns == {
        "id",
        "encrypted_payload",
        "nonce",
        "created_at",
        "updated_at",
    }
    assert attachment_columns == {
        "id",
        "project_id",
        "credential_id",
        "attached_at",
        "attached_by",
    }


def test_project_folder_migration_requires_explicit_adoption_and_preserves_state(
    isolated_alembic: Path,
) -> None:
    _run_alembic(["upgrade", "0037_schedule_id_nonreuse"])
    with sqlite3.connect(isolated_alembic) as conn:
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute(
            "INSERT INTO projects (id,slug,name,domain,locale,is_active,created_at,updated_at) "
            "VALUES (1,'folder-fixture','Fixture','fixture.test','en-US',1,"
            "CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
        )
        for binding_id, root in ((1, "/fixture/primary"), (2, "/fixture/task")):
            conn.execute(
                "INSERT INTO workspace_bindings (id,project_id,repo_fingerprint,last_known_root,"
                "created_at,updated_at) VALUES (?,1,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)",
                (binding_id, f"path:{binding_id}", root),
            )
        conn.execute(
            "INSERT INTO agent_sessions (project_id,workspace_binding_id,runtime,cwd,created_at,"
            "last_seen_at) VALUES (1,2,'codex','/fixture/task',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
        )
        conn.execute(
            "INSERT INTO scheduled_jobs (project_id,kind,cron_expr,enabled,execution_json) "
            "VALUES (1,'saved','* * * * *',0,?)",
            (json.dumps({"project_dir": "/fixture/old", "host_key": "claude"}),),
        )
        before = {
            table: conn.execute(f"SELECT * FROM {table}").fetchall()
            for table in ("workspace_bindings", "agent_sessions", "scheduled_jobs")
        }
        before_columns = {
            table: ",".join(row[1] for row in conn.execute(f"PRAGMA table_info({table})"))
            for table in before
        }
        project_columns = ",".join(row[1] for row in conn.execute("PRAGMA table_info(projects)"))
        project_before = conn.execute(f"SELECT {project_columns} FROM projects").fetchall()
    _run_alembic(["upgrade", "head"])
    _run_alembic(["upgrade", "head"])
    with sqlite3.connect(isolated_alembic) as conn:
        assert conn.execute("SELECT primary_workspace_binding_id FROM projects").fetchall() == [
            (None,)
        ]
        assert conn.execute(f"SELECT {project_columns} FROM projects").fetchall() == project_before
        assert {
            table: conn.execute(f"SELECT {before_columns[table]} FROM {table}").fetchall()
            for table in before
        } == before
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("UPDATE projects SET primary_workspace_binding_id=1 WHERE id=1")
        conn.execute("UPDATE alembic_version SET version_num='0041_account_owners'")
    # A lost stamp must preserve an explicitly selected reference on retry.
    _run_alembic(["upgrade", "head"])
    with sqlite3.connect(isolated_alembic) as conn:
        assert conn.execute("SELECT primary_workspace_binding_id FROM projects").fetchone() == (1,)
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("DELETE FROM workspace_bindings WHERE id=1")
        assert conn.execute("SELECT primary_workspace_binding_id FROM projects").fetchone() == (
            None,
        )


def test_project_folder_migration_refuses_incompatible_retained_column(
    isolated_alembic: Path,
) -> None:
    _run_alembic(["upgrade", "0040_artifact_managed_files"])
    with sqlite3.connect(isolated_alembic) as conn:
        conn.execute("ALTER TABLE projects ADD COLUMN primary_workspace_binding_id INTEGER")
    with pytest.raises(subprocess.CalledProcessError) as failure:
        _run_alembic(["upgrade", "head"])
    assert "incompatible schema" in failure.value.stderr
    with sqlite3.connect(isolated_alembic) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0040_artifact_managed_files",
        )
        assert conn.execute("PRAGMA foreign_key_list(projects)").fetchall() == []


def _project_migration_fixture(db_path: Path) -> dict:
    _run_alembic(["upgrade", "0032_shared_telegram_application"])
    with sqlite3.connect(db_path) as conn:
        _insert_legacy_project(conn, project_id=7, now="2026-10-09T00:00:00")
        conn.execute("UPDATE projects SET niche='retained', schedule_json='{}' WHERE id=7")
        conn.execute("""INSERT INTO workspace_bindings
            (id,project_id,repo_fingerprint,last_known_root,created_at,updated_at,content_model_json)
            VALUES (3,7,'path:retained','/tmp/retained',
                    '2026-10-09','2026-10-09','{"keep":true}')""")
        conn.execute("""INSERT INTO agent_sessions
            (project_id,workspace_binding_id,runtime,created_at,last_seen_at)
            VALUES (7,3,'test','2026-10-09','2026-10-09')""")
        conn.execute("""INSERT INTO runs (id,project_id,kind,status,started_at,metadata_json)
            VALUES (4,7,'maintenance','success','2026-10-09','{"keep":"run"}')""")
        conn.execute("""INSERT INTO run_steps
            (run_id,step_index,skill_name,status,cost_cents,input_snapshot_json)
            VALUES (4,0,'retained','success',0,'{"keep":"nested"}')""")
        return {
            "rows": {
                name: conn.execute(f'SELECT * FROM "{name}"').fetchall()
                for name in (
                    "projects",
                    "workspace_bindings",
                    "agent_sessions",
                    "runs",
                    "run_steps",
                )
            },
            "indexes": conn.execute(
                "SELECT name,sql FROM sqlite_master WHERE type='index' ORDER BY name"
            ).fetchall(),
            "fks": {
                name: conn.execute(f'PRAGMA foreign_key_list("{name}")').fetchall()
                for name in ("workspace_bindings", "agent_sessions", "runs", "run_steps")
            },
        }


def _assert_project_migration_preserved(db_path: Path, before: dict) -> None:
    with sqlite3.connect(db_path) as conn:
        for name, rows in before["rows"].items():
            assert conn.execute(f'SELECT * FROM "{name}"').fetchall() == rows
        assert (
            conn.execute(
                "SELECT name,sql FROM sqlite_master WHERE type='index' ORDER BY name"
            ).fetchall()
            == before["indexes"]
        )
        for name, fks in before["fks"].items():
            assert conn.execute(f'PRAGMA foreign_key_list("{name}")').fetchall() == fks
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_project_id_migration_preserves_data_and_never_reuses_ids(isolated_alembic: Path) -> None:
    before = _project_migration_fixture(isolated_alembic)
    _run_alembic(["upgrade", "0033_project_id_nonreuse"])
    _assert_project_migration_preserved(isolated_alembic, before)
    with sqlite3.connect(isolated_alembic) as conn:
        ddl = conn.execute("SELECT sql FROM sqlite_master WHERE name='projects'").fetchone()[0]
        assert "AUTOINCREMENT" in ddl.upper()
        assert (
            conn.execute("SELECT seq FROM sqlite_sequence WHERE name='projects'").fetchone()[0] >= 7
        )
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("DELETE FROM projects")
        assert conn.execute(
            "SELECT project_id,workspace_binding_id FROM agent_sessions"
        ).fetchall() == [(None, None)]
    # Reopen the database; the deleted maximum must survive an empty table.
    with sqlite3.connect(isolated_alembic) as conn:
        new_id = conn.execute("""INSERT INTO projects
            (slug,name,domain,locale,is_active,created_at,updated_at)
            VALUES ('legacy-project-7','New','new.local','en-US',1,
                    '2026-10-09','2026-10-09')""").lastrowid
        assert new_id > 7
        conn.execute("DELETE FROM projects")
        saved_sequence = conn.execute(
            "SELECT seq FROM sqlite_sequence WHERE name='projects'"
        ).fetchone()[0]
        # Simulate a crash after successful DDL but before the Alembic stamp.
        conn.execute("UPDATE alembic_version SET version_num='0032_shared_telegram_application'")
    _run_alembic(["upgrade", "0033_project_id_nonreuse"])
    with sqlite3.connect(isolated_alembic) as conn:
        assert (
            conn.execute("SELECT seq FROM sqlite_sequence WHERE name='projects'").fetchone()[0]
            == saved_sequence
        )
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_project_id_migration_failure_rolls_back_and_restores_foreign_keys(
    isolated_alembic: Path,
) -> None:
    before = _project_migration_fixture(isolated_alembic)
    migration = importlib.import_module("stackos.db.migrations.versions.0033_project_id_nonreuse")
    engine = make_engine(isolated_alembic)
    with engine.connect() as conn:

        def fail_after_parent_drop(_conn, _cursor, statement, _parameters, _context, _many):
            if statement.strip().upper() == "DROP TABLE PROJECTS":
                raise RuntimeError("injected after parent drop")

        sa.event.listen(conn, "after_cursor_execute", fail_after_parent_drop)
        context = MigrationContext.configure(conn, opts={"transaction_per_migration": True})
        with (
            context.begin_transaction(_per_migration=True),
            Operations.context(context),
            pytest.raises(RuntimeError, match="injected after parent drop"),
        ):
            migration.upgrade()
        sa.event.remove(conn, "after_cursor_execute", fail_after_parent_drop)
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert conn.exec_driver_sql("PRAGMA foreign_key_check").all() == []
        assert (
            "AUTOINCREMENT"
            not in conn.exec_driver_sql("SELECT sql FROM sqlite_master WHERE name='projects'")
            .scalar_one()
            .upper()
        )
        conn.rollback()
        context = MigrationContext.configure(conn, opts={"transaction_per_migration": True})
        with context.begin_transaction(_per_migration=True), Operations.context(context):
            migration.upgrade()
        assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
        assert (
            "AUTOINCREMENT"
            in conn.exec_driver_sql("SELECT sql FROM sqlite_master WHERE name='projects'")
            .scalar_one()
            .upper()
        )
    engine.dispose()
    _assert_project_migration_preserved(isolated_alembic, before)
    _run_alembic(["upgrade", "head"])


def test_ownership_migration_preserves_existing_data_and_refuses_history_loss(
    isolated_alembic: Path,
) -> None:
    _run_alembic(["upgrade", "0033_project_id_nonreuse"])
    now = "2026-10-14 00:00:00"
    with sqlite3.connect(isolated_alembic) as conn:
        _insert_legacy_project(conn, project_id=1, now=now)
    _run_alembic(["upgrade", "0034_work_item_ownership"])
    with sqlite3.connect(isolated_alembic) as conn:
        assert conn.execute("SELECT id FROM projects").fetchall() == [(1,)]
        assert conn.execute("SELECT * FROM work_item_ownership").fetchall() == []
        values = (
            1,
            "ticket:1",
            "session:original",
            1,
            1,
            "a" * 64,
            0,
            json.dumps({"stopped": True, "failures_used": 2}),
            now,
            now,
        )
        statement = """
            INSERT INTO work_item_ownership
            (project_id, canonical_item_id, owner_ref, epoch, revision, scope_digest,
             checkpoint_revision, continuity_json, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        conn.execute(statement, values)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(statement, values)
    with pytest.raises(subprocess.CalledProcessError):
        _run_alembic(["downgrade", "0033_project_id_nonreuse"])
    with sqlite3.connect(isolated_alembic) as conn:
        persisted = conn.execute(
            "SELECT owner_ref, epoch, revision, continuity_json FROM work_item_ownership"
        ).fetchone()
        assert persisted[:3] == ("session:original", 1, 1)
        assert json.loads(persisted[3]) == {"stopped": True, "failures_used": 2}
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "0034_work_item_ownership",
        )
        conn.execute("DELETE FROM work_item_ownership")
    _run_alembic(["downgrade", "0033_project_id_nonreuse"])
    assert "work_item_ownership" not in _list_tables(isolated_alembic)
    _run_alembic(["upgrade", "head"])
    assert "work_item_ownership" in _list_tables(isolated_alembic)
    with sqlite3.connect(isolated_alembic) as conn:
        assert conn.execute("SELECT id FROM projects").fetchall() == [(1,)]


def test_workflow_schedule_migration_preserves_history_and_disarms_legacy(
    isolated_alembic: Path,
) -> None:

    from stackos.db.models import AgentRequest, RunPlan, ScheduledJob
    from stackos.repositories.agent_requests import AgentRequestRepository
    from stackos.repositories.run_plans import RunPlanRepository
    from stackos.repositories.tracker import TrackerRepository

    _run_alembic(["upgrade", "0035_generic_task_delivery"])
    with sqlite3.connect(isolated_alembic) as conn:
        _insert_legacy_project(conn, project_id=1, now="2026-11-05")
        conn.execute(
            "INSERT INTO scheduled_jobs "
            "(id, project_id, kind, cron_expr, enabled, next_run_at, last_run_status) "
            "VALUES (41, 1, 'old-review', '0 9 * * 1', 1, '2026-11-12', 'success')"
        )
    engine = make_engine(isolated_alembic)
    with _historical_project_fixture_session(engine) as session:
        tracker = TrackerRepository(session)
        tracker.configure_delivery(project_id=1, delivery={"host_key": "codex"})
        plan = (
            RunPlanRepository(session)
            .create(
                project_id=1,
                run_plan_json={
                    "schema_version": "stackos.run-plan.v1",
                    "key": "historic.run",
                    "title": "Historic",
                    "steps": [{"id": "work", "title": "Work"}],
                },
            )
            .data
        )
        request = (
            AgentRequestRepository(session)
            .create(project_id=1, request_key="historic", title="Historic request")
            .data
        )
    engine.dispose()
    _run_alembic(["upgrade", "0037_schedule_id_nonreuse"])
    _run_alembic(["upgrade", "0037_schedule_id_nonreuse"])
    engine = make_engine(isolated_alembic)
    with _historical_project_fixture_session(engine) as session:
        row = session.get(ScheduledJob, 41)
        assert row.project_id == 1 and row.kind == "old-review" and row.cron_expr == "0 9 * * 1"
        assert row.enabled is False and row.next_run_at is None
        assert row.last_run_status == "success"
        assert row.template_key is None and row.execution_json is None
        assert session.get(RunPlan, plan.id).title == "Historic"
        assert session.get(AgentRequest, request.id).title == "Historic request"
        assert TrackerRepository(session).delivery_defaults(project_id=1) == {"host_key": "codex"}
        assert (
            TrackerRepository(session)
            .get(project_id=1, task_key=f"workflow-{plan.id}", include_graph=False)
            .tasks[0]
            .title
            == "Historic"
        )
        row.last_request_id = request.id
        session.add(row)
        session.commit()
        session.delete(session.get(AgentRequest, request.id))
        session.commit()
        session.refresh(row)
        assert row.last_request_id is None
    engine.dispose()
    # Rebuild committed but version stamp lost: retry preserves explicitly saved state.
    with sqlite3.connect(isolated_alembic) as conn:
        conn.execute("UPDATE scheduled_jobs SET enabled=1, name='Configured after migration'")
        conn.execute("UPDATE alembic_version SET version_num='0035_generic_task_delivery'")
    _run_alembic(["upgrade", "0037_schedule_id_nonreuse"])
    with sqlite3.connect(isolated_alembic) as conn:
        assert conn.execute("SELECT enabled, name FROM scheduled_jobs").fetchone() == (
            1,
            "Configured after migration",
        )


def test_workflow_schedule_migration_failure_rolls_back_and_can_retry(
    isolated_alembic: Path,
) -> None:
    _run_alembic(["upgrade", "0035_generic_task_delivery"])
    with sqlite3.connect(isolated_alembic) as conn:
        _insert_legacy_project(conn, project_id=1, now="2026-11-05")
        conn.execute(
            "INSERT INTO scheduled_jobs (project_id, kind, cron_expr, enabled) "
            "VALUES (1, 'legacy', '0 9 * * mon', 1)"
        )
    migration = importlib.import_module("stackos.db.migrations.versions.0036_workflow_schedules")
    engine = make_engine(isolated_alembic)
    with engine.connect() as conn:

        def fail_after_drop(_conn, _cursor, statement, _parameters, _context, _many):
            if statement.strip().upper() == "DROP TABLE SCHEDULED_JOBS":
                raise RuntimeError("injected schedule migration failure")

        sa.event.listen(conn, "after_cursor_execute", fail_after_drop)
        context = MigrationContext.configure(conn, opts={"transaction_per_migration": True})
        with (
            pytest.raises(RuntimeError, match="injected schedule migration failure"),
            context.begin_transaction(_per_migration=True),
            Operations.context(context),
        ):
            migration.upgrade()
        sa.event.remove(conn, "after_cursor_execute", fail_after_drop)
        conn.rollback()
        assert "name" not in {
            column[1] for column in conn.exec_driver_sql("PRAGMA table_info(scheduled_jobs)").all()
        }
        assert conn.exec_driver_sql("SELECT enabled FROM scheduled_jobs").scalar_one() == 1
    engine.dispose()
    _run_alembic(["upgrade", "head"])
    with sqlite3.connect(isolated_alembic) as conn:
        assert conn.execute("SELECT enabled FROM scheduled_jobs").fetchone()[0] == 0
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("keep_live_schedule", [False, True])
def test_schedule_id_upgrade_retains_removed_history_and_sequence(
    isolated_alembic: Path, keep_live_schedule: bool
) -> None:
    from sqlmodel import Session

    from stackos.db.models import AgentRequest, ScheduledJob
    from stackos.repositories.agent_requests import AgentRequestRepository
    from stackos.repositories.base import NotFoundError
    from stackos.repositories.projects import ScheduledJobRepository
    from stackos.repositories.run_plans import RunPlanRepository

    _run_alembic(["upgrade", "0036_workflow_schedules"])
    with sqlite3.connect(isolated_alembic) as conn:
        _insert_legacy_project(conn, project_id=1, now="2026-11-05")
    engine = make_engine(isolated_alembic)
    with _historical_project_fixture_session(engine) as session:
        schedules = ScheduledJobRepository(session)
        live = schedules.set(project_id=1, kind="kept", name="Kept", cron_expr="0 9 * * mon").data
        session.add(
            ScheduledJob(
                id=71, project_id=1, kind="removed", name="Removed", cron_expr="0 9 * * mon"
            )
        )
        session.commit()
        plan = (
            RunPlanRepository(session)
            .create(
                project_id=1,
                run_plan_json={
                    "schema_version": "stackos.run-plan.v1",
                    "key": "removed.history",
                    "title": "Retained history",
                    "steps": [{"id": "work", "title": "Work"}],
                },
            )
            .data
        )
        request = (
            AgentRequestRepository(session)
            .create(
                project_id=1,
                request_key="schedule:71:old-due",
                title="Removed",
                source_kind="schedule",
                metadata_json={"schedule_id": 71, "schedule_name": "Removed"},
            )
            .data
        )
        row = session.get(AgentRequest, request.id)
        row.run_plan_id = plan.id
        session.add(row)
        session.commit()
        schedules.remove(71, project_id=1)
        if not keep_live_schedule:
            schedules.remove(live.id, project_id=1)
    engine.dispose()
    _run_alembic(["upgrade", "0037_schedule_id_nonreuse"])
    _run_alembic(["upgrade", "0037_schedule_id_nonreuse"])
    engine = make_engine(isolated_alembic)
    with _historical_project_fixture_session(engine) as session:
        schedules = ScheduledJobRepository(session)
        assert schedules.list(1) == ([live] if keep_live_schedule else [])
        replacement = schedules.set(
            project_id=1, kind="replacement", name="Replacement", cron_expr="0 10 * * mon"
        ).data
        assert replacement.id > 71
        assert schedules.runs(project_id=1, schedule_id=replacement.id).items == []
        assert [item.request_id for item in schedules.runs(project_id=1, schedule_id=71).items] == [
            request.id
        ]
        with pytest.raises(NotFoundError):
            schedules.toggle(71, project_id=1, enabled=False)
        with pytest.raises(NotFoundError):
            schedules.remove(71, project_id=1)
        schedules.remove(replacement.id, project_id=1)
    engine.dispose()
    # Simulate a lost version stamp after an allocated/deleted post-upgrade ID.
    with sqlite3.connect(isolated_alembic) as conn:
        saved_sequence = conn.execute(
            "SELECT seq FROM sqlite_sequence WHERE name='scheduled_jobs'"
        ).fetchone()[0]
        conn.execute("UPDATE alembic_version SET version_num='0036_workflow_schedules'")
    _run_alembic(["upgrade", "head"])
    engine = make_engine(isolated_alembic)
    with Session(engine) as session:
        next_schedule = (
            ScheduledJobRepository(session)
            .set(project_id=1, kind="after-replay", cron_expr="0 11 * * mon")
            .data
        )
        assert next_schedule.id > replacement.id
    engine.dispose()
    with sqlite3.connect(isolated_alembic) as conn:
        assert (
            conn.execute("SELECT seq FROM sqlite_sequence WHERE name='scheduled_jobs'").fetchone()[
                0
            ]
            > saved_sequence
        )
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


@pytest.mark.parametrize("failure_phase", ["rebuild", "sequence"])
def test_schedule_id_upgrade_failure_rolls_back_and_retries(
    isolated_alembic: Path, failure_phase: str
) -> None:
    _run_alembic(["upgrade", "0036_workflow_schedules"])
    with sqlite3.connect(isolated_alembic) as conn:
        _insert_legacy_project(conn, project_id=1, now="2026-11-05")
        conn.execute(
            "INSERT INTO scheduled_jobs (id, project_id, kind, cron_expr, enabled) "
            "VALUES (9, 1, 'kept', '0 9 * * mon', 1)"
        )
    migration = importlib.import_module("stackos.db.migrations.versions.0037_schedule_id_nonreuse")
    engine = make_engine(isolated_alembic)
    with engine.connect() as conn:

        def fail_after_write(_conn, _cursor, statement, _parameters, _context, _many):
            sql = statement.strip().upper()
            if (failure_phase == "rebuild" and sql == "DROP TABLE SCHEDULED_JOBS") or (
                failure_phase == "sequence" and sql.startswith("UPDATE SQLITE_SEQUENCE")
            ):
                raise RuntimeError("injected schedule identity failure")

        sa.event.listen(conn, "after_cursor_execute", fail_after_write)
        context = MigrationContext.configure(conn, opts={"transaction_per_migration": True})
        with (
            pytest.raises(RuntimeError, match="injected schedule identity failure"),
            context.begin_transaction(_per_migration=True),
            Operations.context(context),
        ):
            migration.upgrade()
        sa.event.remove(conn, "after_cursor_execute", fail_after_write)
        conn.rollback()
        assert (
            "AUTOINCREMENT"
            not in conn.exec_driver_sql("SELECT sql FROM sqlite_master WHERE name='scheduled_jobs'")
            .scalar_one()
            .upper()
        )
        assert conn.exec_driver_sql("SELECT id, enabled FROM scheduled_jobs").one() == (9, 1)
        assert (
            conn.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE name='_alembic_tmp_scheduled_jobs'"
            ).first()
            is None
        )
    engine.dispose()
    _run_alembic(["upgrade", "head"])
    with sqlite3.connect(isolated_alembic) as conn:
        # The later main-thread transition disarms this goal-less historical fixture.
        assert conn.execute("SELECT id, enabled FROM scheduled_jobs").fetchone() == (9, 0)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_generic_delivery_migration_preserves_settings_and_history(isolated_alembic: Path) -> None:

    from stackos.db.models import Plugin, PluginSource, ProjectPlugin, RunPlan, RunPlanStatus
    from stackos.repositories.tracker import TrackerRepository
    from stackos.repositories.tracker.utils import DEFAULT_PRIORITIES

    # 0035's immutable catalog predates Backlog in current tracker setup.
    migration_lanes = [
        ("planning", "Planning"),
        ("implementation", "Implementation"),
        ("verification", "Verification"),
        ("done", "Done"),
    ]

    _run_alembic(["upgrade", "0034_work_item_ownership"])
    with sqlite3.connect(isolated_alembic) as conn:
        for project_id in (1, 2, 3):
            _insert_legacy_project(conn, project_id=project_id, now="2026-11-05")
    legacy = {
        "host_key": "codex",
        "delivery_agent": {
            "name": "builder",
            "instructions": "Exact build\nsource instructions",
            "host_key": "codex",
            "model": "gpt-6.1-sol",
            "provider": "openai",
            "profile": None,
        },
        "review_agent": {
            "name": "reviewer",
            "instructions": "Exact review instructions",
            "host_key": "hermes",
            "model": "gpt-6-astra",
            "provider": "openrouter",
            "profile": "work",
        },
    }
    engine = make_engine(isolated_alembic)
    with _historical_project_fixture_session(engine) as session:
        plugin = Plugin(slug="engineering", name="Engineering", source=PluginSource.BUILTIN)
        session.add(plugin)
        session.flush()
        for project_id in (1, 2):
            session.add(
                ProjectPlugin(
                    project_id=project_id,
                    plugin_id=plugin.id,
                    config_json={"delivery": legacy, "unrelated": {"enabled": False}},
                )
            )
        session.add(ProjectPlugin(project_id=3, plugin_id=plugin.id, config_json={"keep": 3}))
        repo = TrackerRepository(session)
        repo.create_task(
            project_id=1,
            key="historical",
            title="Historical",
            status="complete",
            metadata_json={"delivery": {**legacy, "status": "complete"}},
            context_json={"selected_sources": ["approved:v1"]},
        )
        repo.create_ticket(
            project_id=1,
            task_key="historical",
            key="old",
            title="Old",
            status="complete",
            completion_evidence_json={
                "automatic_delivery": {
                    "repair_pass_used": True,
                    "sessions": {"review": {"thread_id": "native-old"}},
                    "attempts": [{"review": {"result": {"decision": "reject"}}}],
                }
            },
        )
        tracker = repo.ensure_tracker(project_id=1)
        tracker.config_json = {
            "unrelated": [1, 2],
            "delivery": {
                "host_key": "claude-code",
                "delivery_agent": {"model": "saved-generic-model", "provider": None},
                "review_agent": {"instructions": "Current generic review"},
            },
        }
        session.add(tracker)
        session.add(
            RunPlan(
                project_id=1,
                key="historical",
                title="Historical",
                status=RunPlanStatus.COMPLETED,
                template_snapshot_json={"extensions": {"delivery": legacy}},
            )
        )
        session.commit()
    engine.dispose()
    preserved_tables = ("tracker_tasks", "tracker_tickets", "run_plans", "tracker_revisions")
    with sqlite3.connect(isolated_alembic) as conn:
        before = {
            table: conn.execute(f"SELECT * FROM {table}").fetchall() for table in preserved_tables
        }
        tables_before = _list_tables(isolated_alembic)
    _run_alembic(["upgrade", "head"])
    with sqlite3.connect(isolated_alembic) as conn:
        assert _list_tables(isolated_alembic) == tables_before | {
            "user_sessions",
            "local_runtime_connections",
            "task_delivery_capacity",
            "managed_upgrades",
            "patterns",
            "pattern_deletions",
            "project_setup_receipts",
            "tracker_receipt_projections",
        }
        for table, rows in before.items():
            if table == "tracker_revisions":
                # The Board data migration appends its own receipt, retaining
                # every historical revision and frozen delivery record intact.
                assert (
                    conn.execute(
                        "SELECT * FROM tracker_revisions "
                        "WHERE change_kind != 'board-arrivals-normalization'"
                    ).fetchall()
                    == rows
                )
                assert conn.execute(
                    "SELECT COUNT(*) FROM tracker_revisions "
                    "WHERE change_kind = 'board-arrivals-normalization'"
                ).fetchone() == (1,)
            else:
                assert conn.execute(f"SELECT * FROM {table}").fetchall() == rows
        configs = {
            project_id: json.loads(config)
            for project_id, config in conn.execute(
                "SELECT project_id, config_json FROM task_trackers"
            )
        }
        assert configs[1] == {
            "unrelated": [1, 2],
            "delivery": {
                **legacy,
                "host_key": "claude-code",
                "delivery_agent": {
                    **legacy["delivery_agent"],
                    "model": "saved-generic-model",
                    "provider": None,
                },
                "review_agent": {
                    **legacy["review_agent"],
                    "instructions": "Current generic review",
                },
            },
        }
        assert configs[2] == {"delivery": legacy}
        assert 3 not in configs
        assert [
            json.loads(row[0])
            for row in conn.execute("SELECT config_json FROM project_plugins ORDER BY project_id")
        ] == [{"unrelated": {"enabled": False}}, {"unrelated": {"enabled": False}}, {"keep": 3}]
        tracker_id = conn.execute("SELECT id FROM task_trackers WHERE project_id=2").fetchone()[0]
        assert (
            conn.execute(
                "SELECT key, label FROM task_tracker_lanes WHERE tracker_id=? ORDER BY position",
                (tracker_id,),
            ).fetchall()
            == migration_lanes
        )
        assert conn.execute(
            "SELECT key, label, rank FROM task_tracker_priorities "
            "WHERE tracker_id=? ORDER BY position",
            (tracker_id,),
        ).fetchall() == list(DEFAULT_PRIORITIES)
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        after = conn.execute("SELECT config_json FROM task_trackers ORDER BY id").fetchall()
        migrated_rows = {
            table: conn.execute(f"SELECT * FROM {table}").fetchall() for table in preserved_tables
        }
    # A replay after migration/stamp interruption cannot reinterpret retired defaults.
    migration = importlib.import_module("stackos.db.migrations.versions.0035_generic_task_delivery")
    engine = make_engine(isolated_alembic)
    with engine.begin() as conn, Operations.context(MigrationContext.configure(conn)):
        migration.upgrade()
        assert (
            conn.exec_driver_sql("SELECT config_json FROM task_trackers ORDER BY id").all() == after
        )
    # Current setup appends Backlog; it must not reinterpret migrated rows or
    # reorder the existing catalog. Repeating setup must not add a second lane.
    with Session(engine) as session:
        repo = TrackerRepository(session)
        for _ in range(2):
            assert repo.ensure_tracker(project_id=2).id == tracker_id
            session.commit()
    with sqlite3.connect(isolated_alembic) as conn:
        assert conn.execute(
            "SELECT key, label, position FROM task_tracker_lanes "
            "WHERE tracker_id=? ORDER BY position",
            (tracker_id,),
        ).fetchall() == [
            (key, label, index) for index, (key, label) in enumerate(migration_lanes)
        ] + [("backlog", "Backlog", len(migration_lanes))]
        assert conn.execute("SELECT config_json FROM task_trackers ORDER BY id").fetchall() == after
        for table, rows in migrated_rows.items():
            assert conn.execute(f"SELECT * FROM {table}").fetchall() == rows
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    engine.dispose()


@pytest.mark.parametrize("null_owner", ["plugin", "tracker"])
@pytest.mark.parametrize("storage", ["json-null", "sql-null"])
def test_generic_delivery_migration_handles_null_configuration(
    isolated_alembic: Path, null_owner: str, storage: str
) -> None:

    from stackos.db.models import Plugin, PluginSource, ProjectPlugin
    from stackos.repositories.tracker import TrackerRepository

    _run_alembic(["upgrade", "0034_work_item_ownership"])
    with sqlite3.connect(isolated_alembic) as conn:
        _insert_legacy_project(conn, project_id=1, now="2026-11-06")
    defaults = {
        "host_key": "codex",
        "delivery_agent": {
            "name": "builder",
            "instructions": "Exact build instructions",
            "model": "gpt-6.1-sol",
            "provider": None,
            "profile": None,
        },
        "review_agent": {"name": "reviewer", "instructions": "Review", "model": "gpt-6-astra"},
    }
    engine = make_engine(isolated_alembic)
    with _historical_project_fixture_session(engine) as session:
        plugin = Plugin(slug="engineering", name="Engineering", source=PluginSource.BUILTIN)
        session.add(plugin)
        session.flush()
        session.add(
            ProjectPlugin(
                project_id=1,
                plugin_id=plugin.id,
                config_json=None
                if null_owner == "plugin"
                else {"delivery": defaults, "keep": None},
            )
        )
        TrackerRepository(session).ensure_tracker(project_id=1)
        session.commit()
    engine.dispose()
    null_table = "project_plugins" if null_owner == "plugin" else "task_trackers"
    with sqlite3.connect(isolated_alembic) as conn:
        # Exercise the real models' JSON-null storage as well as SQL NULL.
        assert conn.execute(f"SELECT config_json FROM {null_table}").fetchone() == ("null",)
        if storage == "sql-null":
            conn.execute(f"UPDATE {null_table} SET config_json = NULL")
        tracker_before = conn.execute("SELECT * FROM task_trackers").fetchall()
        plugin_before = conn.execute("SELECT * FROM project_plugins").fetchall()
    _run_alembic(["upgrade", "head"])
    with sqlite3.connect(isolated_alembic) as conn:
        if null_owner == "plugin":
            assert conn.execute("SELECT * FROM task_trackers").fetchall() == tracker_before
            assert conn.execute("SELECT * FROM project_plugins").fetchall() == plugin_before
        else:
            assert json.loads(
                conn.execute("SELECT config_json FROM task_trackers").fetchone()[0]
            ) == {
                "delivery": defaults,
            }
            assert json.loads(
                conn.execute("SELECT config_json FROM project_plugins").fetchone()[0]
            ) == {
                "keep": None,
            }
            assert (
                conn.execute("SELECT id FROM task_trackers").fetchone()[0] == tracker_before[0][0]
            )
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []


def test_alembic_downgrade_then_upgrade_idempotent(isolated_alembic: Path) -> None:
    _run_alembic(["upgrade", "head"])
    _run_alembic(["downgrade", "base"])
    assert _list_tables(isolated_alembic) == set()

    _run_alembic(["upgrade", "head"])
    assert _list_tables(isolated_alembic) == EXPECTED_TABLES


def test_workflow_extension_migration_recovers_partial_table(
    isolated_alembic: Path,
) -> None:
    _run_alembic(["upgrade", "0016_tracker_completion_evidence"])

    conn = sqlite3.connect(isolated_alembic)
    try:
        conn.execute(
            """
            CREATE TABLE workflow_template_extensions (
                id INTEGER NOT NULL,
                project_id INTEGER NOT NULL,
                workflow_key VARCHAR(160) NOT NULL,
                enabled BOOLEAN NOT NULL,
                input_defaults_json JSON,
                selected_context_json JSON,
                required_input_keys_json JSON,
                guardrails_json JSON,
                step_overrides_json JSON,
                metadata_json JSON,
                created_by VARCHAR(200),
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL,
                PRIMARY KEY (id),
                UNIQUE (project_id, workflow_key),
                FOREIGN KEY(project_id) REFERENCES projects (id) ON DELETE CASCADE
            )
            """
        )
        conn.commit()
    finally:
        conn.close()

    _run_alembic(["upgrade", "head"])

    columns = _table_columns(isolated_alembic, "workflow_template_extensions")
    assert "template_overrides_json" in columns


def test_browser_replacement_preserves_historic_rows_and_profile_path(
    isolated_alembic: Path,
    tmp_path: Path,
) -> None:
    _run_alembic(["upgrade", "0024_provider_object_references"])
    external_cookie = tmp_path / "main-account-cookie-sentinel"
    external_cookie.write_text("do-not-touch", encoding="utf-8")
    legacy_profile_dir = browser_profile_dir(tmp_path / "data", project_id=1, profile_key="stable")
    legacy_profile_dir.mkdir(parents=True)
    profile_sentinel = legacy_profile_dir / "synthetic-cookie-sentinel"
    profile_sentinel.write_text("preserve-profile", encoding="utf-8")

    conn = sqlite3.connect(isolated_alembic)
    try:
        now = "2026-07-24 00:00:00"
        conn.execute(
            """
            INSERT INTO projects (id, slug, name, domain, locale, is_active, created_at, updated_at)
            VALUES (1, 'browser-migration', 'Browser Migration', 'example.com', 'en-US', 1, ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO browser_profiles
            (id, project_id, profile_key, name, provider, status, profile_ref,
             launch_options_json, created_at, updated_at)
            VALUES (1, 1, 'stable', 'Stable', 'playwright', 'ready',
                    'browser-profile:project-1:stable', ?, ?, ?)
            """,
            ('{"locale":"en-US","args":["--user-data-dir=/private/main"]}', now, now),
        )
        conn.execute(
            """
            INSERT INTO browser_sessions
            (id, project_id, profile_id, session_ref, provider, status, headless,
             started_at, updated_at)
            VALUES (1, 1, 1, 'browser-session:project-1:stable:historic',
                    'playwright', 'stopped', 1, ?, ?)
            """,
            (now, now),
        )
        conn.execute(
            """
            INSERT INTO browser_action_receipts
            (id, project_id, profile_id, session_id, session_ref, page_ref,
             operation, method, side_effect_class, status, input_summary_json,
             result_json, created_at, completed_at)
            VALUES (1, 1, 1, 1, 'browser-session:project-1:stable:historic',
                    'browser-session:project-1:stable:historic:page-1',
                    'browser.page.call', 'goto', 'navigation', 'ok',
                    '{"url":"https://historic.example.test"}',
                    '{"status":"ok"}', ?, ?)
            """,
            (now, now),
        )
        conn.commit()
    finally:
        conn.close()

    _run_alembic(["upgrade", "head"])
    _run_alembic(["upgrade", "head"])

    conn = sqlite3.connect(isolated_alembic)
    try:
        options = conn.execute(
            "SELECT launch_options_json FROM browser_profiles WHERE id = 1"
        ).fetchone()
        historic = conn.execute("SELECT headless FROM browser_sessions WHERE id = 1").fetchone()
        receipt = conn.execute(
            "SELECT operation, method, status FROM browser_action_receipts WHERE id = 1"
        ).fetchone()
    finally:
        conn.close()
    assert options is not None
    assert json.loads(options[0]) == {"locale": "en-US"}
    assert historic == (1,)
    assert receipt == ("browser.page.call", "goto", "ok")
    assert BROWSER_PROFILE_DIRNAME == "playwright-chromium"
    assert profile_sentinel.read_text(encoding="utf-8") == "preserve-profile"
    assert external_cookie.read_text(encoding="utf-8") == "do-not-touch"


def test_project_owner_migration_preserves_unassigned_data_and_refuses_owner_loss(
    isolated_alembic: Path,
) -> None:
    _run_alembic(["upgrade", "0038_user_sessions"])
    with sqlite3.connect(isolated_alembic) as connection:
        _insert_legacy_project(connection, project_id=7, now="2026-11-10 00:00:00")
        project_columns = ",".join(
            row[1] for row in connection.execute("PRAGMA table_info(projects)")
        )
        before = connection.execute(
            f"SELECT {project_columns} FROM projects WHERE id = 7"
        ).fetchone()
    _run_alembic(["upgrade", "head"])
    with sqlite3.connect(isolated_alembic) as connection:
        after = connection.execute(
            f"SELECT {project_columns} FROM projects WHERE id = 7"
        ).fetchone()
        assert after == before
        assert connection.execute(
            "SELECT owner_user_id, environment_id FROM projects WHERE id = 7"
        ).fetchone() == (None, None)
        connection.execute(
            "UPDATE projects SET owner_user_id = ?, environment_id = ? WHERE id = 7",
            ("00000000-0000-0000-0000-000000000001", "synthetic-owner-migration"),
        )
    with pytest.raises(subprocess.CalledProcessError) as refused:
        _run_alembic(["downgrade", "0038_user_sessions"])
    assert "Refusing to discard private project ownership" in refused.value.stderr
    with sqlite3.connect(isolated_alembic) as connection:
        assert set(connection.execute("SELECT version_num FROM alembic_version").fetchall()) == {
            ("0039_project_owners",),
            ("0053_revision_delivery_index",),
        }
        assert connection.execute(
            "SELECT owner_user_id, environment_id FROM projects WHERE id = 7"
        ).fetchone() == ("00000000-0000-0000-0000-000000000001", "synthetic-owner-migration")


def test_computer_authorization_migration_preserves_data_and_refuses_loss(
    isolated_alembic: Path,
) -> None:
    _run_alembic(["upgrade", "0039_project_owners"])
    with sqlite3.connect(isolated_alembic) as connection:
        _insert_legacy_project(connection, project_id=7, now="2026-11-10 00:00:00")
        project_columns = ",".join(
            row[1] for row in connection.execute("PRAGMA table_info(projects)")
        )
        before = connection.execute(
            f"SELECT {project_columns} FROM projects WHERE id = 7"
        ).fetchone()
    _run_alembic(["upgrade", "head"])
    with sqlite3.connect(isolated_alembic) as connection:
        assert (
            connection.execute(f"SELECT {project_columns} FROM projects WHERE id = 7").fetchone()
            == before
        )
        assert connection.execute("SELECT * FROM local_runtime_connections").fetchall() == []
        connection.execute(
            "INSERT INTO local_runtime_connections "
            "(id, project_id, owner_user_id, environment_id, server_origin, credential_digest, "
            "created_at, expires_at) VALUES (?, 7, ?, ?, ?, ?, ?, ?)",
            (
                "connection",
                "owner",
                "synthetic",
                "http://127.0.0.1:19960",
                "digest",
                "2026-11-10 00:00:00",
                2000000000,
            ),
        )
    with pytest.raises(subprocess.CalledProcessError) as refused:
        _run_alembic(["downgrade", "0039_project_owners"])
    assert "Refusing to discard computer authorizations" in refused.value.stderr
    with sqlite3.connect(isolated_alembic) as connection:
        assert connection.execute("SELECT id FROM local_runtime_connections").fetchall() == [
            ("connection",)
        ]
        assert ("0040_local_runtime_connections",) in connection.execute(
            "SELECT version_num FROM alembic_version"
        ).fetchall()
