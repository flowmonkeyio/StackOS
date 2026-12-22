"""MCP server composition and Streamable HTTP mount.

Tool contracts and wire schemas live in ``tool_registry``. Dispatch scope,
grants, idempotency, and error handling live in ``dispatcher``. This module
owns the low-level server, FastAPI lifespan integration, and ASGI routes.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI
from starlette.types import Receive, Scope, Send

from stackos import __version__
from stackos.logging import get_logger
from stackos.mcp.dispatcher import MCPDispatcher
from stackos.mcp.tool_registry import (
    ToolRegistry,
    ToolSpec,
    _to_tool,
    assert_envelope_discipline,
)

if TYPE_CHECKING:
    import mcp.types as mcp_types
    from mcp.server.context import ServerRequestContext
    from mcp.server.lowlevel.server import Server
    from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

_log = get_logger(__name__)

STACKOS_MCP_INSTRUCTIONS = (
    "StackOS agent bridge — use workspace.startSession once for a selected folder. "
    "Bound sessions inject the current `project_id`, so omit injected fields. "
    "For global work start with global_session=true and pass project_id on each "
    "scoped call (inside arguments for toolbox.call). Use workspace.resolve for "
    "diagnostics. Find unknown names with operation.list (surface=mcp, mode=grouped) "
    "through toolbox.call. Describe related exact names together and reuse their schemas. "
    "For step grants pass outer run_id. The bridge resolves run_token. "
    "Direct daemon clients supply their own scope and required tokens. "
    "Inspect returned status, refs and recovery hints before any retry."
)


@asynccontextmanager
async def _mcp_lifespan(_server: Server[dict[str, Any]]) -> AsyncIterator[dict[str, Any]]:
    """Provide the low-level server lifespan context for each transport session."""
    _log.info("mcp.server.lifespan.start")
    try:
        yield {}
    finally:
        _log.info("mcp.server.lifespan.stop")


def build_server(registry: ToolRegistry, dispatcher: MCPDispatcher) -> Server[dict[str, Any]]:
    """Construct the low-level server with list-tools and call-tool wiring."""
    import mcp.types as mcp_types
    from mcp.server.lowlevel.server import Server

    async def _handle_list_tools(
        _ctx: ServerRequestContext[dict[str, Any], Any],
        _params: mcp_types.PaginatedRequestParams | None,
    ) -> mcp_types.ListToolsResult:  # pragma: no cover - covered by integration tests
        return mcp_types.ListToolsResult(tools=[_to_tool(spec) for spec in registry.all()])

    async def _handle_call_tool(
        ctx: ServerRequestContext[dict[str, Any], Any],
        params: mcp_types.CallToolRequestParams,
    ) -> mcp_types.CallToolResult:
        result = await dispatcher.dispatch(
            params.name,
            params.arguments,
            request_context=ctx,
        )
        structured = result.payload["error"] if result.is_error else result.payload
        text = json.dumps(structured, default=str)
        return mcp_types.CallToolResult(
            content=[mcp_types.TextContent(type="text", text=text)],
            structured_content=structured,
            is_error=result.is_error,
        )

    return Server[dict[str, Any]](
        name="stackos",
        version=__version__,
        instructions=STACKOS_MCP_INSTRUCTIONS,
        lifespan=_mcp_lifespan,
        on_list_tools=_handle_list_tools,
        on_call_tool=_handle_call_tool,
    )


class _LazyMCPSessionRuntime:
    """Defer importing and starting the MCP HTTP SDK/cryptography stack until first /mcp call."""

    def __init__(self, app: FastAPI, registry: ToolRegistry, dispatcher: MCPDispatcher) -> None:
        self._app = app
        self._registry = registry
        self._dispatcher = dispatcher
        self._stop_event: asyncio.Event | None = None
        self._runner_task: asyncio.Task[None] | None = None
        self._ready: asyncio.Future[StreamableHTTPSessionManager] | None = None

    def open_lifespan(self) -> None:
        self._stop_event = asyncio.Event()

    async def close_lifespan(self) -> None:
        stop, task, ready = self._stop_event, self._runner_task, self._ready
        self._stop_event = None
        self._runner_task = None
        self._ready = None
        self._app.state.mcp_session_manager = None
        if task is None or stop is None:
            return
        if ready is not None and not ready.done():
            ready.cancel()
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        else:
            stop.set()
            await task

    async def ensure_manager(self) -> StreamableHTTPSessionManager:
        stop = self._stop_event
        if stop is None:
            raise RuntimeError("Task group is not initialized. Make sure to use run().")
        # Publish the lifespan-owned runner before the first await. Concurrent
        # requests share its readiness future and can cancel their own wait.
        ready = self._ready
        if ready is None:
            from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

            server = getattr(self._app.state, "mcp_server", None)
            if server is None:
                server = build_server(self._registry, self._dispatcher)
                self._app.state.mcp_server = server
            manager = StreamableHTTPSessionManager(
                app=server,
                stateless=True,
                json_response=True,
            )
            ready = asyncio.get_running_loop().create_future()
            self._ready = ready

            async def _runner() -> None:
                try:
                    async with manager.run():
                        self._app.state.mcp_session_manager = manager
                        ready.set_result(manager)
                        await stop.wait()
                except BaseException as exc:
                    if ready.done():
                        raise
                    self._ready = None
                    ready.set_exception(exc)
                    ready.exception()  # The last waiting request may already have gone away.

            self._runner_task = asyncio.create_task(_runner(), name="stackos-mcp-session-manager")
        manager = await asyncio.shield(ready)
        if stop is not self._stop_event:
            raise RuntimeError("MCP session manager stopped during startup.")
        return manager


def register_mcp(app: FastAPI) -> None:
    """Build and mount the MCP Streamable HTTP transport at ``/mcp``."""
    from stackos.mcp.tools import register_all
    from stackos.operations.registry import build_operation_registry

    operation_registry = build_operation_registry()
    registry = ToolRegistry()
    register_all(registry, operation_registry=operation_registry)
    assert_envelope_discipline(registry)
    _log.info("mcp.server.registered", tool_count=len(registry))

    def _engine_resolver() -> Any:
        engine = getattr(app.state, "engine", None)
        if engine is None:  # pragma: no cover - only hit if lifespan did not run
            raise RuntimeError("MCP engine not initialised on app.state")
        return engine

    def _settings_resolver() -> Any:
        settings = getattr(app.state, "settings", None)
        if settings is None:  # pragma: no cover - lifespan did not finish
            raise RuntimeError("settings not initialised on app.state")
        return settings

    dispatcher = MCPDispatcher(
        registry,
        _engine_resolver,
        _settings_resolver,
        operation_registry=operation_registry,
        services_resolver=lambda: getattr(app.state, "operation_services", {}),
    )

    app.state.mcp_server = None
    app.state.mcp_registry = registry
    app.state.mcp_dispatcher = dispatcher
    app.state.operation_registry = operation_registry
    app.state.mcp_session_manager = None

    mcp_runtime = _LazyMCPSessionRuntime(app, registry, dispatcher)
    existing_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def _wrapped_lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
        async with existing_lifespan(fastapi_app):
            mcp_runtime.open_lifespan()
            try:
                yield
            finally:
                await mcp_runtime.close_lifespan()

    app.router.lifespan_context = _wrapped_lifespan

    class _MCPASGIApp:
        """Class wrapper so Starlette treats the endpoint as a raw ASGI app."""

        def __init__(self, runtime: _LazyMCPSessionRuntime) -> None:
            self._runtime = runtime

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            manager = await self._runtime.ensure_manager()
            await manager.handle_request(scope, receive, send)

    asgi_app = _MCPASGIApp(mcp_runtime)

    from starlette.routing import Route

    app.router.routes.append(
        Route(
            "/mcp",
            asgi_app,
            methods=["GET", "POST", "DELETE", "OPTIONS"],
        )
    )
    app.mount("/mcp", asgi_app)


__all__ = [
    "MCPDispatcher",
    "ToolRegistry",
    "ToolSpec",
    "assert_envelope_discipline",
    "build_server",
    "register_mcp",
]
