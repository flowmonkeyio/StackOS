"""Explicitly gated live PostgreSQL 17 / Supabase J-activation E2E suite.

Exercises server-mode plugin activation and project-scoped catalog ownership
against a disposable local Supabase fixture (Supabase Auth + PostgreSQL 17)
and a real ``stackos serve`` subprocess:

- Cold-start concurrent ``Promise.all``-equivalent catalog reads
  (``GET /api/v1/plugins?project_id=&compact=true``, ``/capabilities``,
  ``/providers``, ``action.list``, ``integration.list``) plus simultaneous
  separate-process ``Session`` sync proving real PostgreSQL 17
  ``pg_advisory_xact_lock`` serialization and zero UNIQUE races.
- All eight admitted ``_CATALOG_READ`` GET/HEAD routes with single owned
  ``project_id`` enforcement and sibling route closure.
- Concurrent first-time ``plugin.enable`` HTTP convergence plus genuine
  multi-connection PostgreSQL 17 ``UniqueViolation`` (``IntegrityError``)
  convergence on both ``enable()`` and direct opt-out ``disable()``.
- Direct opt-out ``plugin.disable`` of default-enabled ``utils`` vs strict
  opt-in ``finance`` ``409 ConflictError``, ``config_json`` preservation, and
  ``403/-32007`` ``config_json`` tampering fence.
- Downstream ``AuthRepository``, ``ActionRepository`` (``action.describe`` /
  ``action.run``), and ``FinanceConsole._project`` seams while HTTP
  ``finance.status`` stays ``403``.
- Real subprocess CLI ``stackos ops call plugin.{enable,disable,list}`` via
  ``ServerSession`` (stdin ``--input -`` and temp JSON file), including default
  compact ``enabled_for_project`` and ``config_json`` / foreign rejection.
- Foreign-user (``u2``), MCP ``/mcp``, ``run_token`` (including owned
  ``project_id`` + foreign ``run_token`` anti-oracle), local-runtime token,
  missing ``project_id``, Origin/CSRF/unauthenticated, and legacy-route
  zero-mutation denials.
- Clean fail-closed teardown of synthetic Supabase Auth users, projects,
  credentials, sessions, and subprocesses with zero SQLite DB artifacts.

Skipped cleanly unless ``STACKOS_TEST_POSTGRES_ENV_FILE`` points to an
explicitly prepared disposable local Supabase ``server.env`` file so default
``pytest`` and sandboxed test runs require no Docker, Supabase, or network.
"""

from __future__ import annotations

import asyncio
import json
import os
import secrets
import shlex
import signal
import socket
import stat
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import delete, text
from sqlmodel import Session, col, select

from stackos.auth import UserPrincipal
from stackos.cli.server_session import ServerSession
from stackos.config import Settings, get_settings
from stackos.db.connection import make_settings_engine
from stackos.db.migrate import upgrade_to_head
from stackos.db.model_auth import Credential, UserSession
from stackos.db.models import Plugin, Project, ProjectPlugin
from stackos.execution_context import ExecutionContext
from stackos.mcp.errors import ToolNotGrantedError
from stackos.plugins.builtin_finance import FinanceConsole
from stackos.project_cleanup import ProjectCleanupService
from stackos.repositories.base import NotFoundError
from stackos.repositories.plugins import _BUILTIN_SYNC_ADVISORY_LOCK_KEY, PluginRepository
from stackos.task_delivery import abort_run_plan

_SETTINGS_FIELD_ENV_KEYS: frozenset[str] = frozenset(
    f"STACKOS_{name.upper()}" for name in Settings.model_fields
)
_STRIPPED_SUBPROCESS_ENV_KEYS: frozenset[str] = _SETTINGS_FIELD_ENV_KEYS | frozenset(
    {
        "STACKOS_ENV_FILE",
        "STACKOS_WORKSPACE_ROOT",
        "STACKOS_PACKAGED_CLI",
        "STACKOS_MCP_BRIDGE_COMMAND",
        "CLAUDE_PROJECT_DIR",
        "PYTHONHOME",
        "PYTHONPATH",
    }
)


def _pick_free_loopback_port(excluded: set[int]) -> int:
    for _ in range(50):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.bind(("127.0.0.1", 0))
            port = int(listener.getsockname()[1])
        if 1024 <= port <= 65535 and port not in excluded:
            return port
    raise RuntimeError("Unable to allocate an unused loopback port for CLI ServerSession config")


def _write_private_file(path: Path, content: bytes | str) -> Path:
    data = content.encode("utf-8") if isinstance(content, str) else content
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        with suppress(OSError):
            path.unlink()
        raise
    os.chmod(path, 0o600)
    return path


def _clean_subprocess_env(env_file: Path) -> dict[str, str]:
    """Build a subprocess env with STACKOS_ENV_FILE only and zero STACKOS_* overrides."""
    env = {
        key: value for key, value in os.environ.items() if key not in _STRIPPED_SUBPROCESS_ENV_KEYS
    }
    env["STACKOS_ENV_FILE"] = str(env_file.resolve())
    return env


def _load_settings_from_env_file(
    env_file: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Settings:
    with monkeypatch.context() as patch:
        for key in _STRIPPED_SUBPROCESS_ENV_KEYS:
            patch.delenv(key, raising=False)
        patch.setenv("STACKOS_ENV_FILE", str(env_file.resolve()))
        return get_settings()


class _ManagedServer:
    """Subprocess lifecycle wrapper for an isolated ``stackos serve`` instance."""

    def __init__(self, *, name: str, env_file: Path, log_path: Path) -> None:
        self.name = name
        self.env_file = env_file.resolve()
        self.log_path = log_path
        self.process: subprocess.Popen[bytes] | None = None
        self._pgid: int | None = None
        self._log_handle: Any | None = None

    def start(self) -> None:
        assert self.process is None or self.process.poll() is not None
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._log_handle = self.log_path.open("ab")
        self.process = subprocess.Popen(
            [sys.executable, "-m", "stackos", "serve"],
            env=_clean_subprocess_env(self.env_file),
            stdout=self._log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        self._pgid = self.process.pid

    def stop(self, *, timeout: float = 15.0) -> tuple[bool, str | None]:
        errors: list[str] = []
        proc = self.process
        pgid = self._pgid
        if proc is not None:
            if proc.poll() is None:
                try:
                    if pgid is not None and pgid > 1 and pgid != os.getpgrp():
                        os.killpg(pgid, signal.SIGTERM)
                    else:
                        proc.terminate()
                except ProcessLookupError:
                    pass
                except OSError as exc:
                    errors.append(f"{self.name} SIGTERM failed: {exc}")
                try:
                    proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    try:
                        if pgid is not None and pgid > 1 and pgid != os.getpgrp():
                            os.killpg(pgid, signal.SIGKILL)
                        else:
                            proc.kill()
                    except ProcessLookupError:
                        pass
                    except OSError as exc:
                        errors.append(f"{self.name} SIGKILL failed: {exc}")
                    with suppress(subprocess.TimeoutExpired):
                        proc.wait(timeout=5.0)
            if proc.poll() is None:
                errors.append(f"{self.name} pid={proc.pid} did not exit")
            else:
                self.process = None

        if pgid is not None and pgid > 1 and pgid != os.getpgrp():
            deadline = time.monotonic() + 3.0
            retired = False
            while time.monotonic() < deadline:
                try:
                    os.killpg(pgid, 0)
                except ProcessLookupError:
                    retired = True
                    break
                except PermissionError as exc:
                    errors.append(f"{self.name} pgid={pgid} probe denied: {exc}")
                    break
                time.sleep(0.05)
            if not retired and not errors:
                errors.append(f"{self.name} process group pgid={pgid} still alive")
        self._pgid = None

        if self._log_handle is not None:
            with suppress(OSError):
                self._log_handle.close()
            self._log_handle = None
        return (len(errors) == 0, "; ".join(errors) or None)

    def tail_log(self, max_chars: int = 4000) -> str:
        if not self.log_path.is_file():
            return ""
        return self.log_path.read_text(encoding="utf-8", errors="replace")[-max_chars:]


def _wait_until(
    description: str,
    predicate: Callable[[], Any],
    *,
    timeout: float,
    interval: float = 0.2,
    server: _ManagedServer | None = None,
) -> Any:
    deadline = time.monotonic() + timeout
    last_error: str | None = None
    while time.monotonic() < deadline:
        if server is not None and server.process is not None and server.process.poll() is not None:
            raise AssertionError(
                f"{server.name} exited unexpectedly (code={server.process.returncode}) "
                f"while waiting for {description}.\nLog tail:\n{server.tail_log()}"
            )
        try:
            value = predicate()
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
        else:
            if value:
                return value
        time.sleep(interval)
    log_tail = f"\n--- {server.name} ---\n{server.tail_log()}" if server is not None else ""
    raise AssertionError(
        f"Timed out after {timeout:.1f}s waiting for {description}"
        + (f" (last_error={last_error})" if last_error else "")
        + log_tail
    )


def _create_supabase_user(settings: Settings, *, email: str, password: str) -> str:
    assert settings.supabase_url is not None
    assert settings.supabase_service_role_key is not None
    service_key = settings.supabase_service_role_key.get_secret_value()
    with httpx.Client(timeout=15.0, trust_env=False) as client:
        response = client.post(
            f"{settings.supabase_url}/auth/v1/admin/users",
            headers={
                "apikey": service_key,
                "Authorization": f"Bearer {service_key}",
            },
            json={"email": email, "password": password, "email_confirm": True},
        )
    assert response.status_code == 200, response.text
    return str(response.json()["id"])


def _delete_supabase_user(settings: Settings, user_id: str) -> None:
    if settings.supabase_url is None or settings.supabase_service_role_key is None:
        raise RuntimeError(f"Missing Supabase admin settings for deleting user {user_id}")
    service_key = settings.supabase_service_role_key.get_secret_value()
    with httpx.Client(timeout=15.0, trust_env=False) as client:
        response = client.delete(
            f"{settings.supabase_url}/auth/v1/admin/users/{user_id}",
            headers={
                "apikey": service_key,
                "Authorization": f"Bearer {service_key}",
            },
        )
    if response.status_code not in {200, 204, 404}:
        raise RuntimeError(
            f"Supabase Auth user {user_id} deletion failed with HTTP "
            f"{response.status_code}: {response.text[:300]}"
        )


def _server_login_client(server_url: str, email: str, password: str) -> tuple[httpx.Client, str]:
    client = httpx.Client(
        base_url=server_url,
        timeout=30.0,
        follow_redirects=False,
        trust_env=False,
    )
    login = client.post(
        "/api/v1/auth/login",
        headers={"Origin": server_url},
        json={"email": email, "password": password},
    )
    assert login.status_code == 200, login.text
    csrf = str(login.json()["csrf_token"])
    client.headers["Origin"] = server_url
    client.headers["X-CSRF-Token"] = csrf
    return client, csrf


def _clone_auth_client(source: httpx.Client, server_url: str, csrf: str) -> httpx.Client:
    """Create a thread-local httpx.Client carrying the same session cookie + CSRF."""
    clone = httpx.Client(
        base_url=server_url,
        timeout=30.0,
        follow_redirects=False,
        trust_env=False,
    )
    for name, value in source.cookies.items():
        clone.cookies.set(name, value)
    clone.headers["Origin"] = server_url
    clone.headers["X-CSRF-Token"] = csrf
    return clone


def _call_op(client: httpx.Client, name: str, arguments: dict[str, Any]) -> httpx.Response:
    return client.post(f"/api/v1/operations/{name}/call", json={"arguments": arguments})


def _create_project(client: httpx.Client, slug: str, name: str) -> int:
    response = client.post(
        "/api/v1/projects",
        json={"slug": slug, "name": name, "domain": "example.test"},
    )
    assert response.status_code == 201, response.text
    return int(response.json()["data"]["id"])


def _bind_principal(session: Session, user_id: str, environment_id: str) -> UserPrincipal:
    ctx = ExecutionContext.for_verified_user(
        user_id=user_id,
        environment_id=environment_id,
        session=session,
    )
    assert ctx.actor.principal is not None
    return ctx.actor.principal


def _snapshot_project_plugins(engine: Any, project_ids: list[int]) -> list[dict[str, Any]]:
    with Session(engine) as session:
        rows = session.exec(
            select(ProjectPlugin, Plugin.slug)
            .join(Plugin, col(ProjectPlugin.plugin_id) == col(Plugin.id))
            .where(col(ProjectPlugin.project_id).in_(project_ids))
            .order_by(col(ProjectPlugin.project_id).asc(), col(Plugin.slug).asc())
        ).all()
        return [
            {
                "project_id": row.project_id,
                "plugin_slug": slug,
                "enabled": row.enabled,
                "config_json": row.config_json,
                "enabled_at": row.enabled_at.isoformat() if row.enabled_at is not None else None,
                "disabled_at": row.disabled_at.isoformat() if row.disabled_at is not None else None,
            }
            for row, slug in rows
        ]


def _run_cold_start_sync_with_advisory_lock(
    *,
    acquire_lock: Callable[[], Any],
    release_lock: Callable[[], Any],
    wait_for_waiters: Callable[[], Any],
    cold_tasks: Sequence[Callable[[threading.Barrier], Any]],
    result_timeout: float = 30.0,
) -> list[Any]:
    """Run concurrent cold-start catalog/sync tasks while holding the PG advisory lock.

    Always releases/closes the held advisory lock inside the executor lifetime
    BEFORE ``ThreadPoolExecutor.__exit__`` waits for workers, and aborts the
    start barrier on failure paths only so a draining barrier on a valid
    success schedule never raises ``BrokenBarrierError``.
    """
    assert cold_tasks, "cold_tasks must be non-empty"
    start_barrier = threading.Barrier(len(cold_tasks))
    lock_acquired = False
    lock_released = False

    def _release_once(*, suppress_errors: bool = False) -> None:
        nonlocal lock_released
        if lock_acquired and not lock_released:
            lock_released = True
            if suppress_errors:
                with suppress(Exception):
                    release_lock()
            else:
                release_lock()

    acquire_lock()
    lock_acquired = True
    primary_exc: BaseException | None = None
    try:
        with ThreadPoolExecutor(max_workers=len(cold_tasks)) as pool:
            try:
                try:
                    futures = [pool.submit(task, start_barrier) for task in cold_tasks]
                    wait_for_waiters()
                except BaseException as exc:
                    primary_exc = exc
                    start_barrier.abort()
                    raise
                finally:
                    _release_once(suppress_errors=primary_exc is not None)
                return [fut.result(timeout=result_timeout) for fut in futures]
            except BaseException as exc:
                if primary_exc is None:
                    primary_exc = exc
                start_barrier.abort()
                raise
    except BaseException as exc:
        if primary_exc is None:
            primary_exc = exc
        raise
    finally:
        _release_once(suppress_errors=primary_exc is not None)


def _run_pg_race_convergence(
    engine: Any,
    *,
    project_id: int,
    user_id: str,
    environment_id: str,
) -> None:
    """Exercise real PostgreSQL 17 UniqueViolation (IntegrityError) convergence.

    Forces two concurrent PostgreSQL 17 sessions to both observe ``row is None``
    and issue competing ``INSERT INTO project_plugins`` commits for:
    1. ``enable(finance)`` — loser catches PG17 ``IntegrityError`` and preserves
       winner's ``config_json`` when ``config_json=None``.
    2. Direct opt-out ``disable(utils)`` — loser catches PG17 ``IntegrityError``
       and disables while preserving winner's ``config_json``.
    """

    def _run_two_session_race(
        *,
        plugin_slug: str,
        winner_config: dict[str, Any],
        loser_action: str,
    ) -> None:
        both_staged = threading.Barrier(2)
        winner_committed = threading.Event()
        errors: list[BaseException] = []
        results: dict[str, Any] = {}

        def _install_barrier(session: Session, *, is_winner: bool) -> None:
            real_commit = session.commit
            triggered = False

            def coordinated_commit() -> None:
                nonlocal triggered
                if not triggered and any(isinstance(obj, ProjectPlugin) for obj in session.new):
                    triggered = True
                    both_staged.wait(timeout=15.0)
                    if is_winner:
                        try:
                            real_commit()
                        finally:
                            winner_committed.set()
                        return
                    assert winner_committed.wait(timeout=15.0), "winner did not commit in time"
                real_commit()

            session.commit = coordinated_commit  # type: ignore[method-assign]

        def winner_worker() -> None:
            try:
                with Session(engine) as session:
                    _bind_principal(session, user_id, environment_id)
                    _install_barrier(session, is_winner=True)
                    results["winner"] = (
                        PluginRepository(session)
                        .enable(
                            project_id=project_id,
                            plugin_slug=plugin_slug,
                            config_json=winner_config,
                        )
                        .data
                    )
            except BaseException as exc:  # pragma: no cover - surfaced below
                errors.append(exc)
                both_staged.abort()
                winner_committed.set()

        def loser_worker() -> None:
            try:
                with Session(engine) as session:
                    _bind_principal(session, user_id, environment_id)
                    _install_barrier(session, is_winner=False)
                    repo = PluginRepository(session)
                    if loser_action == "enable":
                        results["loser"] = repo.enable(
                            project_id=project_id,
                            plugin_slug=plugin_slug,
                            config_json=None,
                        ).data
                    else:
                        results["loser"] = repo.disable(
                            project_id=project_id,
                            plugin_slug=plugin_slug,
                        ).data
            except BaseException as exc:  # pragma: no cover - surfaced below
                errors.append(exc)
                both_staged.abort()

        t_winner = threading.Thread(target=winner_worker)
        t_loser = threading.Thread(target=loser_worker)
        t_winner.start()
        t_loser.start()
        t_winner.join(timeout=30.0)
        t_loser.join(timeout=30.0)
        assert not t_winner.is_alive() and not t_loser.is_alive()
        assert not errors, errors

        if loser_action == "enable":
            assert results["winner"].enabled is True
            assert results["loser"].enabled is True
            assert results["loser"].config_json == winner_config
        else:
            assert results["loser"].enabled is False
            assert results["loser"].disabled_at is not None
            assert results["loser"].config_json == winner_config

    _run_two_session_race(
        plugin_slug="finance",
        winner_config={"pg17_enable_winner": True},
        loser_action="enable",
    )
    _run_two_session_race(
        plugin_slug="utils",
        winner_config={"pg17_disable_winner": True},
        loser_action="disable",
    )

    rows = _snapshot_project_plugins(engine, [project_id])
    by_slug = {row["plugin_slug"]: row for row in rows}
    assert len(rows) == 2
    assert by_slug["finance"]["enabled"] is True
    assert by_slug["finance"]["config_json"] == {"pg17_enable_winner": True}
    assert by_slug["utils"]["enabled"] is False
    assert by_slug["utils"]["disabled_at"] is not None
    assert by_slug["utils"]["config_json"] == {"pg17_disable_winner": True}


def test_j_activation_live_postgres_end_to_end(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Full live PostgreSQL 17 / Supabase J-activation E2E verification."""
    selected_file = os.environ.get("STACKOS_TEST_POSTGRES_ENV_FILE")
    if not selected_file:
        pytest.skip("requires explicit disposable STACKOS_TEST_POSTGRES_ENV_FILE")

    server_env_path = Path(selected_file).expanduser().resolve(strict=True)
    server_settings = _load_settings_from_env_file(server_env_path, monkeypatch)
    assert server_settings.process_role == "server"
    assert server_settings.server_url is not None
    assert server_settings.environment_id is not None
    assert server_settings.supabase_url is not None
    assert server_settings.supabase_anon_key is not None
    assert server_settings.supabase_service_role_key is not None

    server_url = server_settings.server_url
    environment_id = server_settings.environment_id

    work_root = tmp_path.resolve()
    cli_data = (work_root / "cli-data").resolve()
    cli_state = (work_root / "cli-state").resolve()
    cli_data.mkdir(mode=0o700, parents=True, exist_ok=True)
    cli_state.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(cli_data, 0o700)
    os.chmod(cli_state, 0o700)

    server = _ManagedServer(
        name="stackos-server",
        env_file=server_env_path,
        log_path=work_root / "logs" / "server.log",
    )

    suffix = uuid4().hex[:10]
    u1_email = f"j-act-u1-{suffix}@example.test"
    u1_password = f"JAct!U1-{secrets.token_urlsafe(12)}"
    u2_email = f"j-act-u2-{suffix}@example.test"
    u2_password = f"JAct!U2-{secrets.token_urlsafe(12)}"

    created_user_ids: list[str] = []
    created_projects: list[tuple[int, str]] = []
    active_run_plans: list[tuple[int, int]] = []
    u1_client: httpx.Client | None = None
    u2_client: httpx.Client | None = None

    upgrade_to_head(server_settings)
    engine = make_settings_engine(server_settings)
    primary_error: BaseException | None = None
    try:
        assert engine.dialect.name == "postgresql"
        assert not (server_settings.data_dir / "stackos.db").exists()

        # ------------------------------------------------------------------
        # Phase 1: Start isolated `stackos serve` subprocess & provision u1/u2
        # ------------------------------------------------------------------
        server.start()

        def server_healthy() -> bool:
            with httpx.Client(timeout=5.0, trust_env=False) as probe:
                resp = probe.get(f"{server_url}/api/v1/health")
                return resp.status_code == 200 and resp.json().get("db_status") == "ok"

        _wait_until("server health", server_healthy, timeout=30.0, server=server)

        u1_user_id = _create_supabase_user(server_settings, email=u1_email, password=u1_password)
        created_user_ids.append(u1_user_id)
        u2_user_id = _create_supabase_user(server_settings, email=u2_email, password=u2_password)
        created_user_ids.append(u2_user_id)

        owner_client, u1_csrf = _server_login_client(server_url, u1_email, u1_password)
        u1_client = owner_client
        foreign_client, _u2_csrf = _server_login_client(server_url, u2_email, u2_password)
        u2_client = foreign_client

        p1_slug = f"j-act-u1-main-{suffix}"
        p1 = _create_project(owner_client, p1_slug, f"J-Act U1 Main {suffix}")
        created_projects.append((p1, p1_slug))

        p1_fresh_slug = f"j-act-u1-fresh-{suffix}"
        p1_fresh = _create_project(owner_client, p1_fresh_slug, f"J-Act U1 Fresh {suffix}")
        created_projects.append((p1_fresh, p1_fresh_slug))

        p1_race_slug = f"j-act-u1-race-{suffix}"
        p1_race = _create_project(owner_client, p1_race_slug, f"J-Act U1 Race {suffix}")
        created_projects.append((p1_race, p1_race_slug))

        p2_slug = f"j-act-u2-foreign-{suffix}"
        p2 = _create_project(foreign_client, p2_slug, f"J-Act U2 Foreign {suffix}")
        created_projects.append((p2, p2_slug))

        # ------------------------------------------------------------------
        # Phase 2: Cold-start Promise.all catalog reads + multi-process PG17
        #          advisory lock serialization proof (R3)
        # ------------------------------------------------------------------
        PluginRepository._builtin_sync_generations.pop(engine, None)
        lock_classid = (_BUILTIN_SYNC_ADVISORY_LOCK_KEY >> 32) & 0xFFFFFFFF
        lock_objid = _BUILTIN_SYNC_ADVISORY_LOCK_KEY & 0xFFFFFFFF

        lock_conn: Any | None = None
        lock_tx: Any | None = None

        def _acquire_pg_advisory_lock() -> None:
            nonlocal lock_conn, lock_tx
            conn = engine.connect()
            try:
                tx = conn.begin()
                conn.exec_driver_sql(
                    f"SELECT pg_advisory_xact_lock({_BUILTIN_SYNC_ADVISORY_LOCK_KEY})"
                )
            except BaseException:
                with suppress(Exception):
                    conn.close()
                raise
            lock_conn = conn
            lock_tx = tx

        def _release_pg_advisory_lock() -> None:
            nonlocal lock_conn, lock_tx
            tx, conn = lock_tx, lock_conn
            lock_tx = None
            lock_conn = None
            try:
                if tx is not None:
                    tx.rollback()
            finally:
                if conn is not None:
                    conn.close()

        def _make_cold_get(path: str) -> Callable[[threading.Barrier], tuple[int, Any]]:
            def _run(barrier: threading.Barrier) -> tuple[int, Any]:
                with _clone_auth_client(owner_client, server_url, u1_csrf) as client:
                    barrier.wait(timeout=15.0)
                    resp = client.get(path)
                    return resp.status_code, resp.json() if resp.status_code == 200 else resp.text

            return _run

        def _make_cold_op(
            op_name: str, args: dict[str, Any]
        ) -> Callable[[threading.Barrier], tuple[int, Any]]:
            def _run(barrier: threading.Barrier) -> tuple[int, Any]:
                with _clone_auth_client(owner_client, server_url, u1_csrf) as client:
                    barrier.wait(timeout=15.0)
                    resp = _call_op(client, op_name, args)
                    return resp.status_code, resp.json() if resp.status_code == 200 else resp.text

            return _run

        def _external_process_sync(barrier: threading.Barrier) -> str:
            with Session(engine) as session:
                ExecutionContext.for_system(
                    purpose="cold_start_plugin_sync",
                    process_role="server",
                    environment_id=environment_id,
                    session=session,
                )
                barrier.wait(timeout=15.0)
                PluginRepository(session).sync_builtin_plugins()
                return "synced"

        def _both_processes_waiting_on_advisory_lock() -> bool:
            with engine.connect() as probe_conn:
                waiters = probe_conn.execute(
                    text(
                        "SELECT count(*) FROM pg_catalog.pg_locks "
                        "WHERE locktype = 'advisory' "
                        "AND database = ("
                        "  SELECT oid FROM pg_catalog.pg_database "
                        "  WHERE datname = current_database()"
                        ") "
                        "AND classid = CAST(:classid AS oid) "
                        "AND objid = CAST(:objid AS oid) "
                        "AND objsubid = 1 "
                        "AND NOT granted"
                    ),
                    {"classid": lock_classid, "objid": lock_objid},
                ).scalar_one()
            return int(waiters) >= 2

        cold_results = _run_cold_start_sync_with_advisory_lock(
            acquire_lock=_acquire_pg_advisory_lock,
            release_lock=_release_pg_advisory_lock,
            wait_for_waiters=lambda: _wait_until(
                "both stackos serve and external Session waiting on pg_advisory_xact_lock",
                _both_processes_waiting_on_advisory_lock,
                timeout=10.0,
                interval=0.05,
                server=server,
            ),
            cold_tasks=[
                _make_cold_get(f"/api/v1/plugins?project_id={p1}&compact=true"),
                _make_cold_get(f"/api/v1/capabilities?project_id={p1}"),
                _make_cold_get(f"/api/v1/providers?project_id={p1}"),
                _make_cold_op(
                    "action.list",
                    {
                        "project_id": p1,
                        "include_unavailable_integrations": True,
                        "response_mode": "raw",
                    },
                ),
                _make_cold_op(
                    "integration.list",
                    {
                        "project_id": p1,
                        "include_unavailable": True,
                        "response_mode": "raw",
                    },
                ),
                _external_process_sync,
            ],
            result_timeout=30.0,
        )
        plugins_status, plugins_body = cold_results[0]
        caps_status, caps_body = cold_results[1]
        provs_status, provs_body = cold_results[2]
        actions_status, actions_body = cold_results[3]
        integrations_status, integrations_body = cold_results[4]
        assert cold_results[5] == "synced"

        assert plugins_status == 200, plugins_body
        assert caps_status == 200, caps_body
        assert provs_status == 200, provs_body
        assert actions_status == 200, actions_body
        assert integrations_status == 200, integrations_body
        plugins_by_slug = {item["slug"]: item for item in plugins_body}
        assert plugins_by_slug["finance"]["enabled_for_project"] is None
        assert plugins_by_slug["utils"]["enabled_for_project"] is None
        assert len(caps_body) > 0
        assert any(p["plugin_slug"] == "utils" for p in provs_body)
        assert actions_body["count"] == len(actions_body["items"]) and actions_body["count"] > 0
        assert integrations_body["project_id"] == p1

        # Verify all 8 admitted _CATALOG_READ GET/HEAD routes on live server.
        admitted_catalog_routes: list[tuple[str, dict[str, str]]] = [
            ("/api/v1/plugins", {}),
            ("/api/v1/plugins/finance", {}),
            ("/api/v1/catalog", {}),
            ("/api/v1/catalog/utils", {}),
            ("/api/v1/capabilities", {}),
            ("/api/v1/providers", {}),
            ("/api/v1/actions", {}),
            ("/api/v1/actions/sitemap.fetch", {"plugin_slug": "utils"}),
        ]
        for path, extra in admitted_catalog_routes:
            get_ok = u1_client.get(path, params={"project_id": str(p1), **extra})
            assert get_ok.status_code == 200, (path, get_ok.text)
            assert len(get_ok.content) > 0
            head_ok = u1_client.head(path, params={"project_id": str(p1), **extra})
            assert head_ok.status_code == 200 and head_ok.content == b"", (path, head_ok.text)
            head_len = head_ok.headers.get("content-length")
            assert head_len is None or int(head_len) == len(get_ok.content)
            assert u1_client.get(path, params=extra).status_code == 403
            assert u1_client.head(path, params=extra).status_code == 403
            assert u1_client.get(f"{path}?project_id={p1}&project_id={p1}").status_code == 422
            assert u1_client.get(path, params={"project_id": str(p2), **extra}).status_code == 404
            assert (
                u1_client.get(
                    path, params={"project_id": str(p1), "unknown_id": "1", **extra}
                ).status_code
                == 403
            )
        for method, denied_path in (
            ("GET", f"/api/v1/capabilities/seo-content?project_id={p1}"),
            ("GET", f"/api/v1/providers/openai-images?project_id={p1}"),
            ("POST", f"/api/v1/plugins?project_id={p1}"),
        ):
            assert u1_client.request(method, denied_path).status_code == 403

        # ------------------------------------------------------------------
        # Phase 3: Concurrent first-time plugin.enable convergence (HTTP + PG17)
        # ------------------------------------------------------------------
        assert _snapshot_project_plugins(engine, [p1_fresh, p1_race]) == []

        enable_barrier = threading.Barrier(6)

        def _concurrent_http_enable() -> tuple[int, dict[str, Any]]:
            with _clone_auth_client(owner_client, server_url, u1_csrf) as client:
                enable_barrier.wait(timeout=15.0)
                resp = _call_op(
                    client,
                    "plugin.enable",
                    {"project_id": p1_fresh, "plugin_slug": "seo", "response_mode": "raw"},
                )
                return resp.status_code, resp.json()

        with ThreadPoolExecutor(max_workers=6) as pool:
            http_enable_results = [
                fut.result(timeout=30.0)
                for fut in [pool.submit(_concurrent_http_enable) for _ in range(6)]
            ]
        for status_code, body in http_enable_results:
            assert status_code == 200, body
            assert body["data"]["enabled"] is True
            assert body["data"]["plugin_slug"] == "seo"
        fresh_rows = _snapshot_project_plugins(engine, [p1_fresh])
        assert len(fresh_rows) == 1
        assert fresh_rows[0]["plugin_slug"] == "seo" and fresh_rows[0]["enabled"] is True

        # True multi-connection PG17 UniqueViolation convergence for enable() and disable().
        _run_pg_race_convergence(
            engine,
            project_id=p1_race,
            user_id=u1_user_id,
            environment_id=environment_id,
        )

        # ------------------------------------------------------------------
        # Phase 4: Direct utils disable vs finance ConflictError & config_json
        #          preservation / 403 fence (R7 / R8)
        # ------------------------------------------------------------------
        # Strict opt-in finance disable without existing row -> 409 ConflictError.
        fin_conflict = _call_op(
            u1_client,
            "plugin.disable",
            {"project_id": p1_fresh, "plugin_slug": "finance"},
        )
        assert fin_conflict.status_code == 409, fin_conflict.text
        assert fin_conflict.json()["code"] == -32008
        assert not any(
            row["plugin_slug"] == "finance" for row in _snapshot_project_plugins(engine, [p1_fresh])
        )

        # config_json tampering rejected with canonical 403 / -32007 and zero DB writes.
        for bad_cfg in (None, {}, {"injected": True}):
            cfg_denied = _call_op(
                u1_client,
                "plugin.enable",
                {"project_id": p1_fresh, "plugin_slug": "finance", "config_json": bad_cfg},
            )
            assert cfg_denied.status_code == 403, cfg_denied.text
            assert cfg_denied.json()["code"] == -32007
            assert "verified user plugin enablement" in cfg_denied.json()["detail"]
        assert not any(
            row["plugin_slug"] == "finance" for row in _snapshot_project_plugins(engine, [p1_fresh])
        )

        # Seed pre-existing config_json on disabled finance row for p1 -> verify preservation.
        preserved_config = {"workspaces": [{"key": "pg17-retained", "path": "/synthetic/inert"}]}
        with Session(engine) as session:
            _bind_principal(session, u1_user_id, environment_id)
            repo = PluginRepository(session)
            repo.enable(project_id=p1, plugin_slug="finance", config_json=preserved_config)
            repo.disable(project_id=p1, plugin_slug="finance")

        enabled_fin = _call_op(
            u1_client,
            "plugin.enable",
            {"project_id": p1, "plugin_slug": "finance", "response_mode": "raw"},
        )
        assert enabled_fin.status_code == 200, enabled_fin.text
        assert enabled_fin.json()["data"]["enabled"] is True
        assert enabled_fin.json()["data"]["config_json"] == preserved_config

        # Direct opt-out disable of default-enabled utils on fresh p1.
        disabled_utils = _call_op(
            u1_client,
            "plugin.disable",
            {"project_id": p1, "plugin_slug": "utils", "response_mode": "raw"},
        )
        assert disabled_utils.status_code == 200, disabled_utils.text
        assert disabled_utils.json()["data"]["enabled"] is False
        assert disabled_utils.json()["data"]["enabled_at"] is None
        assert disabled_utils.json()["data"]["disabled_at"] is not None

        # Default compact plugin.list retains enabled_for_project accurately.
        compact_list = _call_op(u1_client, "plugin.list", {"project_id": p1})
        assert compact_list.status_code == 200, compact_list.text
        compact_by_slug = {item["slug"]: item for item in compact_list.json()["items"]}
        assert compact_by_slug["finance"]["enabled_for_project"] is True
        assert compact_by_slug["utils"]["enabled_for_project"] is False
        assert compact_by_slug["seo"]["enabled_for_project"] is None

        # Catalog isolation: disabled utils hidden on p1, still visible on foreign p2.
        assert u1_client.get("/api/v1/catalog/utils", params={"project_id": p1}).status_code == 404
        assert u1_client.head("/api/v1/catalog/utils", params={"project_id": p1}).status_code == 404
        u2_utils = u2_client.get("/api/v1/catalog/utils", params={"project_id": p2})
        assert u2_utils.status_code == 200, u2_utils.text
        assert u2_utils.json()["plugin"]["enabled_for_project"] is None

        # ------------------------------------------------------------------
        # Phase 5: Downstream AuthRepository, Actions & FinanceConsole seams
        # ------------------------------------------------------------------
        # 5a. While utils is disabled on p1, Firecrawl attach & utils actions fail closed.
        store_attach_blocked = u1_client.post(
            "/api/v1/auth/accounts/firecrawl",
            json={
                "display_name": f"Firecrawl Blocked {suffix}",
                "fields": {"api_key": "fc-live-blocked"},
                "attach_project_id": p1,
            },
        )
        assert store_attach_blocked.status_code == 409, store_attach_blocked.text
        assert "provider plugin is disabled for project" in store_attach_blocked.text

        global_account = u1_client.post(
            "/api/v1/auth/accounts/firecrawl",
            json={
                "display_name": f"Firecrawl Global {suffix}",
                "fields": {"api_key": "fc-live-global"},
            },
        )
        assert global_account.status_code == 201, global_account.text
        credential_ref = str(global_account.json()["data"]["credential_ref"])

        attach_blocked = u1_client.post(
            f"/api/v1/projects/{p1}/connections/accounts/{credential_ref}"
        )
        assert attach_blocked.status_code == 409, attach_blocked.text
        assert "provider plugin is disabled for project" in attach_blocked.text

        desc_disabled = _call_op(
            u1_client,
            "action.describe",
            {"project_id": p1, "action_ref": "utils.sitemap.fetch", "response_mode": "raw"},
        )
        assert desc_disabled.status_code == 200, desc_disabled.text
        assert desc_disabled.json()["availability"]["status"] == "plugin_disabled"
        assert desc_disabled.json()["availability"]["executable"] is False
        assert desc_disabled.json()["exposure"]["next_action"]["tool"] == "plugin.enable"

        run_disabled = _call_op(
            u1_client,
            "action.run",
            {
                "project_id": p1,
                "action_ref": "utils.sitemap.fetch",
                "input_json": {"urls": ["https://example.test/sitemap.xml"]},
                "dry_run": True,
                "response_mode": "raw",
            },
        )
        assert run_disabled.status_code == 422, run_disabled.text
        assert run_disabled.json()["data"]["status"] == "plugin_disabled"
        assert run_disabled.json()["data"]["exposure"]["next_action"]["tool"] == "plugin.enable"

        # 5b. Re-enable utils -> attach & dry-run action succeed.
        reenabled_utils = _call_op(
            u1_client,
            "plugin.enable",
            {"project_id": p1, "plugin_slug": "utils", "response_mode": "raw"},
        )
        assert reenabled_utils.status_code == 200, reenabled_utils.text
        assert (
            u1_client.post(
                f"/api/v1/projects/{p1}/connections/accounts/{credential_ref}"
            ).status_code
            == 200
        )
        desc_ready = _call_op(
            u1_client,
            "action.describe",
            {"project_id": p1, "action_ref": "utils.sitemap.fetch", "response_mode": "raw"},
        )
        assert desc_ready.status_code == 200, desc_ready.text
        assert desc_ready.json()["availability"]["status"] == "ready"
        assert desc_ready.json()["availability"]["executable"] is True
        run_ready = _call_op(
            u1_client,
            "action.run",
            {
                "project_id": p1,
                "action_ref": "utils.sitemap.fetch",
                "input_json": {"urls": ["https://example.test/sitemap.xml"]},
                "dry_run": True,
                "response_mode": "raw",
            },
        )
        assert run_ready.status_code == 200, run_ready.text

        # 5c. FinanceConsole._project seam on PG17 while HTTP finance.status stays 403.
        assert _call_op(u1_client, "finance.status", {"project_id": p1}).status_code == 403
        with Session(engine) as session:
            _bind_principal(session, u1_user_id, environment_id)
            console = FinanceConsole(session, server_settings)
            assert console._project(p1).id == p1
            with pytest.raises(NotFoundError):
                console._project(p2)

        disabled_fin = _call_op(
            u1_client,
            "plugin.disable",
            {"project_id": p1, "plugin_slug": "finance", "response_mode": "raw"},
        )
        assert disabled_fin.status_code == 200, disabled_fin.text
        assert disabled_fin.json()["data"]["config_json"] == preserved_config
        assert _call_op(u1_client, "finance.status", {"project_id": p1}).status_code == 403
        with Session(engine) as session:
            _bind_principal(session, u1_user_id, environment_id)
            console = FinanceConsole(session, server_settings)
            with pytest.raises(ToolNotGrantedError) as fin_exc:
                console._project(p1)
            assert fin_exc.value.data["finance_code"] == "plugin_not_enabled"

        # ------------------------------------------------------------------
        # Phase 6: Real subprocess CLI `stackos ops call` via ServerSession
        # ------------------------------------------------------------------
        cli_port = _pick_free_loopback_port({5180, server_settings.port})
        cli_env_path = (work_root / "cli.env").resolve()
        cli_env_values = {
            "STACKOS_PROCESS_ROLE": "runtime",
            "STACKOS_ENVIRONMENT_ID": environment_id,
            "STACKOS_SERVER_URL": server_url,
            "STACKOS_HOST": "127.0.0.1",
            "STACKOS_PORT": str(cli_port),
            "STACKOS_DATA_DIR": str(cli_data),
            "STACKOS_STATE_DIR": str(cli_state),
        }
        _write_private_file(
            cli_env_path,
            "".join(f"{key}={shlex.quote(value)}\n" for key, value in cli_env_values.items()),
        )
        cli_settings = _load_settings_from_env_file(cli_env_path, monkeypatch)
        cli_session = ServerSession(cli_settings)
        cli_identity = cli_session.login(u1_email, u1_password)
        assert cli_identity["user_id"] == u1_user_id
        assert stat.S_IMODE(cli_session.path.stat().st_mode) == 0o600
        assert not cli_settings.token_path.exists()

        def _run_cli(
            args: list[str], *, stdin_text: str | None = None
        ) -> subprocess.CompletedProcess[str]:
            return subprocess.run(
                [sys.executable, "-m", "stackos", *args],
                env=_clean_subprocess_env(cli_env_path),
                input=stdin_text,
                capture_output=True,
                text=True,
                timeout=30.0,
                check=False,
            )

        # CLI enable via stdin preserves pre-existing config_json.
        cli_enable = _run_cli(
            ["ops", "call", "plugin.enable", "--project", str(p1), "--input", "-"],
            stdin_text=json.dumps({"plugin_slug": "finance"}),
        )
        assert cli_enable.returncode == 0, cli_enable.stderr or cli_enable.stdout
        assert json.loads(cli_enable.stdout)["data"]["enabled"] is True

        # CLI default compact plugin.list retains enabled_for_project.
        cli_list = _run_cli(["ops", "call", "plugin.list", "--project", str(p1)])
        assert cli_list.returncode == 0, cli_list.stderr or cli_list.stdout
        cli_list_by_slug = {item["slug"]: item for item in json.loads(cli_list.stdout)["items"]}
        assert cli_list_by_slug["finance"]["enabled_for_project"] is True
        assert cli_list_by_slug["utils"]["enabled_for_project"] is True
        assert cli_list_by_slug["seo"]["enabled_for_project"] is None

        # CLI disable via temp JSON file updates compact plugin.list and keeps config_json.
        cli_disable_file = work_root / "cli-disable-finance.json"
        cli_disable_file.write_text(json.dumps({"plugin_slug": "finance"}), encoding="utf-8")
        cli_disable = _run_cli(
            [
                "ops",
                "call",
                "plugin.disable",
                "--project",
                str(p1),
                "--input",
                str(cli_disable_file),
            ]
        )
        assert cli_disable.returncode == 0, cli_disable.stderr or cli_disable.stdout
        assert json.loads(cli_disable.stdout)["data"]["enabled"] is False
        with Session(engine) as session:
            _bind_principal(session, u1_user_id, environment_id)
            assert (
                PluginRepository(session).get_project_config(project_id=p1, plugin_slug="finance")
                == preserved_config
            )

        # CLI config_json tampering and foreign project_id fail cleanly with exit code 1.
        cli_cfg_denied = _run_cli(
            ["ops", "call", "plugin.enable", "--project", str(p1), "--input", "-"],
            stdin_text=json.dumps({"plugin_slug": "finance", "config_json": {"tampered": True}}),
        )
        assert cli_cfg_denied.returncode == 1
        assert "daemon API error 403" in cli_cfg_denied.stderr
        assert "-32007" in cli_cfg_denied.stderr

        cli_foreign_denied = _run_cli(
            ["ops", "call", "plugin.enable", "--project", str(p2), "--input", "-"],
            stdin_text=json.dumps({"plugin_slug": "finance"}),
        )
        assert cli_foreign_denied.returncode == 1
        assert "daemon API error 404" in cli_foreign_denied.stderr

        cli_session.catalogue_request("logout", csrf=str(cli_identity["csrf_token"]))
        assert not cli_session.path.exists()

        # ------------------------------------------------------------------
        # Phase 7: Foreign (u2), MCP, run_token anti-oracle, runtime token,
        #          missing project_id, Origin/CSRF & legacy zero-mutation denials
        # ------------------------------------------------------------------
        def _start_plan(client: httpx.Client, project_id: int, key: str) -> tuple[int, str]:
            created = _call_op(
                client,
                "runPlan.create",
                {
                    "project_id": project_id,
                    "run_plan_json": {
                        "schema_version": "stackos.run-plan.v1",
                        "key": key,
                        "title": f"Oracle Plan {key}",
                        "steps": [{"id": "work", "title": "Work"}],
                    },
                    "response_mode": "raw",
                },
            )
            assert created.status_code == 200, created.text
            plan_id = int(created.json()["data"]["id"])
            started = _call_op(
                client,
                "runPlan.start",
                {"project_id": project_id, "run_plan_id": plan_id, "response_mode": "raw"},
            )
            assert started.status_code == 200, started.text
            active_run_plans.append((project_id, plan_id))
            return plan_id, str(started.json()["data"]["run_token"])

        u1_plan_id, own_run_token = _start_plan(u1_client, p1, f"j-act-oracle-u1-{suffix}")
        u2_plan_id, foreign_run_token = _start_plan(u2_client, p2, f"j-act-oracle-u2-{suffix}")

        before_denials = _snapshot_project_plugins(engine, [p1, p1_fresh, p1_race, p2])

        # 7a. Foreign user (u2) denied with 404 on activation & catalog reads for p1.
        for op_name in ("plugin.enable", "plugin.disable"):
            assert (
                _call_op(
                    u2_client, op_name, {"project_id": p1, "plugin_slug": "finance"}
                ).status_code
                == 404
            )
        assert _call_op(u2_client, "plugin.list", {"project_id": p1}).status_code == 404
        for cat_path in (
            "/api/v1/plugins",
            "/api/v1/catalog",
            "/api/v1/capabilities",
            "/api/v1/providers",
            "/api/v1/actions",
        ):
            assert u2_client.get(cat_path, params={"project_id": str(p1)}).status_code == 404
            assert u2_client.head(cat_path, params={"project_id": str(p1)}).status_code == 404

        # 7b. run_token anti-oracle (owned project_id + foreign vs bogus vs own vs missing).
        expected_run_token_error = {
            "detail": (
                "plugin activation requires direct verified owner authority without a run token"
            ),
            "code": -32007,
            "retryable": False,
            "data": None,
            "retry_after": None,
            "hint": None,
        }
        for op_name in ("plugin.enable", "plugin.disable"):
            probes = [
                _call_op(
                    u1_client,
                    op_name,
                    {"project_id": p1, "plugin_slug": "finance", "run_token": foreign_run_token},
                ),
                _call_op(
                    u1_client,
                    op_name,
                    {
                        "project_id": p1,
                        "plugin_slug": "finance",
                        "run_token": "tok_bogus_nonexistent",
                    },
                ),
                _call_op(
                    u1_client,
                    op_name,
                    {"project_id": p1, "plugin_slug": "finance", "run_token": ""},
                ),
                _call_op(
                    u1_client,
                    op_name,
                    {"project_id": p1, "plugin_slug": "finance", "run_token": own_run_token},
                ),
                _call_op(
                    u1_client,
                    op_name,
                    {"plugin_slug": "finance", "run_token": foreign_run_token},
                ),
                _call_op(
                    u1_client,
                    op_name,
                    {"plugin_slug": "finance", "run_token": "tok_bogus_nonexistent"},
                ),
            ]
            for resp in probes:
                assert resp.status_code == 403, resp.text
                assert resp.json() == expected_run_token_error
                assert "run_id" not in resp.text and "run_project_id" not in resp.text

        # 7c. Missing / null project_id -> 403 / -32007.
        for op_name in ("plugin.enable", "plugin.disable"):
            for missing_args in (
                {"plugin_slug": "finance"},
                {"project_id": None, "plugin_slug": "finance"},
            ):
                missing_resp = _call_op(u1_client, op_name, missing_args)
                assert missing_resp.status_code == 403, missing_resp.text
                assert missing_resp.json()["code"] == -32007

        # 7d. MCP /mcp calling plugin.enable / plugin.disable as verified owner -> -32007.
        mcp_headers = {"Accept": "application/json, text/event-stream"}
        mcp_init = u1_client.post(
            "/mcp",
            headers=mcp_headers,
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "j-act-live-probe", "version": "1"},
                },
            },
        )
        assert mcp_init.status_code == 200, mcp_init.text
        for op_name in ("plugin.enable", "plugin.disable"):
            for mcp_args in (
                {"project_id": p1, "plugin_slug": "finance"},
                {"plugin_slug": "finance"},
            ):
                mcp_resp = u1_client.post(
                    "/mcp",
                    headers=mcp_headers,
                    json={
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": op_name, "arguments": mcp_args},
                    },
                )
                assert mcp_resp.status_code == 200, mcp_resp.text
                mcp_result = mcp_resp.json()["result"]
                assert mcp_result["isError"] is True, mcp_result
                assert mcp_result["structuredContent"]["code"] == -32007

        # 7e. Legacy direct server REST routes -> 403.
        for action in ("enable", "disable"):
            legacy = u1_client.post(f"/api/v1/projects/{p1}/plugins/finance/{action}", json={})
            assert legacy.status_code == 403, legacy.text

        # 7f. Local-runtime bearer token -> 403, then cleanly revoke connection.
        issued = _call_op(u1_client, "localRuntime.authorize", {"project_id": p1})
        assert issued.status_code == 200, issued.text
        conn_id = str(issued.json()["connection_id"])
        runtime_cred = str(issued.json()["credential"])
        try:
            with httpx.Client(
                base_url=server_url, timeout=15.0, follow_redirects=False, trust_env=False
            ) as runtime_probe:
                for op_name in ("plugin.enable", "plugin.disable"):
                    rt_resp = runtime_probe.post(
                        f"/api/v1/operations/{op_name}/call",
                        headers={"Authorization": f"Bearer {runtime_cred}"},
                        json={"arguments": {"project_id": p1, "plugin_slug": "finance"}},
                    )
                    assert rt_resp.status_code == 403, rt_resp.text
        finally:
            revoked = _call_op(
                u1_client,
                "localRuntime.revoke",
                {"project_id": p1, "connection_id": conn_id},
            )
            assert revoked.status_code == 200, revoked.text

        # 7g. Wrong Origin -> 403; wrong/missing CSRF -> 403; unauthenticated -> 401.
        for op_name in ("plugin.enable", "plugin.disable"):
            with _clone_auth_client(u1_client, server_url, u1_csrf) as probe:
                probe.headers["Origin"] = "http://evil.example"
                assert (
                    _call_op(
                        probe, op_name, {"project_id": p1, "plugin_slug": "finance"}
                    ).status_code
                    == 403
                )
            with _clone_auth_client(u1_client, server_url, "wrong-csrf") as probe:
                assert (
                    _call_op(
                        probe, op_name, {"project_id": p1, "plugin_slug": "finance"}
                    ).status_code
                    == 403
                )
            with _clone_auth_client(u1_client, server_url, u1_csrf) as probe:
                probe.headers.pop("X-CSRF-Token", None)
                assert (
                    _call_op(
                        probe, op_name, {"project_id": p1, "plugin_slug": "finance"}
                    ).status_code
                    == 403
                )
            with httpx.Client(
                base_url=server_url,
                headers={"Origin": server_url},
                timeout=15.0,
                follow_redirects=False,
                trust_env=False,
            ) as unauth:
                assert (
                    _call_op(
                        unauth, op_name, {"project_id": p1, "plugin_slug": "finance"}
                    ).status_code
                    == 401
                )

        # Confirm zero mutations across all projects after every denial probe.
        assert _snapshot_project_plugins(engine, [p1, p1_fresh, p1_race, p2]) == before_denials

        # Cleanly abort test run plans while server is up before teardown.
        for client, project_id, plan_id in (
            (u1_client, p1, u1_plan_id),
            (u2_client, p2, u2_plan_id),
        ):
            aborted = _call_op(
                client,
                "runPlan.abort",
                {
                    "project_id": project_id,
                    "run_plan_id": plan_id,
                    "reason": "J-activation live E2E complete",
                    "response_mode": "raw",
                },
            )
            assert aborted.status_code == 200, aborted.text
            active_run_plans.remove((project_id, plan_id))
    except BaseException as exc:
        primary_error = exc
        raise
    finally:
        teardown_errors: list[str] = []
        for client_name, open_client in (("u1_client", u1_client), ("u2_client", u2_client)):
            if open_client is not None:
                try:
                    open_client.close()
                except Exception as exc:
                    teardown_errors.append(f"Closing {client_name} failed: {exc}")

        server_ok, server_err = server.stop()
        if not server_ok:
            teardown_errors.append(f"Server subprocess stop unconfirmed: {server_err}")

        try:
            if not server_ok:
                if created_projects:
                    teardown_errors.append(
                        "Retained project state because server subprocess stop was unconfirmed"
                    )
            else:
                for project_id, plan_id in list(active_run_plans):
                    try:
                        with Session(engine) as session:
                            row = session.get(Project, project_id)
                            if row is not None and row.owner_user_id is not None:
                                _bind_principal(session, row.owner_user_id, environment_id)
                            else:
                                ExecutionContext.for_system(
                                    purpose="j_activation_teardown_abort",
                                    process_role="server",
                                    environment_id=environment_id,
                                    session=session,
                                )
                            abort_run_plan(
                                session,
                                run_plan_id=plan_id,
                                project_id=project_id,
                                reason="J-activation live E2E teardown",
                            )
                    except Exception as exc:
                        teardown_errors.append(
                            f"abort_run_plan({plan_id}) failed: {type(exc).__name__}: {exc}"
                        )

                for project_id, slug in created_projects:
                    try:
                        with Session(engine) as session:
                            row = session.get(Project, project_id)
                            if row is not None and row.owner_user_id is not None:
                                _bind_principal(session, row.owner_user_id, environment_id)
                            else:
                                ExecutionContext.for_system(
                                    purpose="j_activation_teardown_cleanup",
                                    process_role="server",
                                    environment_id=environment_id,
                                    session=session,
                                )
                            cleanup = asyncio.run(
                                ProjectCleanupService(session, server_settings).delete(
                                    project_id,
                                    confirmation={
                                        "permanent": True,
                                        "project_id": project_id,
                                        "project_slug": slug,
                                    },
                                )
                            )
                        if cleanup.status not in {"deleted", "missing"}:
                            teardown_errors.append(
                                f"Project {project_id} ({slug}) cleanup did not delete: "
                                f"status={cleanup.status}, blockers={cleanup.blockers}, "
                                f"error_code={cleanup.error_code}"
                            )
                    except Exception as exc:
                        teardown_errors.append(
                            f"Project {project_id} ({slug}) cleanup failed: "
                            f"{type(exc).__name__}: {exc}"
                        )

                if created_projects:
                    try:
                        leftover = _snapshot_project_plugins(
                            engine, [pid for pid, _ in created_projects]
                        )
                        if leftover:
                            teardown_errors.append(
                                f"Leftover project_plugins rows after cleanup: {leftover}"
                            )
                    except Exception as exc:
                        teardown_errors.append(
                            f"Verifying empty project_plugins rows failed: {exc}"
                        )

            if created_user_ids:
                if server_ok:
                    try:
                        with engine.begin() as connection:
                            connection.execute(
                                delete(Credential).where(
                                    col(Credential.owner_user_id).in_(created_user_ids)
                                )
                            )
                    except Exception as exc:
                        teardown_errors.append(
                            f"Credential cleanup failed: {type(exc).__name__}: {exc}"
                        )
                try:
                    with engine.begin() as connection:
                        connection.execute(
                            delete(UserSession).where(
                                col(UserSession.user_id).in_(created_user_ids)
                            )
                        )
                except Exception as exc:
                    teardown_errors.append(
                        f"UserSession cleanup failed: {type(exc).__name__}: {exc}"
                    )
        finally:
            try:
                engine.dispose()
            except Exception as exc:
                teardown_errors.append(f"Engine dispose failed: {type(exc).__name__}: {exc}")

        for user_id in created_user_ids:
            try:
                _delete_supabase_user(server_settings, user_id)
            except Exception as exc:
                teardown_errors.append(str(exc))

        for db_path in (server_settings.data_dir / "stackos.db", cli_data / "stackos.db"):
            if db_path.exists():
                teardown_errors.append(f"Unexpected SQLite database exists at {db_path}")

        if teardown_errors:
            formatted = "\n".join(
                f"  {index}. {message}" for index, message in enumerate(teardown_errors, start=1)
            )
            summary = (
                f"J-activation live teardown failed with {len(teardown_errors)} error(s):\n"
                f"{formatted}"
            )
            if primary_error is not None:
                raise AssertionError(summary) from primary_error
            raise AssertionError(summary)


def test_cold_start_advisory_lock_releases_before_executor_join_on_failure() -> None:
    """Prove failed waiter observation releases the advisory lock before executor shutdown.

    Regression for F1: if ``wait_for_waiters`` fails while workers are blocked
    waiting on the held PostgreSQL advisory lock (which has no statement/lock
    timeout), ``_run_cold_start_sync_with_advisory_lock`` MUST release/close
    the lock BEFORE ``ThreadPoolExecutor.__exit__`` joins workers so the
    original assertion reaches teardown without external rescue.
    """
    # 1. Failure path: waiter check raises while workers are unconditionally blocked on lock.
    events_lock = threading.Lock()
    events: list[str] = []
    lock_released_event = threading.Event()
    worker_blocked = threading.Event()
    release_count = 0

    def record(name: str) -> None:
        with events_lock:
            events.append(name)

    def acquire_lock() -> None:
        lock_released_event.clear()
        record("lock_acquired")

    def release_lock() -> None:
        nonlocal release_count
        release_count += 1
        record("lock_released")
        lock_released_event.set()

    def blocked_external_sync(barrier: threading.Barrier) -> str:
        barrier.wait(timeout=2.0)
        record("worker_waiting")
        worker_blocked.set()
        # No timeout: models PostgreSQL pg_advisory_xact_lock with no lock_timeout.
        lock_released_event.wait()
        record("worker_unblocked")
        return "synced"

    def blocked_catalog_read(barrier: threading.Barrier) -> str:
        barrier.wait(timeout=2.0)
        lock_released_event.wait()
        return "catalog_ok"

    def failing_wait_for_waiters() -> None:
        assert worker_blocked.wait(timeout=2.0), "worker did not reach advisory lock wait"
        raise AssertionError("simulated waiter observation failure")

    caught: list[BaseException] = []

    def run_failure_case() -> None:
        try:
            _run_cold_start_sync_with_advisory_lock(
                acquire_lock=acquire_lock,
                release_lock=release_lock,
                wait_for_waiters=failing_wait_for_waiters,
                cold_tasks=[blocked_external_sync, blocked_catalog_read],
            )
        except BaseException as exc:
            caught.append(exc)

    runner = threading.Thread(target=run_failure_case, daemon=True)
    runner.start()
    runner.join(timeout=5.0)
    if runner.is_alive():
        # Clean up thread ONLY after recording failure so pytest does not hang on regression.
        lock_released_event.set()
        runner.join(timeout=2.0)
        pytest.fail(
            f"Deadlocked waiting for executor join before releasing advisory lock; events={events}"
        )

    assert len(caught) == 1 and isinstance(caught[0], AssertionError)
    assert str(caught[0]) == "simulated waiter observation failure"
    assert release_count == 1
    assert events.index("lock_acquired") < events.index("worker_waiting")
    assert events.index("worker_waiting") < events.index("lock_released")
    assert events.index("lock_released") < events.index("worker_unblocked")

    # 2. Happy path: lock released once after waiters observed; all worker results returned.
    happy_events: list[str] = []
    happy_released = threading.Event()
    happy_both_waiting = threading.Barrier(3)
    happy_release_count = 0

    def happy_acquire() -> None:
        happy_released.clear()
        happy_events.append("acquired")

    def happy_release() -> None:
        nonlocal happy_release_count
        happy_release_count += 1
        happy_events.append("released")
        happy_released.set()

    def make_happy_worker(result_value: str) -> Callable[[threading.Barrier], str]:
        def _worker(barrier: threading.Barrier) -> str:
            barrier.wait(timeout=2.0)
            happy_both_waiting.wait(timeout=2.0)
            happy_released.wait(timeout=5.0)
            assert happy_released.is_set()
            return result_value

        return _worker

    results = _run_cold_start_sync_with_advisory_lock(
        acquire_lock=happy_acquire,
        release_lock=happy_release,
        wait_for_waiters=lambda: happy_both_waiting.wait(timeout=2.0),
        cold_tasks=[make_happy_worker("catalog_ok"), make_happy_worker("synced")],
    )
    assert results == ["catalog_ok", "synced"]
    assert happy_release_count == 1
    assert happy_events == ["acquired", "released"]

    # 3. Early waiter failure while a worker is parked at start_barrier aborts promptly.
    early_released = threading.Event()
    first_at_barrier = threading.Event()
    second_failed = threading.Event()
    early_release_count = 0

    def early_release() -> None:
        nonlocal early_release_count
        early_release_count += 1
        early_released.set()

    def worker_reaches_barrier(barrier: threading.Barrier) -> str:
        first_at_barrier.set()
        barrier.wait(timeout=15.0)
        return "never"

    def worker_fails_before_barrier(_barrier: threading.Barrier) -> str:
        second_failed.set()
        raise RuntimeError("worker failed before reaching start_barrier")

    def early_fail() -> None:
        assert first_at_barrier.wait(timeout=2.0)
        assert second_failed.wait(timeout=2.0)
        raise AssertionError("server exited before cold tasks reached barrier")

    started_at = time.monotonic()
    with pytest.raises(AssertionError, match="server exited before cold tasks reached barrier"):
        _run_cold_start_sync_with_advisory_lock(
            acquire_lock=early_released.clear,
            release_lock=early_release,
            wait_for_waiters=early_fail,
            cold_tasks=[worker_reaches_barrier, worker_fails_before_barrier],
        )
    elapsed = time.monotonic() - started_at
    assert early_release_count == 1
    assert early_released.is_set()
    assert elapsed < 3.0, f"expected prompt barrier abort (<3s), took {elapsed:.2f}s"

    # 4. Secondary release error on failure path preserves the original waiter AssertionError.
    secondary_released = threading.Event()

    def flaky_release() -> None:
        secondary_released.set()
        raise RuntimeError("secondary rollback transport error")

    def raise_primary_failure() -> None:
        raise AssertionError("primary waiter failure")

    with pytest.raises(AssertionError, match="primary waiter failure"):
        _run_cold_start_sync_with_advisory_lock(
            acquire_lock=secondary_released.clear,
            release_lock=flaky_release,
            wait_for_waiters=raise_primary_failure,
            cold_tasks=[lambda barrier: barrier.wait(timeout=15.0)],
        )
    assert secondary_released.is_set()


def test_cold_start_advisory_lock_does_not_abort_draining_barrier_on_success(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Regression for F2: successful waiter observation must never break a draining barrier.

    Reproduces the valid scheduling window where two workers have already passed
    ``start_barrier.wait()`` and reached the PostgreSQL advisory lock (so
    ``wait_for_waiters`` succeeds), while a third notified barrier waiter has
    not yet reacquired ``Barrier._cond`` to check ``_state < 0``.
    """
    lock_released = threading.Event()
    delayed_in_barrier = threading.Event()
    delayed_notified = threading.Event()
    allow_delayed_resume = threading.Event()
    delayed_tid_box: list[int | None] = [None]
    barrier_box: list[threading.Barrier] = []
    ready_lock = threading.Lock()
    lock_waiters = 0
    two_waiters_ready = threading.Event()
    release_count = 0

    class _DelayedNotifiedBarrier(threading.Barrier):
        def __init__(self, parties: int, action: Any = None, timeout: float | None = None) -> None:
            super().__init__(parties, action=action, timeout=timeout)
            barrier_box.append(self)

        def _wait(self, timeout: float | None) -> None:
            if threading.current_thread().ident == delayed_tid_box[0]:
                delayed_in_barrier.set()
                cond: Any = self._cond  # type: ignore[attr-defined]
                if not cond.wait_for(lambda: self._state != 0, timeout):  # type: ignore[attr-defined]
                    self._break()  # type: ignore[attr-defined]
                    raise threading.BrokenBarrierError
                # Park between notify_all() wake and the post-wait _state < 0 check.
                cond.release()
                try:
                    delayed_notified.set()
                    assert allow_delayed_resume.wait(timeout=5.0), (
                        "delayed barrier waiter was not resumed"
                    )
                finally:
                    cond.acquire()
                if self._state < 0:  # type: ignore[attr-defined]
                    raise threading.BrokenBarrierError
                assert self._state == 1  # type: ignore[attr-defined]
                return
            super()._wait(timeout)  # type: ignore[misc]

    monkeypatch.setattr(threading, "Barrier", _DelayedNotifiedBarrier)

    def acquire_lock() -> None:
        lock_released.clear()

    def release_lock() -> None:
        nonlocal release_count
        release_count += 1
        lock_released.set()
        allow_delayed_resume.set()

    def make_fast_worker(value: str) -> Callable[[threading.Barrier], str]:
        def _worker(barrier: threading.Barrier) -> str:
            assert delayed_in_barrier.wait(timeout=5.0)
            barrier.wait(timeout=5.0)
            nonlocal lock_waiters
            with ready_lock:
                lock_waiters += 1
                if lock_waiters >= 2:
                    two_waiters_ready.set()
            assert lock_released.wait(timeout=5.0)
            return value

        return _worker

    def delayed_worker(barrier: threading.Barrier) -> str:
        delayed_tid_box[0] = threading.current_thread().ident
        barrier.wait(timeout=5.0)
        assert lock_released.wait(timeout=5.0)
        return "delayed_ok"

    def wait_for_waiters() -> None:
        assert two_waiters_ready.wait(timeout=5.0)
        assert delayed_notified.wait(timeout=5.0)

    try:
        results = _run_cold_start_sync_with_advisory_lock(
            acquire_lock=acquire_lock,
            release_lock=release_lock,
            wait_for_waiters=wait_for_waiters,
            cold_tasks=[
                delayed_worker,
                make_fast_worker("catalog_ok"),
                make_fast_worker("synced"),
            ],
            result_timeout=10.0,
        )
    finally:
        allow_delayed_resume.set()
        lock_released.set()

    assert results == ["delayed_ok", "catalog_ok", "synced"]
    assert release_count == 1
    assert len(barrier_box) == 1
    assert not barrier_box[0].broken
