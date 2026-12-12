"""MCP server composition and Streamable HTTP mount.

Tool contracts and wire schemas live in ``tool_registry``. Dispatch scope,
grants, idempotency, and error handling live in ``dispatcher``. This module
owns the low-level server, FastAPI lifespan integration, and ASGI routes.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import mcp.types as mcp_types
from fastapi import FastAPI
from mcp.server.context import ServerRequestContext
from mcp.server.lowlevel.server import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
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
    server = build_server(registry, dispatcher)

    app.state.mcp_server = server
    app.state.mcp_registry = registry
    app.state.mcp_dispatcher = dispatcher
    app.state.operation_registry = operation_registry

    session_manager = StreamableHTTPSessionManager(
        app=server,
        stateless=True,
        json_response=True,
    )
    app.state.mcp_session_manager = session_manager

    existing_lifespan = app.router.lifespan_context

    @asynccontextmanager
    async def _wrapped_lifespan(fastapi_app: FastAPI) -> AsyncIterator[None]:
        async with AsyncExitStack() as stack:
            await stack.enter_async_context(existing_lifespan(fastapi_app))
            await stack.enter_async_context(session_manager.run())
            yield

    app.router.lifespan_context = _wrapped_lifespan

    class _MCPASGIApp:
        """Class wrapper so Starlette treats the endpoint as a raw ASGI app."""

        def __init__(self, manager: StreamableHTTPSessionManager) -> None:
            self._manager = manager

        async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
            await self._manager.handle_request(scope, receive, send)

    asgi_app = _MCPASGIApp(session_manager)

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
