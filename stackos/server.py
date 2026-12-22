"""FastAPI app factory.

Wires middleware in the order: Host header check (outermost so it runs
even on auth-whitelisted non-ingress paths) → CORS (same-origin) →
bearer-token auth.
Lifespan ensures dirs/seed/token before the first request lands.
"""

from __future__ import annotations

import asyncio
import os
import secrets
import stat
import sys
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from importlib import import_module
from pathlib import Path
from typing import Any

from apscheduler.events import EVENT_SCHEDULER_SHUTDOWN
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlmodel import Session, SQLModel
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.responses import Response
from starlette.types import Scope

from stackos import __milestone__, __version__
from stackos.api import register_routers
from stackos.auth import BearerTokenMiddleware, derive_ui_token, ensure_token
from stackos.config import Settings, get_settings
from stackos.crypto import cleanup_old_backup
from stackos.crypto.aes_gcm import configure_seed_path
from stackos.db.connection import make_engine
from stackos.logging import configure_logging, get_logger
from stackos.mcp import register_mcp

_LAZY_EXPORTS: dict[str, str] = {
    "ActionConnectorRegistry": "stackos.actions",
    "ActionRepository": "stackos.actions",
    "DEFAULT_ACTION_CONNECTORS": "stackos.actions",
    "DEFAULT_STALE_AFTER_SECONDS": "stackos.jobs.runs_reaper",
    "DurableActionDispatcher": "stackos.actions.durable_dispatcher",
    "PatternRepository": "stackos.repositories.patterns",
    "REAPER_MISFIRE_GRACE_SECONDS": "stackos.jobs.scheduler",
    "RUNS_REAPER_JOB_ID": "stackos.jobs.scheduler",
    "RunRepository": "stackos.repositories.runs",
    "WorkflowScheduleRuntime": "stackos.jobs.workflow_schedules",
    "build_scheduler": "stackos.jobs.scheduler",
    "build_telegram_runtime": "stackos.integrations.telegram_tdlib.daemon",
    "bundled_patterns_source": "stackos.repositories.patterns",
    "reap_orphaned_runs": "stackos.jobs.runs_reaper",
    "restore_telegram_accounts": "stackos.integrations.telegram_tdlib.daemon",
    "run_due_backup": "stackos.backups",
    "upgrade_to_head": "stackos.db.migrate",
}


def __getattr__(name: str) -> Any:
    if name == "reaper_session_factory":
        from stackos.jobs.runs_reaper import make_session_factory

        globals()[name] = make_session_factory
        return make_session_factory
    try:
        module_name = _LAZY_EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


def _sym(name: str) -> Any:
    return getattr(sys.modules[__name__], name)


def _scheduled_backup_job(*args: Any, **kwargs: Any) -> Any:
    return _sym("run_due_backup")(*args, **kwargs)


_SEED_BYTES = 32
_REQUIRED_MODE = 0o600

# Hosts the daemon will respond to. The port-suffix variants are accepted
# because some clients send `Host: 127.0.0.1:5180`. We do *not* hard-code
# the port here so non-default ports still work; the suffix is stripped
# before comparison.
_ALLOWED_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "[::1]", "::1"})
_PUBLIC_INGRESS_PREFIXES: tuple[str, ...] = (
    "/api/v1/ingress/slack",
    "/api/v1/ingress/hubspot",
)
_OAUTH_CALLBACK_PATH = "/api/v1/auth/oauth/callback"
_SLOW_REQUEST_MS = 100
_PRIVATE_TRANSFER_STAGING_ROOTS = ("imap-transfers", "stripe-invoice-transfers")
BACKUP_MAINTENANCE_JOB_ID = "background-encrypted-backups"


class GeneratedAssetsStaticFiles(StaticFiles):
    """Serve public generated media without exposing private staging trees."""

    @staticmethod
    def _is_within(candidate: Path, root: Path) -> bool:
        """Compare resolved paths conservatively across case-insensitive filesystems."""
        candidate_parts = tuple(part.casefold() for part in candidate.parts)
        root_parts = tuple(part.casefold() for part in root.parts)
        return candidate_parts[: len(root_parts)] == root_parts

    def lookup_path(self, path: str) -> tuple[str, os.stat_result | None]:
        # A public sibling can be a symlink into the reserved staging tree.
        # Resolve both paths before StaticFiles stats or opens the candidate so
        # that an alias cannot bypass the normalized lexical check below.
        for directory in self.all_directories:
            try:
                candidate = Path(os.path.realpath(os.path.join(directory, path)))
                staging_roots = [
                    Path(os.path.realpath(os.path.join(directory, name)))
                    for name in _PRIVATE_TRANSFER_STAGING_ROOTS
                ]
            except (OSError, ValueError):
                return "", None
            if any(self._is_within(candidate, root) for root in staging_roots):
                return "", None
        return super().lookup_path(path)

    async def get_response(self, path: str, scope: Scope) -> Response:
        # StaticFiles.__call__ supplies the result of StaticFiles.get_path here,
        # so duplicate separators and decoded dot segments have already been
        # normalized before we enforce the reserved top-level boundary. Keep
        # this check before super().get_response(), which performs file lookup.
        parts = Path(path).parts
        if parts and parts[0].casefold() in _PRIVATE_TRANSFER_STAGING_ROOTS:
            raise HTTPException(status_code=404)
        return await super().get_response(path, scope)


class RequestTimingMiddleware(BaseHTTPMiddleware):
    """Expose local request timing and record actionable slow requests.

    Query strings and request bodies are deliberately excluded: timing logs
    must remain useful without becoming another place that can retain user or
    provider data.
    """

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        started = time.perf_counter()
        try:
            response = await call_next(request)
        except Exception:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            get_logger("stackos.http").exception(
                "http.request.failed",
                method=request.method,
                path=request.url.path,
                duration_ms=duration_ms,
            )
            raise

        duration_ms = round((time.perf_counter() - started) * 1000, 2)
        timing = f"stackos-http;dur={duration_ms:.2f}"
        existing_timing = response.headers.get("server-timing")
        response.headers["server-timing"] = (
            f"{existing_timing}, {timing}" if existing_timing else timing
        )
        response.headers["x-stackos-request-duration-ms"] = f"{duration_ms:.2f}"

        if duration_ms >= _SLOW_REQUEST_MS:
            content_length = response.headers.get("content-length")
            get_logger("stackos.http").warning(
                "http.request.slow",
                method=request.method,
                path=request.url.path,
                status_code=response.status_code,
                duration_ms=duration_ms,
                response_bytes=(
                    int(content_length) if content_length and content_length.isdigit() else None
                ),
            )
        return response


class HostHeaderMiddleware(BaseHTTPMiddleware):
    """Reject requests whose `Host:` header is not loopback with 421.

    Defence-in-depth against DNS rebinding and stray cross-origin probes
    (curl from another machine, browser plugins, etc.). The CLI already
    refuses non-loopback `--host`, so this is the runtime backstop.
    """

    def __init__(self, app: object, *, oauth_callback_host: str) -> None:
        super().__init__(app)  # type: ignore[arg-type]
        self._oauth_callback_host = oauth_callback_host.lower()

    async def dispatch(
        self,
        request: Request,
        call_next: RequestResponseEndpoint,
    ) -> Response:
        """Strip the optional `:port` suffix and compare to the allow-list."""
        host_header = request.headers.get("host", "")
        # Strip port from forms like "127.0.0.1:5180" or "[::1]:5180".
        if host_header.startswith("["):
            # IPv6 literal: "[::1]:5180" -> "[::1]"
            host_only, _, _ = host_header.partition("]")
            host_only = host_only + "]"
        else:
            host_only = host_header.split(":", 1)[0] if host_header else ""

        oauth_callback_host = (
            request.method == "GET"
            and request.url.path == _OAUTH_CALLBACK_PATH
            and host_only.lower() == self._oauth_callback_host
        )
        if (
            host_only not in _ALLOWED_HOSTS
            and not _is_public_ingress_path(request.url.path)
            and not oauth_callback_host
        ):
            return JSONResponse(
                {"detail": f"Host header {host_header!r} is not loopback"},
                status_code=421,
            )
        return await call_next(request)


def _is_public_ingress_path(path: str) -> bool:
    """Allow tunnel/deployed hosts only on provider-verified webhook paths."""
    return any(
        path == prefix or path.startswith(prefix + "/") for prefix in _PUBLIC_INGRESS_PREFIXES
    )


def _ensure_seed(seed_path: Path) -> None:
    """Generate `seed.bin` if absent; refuse to start if mode is wrong.

    The seed only matters once integrations land (M5), but we generate it at
    M0 so install ordering doesn't matter and so doctor can verify mode 0600
    on every fresh install.
    """
    if seed_path.exists():
        mode = stat.S_IMODE(seed_path.stat().st_mode)
        if mode != _REQUIRED_MODE:
            raise RuntimeError(
                f"seed file at {seed_path} has mode {oct(mode)}; expected {oct(_REQUIRED_MODE)}"
            )
        return
    seed_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(seed_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _REQUIRED_MODE)
    try:
        os.write(fd, secrets.token_bytes(_SEED_BYTES))
    finally:
        os.close(fd)
    os.chmod(seed_path, _REQUIRED_MODE)


def _build_lifespan(
    settings: Settings,
) -> Callable[[FastAPI], AbstractAsyncContextManager[None]]:
    """Build a FastAPI lifespan for the given settings (closure binds settings)."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        """Startup: ensure dirs, seed, token, engine. Shutdown: clean log."""
        settings.ensure_dirs()
        configure_logging(log_path=settings.log_path, level=settings.log_level)
        log = get_logger("stackos.server")

        _ensure_seed(settings.seed_path)
        # Register the seed path once and remove the previous rotation
        # backup at startup.
        configure_seed_path(settings.seed_path)
        cleanup_old_backup(settings.seed_path)
        token = ensure_token(settings.token_path)

        # Bring the SQLite schema to the tracked Alembic head on every daemon
        # boot. The follow-up ``create_all`` remains a safety net whenever
        # migrations ran or an unstamped legacy database is missing ORM tables.
        migration_result = _sym("upgrade_to_head")(settings)
        engine = make_engine(settings.db_path)

        if not (
            getattr(migration_result, "already_at_head", False)
            and getattr(migration_result, "schema_complete", False)
        ):
            import stackos.db.models  # noqa: F401

            SQLModel.metadata.create_all(engine)
        try:
            with Session(engine) as session:
                refreshed = _sym("PatternRepository")(session).refresh_bundle(
                    _sym("bundled_patterns_source")().read_text(encoding="utf-8")
                )
            log.info("pattern_bundle_refreshed", **refreshed)
        except Exception as exc:
            # Invalid/missing package assets must preserve local content and
            # leave the console available for repair. Never log bundle bodies.
            log.warning("pattern_bundle_refresh_failed", error_type=type(exc).__name__)
        app.state.settings = settings
        app.state.token = token
        app.state.ui_token = derive_ui_token(token)
        app.state.engine = engine
        app.state.started_at = time.monotonic()

        telegram_runtime = _sym("build_telegram_runtime")(engine, settings)
        connectors = _sym("ActionConnectorRegistry")(fallback=_sym("DEFAULT_ACTION_CONNECTORS"))

        def _make_telegram_connector():
            from stackos.actions.telegram import TelegramActionConnector

            return TelegramActionConnector(telegram_runtime)

        connectors.register_lazy("telegram", _make_telegram_connector)
        delivery = _sym("DurableActionDispatcher")(
            session_factory=lambda: Session(engine),
            connectors=connectors,
            asset_dir=settings.generated_assets_dir,
        )
        app.state.operation_services = {
            "settings": settings,
            "telegram_runtime": telegram_runtime,
            "action_connectors": connectors,
            "durable_dispatcher": delivery,
        }

        with Session(engine) as session:
            has_running_actions = (
                "ActionRepository" in globals()
                or session.connection()
                .exec_driver_sql("SELECT 1 FROM action_calls WHERE status = 'running' LIMIT 1")
                .first()
                is not None
            )
            reconciled_actions = (
                _sym("ActionRepository")(session).reconcile_running_calls()
                if has_running_actions
                else 0
            )
            if reconciled_actions:
                log.info(
                    "daemon.action_recovery_sweep.reconciled",
                    count=reconciled_actions,
                )

        # Build the APScheduler instance + run the crash-recovery
        # sweep BEFORE registering recurring jobs (per audit BLOCKER-13).
        # The sweep's effects are idempotent (rows that aren't stale are
        # skipped) so re-running on every boot is fine.
        scheduler = _sym("build_scheduler")(settings, engine, background_delivery=True)
        from stackos.operations.maintenance import upgrade_runtime

        upgrade_runtime(scheduler)  # Identify loaded target generation; never continue at startup.
        app.state.scheduler = scheduler
        workflow_schedules = _sym("WorkflowScheduleRuntime")(scheduler, lambda: Session(engine))
        app.state.workflow_schedules = workflow_schedules
        app.state.operation_services.update(
            scheduler=scheduler,
            session_factory=lambda: Session(engine),
            schedule_reconcile=workflow_schedules.reconcile,
        )

        # Use the same stale-run policy at startup and on each scheduled
        # sweep. RunRepository.reap_stale preserves live started plans,
        # aborts stale process-bound runs and never resumes work.
        stale_after = _sym("DEFAULT_STALE_AFTER_SECONDS")
        with Session(engine) as session:
            has_running_runs = (
                "RunRepository" in globals()
                or session.connection()
                .exec_driver_sql("SELECT 1 FROM runs WHERE status = 'running' LIMIT 1")
                .first()
                is not None
            )
            reaped = (
                _sym("RunRepository")(session).reap_stale(stale_after_seconds=stale_after)
                if has_running_runs
                else 0
            )
            if reaped:
                log.info("daemon.recovery_sweep.reaped", count=reaped)

        # Register recurring background jobs. The reaper uses the ``memory``
        # jobstore because its body closes over the daemon-local engine +
        # session factory and is not picklable.
        scheduler.add_job(
            _sym("reap_orphaned_runs"),
            kwargs={
                "session_factory": _sym("reaper_session_factory")(engine),
                "stale_after_seconds": stale_after,
            },
            trigger=IntervalTrigger(minutes=5),
            id=_sym("RUNS_REAPER_JOB_ID"),
            name="runs reaper (orphan sweep)",
            replace_existing=True,
            jobstore="memory",
            misfire_grace_time=_sym("REAPER_MISFIRE_GRACE_SECONDS"),
        )
        scheduler.add_job(
            _scheduled_backup_job,
            kwargs={"settings": settings},
            trigger=IntervalTrigger(minutes=5),
            id=BACKUP_MAINTENANCE_JOB_ID,
            name="encrypted local backup maintenance",
            replace_existing=True,
            jobstore="memory",
            executor="long",
            coalesce=True,
            max_instances=1,
        )

        try:
            scheduler.start()
            # Preserve the admission fence before serving traffic. Actual
            # dispatch runs independently once recovery has committed.
            await asyncio.shield(scheduler.task_delivery_startup)
            app.state.scheduler_running = True

            await _sym("restore_telegram_accounts")(engine, settings, telegram_runtime)
            await delivery.start()

            log.info(
                "daemon.started",
                host=settings.host,
                port=settings.port,
                version=__version__,
                milestone=__milestone__,
                data_dir=str(settings.data_dir),
                state_dir=str(settings.state_dir),
            )
            yield
        finally:
            log.info("daemon.shutdown.clean")
            if workflow_schedules.connection is not None:
                workflow_schedules.disconnect(workflow_schedules.connection)
            if "stackos.host_mcp.service" in sys.modules:
                from stackos.host_mcp.service import shutdown_usage

                shutdown_usage()
            try:
                await delivery.stop()
            finally:
                try:
                    await telegram_runtime.close_all()
                finally:
                    # AsyncIOScheduler.shutdown queues a callback. Await its
                    # completion event before disposing state; wait=True drains
                    # the long executor's backup thread inside that callback.
                    import contextlib as _ctx_lib

                    with _ctx_lib.suppress(Exception):  # pragma: no cover — defensive
                        if scheduler.running:
                            await scheduler.task_delivery_stop()
                            stopped = asyncio.Event()
                            scheduler.add_listener(
                                lambda _event: stopped.set(), EVENT_SCHEDULER_SHUTDOWN
                            )
                            scheduler.shutdown(wait=True)
                            await stopped.wait()
                    app.state.scheduler_running = False
                    engine.dispose()

    return lifespan


def create_app(settings: Settings | None = None) -> FastAPI:
    """Build a FastAPI app with middleware, lifespan, and routes wired.

    `settings` may be supplied for tests that want isolated paths; in
    production, callers pass `None` and we resolve the global Settings.
    """
    settings = settings or get_settings()
    # Pre-flight ensure so the token exists before middleware reads it.
    settings.ensure_dirs()
    _ensure_seed(settings.seed_path)
    # Wire the crypto layer up before any request hits an integration repo.
    configure_seed_path(settings.seed_path)
    cleanup_old_backup(settings.seed_path)
    token = ensure_token(settings.token_path)
    ui_token = derive_ui_token(token)

    app = FastAPI(
        title="StackOS",
        version=__version__,
        summary="Local StackOS runtime for agents and humans.",
        description=(
            "A local Python daemon (FastAPI + SQLite/WAL + MCP Streamable HTTP) "
            "plus Vue UI for projects, plugins, workflow templates, run plans, "
            "resources, actions, and auditable runs."
        ),
        lifespan=_build_lifespan(settings),
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.ui_token = ui_token
    app.dependency_overrides[get_settings] = lambda: settings

    # Middleware order — Starlette runs the *last-added* first on the
    # request path, so we add inside-out: auth, then CORS, then host check.
    app.add_middleware(BearerTokenMiddleware, token=token, ui_token=ui_token)
    app.add_middleware(
        CORSMiddleware,
        # Same-origin only: no cross-origin browser fetches.
        allow_origins=[f"http://{settings.host}:{settings.port}"],
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["authorization", "content-type", "if-match", "x-request-id"],
    )
    app.add_middleware(
        HostHeaderMiddleware,
        oauth_callback_host=settings.oauth_callback_host,
    )
    app.add_middleware(RequestTimingMiddleware)

    register_routers(app)

    # Mount the MCP Streamable HTTP transport at /mcp. Bearer-token
    # middleware already covers ``/mcp/*`` via ``PROTECTED_PREFIXES``,
    # so the MCP layer never re-checks auth — every request landing on
    # a tool handler has already cleared the BearerTokenMiddleware.
    register_mcp(app)

    app.mount(
        "/generated-assets",
        GeneratedAssetsStaticFiles(directory=settings.generated_assets_dir),
        name="generated-assets",
    )
    _mount_ui(app, settings)

    return app


def _mount_ui(app: FastAPI, settings: Settings) -> None:
    """Mount static UI bundle at `/`; serve a placeholder if not yet built.

    SPA-aware: for routes that aren't static files (e.g. ``/projects/12/resources``)
    we fall back to ``index.html`` so the browser-side router can resolve
    them. The fallback only fires for requests that don't match any API
    or static-file path, which avoids leaking the SPA in place of a real
    404 from the API.
    """
    _ = settings
    ui_dist = Path(__file__).parent / "ui_dist"
    index = ui_dist / "index.html"

    # Always register the placeholder/static branch *after* API routes are
    # included so router precedence is deterministic.
    if index.is_file():
        app.mount("/assets", StaticFiles(directory=ui_dist / "assets"), name="ui-assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def _ui_spa(full_path: str) -> Response:
            """Return the static asset if present, else fall back to index.html.

            Anything starting with ``api/`` or ``mcp/`` should never reach
            this handler (those routers come before the catch-all in
            ``register_routers`` ordering), but we guard with a 404 just
            in case so we don't paper over a missing API endpoint with
            the SPA shell.
            """
            if full_path.startswith(("api/", "mcp/", "generated-assets/")):
                return JSONResponse({"detail": "Not Found"}, status_code=404)
            target = ui_dist / full_path
            try:
                target_resolved = target.resolve()
                ui_dist_resolved = ui_dist.resolve()
            except OSError:
                target_resolved = target
                ui_dist_resolved = ui_dist
            if full_path and target.is_file() and ui_dist_resolved in target_resolved.parents:
                return FileResponse(target_resolved)
            return FileResponse(
                index,
                media_type="text/html",
                headers={"cache-control": "no-cache"},
            )

        _ = _ui_spa
        return

    @app.get("/", include_in_schema=False)
    async def _ui_placeholder() -> HTMLResponse:
        """Placeholder shown until `make build-ui` populates ui_dist/."""
        body = (
            "<!doctype html><html><head><meta charset='utf-8'>"
            "<title>StackOS</title></head><body>"
            "<h1>StackOS daemon is running.</h1>"
            "<p>UI not built yet — run <code>make build-ui</code>.</p>"
            f"<p>API docs: <a href='/api/docs'>/api/docs</a></p>"
            f"<p>Version: {__version__}</p>"
            "</body></html>"
        )
        return HTMLResponse(body, status_code=200)

    # Touch the variable so linters know it's intentionally registered as a route.
    _ = _ui_placeholder
