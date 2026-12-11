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
import time
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

from apscheduler.events import EVENT_SCHEDULER_SHUTDOWN
from apscheduler.triggers.interval import IntervalTrigger
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from sqlmodel import Session, SQLModel
from starlette.background import BackgroundTask
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stackos import __milestone__, __version__
from stackos.actions import DEFAULT_ACTION_CONNECTORS, ActionConnectorRegistry, ActionRepository
from stackos.actions.durable_dispatcher import DurableActionDispatcher
from stackos.actions.telegram import TelegramActionConnector
from stackos.api import register_routers
from stackos.api.deps import get_execution_context
from stackos.artifacts.files import (
    FileSource,
    UploadTooLargeError,
    resolve_file,
    safe_download_headers,
    sanitize_download_media_type,
    upload_project_file,
)
from stackos.auth import BearerTokenMiddleware, derive_ui_token, ensure_token
from stackos.backups import run_due_backup
from stackos.config import Settings, get_settings
from stackos.crypto import cleanup_old_backup
from stackos.crypto.aes_gcm import configure_seed_path
from stackos.db.connection import make_settings_engine
from stackos.db.migrate import upgrade_to_head
from stackos.execution_context import (
    ExecutionContext,
    SurfaceKind,
    bind_execution_context,
    current_execution_context,
)
from stackos.install import bundled_patterns_source
from stackos.integrations.telegram_tdlib.daemon import (
    build_telegram_runtime,
    restore_telegram_accounts,
)
from stackos.jobs.runs_reaper import (
    DEFAULT_STALE_AFTER_SECONDS,
    reap_orphaned_runs,
)
from stackos.jobs.runs_reaper import (
    make_session_factory as reaper_session_factory,
)
from stackos.jobs.scheduler import (
    REAPER_MISFIRE_GRACE_SECONDS,
    RUNS_REAPER_JOB_ID,
    build_scheduler,
)
from stackos.jobs.workflow_schedules import WorkflowScheduleRuntime
from stackos.local_runtime.ui import _mount_ui
from stackos.logging import configure_logging, get_logger
from stackos.mcp import register_mcp
from stackos.repositories.patterns import PatternRepository
from stackos.repositories.resources import ArtifactOut
from stackos.repositories.runs import RunRepository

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


class FileUploadOut(BaseModel):
    """Concrete wire contract for a published project artifact upload."""

    artifact: ArtifactOut
    artifact_id: int
    project_id: int
    uri: str
    download_uri: str
    filename: str
    content_type: str
    bytes: int
    sha256: str
    idempotency_key: str | None = None
    request_sha256: str
    replayed: bool


class ProjectFileUploadEnvelopeOut(BaseModel):
    """Concrete OpenAPI envelope for ``POST /api/v1/projects/{project_id}/files/upload``."""

    data: FileUploadOut
    run_id: int | None = None
    project_id: int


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


class RequestTimingMiddleware:
    """Pure ASGI middleware exposing request timing and recording slow/failed requests.

    Query strings and request bodies are deliberately excluded: timing logs
    must remain useful without becoming another place that can retain user or
    provider data.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        scope.setdefault("state", {})
        started = time.perf_counter()
        method = scope.get("method", "")
        path = scope.get("path", "")

        def _resolved_ctx() -> ExecutionContext | None:
            active = current_execution_context()
            if active is not None:
                return active
            state = scope.get("state")
            if isinstance(state, dict):
                candidate = state.get("execution_context")
                if isinstance(candidate, ExecutionContext):
                    return candidate
            return None

        async def send_with_timing(message: Message) -> None:
            if message["type"] == "http.response.start":
                duration_ms = round((time.perf_counter() - started) * 1000, 2)
                timing = f"stackos-http;dur={duration_ms:.2f}"
                raw_headers = list(message.get("headers", ()))
                existing_parts = [
                    v.decode("latin-1") for k, v in raw_headers if k.lower() == b"server-timing"
                ]
                existing_timing = ", ".join(existing_parts)
                new_timing = f"{existing_timing}, {timing}" if existing_timing else timing
                content_length: str | None = None
                filtered: list[tuple[bytes, bytes]] = []
                for k, v in raw_headers:
                    lower = k.lower()
                    if lower == b"content-length" and content_length is None:
                        content_length = v.decode("latin-1")
                    if lower in {b"server-timing", b"x-stackos-request-duration-ms"}:
                        continue
                    filtered.append((k, v))
                filtered.append((b"server-timing", new_timing.encode("latin-1")))
                filtered.append(
                    (b"x-stackos-request-duration-ms", f"{duration_ms:.2f}".encode("ascii"))
                )
                message = {**message, "headers": filtered}

                if duration_ms >= _SLOW_REQUEST_MS:
                    status_code = message.get("status")
                    response_bytes = (
                        int(content_length) if content_length and content_length.isdigit() else None
                    )
                    ctx = _resolved_ctx()
                    if ctx is not None and current_execution_context() is None:
                        with bind_execution_context(ctx):
                            get_logger("stackos.http").warning(
                                "http.request.slow",
                                method=method,
                                path=path,
                                status_code=status_code,
                                duration_ms=duration_ms,
                                response_bytes=response_bytes,
                            )
                    else:
                        get_logger("stackos.http").warning(
                            "http.request.slow",
                            method=method,
                            path=path,
                            status_code=status_code,
                            duration_ms=duration_ms,
                            response_bytes=response_bytes,
                        )
            await send(message)

        try:
            await self.app(scope, receive, send_with_timing)
        except Exception as exc:
            duration_ms = round((time.perf_counter() - started) * 1000, 2)
            ctx = _resolved_ctx()
            if ctx is not None and current_execution_context() is None:
                with bind_execution_context(ctx):
                    get_logger("stackos.http").error(
                        "http.request.failed",
                        method=method,
                        path=path,
                        duration_ms=duration_ms,
                        error_type=type(exc).__name__,
                    )
            else:
                get_logger("stackos.http").error(
                    "http.request.failed",
                    method=method,
                    path=path,
                    duration_ms=duration_ms,
                    error_type=type(exc).__name__,
                )
            raise


class HostHeaderMiddleware:
    """Pure ASGI middleware rejecting requests whose `Host:` header is not loopback with 421.

    Defence-in-depth against DNS rebinding and stray cross-origin probes
    (curl from another machine, browser plugins, etc.). The CLI already
    refuses non-loopback `--host`, so this is the runtime backstop.
    """

    def __init__(self, app: ASGIApp, *, oauth_callback_host: str) -> None:
        self.app = app
        self._oauth_callback_host = oauth_callback_host.lower()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Strip the optional `:port` suffix and compare to the allow-list."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        host_header = ""
        for raw_name, raw_value in scope.get("headers", ()):
            if raw_name.lower() == b"host":
                host_header = raw_value.decode("latin-1")
                break
        # Strip port from forms like "127.0.0.1:5180" or "[::1]:5180".
        if host_header.startswith("["):
            # IPv6 literal: "[::1]:5180" -> "[::1]"
            host_only, _, _ = host_header.partition("]")
            host_only = host_only + "]"
        else:
            host_only = host_header.split(":", 1)[0] if host_header else ""

        method = scope.get("method", "")
        path = scope.get("path", "")
        oauth_callback_host = (
            method == "GET"
            and path == _OAUTH_CALLBACK_PATH
            and host_only.lower() == self._oauth_callback_host
        )
        if (
            host_only not in _ALLOWED_HOSTS
            and not _is_public_ingress_path(path)
            and not oauth_callback_host
        ):
            response = JSONResponse(
                {"detail": f"Host header {host_header!r} is not loopback"},
                status_code=421,
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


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


def _system_context(
    settings: Settings,
    *,
    purpose: str,
    surface: SurfaceKind = "system",
) -> ExecutionContext:
    return ExecutionContext.for_system(
        purpose=purpose,
        process_role=settings.process_role,
        environment_id=settings.environment_id if settings.process_role == "server" else None,
        surface=surface,
    )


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
        # M4: register the seed path with the crypto layer so encrypt/decrypt
        # can resolve it without each call passing it explicitly. We also
        # delete the rotation backup left over from the previous boot
        # (PLAN.md L1142 — bak kept for one boot only).
        configure_seed_path(settings.seed_path)
        cleanup_old_backup(settings.seed_path)
        if settings.process_role == "standalone":
            token = ensure_token(settings.token_path)
            ui_token = derive_ui_token(token)
        else:
            token = ""
            ui_token = ""

        # Bring the selected database to the tracked Alembic head on every daemon
        # boot. The follow-up ``create_all`` remains a no-op safety net for
        # tests and partially-initialised dev databases.
        upgrade_to_head(settings)
        engine = make_settings_engine(settings)

        SQLModel.metadata.create_all(engine)
        try:
            with Session(engine) as session:
                pattern_ctx = _system_context(
                    settings, purpose="pattern_bundle_refresh"
                ).with_session(session)
                with bind_execution_context(pattern_ctx):
                    refreshed = PatternRepository(pattern_ctx).refresh_bundle(
                        bundled_patterns_source().read_text(encoding="utf-8")
                    )
                    log.info("pattern_bundle_refreshed", **refreshed)
        except Exception as exc:
            # Invalid/missing package assets must preserve local content and
            # leave the console available for repair. Never log bundle bodies.
            log.warning("pattern_bundle_refresh_failed", error_type=type(exc).__name__)
        app.state.settings = settings
        app.state.token = token
        app.state.ui_token = ui_token
        app.state.engine = engine
        app.state.started_at = time.monotonic()

        telegram_runtime = build_telegram_runtime(engine, settings)
        connectors = ActionConnectorRegistry()
        for key in DEFAULT_ACTION_CONNECTORS.list_keys():
            connectors.register(DEFAULT_ACTION_CONNECTORS.get(key))
        connectors.register(TelegramActionConnector(telegram_runtime))
        delivery = DurableActionDispatcher(
            session_factory=lambda: Session(engine),
            connectors=connectors,
            asset_dir=settings.generated_assets_dir,
        )
        from stackos.local_runtime.exchange import InvocationExchange

        app.state.operation_services = {
            "settings": settings,
            "telegram_runtime": telegram_runtime,
            "action_connectors": connectors,
            "durable_dispatcher": delivery,
            "local_invocations": InvocationExchange(),
        }

        with Session(engine) as session:
            recovery_ctx = _system_context(settings, purpose="startup_recovery").with_session(
                session
            )
            with bind_execution_context(recovery_ctx):
                if settings.process_role == "server":
                    from stackos.task_delivery import mark_interrupted_connected_deliveries

                    mark_interrupted_connected_deliveries(recovery_ctx)
                reconciled_actions = ActionRepository(recovery_ctx).reconcile_running_calls()
                if reconciled_actions:
                    log.info(
                        "daemon.action_recovery_sweep.reconciled",
                        count=reconciled_actions,
                    )

        # Build the APScheduler instance + run the crash-recovery
        # sweep BEFORE registering recurring jobs (per audit BLOCKER-13).
        # The sweep's effects are idempotent (rows that aren't stale are
        # skipped) so re-running on every boot is fine.
        scheduler = build_scheduler(settings, engine)
        from stackos.operations.maintenance import upgrade_runtime

        upgrade_runtime(scheduler)  # Identify loaded target generation; never continue at startup.
        app.state.scheduler = scheduler
        workflow_schedules = WorkflowScheduleRuntime(
            scheduler, lambda: Session(engine), operation_services=app.state.operation_services
        )
        app.state.workflow_schedules = workflow_schedules
        app.state.operation_services.update(
            scheduler=scheduler,
            session_factory=lambda: Session(engine),
            schedule_reconcile=workflow_schedules.reconcile,
        )

        # Crash-recovery sweep: any ``status='running' AND
        # heartbeat_at < now - 5 min`` row gets ``aborted`` with
        # ``error='daemon-restart-orphan'``. Per PLAN.md L1366-L1391
        # we don't auto-resume — we surface the orphan in the UI's
        # RunsView with a "Resumable" badge.
        with Session(engine) as session:
            reaper_ctx = _system_context(settings, purpose="startup_runs_reaper").with_session(
                session
            )
            with bind_execution_context(reaper_ctx):
                reaped = RunRepository(reaper_ctx).reap_stale(
                    stale_after_seconds=DEFAULT_STALE_AFTER_SECONDS
                )
                if reaped:
                    log.info("daemon.recovery_sweep.reaped", count=reaped)

        # Register recurring background jobs. The reaper uses the ``memory``
        # jobstore because its body closes over the daemon-local engine +
        # session factory and is not picklable.
        scheduler.add_job(
            reap_orphaned_runs,
            kwargs={
                "session_factory": reaper_session_factory(engine, settings=settings),
                "stale_after_seconds": DEFAULT_STALE_AFTER_SECONDS,
            },
            trigger=IntervalTrigger(minutes=5),
            id=RUNS_REAPER_JOB_ID,
            name="runs reaper (orphan sweep)",
            replace_existing=True,
            jobstore="memory",
            misfire_grace_time=REAPER_MISFIRE_GRACE_SECONDS,
        )
        if settings.process_role == "standalone":
            scheduler.add_job(
                run_due_backup,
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
            app.state.scheduler_running = True

            if settings.process_role == "standalone":
                await restore_telegram_accounts(engine, settings, telegram_runtime)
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
            for connection in list(workflow_schedules.connections.values()):
                workflow_schedules.disconnect(connection)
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
    if settings.process_role == "runtime":
        from stackos.local_runtime.service import create_app as create_runtime_app

        return create_runtime_app(settings)
    # Pre-flight ensure so the token exists before middleware reads it.
    settings.ensure_dirs()
    _ensure_seed(settings.seed_path)
    # Wire the crypto layer up before any request hits an integration repo.
    configure_seed_path(settings.seed_path)
    cleanup_old_backup(settings.seed_path)
    if settings.process_role == "standalone":
        token = ensure_token(settings.token_path)
        ui_token = derive_ui_token(token)
    else:
        token = ""
        ui_token = ""

    app = FastAPI(
        title="StackOS",
        version=__version__,
        summary="Local StackOS runtime for agents and humans.",
        description=(
            "A Python daemon (FastAPI + selected database + MCP Streamable HTTP) "
            "plus Vue UI for projects, plugins, workflow templates, run plans, "
            "resources, actions, and auditable runs."
        ),
        lifespan=_build_lifespan(settings),
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
    )
    app.state.ui_token = ui_token
    app.state.settings = settings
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
        allow_headers=[
            "authorization",
            "content-type",
            "if-match",
            "x-request-id",
            "x-trace-id",
        ],
    )
    app.add_middleware(
        HostHeaderMiddleware,
        oauth_callback_host=settings.oauth_callback_host,
    )
    app.add_middleware(RequestTimingMiddleware)

    register_routers(app)

    @app.get("/api/v1/projects/{project_id}/files/{source}/{file_id}")
    async def download_project_file(
        request: Request,
        project_id: int,
        source: FileSource,
        file_id: int,
        ctx: ExecutionContext = Depends(get_execution_context),
    ) -> FileResponse:
        started = time.perf_counter()
        file_log = get_logger("stackos.files")
        artifact_id = file_id if source == "artifact" else None
        scoped_ctx = ctx.with_scope(project_id=project_id)
        try:
            stored = resolve_file(
                scoped_ctx,
                request.app.state.settings,
                project_id=project_id,
                source=source,
                file_id=file_id,
            )
            size_bytes = stored.path.stat().st_size
        except Exception as exc:
            duration_ms = int((time.perf_counter() - started) * 1000)
            file_log.warning(
                "files.download.rejected",
                project_id=project_id,
                source=source,
                record_id=file_id,
                artifact_id=artifact_id,
                size_bytes=None,
                duration_ms=duration_ms,
                error_type=type(exc).__name__,
            )
            raise
        bound_ctx = ExecutionContext(
            actor=scoped_ctx.actor,
            surface=scoped_ctx.surface,
            trace_id=scoped_ctx.trace_id,
            project_id=project_id,
            run_id=scoped_ctx.run_id,
            session=None,
        )

        def _log_download_completed() -> None:
            elapsed_ms = int((time.perf_counter() - started) * 1000)
            with bind_execution_context(bound_ctx):
                file_log.info(
                    "files.download.completed",
                    project_id=project_id,
                    source=source,
                    record_id=file_id,
                    artifact_id=artifact_id,
                    size_bytes=size_bytes,
                    duration_ms=elapsed_ms,
                )

        return FileResponse(
            stored.path,
            media_type=sanitize_download_media_type(stored.content_type),
            headers=safe_download_headers(filename=stored.path.name),
            background=BackgroundTask(_log_download_completed),
        )

    @app.post(
        "/api/v1/projects/{project_id}/files/upload",
        response_model=ProjectFileUploadEnvelopeOut,
    )
    async def upload_project_file_route(
        request: Request,
        project_id: int,
        ctx: ExecutionContext = Depends(get_execution_context),
    ) -> JSONResponse:
        started = time.perf_counter()
        file_log = get_logger("stackos.files")
        scoped_ctx = ctx.with_scope(project_id=project_id)
        try:
            payload, replayed = await upload_project_file(
                request,
                session=scoped_ctx,
                settings=request.app.state.settings,
                project_id=project_id,
            )
        except UploadTooLargeError as exc:
            duration_ms = int((time.perf_counter() - started) * 1000)
            file_log.warning(
                "files.upload.rejected",
                project_id=project_id,
                artifact_id=None,
                size_bytes=None,
                duration_ms=duration_ms,
                error_type=type(exc).__name__,
            )
            raise HTTPException(
                413,
                {"code": "payload_too_large", "detail": exc.detail, "max_bytes": exc.max_bytes},
            ) from None
        except Exception as exc:
            duration_ms = int((time.perf_counter() - started) * 1000)
            file_log.warning(
                "files.upload.rejected",
                project_id=project_id,
                artifact_id=None,
                size_bytes=None,
                duration_ms=duration_ms,
                error_type=type(exc).__name__,
            )
            raise
        duration_ms = int((time.perf_counter() - started) * 1000)
        artifact_data = payload.get("data") if isinstance(payload, dict) else None
        artifact_id = artifact_data.get("artifact_id") if isinstance(artifact_data, dict) else None
        size_bytes = artifact_data.get("bytes") if isinstance(artifact_data, dict) else None
        file_log.info(
            "files.upload.completed",
            project_id=project_id,
            artifact_id=artifact_id,
            size_bytes=size_bytes,
            replayed=replayed,
            duration_ms=duration_ms,
        )
        headers = {"Cache-Control": "no-store"}
        if replayed:
            headers["X-Idempotency-Replay"] = "true"
        return JSONResponse(status_code=200, content=payload, headers=headers)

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
