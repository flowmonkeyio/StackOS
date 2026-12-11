"""Local execution service bootstrap. Application state stays on the server.

Only connection configuration, native sessions, PID and logs belong here.
Binding-pinned outbound consumers delegate finite invocations to the existing native host.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from secrets import compare_digest
from threading import Event, Thread
from typing import Any

import anyio
import httpx
from fastapi import FastAPI, HTTPException, Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.types import Receive, Scope, Send

from stackos.auth import ensure_token
from stackos.config import Settings, get_settings
from stackos.execution_context import (
    ExecutionContext,
    bind_execution_context,
    normalize_trace_id,
    spawn_context_thread,
)
from stackos.local_runtime.catalogue import _inbound_correlation_id, mount_catalogue
from stackos.local_runtime.connection import (
    LocalBinding,
    LocalConnectionStore,
    UpstreamUnavailable,
    check_connection,
)
from stackos.local_runtime.native import NativeAgentRunner
from stackos.local_runtime.ui import _mount_ui
from stackos.local_runtime.worker import OutboundWorker
from stackos.logging import configure_logging, get_logger, request_id_var
from stackos.operations.desktop import AVAILABILITY_PATH

_log = get_logger("stackos.local_runtime")


def consume_invocations(settings: Settings, stop: Event) -> None:
    """Poll only the selected server. Uncertainty stops this consumer for attention.

    This is transport, not a scheduler: attempts arrive only from the server's
    existing controller. Shutdown fences admission without guessing or killing a
    running native process. The thread owns its client until the last report.
    """
    store = LocalConnectionStore(settings.state_dir)
    # Entries remain even after retirement: uncertainty never recreates a runner
    # or replays an invocation for the same credential in this runtime lifetime.
    consumers: dict[str, tuple[LocalBinding, Event, Thread]] = {}
    workers: dict[str, OutboundWorker] = {}
    supervisor_ctx = ExecutionContext.for_system(
        purpose="runtime_supervisor",
        process_role="runtime",
        environment_id=settings.environment_id,
        surface="worker",
    )

    def consume(binding: LocalBinding, retired: Event) -> None:
        worker_ctx = ExecutionContext.for_system(
            purpose="runtime_supervisor",
            process_role="runtime",
            environment_id=binding.environment_id,
            surface="worker",
            project_id=binding.project_id,
        )
        with (
            bind_execution_context(worker_ctx),
            httpx.Client(timeout=10, follow_redirects=False, trust_env=False) as client,
        ):
            runner = NativeAgentRunner(
                store,
                mcp_config_ref=settings.native_mcp_config_ref,
                launch_allowed=lambda: not stop.is_set() and not retired.is_set(),
            )
            worker = OutboundWorker(client, store, runner, binding=binding)
            workers[binding.connection_id] = worker  # Retain pending outcomes after retirement.
            while not stop.is_set() and not retired.is_set():
                try:
                    local_binding(settings, binding=binding)
                    worker.exchange_once()
                except (httpx.TransportError, UpstreamUnavailable):
                    pass  # Retain the exact worker, pending report and runner.
                except (ValueError, OSError, httpx.HTTPError) as exc:
                    if not getattr(exc, "_stackos_worker_fenced_logged", False):
                        _log.warning(
                            "local_runtime.worker.fenced",
                            connection_id=binding.connection_id,
                            project_id=binding.project_id,
                            environment_id=binding.environment_id,
                            error_type=type(exc).__name__,
                        )
                    return
                if retired.wait(1):
                    return

    with bind_execution_context(supervisor_ctx):
        try:
            while not stop.is_set():
                try:
                    bindings = selected_bindings(settings)
                except (ValueError, OSError) as exc:
                    _log.warning(
                        "local_runtime.supervisor.fenced",
                        environment_id=settings.environment_id,
                        error_type=type(exc).__name__,
                    )
                    return  # Whole-store integrity failure fences all admissions.
                for binding, retired, _ in consumers.values():
                    if binding not in bindings and not retired.is_set():
                        retired.set()  # Never signal an active native process.
                        _log.info(
                            "local_runtime.worker.retired",
                            connection_id=binding.connection_id,
                            project_id=binding.project_id,
                            environment_id=binding.environment_id,
                        )
                for binding in bindings:
                    if binding.connection_id in consumers:
                        continue
                    try:
                        local_binding(settings, binding=binding)
                    except (ValueError, OSError):
                        continue
                    retired = Event()
                    pinned = binding.model_copy(deep=True)
                    worker_ctx = ExecutionContext.for_system(
                        purpose="runtime_supervisor",
                        process_role="runtime",
                        environment_id=pinned.environment_id,
                        surface="worker",
                        project_id=pinned.project_id,
                    )
                    thread = spawn_context_thread(
                        target=consume,
                        args=(pinned, retired),
                        daemon=True,
                        name=f"stackos-local-{binding.connection_id}",
                        ctx=worker_ctx,
                    )
                    consumers[binding.connection_id] = (pinned, retired, thread)
                    thread.start()
                    _log.info(
                        "local_runtime.worker.started",
                        connection_id=pinned.connection_id,
                        project_id=pinned.project_id,
                        environment_id=pinned.environment_id,
                    )
                stop.wait(1)
        finally:
            for _, retired, _ in consumers.values():
                retired.set()


def selected_bindings(settings: Settings) -> list[LocalBinding]:
    bindings = LocalConnectionStore(settings.state_dir).load_all()
    if any(
        (b.environment_id, b.server_url) != (settings.environment_id, settings.server_url)
        for b in bindings
    ):
        raise ValueError("saved computer binding differs from selected environment/server")
    return bindings


def connection_health(
    settings: Settings, *, local: bool = False, connection_id: str | None = None
) -> tuple[int, dict[str, Any]]:
    bindings = selected_bindings(settings)
    if connection_id is not None:
        bindings = [b for b in bindings if b.connection_id == connection_id]
        if not bindings:
            raise ValueError("unknown computer binding")
    outcomes: list[dict[str, Any]] = []
    for binding in bindings:
        try:
            local_binding(settings, binding=binding)
            state = "configured" if local else connection_state(settings, binding=binding)
        except (httpx.TransportError, UpstreamUnavailable):
            state = "unavailable"
        except (ValueError, OSError, httpx.HTTPError):
            state = "needs_attention"
        outcomes.append(
            {
                "connection_id": binding.connection_id,
                "project_id": binding.project_id,
                "connection_state": state,
            }
        )
    good = "configured" if local else "authorized"
    ok = not outcomes or (
        any(o["connection_state"] == good for o in outcomes)
        if local
        else all(o["connection_state"] == good for o in outcomes)
    )
    state = (good if ok else "needs_attention") if outcomes else "not_connected"
    body: dict[str, Any] = {
        "status": "ok" if ok else "needs_attention",
        "process_role": "runtime",
        "environment_id": settings.environment_id,
        "server_url": settings.server_url,
        "connection_state": state,
        "connection_count": len(outcomes),
        "connections": outcomes,
    }
    if len(outcomes) == 1:
        body.update(
            connection_id=outcomes[0]["connection_id"], project_id=outcomes[0]["project_id"]
        )
    return (200 if ok else 503), body


def local_binding(
    settings: Settings, *, binding: LocalBinding | None = None
) -> LocalBinding | None:
    store = LocalConnectionStore(settings.state_dir)
    binding = binding or store.load()
    if binding is None:
        return None
    if (binding.environment_id, binding.server_url) != (
        settings.environment_id,
        settings.server_url,
    ):
        raise ValueError("saved computer binding differs from the selected environment/server")
    store.require_binding(binding)
    return binding


def connection_state(settings: Settings, *, binding: LocalBinding | None = None) -> str:
    binding = local_binding(settings, binding=binding)
    if binding is None:
        return "not_connected"
    with httpx.Client(timeout=5, follow_redirects=False, trust_env=False) as client:
        check_connection(client, binding)
    return "authorized"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    if settings.process_role != "runtime":
        raise ValueError("local execution service requires an explicit runtime environment")

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        settings.ensure_dirs()
        configure_logging(log_path=settings.log_path, level=settings.log_level)
        app.state.token = ensure_token(settings.token_path)
        # Presentation can start offline; every execution exchange still
        # requires current upstream authorization and intact local custody.
        bindings = selected_bindings(settings)
        usable = not bindings
        for binding in bindings:
            try:
                connection_state(settings, binding=binding)
                usable = True
            except (httpx.TransportError, UpstreamUnavailable):
                local_binding(settings, binding=binding)
                usable = True
            except (ValueError, OSError, httpx.HTTPError):
                pass
        if not usable:
            raise ValueError("Selected computer connections need attention")
        stop = Event()
        supervisor_ctx = ExecutionContext.for_system(
            purpose="runtime_supervisor",
            process_role="runtime",
            environment_id=settings.environment_id,
            surface="worker",
        )
        consumer = spawn_context_thread(
            target=consume_invocations,
            args=(settings, stop),
            name="stackos-local-invocations",
            daemon=True,
            ctx=supervisor_ctx,
        )
        consumer.start()
        _log.info(
            "local_runtime.started",
            host=settings.host,
            port=settings.port,
            environment_id=settings.environment_id,
            connection_count=len(bindings),
        )
        try:
            yield
        finally:
            stop.set()
            # Never block app shutdown on an agent or treat a timeout as a stop.
            consumer.join(timeout=0)
            _log.info(
                "local_runtime.stopped",
                environment_id=settings.environment_id,
            )

    app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings

    @app.post(AVAILABILITY_PATH, response_model=None)
    async def native_availability(request: Request) -> StreamingResponse:
        # The local disk token is never browser login. Only Electron main can
        # hold this transport; the project credential stays on this computer.
        if not compare_digest(
            request.headers.get("Authorization", ""), f"Bearer {app.state.token}"
        ):
            raise HTTPException(403, "Native desktop authentication required")
        trace_id = normalize_trace_id(_inbound_correlation_id(request, settings=settings))
        try:
            initial = selected_bindings(settings)
            if not initial:
                raise ValueError("computer not connected")
        except (ValueError, OSError):
            raise HTTPException(503, "Selected computer connection needs attention") from None

        # All ownership is request-local. Older request cleanup cannot close a
        # sibling or a newer physical-presence request's streams.
        streams: dict[str, tuple[LocalBinding, httpx.AsyncClient, httpx.Response]] = {}
        readers: dict[str, asyncio.Task] = {}
        refused: set[str] = set()

        async def close(key: str) -> None:
            task = readers.pop(key, None)
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
            item = streams.pop(key, None)
            if item is not None:
                _, upstream_client, response = item
                await response.aclose()
                await upstream_client.aclose()

        async def open_stream(binding: LocalBinding) -> bool:
            upstream_client = httpx.AsyncClient(
                timeout=httpx.Timeout(5, read=None), follow_redirects=False, trust_env=False
            )
            response = None
            try:
                local_binding(settings, binding=binding)
                cred_secret = binding.credential.get_secret_value()
                stream_trace_id = (
                    trace_id if cred_secret not in trace_id else normalize_trace_id(None)
                )
                async with asyncio.timeout(5):
                    response = await upstream_client.send(
                        upstream_client.build_request(
                            "POST",
                            binding.server_url + AVAILABILITY_PATH,
                            headers={
                                "Authorization": f"Bearer {cred_secret}",
                                "Origin": binding.server_url,
                                "X-Request-Id": stream_trace_id,
                                "X-Trace-Id": stream_trace_id,
                            },
                        ),
                        stream=True,
                    )
                response.raise_for_status()
                streams[binding.connection_id] = (binding, upstream_client, response)
                return True
            except (ValueError, OSError):
                refused.add(binding.connection_id)
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code not in (502, 503, 504):
                    refused.add(binding.connection_id)
            except (httpx.HTTPError, TimeoutError):
                pass
            except BaseException:
                with anyio.CancelScope(shield=True):
                    if response is not None:
                        await response.aclose()
                    await upstream_client.aclose()
                raise
            with anyio.CancelScope(shield=True):
                if response is not None:
                    await response.aclose()
                await upstream_client.aclose()
            return False

        async def read_stream(response: httpx.Response) -> None:
            try:
                async for _ in response.aiter_bytes():
                    pass
            except httpx.HTTPError:
                pass

        async def cleanup() -> None:
            with anyio.CancelScope(shield=True):
                for key in list(streams):
                    await close(key)

        try:
            for binding in initial:
                await open_stream(binding)
            if not streams:
                raise HTTPException(503, "Selected computer availability is unavailable")
        except BaseException:
            await cleanup()
            raise

        class AvailabilityStream(StreamingResponse):
            async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
                try:
                    await super().__call__(scope, receive, send)
                finally:
                    # Also retire upstream if the downstream dies while sending
                    # headers, before the body iterator has ever been entered.
                    await cleanup()

        async def events() -> AsyncIterator[bytes]:
            try:
                while True:
                    try:
                        current = selected_bindings(settings)
                    except (ValueError, OSError):
                        return
                    for key, (binding, _, response) in list(streams.items()):
                        try:
                            if binding not in current:
                                raise ValueError("binding removed")
                            local_binding(settings, binding=binding)
                        except (ValueError, OSError):
                            refused.add(key)
                            await close(key)
                            continue
                        if key not in readers:
                            readers[key] = asyncio.create_task(read_stream(response))
                        elif readers[key].done():
                            await close(key)
                    for binding in current:
                        if (
                            binding.connection_id not in streams
                            and binding.connection_id not in refused
                        ):
                            await open_stream(binding)
                    if not streams:
                        return
                    yield b": presence\n\n"
                    await asyncio.sleep(1)
            finally:
                await cleanup()

        return AvailabilityStream(
            events(),
            media_type="text/event-stream",
            headers={
                "Cache-Control": "no-store",
                "X-Request-Id": trace_id,
                "X-Trace-Id": trace_id,
            },
        )

    @app.get("/api/v1/health", response_model=None)
    def health(request: Request) -> JSONResponse:
        trace_id = normalize_trace_id(_inbound_correlation_id(request, settings=settings))
        token = request_id_var.set(trace_id)
        try:
            pairs = list(request.query_params.multi_items())
            local = pairs == [("readiness", "local")]
            exact = len(pairs) == 1 and pairs[0][0] == "connection_id" and bool(pairs[0][1])
            if pairs and not local and not exact:
                raise HTTPException(400, "Unknown readiness mode")
            try:
                status, body = connection_health(
                    settings,
                    local=local,
                    connection_id=request.query_params.get("connection_id") if exact else None,
                )
            except (ValueError, OSError, httpx.HTTPError):
                raise HTTPException(503, "Selected computer connection needs attention") from None
            return JSONResponse(
                body,
                status_code=status,
                headers={"X-Request-Id": trace_id, "X-Trace-Id": trace_id},
            )
        finally:
            request_id_var.reset(token)

    mount_catalogue(app, settings)
    _mount_ui(app, settings)
    return app
