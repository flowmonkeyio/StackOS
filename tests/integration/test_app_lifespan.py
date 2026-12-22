"""Lifespan integration tests.

Verifies that creating the app (which runs the lifespan startup hook via
`TestClient` __enter__) generates seed.bin and auth.token at the configured
state dir, both with mode 0600.
"""

from __future__ import annotations

import asyncio
import stat
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from pytest import MonkeyPatch
from sqlmodel import Session

import stackos.server as server_module
from stackos import __milestone__, __version__
from stackos.config import Settings
from stackos.db.connection import make_engine
from stackos.db.migrate import upgrade_to_head
from stackos.db.model_core import ActionCall, Project
from stackos.db.model_enums import ActionCallStatus
from stackos.server import create_app


def _mode(p) -> int:  # type: ignore[no-untyped-def]
    """Return the permission bits of a Path."""
    return stat.S_IMODE(p.stat().st_mode)


def test_clean_startup_creates_private_state_and_logs_release(
    settings: Settings,
    monkeypatch: MonkeyPatch,
) -> None:
    """One clean startup creates private state and reports the canonical release."""
    captured_log = Mock()
    monkeypatch.setattr(server_module, "get_logger", lambda _name: captured_log)
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:5180"):
        assert settings.data_dir.is_dir()
        assert settings.state_dir.is_dir()
        assert settings.seed_path.exists()
        assert settings.token_path.exists()
        assert _mode(settings.seed_path) == 0o600
        assert _mode(settings.token_path) == 0o600
        # Seed is exactly 32 bytes; token is urlsafe base64 of 32 bytes
        # (43 chars, no padding required by token_urlsafe).
        assert settings.seed_path.read_bytes().__len__() == 32
        token = settings.token_path.read_text(encoding="utf-8").strip()
        assert len(token) >= 32  # urlsafe-base64 inflation
        started_calls = [
            call for call in captured_log.info.call_args_list if call.args == ("daemon.started",)
        ]

    assert len(started_calls) == 1
    assert started_calls[0].kwargs["version"] == __version__
    assert started_calls[0].kwargs["milestone"] == __milestone__


def test_host_header_check_rejects_non_loopback(settings: Settings) -> None:
    """Non-loopback Host: header is rejected with 421 even on whitelisted paths."""
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:5180") as client:
        resp = client.get("/api/v1/health", headers={"host": "example.com"})
        assert resp.status_code == 421


def test_startup_reconciles_running_action_calls(settings: Settings) -> None:
    """A daemon restart makes orphaned background action outcomes explicit."""
    upgrade_to_head(settings)
    engine = make_engine(settings.db_path)
    with Session(engine) as session:
        project = Project(
            slug="startup-action-reconciliation",
            name="Startup action reconciliation",
            domain="example.test",
            locale="en-US",
        )
        session.add(project)
        session.flush()
        call = ActionCall(
            project_id=int(project.id),
            action_key="builtin.utils.ftp.upload",
            plugin_slug="builtin-utils-ftp",
            operation="file.upload",
            status=ActionCallStatus.RUNNING,
        )
        session.add(call)
        session.commit()
        call_id = int(call.id)
    engine.dispose()

    app = create_app(settings)
    with (
        TestClient(app, base_url="http://127.0.0.1:5180"),
        Session(app.state.engine) as session,
    ):
        reconciled = session.get(ActionCall, call_id)

    assert reconciled is not None
    assert reconciled.status == ActionCallStatus.FAILED
    assert reconciled.completed_at is not None
    assert reconciled.error == "daemon-restart-orphan"
    assert reconciled.response_json is not None
    assert reconciled.response_json["outcome_unknown"] is True
    assert reconciled.response_json["retry_safe"] is False


def test_restore_failure_still_closes_native_runtime_scheduler_and_engine(
    settings: Settings,
    monkeypatch: MonkeyPatch,
) -> None:
    class Runtime:
        closed = False

        async def close_all(self) -> None:
            self.closed = True

    runtime = Runtime()

    async def restore_failure(*_args, **_kwargs) -> None:
        raise RuntimeError("native restore failed")

    monkeypatch.setattr(server_module, "build_telegram_runtime", lambda *_args: runtime)
    monkeypatch.setattr(server_module, "restore_telegram_accounts", restore_failure)
    app = create_app(settings)

    with (
        pytest.raises(RuntimeError, match="native restore failed"),
        TestClient(app, base_url="http://127.0.0.1:5180"),
    ):
        pass

    assert runtime.closed is True
    assert app.state.scheduler_running is False
    assert app.state.scheduler.running is False


def test_native_close_failure_still_stops_scheduler_and_disposes_runtime_state(
    settings: Settings,
    monkeypatch: MonkeyPatch,
) -> None:
    class Runtime:
        closed = False

        async def close_all(self) -> None:
            self.closed = True
            raise RuntimeError("native close failed")

    runtime = Runtime()

    async def no_restore(*_args, **_kwargs) -> None:
        return None

    monkeypatch.setattr(server_module, "build_telegram_runtime", lambda *_args: runtime)
    monkeypatch.setattr(server_module, "restore_telegram_accounts", no_restore)
    app = create_app(settings)

    with (
        pytest.raises(RuntimeError, match="native close failed"),
        TestClient(app, base_url="http://127.0.0.1:5180"),
    ):
        pass

    assert runtime.closed is True
    assert app.state.scheduler_running is False
    assert app.state.scheduler.running is False


@pytest.mark.asyncio
async def test_startup_preserves_queued_delivery_until_telegram_restore_finishes(
    settings: Settings,
    monkeypatch: MonkeyPatch,
    tmp_path,
) -> None:
    from datetime import UTC, datetime

    from sqlmodel import select

    from stackos.db.models import Credential, DurableActionItem
    from stackos.repositories.projects import IntegrationCredentialRepository
    from tests.integration.test_repositories.test_durable_action_dispatcher import (
        _DispatchConnector,
        _dispatcher,
        _job,
        _seed_database,
    )

    # This regression covers an installed restart. Finish fresh schema setup
    # before create_app establishes the seed used by synthetic Account backing.
    upgrade_to_head(settings)
    app = create_app(settings)
    queue_engine, project_id, account_ref, call_id = _seed_database(tmp_path)
    now = datetime.now(UTC).replace(tzinfo=None)
    _job(queue_engine, project_id, account_ref, call_id, now)
    with Session(queue_engine) as session:
        credential = session.exec(
            select(Credential).where(Credential.credential_ref == account_ref)
        ).one()
        credential.status = "pending"
        session.add(credential)
        # The dispatcher's seeding helper deliberately uses placeholder bytes;
        # exercise real local decryption here instead of its usual auth mock.
        IntegrationCredentialRepository(session).set(
            credential_ref=account_ref,
            provider_key=credential.provider_key,
            integration_credential_id=credential.integration_credential_id,
            secret_payload=b"synthetic-test-key",
            commit=False,
        )
        session.commit()

    restore_started, restore_release = asyncio.Event(), asyncio.Event()
    startup_complete, stop = asyncio.Event(), asyncio.Event()
    connector = _DispatchConnector()
    dispatcher_started = False

    class Runtime:
        async def close_all(self):
            pass

    class Dispatcher:
        def __init__(self, **_kwargs):
            pass

        async def start(self):
            nonlocal dispatcher_started
            dispatcher_started = True
            await _dispatcher(queue_engine, connector).run_once(now=now)

        async def stop(self):
            pass

    async def restore(*_args):
        restore_started.set()
        await restore_release.wait()
        with Session(queue_engine) as session:
            credential = session.exec(
                select(Credential).where(Credential.credential_ref == account_ref)
            ).one()
            credential.status = "connected"
            session.add(credential)
            session.commit()

    monkeypatch.setattr(server_module, "build_telegram_runtime", lambda *_args: Runtime())
    monkeypatch.setattr(server_module, "restore_telegram_accounts", restore)
    monkeypatch.setattr(server_module, "DurableActionDispatcher", Dispatcher)

    async def run_lifespan():
        async with app.router.lifespan_context(app):
            startup_complete.set()
            await stop.wait()

    task = asyncio.create_task(run_lifespan())
    try:
        await asyncio.wait_for(restore_started.wait(), timeout=5)
        assert dispatcher_started is False
        assert startup_complete.is_set() is False
        with Session(queue_engine) as session:
            item = session.exec(select(DurableActionItem)).one()
            assert item.state == "pending"
            assert item.attempt_count == 0
        assert connector.requests == []
        restore_release.set()
        await asyncio.wait_for(startup_complete.wait(), timeout=5)
        assert dispatcher_started is True
        with Session(queue_engine) as session:
            item = session.exec(select(DurableActionItem)).one()
            assert item.state == "succeeded", item.error
            assert item.error is None
        assert len(connector.requests) == 1
    finally:
        restore_release.set()
        stop.set()
        await asyncio.wait_for(task, timeout=5)
        queue_engine.dispose()


def test_cli_and_daemon_startup_defer_heavy_manifests_and_connectors(tmp_path) -> None:
    """CLI and daemon boot must not eagerly load builtin code manifests or vendor connectors."""
    import json
    import os
    import subprocess
    import sys
    from pathlib import Path

    probe = """
import asyncio, json, os, sys
from pathlib import Path
from httpx import ASGITransport, AsyncClient

import stackos.cli
from stackos.operations.maintenance import runtime_identity
identity = runtime_identity()
after_cli = set(sys.modules)

from stackos.config import Settings
from stackos.server import create_app

settings = Settings(
    data_dir=Path(os.environ["STACKOS_DATA_DIR"]),
    state_dir=Path(os.environ["STACKOS_STATE_DIR"]),
)
app = create_app(settings)

async def check():
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://127.0.0.1:5180") as client:
            resp = await client.get("/api/v1/health")
            assert resp.status_code == 200, resp.text
            assert resp.json()["db_status"] == "ok"
        return set(sys.modules)

after_boot = asyncio.run(check())

from stackos.actions import DEFAULT_ACTION_CONNECTORS
from stackos.integrations import integration_class_for
from stackos.plugins import BUILTIN_PLUGIN_MANIFESTS

assert len(BUILTIN_PLUGIN_MANIFESTS) >= 8
assert DEFAULT_ACTION_CONNECTORS.get("mock-provider").key == "mock-provider"
assert integration_class_for("serper") is not None

print(json.dumps({
    "identity": identity,
    "cli_forbidden": sorted(
        m for m in (
            "boto3",
            "stackos_connectors",
            "stackos.plugins._builtin_code_manifests",
            "stackos.mcp.bridge.proxy",
            "stackos.repositories.tracker.repository",
        )
        if m in after_cli
    ),
    "boot_forbidden": sorted(
        m for m in (
            "boto3",
            "cryptography",
            "jsonschema",
            "mcp.server.lowlevel.server",
            "mcp.types",
            "stackos_connectors",
            "stackos.actions.openai_images",
            "stackos.actions.repository.repository",
            "stackos.actions.telegram",
            "stackos.auth_providers.repository.repository",
            "stackos.context.repository.repository",
            "stackos.host_mcp.service",
            "stackos.install",
            "stackos.operations.auth_handlers",
            "stackos.operations.communication_platform.ingress",
            "stackos.operations.dispatcher",
            "stackos.plugins._builtin_code_manifests",
            "stackos.plugins.builtin_finance",
            "stackos.project_cleanup",
            "stackos.project_setup_execution",
            "stackos.repositories.agent_requests",
            "stackos.repositories.execution_contexts",
            "stackos.repositories.project_setup",
            "stackos.repositories.run_plan_lifecycle",
            "stackos.repositories.run_plans",
            "stackos.repositories.runs",
            "stackos.repositories.tracker.agent_stats",
            "stackos.repositories.tracker.repository",
            "stackos.repositories.workspaces",
            "stackos.task_delivery",
            "stackos.workflows.authoring_guide",
            "stackos.workflows.template_loader",
            "tomlkit",
        )
        if m in after_boot
    ),
}))
"""
    repo_root = Path(__file__).resolve().parents[2]
    env = {
        **os.environ,
        "PYTHONPATH": str(repo_root),
        "STACKOS_DATA_DIR": str(tmp_path / "data"),
        "STACKOS_STATE_DIR": str(tmp_path / "state"),
    }
    proc = subprocess.run(
        [sys.executable, "-P", "-B", "-c", probe],
        cwd=str(repo_root),
        env=env,
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    payload = json.loads(proc.stdout.strip().splitlines()[-1])
    assert payload["identity"]
    assert payload["cli_forbidden"] == []
    assert payload["boot_forbidden"] == []


def test_lifespan_fast_paths_preserve_migration_pattern_and_action_recovery(
    tmp_path,
) -> None:
    """Fast-path checks must skip redundant work while preserving real recovery and updates."""
    from sqlmodel import col, select

    from stackos.actions import ActionRepository
    from stackos.db.connection import make_engine
    from stackos.db.migrate import upgrade_to_head
    from stackos.db.models import ActionCall, ActionCallStatus, Pattern, Project
    from stackos.install import bundled_patterns_source
    from stackos.repositories.patterns import PatternRepository

    settings = Settings(data_dir=tmp_path / "data", state_dir=tmp_path / "state")
    first_mig = upgrade_to_head(settings)
    assert first_mig.already_at_head is False
    second_mig = upgrade_to_head(settings)
    assert second_mig.already_at_head is True

    raw_bundle = bundled_patterns_source().read_text(encoding="utf-8")
    engine = make_engine(settings.db_path)
    try:
        with Session(engine) as session:
            first_refresh = PatternRepository(session).refresh_bundle(raw_bundle)
            assert first_refresh["inserted"] > 0
            second_refresh = PatternRepository(session).refresh_bundle(raw_bundle)
            assert second_refresh["inserted"] == 0
            assert second_refresh["updated"] == 0

            first_pattern = session.exec(
                select(Pattern).where(col(Pattern.bundled_id).is_not(None))
            ).first()
            assert first_pattern is not None
            first_pattern.body = first_pattern.body + "\n\nLocal customization."
            session.add(first_pattern)
            session.commit()

            third_refresh = PatternRepository(session).refresh_bundle(raw_bundle)
            assert third_refresh["customized"] == 1
            assert third_refresh["updated"] == 0

            assert ActionRepository(session).reconcile_running_calls() == 0

            proj = Project(
                slug="orphan-check",
                name="Orphan Check",
                domain="orphan.example.test",
                locale="en-US",
            )
            session.add(proj)
            session.flush()
            assert proj.id is not None
            call = ActionCall(
                project_id=proj.id,
                plugin_slug="utils",
                action_key="utils.sitemap.fetch",
                operation="fetch",
                status=ActionCallStatus.RUNNING,
            )
            session.add(call)
            session.commit()
            call_id = call.id

            assert ActionRepository(session).reconcile_running_calls() == 1
            recovered = session.get(ActionCall, call_id)
            assert recovered is not None
            assert recovered.status == ActionCallStatus.FAILED
            assert recovered.error == "daemon-restart-orphan"
    finally:
        engine.dispose()


def test_default_action_connectors_keys_and_concurrent_lazy_get() -> None:
    """Every lazy connector key must match connector.key and materialize safely across threads."""
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    import pytest

    from stackos.actions import DEFAULT_ACTION_CONNECTORS, ActionConnectorRegistry

    all_keys = DEFAULT_ACTION_CONNECTORS.list_keys()
    assert len(all_keys) >= 50
    for key in all_keys:
        connector = DEFAULT_ACTION_CONNECTORS.get(key)
        assert connector.key == key

    # Concurrent first-use lazy factory must not race into fallback or poison transient failures.
    class _DummyConnector:
        def __init__(self, key: str, tag: str) -> None:
            self.key = key
            self.tag = tag

        def validate(self, request):  # pragma: no cover - protocol stub
            return []

        def estimate_cost_cents(self, request):  # pragma: no cover - protocol stub
            return 0

        async def execute(self, request):  # pragma: no cover - protocol stub
            raise NotImplementedError

    fallback = ActionConnectorRegistry()
    fallback.register(_DummyConnector("telegram", "fallback-unbound"))  # type: ignore[arg-type]

    calls = 0

    def slow_bound_factory():
        nonlocal calls
        calls += 1
        time.sleep(0.03)
        return _DummyConnector("telegram", "daemon-bound")

    daemon_reg = ActionConnectorRegistry(fallback=fallback)
    daemon_reg.register_lazy("telegram", slow_bound_factory)  # type: ignore[arg-type]

    barrier = threading.Barrier(4)

    def fetch():
        barrier.wait(timeout=2.0)
        return daemon_reg.get("telegram")

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: fetch(), range(4)))

    assert calls == 1
    assert [r.tag for r in results] == ["daemon-bound"] * 4  # type: ignore[attr-defined]

    bad_reg = ActionConnectorRegistry()
    bad_reg.register_lazy(
        "wrong-key",
        lambda: _DummyConnector("actual-key", "bad"),  # type: ignore[arg-type,return-value]
    )
    with pytest.raises(ValueError, match="wrong-key"):
        bad_reg.get("wrong-key")


def test_unstamped_legacy_db_missing_durable_action_jobs_recovers_on_daemon_boot(
    tmp_path,
) -> None:
    """Audit P1-DB: unstamped legacy DB stamped at install restores missing ORM tables on boot."""
    import sqlite3

    from fastapi.testclient import TestClient
    from sqlmodel import SQLModel

    import stackos.db.models  # noqa: F401
    from stackos.db.connection import make_engine
    from stackos.db.migrate import upgrade_to_head

    settings = Settings(data_dir=tmp_path / "data", state_dir=tmp_path / "state")
    settings.ensure_dirs()

    # Build a legacy unstamped create_all database that predates durable_action_jobs.
    engine = make_engine(settings.db_path)
    try:
        SQLModel.metadata.create_all(engine)
    finally:
        engine.dispose()
    with sqlite3.connect(settings.db_path) as conn:
        conn.execute("DROP TABLE durable_action_jobs")
        conn.execute("DROP TABLE IF EXISTS alembic_version")
        conn.commit()

    # Stage 1: installation migration runs upgrade_to_head (stamps 0043 -> upgrades to head).
    install_mig = upgrade_to_head(settings)
    assert install_mig.stamped_existing_schema is True
    assert install_mig.schema_complete is False

    # Stage 2: daemon startup runs upgrade_to_head + lifespan; must NOT skip create_all!
    app = create_app(settings)
    with TestClient(app, base_url="http://127.0.0.1:5180") as client:
        resp = client.get("/api/v1/health")
        assert resp.status_code == 200
        assert resp.json()["db_status"] == "ok"

    with sqlite3.connect(settings.db_path) as conn:
        tables = {
            row[0]
            for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
        }
    assert "durable_action_jobs" in tables

    # Stage 3: subsequent boot now sees complete schema + single head row and takes fast-path.
    warm_mig = upgrade_to_head(settings)
    assert warm_mig.already_at_head is True
    assert warm_mig.schema_complete is True


def test_alembic_fast_path_rejects_extra_unknown_version_rows(tmp_path) -> None:
    """Audit P1-DB: multiple rows in alembic_version must not short-circuit as already_at_head."""
    import sqlite3

    import pytest
    from alembic.util.exc import CommandError

    from stackos.db.migrate import current_alembic_version, upgrade_to_head

    settings = Settings(data_dir=tmp_path / "data", state_dir=tmp_path / "state")
    upgrade_to_head(settings)
    head = current_alembic_version(settings)
    assert head is not None

    with sqlite3.connect(settings.db_path) as conn:
        conn.execute(
            "INSERT INTO alembic_version (version_num) VALUES (?)",
            ("9999_unknown_extra_revision",),
        )
        conn.commit()

    assert current_alembic_version(settings) is None
    with pytest.raises(CommandError):
        upgrade_to_head(settings)
