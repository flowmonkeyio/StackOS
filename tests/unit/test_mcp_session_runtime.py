"""The app lifespan owns lazy MCP startup, even when the first caller goes away."""

import asyncio
from contextlib import asynccontextmanager
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager

from stackos.mcp.server import _LazyMCPSessionRuntime


@pytest.mark.parametrize("shutdown_during_startup", [False, True])
async def test_cancel_first_request_during_manager_startup(monkeypatch, shutdown_during_startup):
    app = FastAPI()
    runtime = _LazyMCPSessionRuntime(app, Mock(), Mock())
    entering = asyncio.Event()
    release = asyncio.Event()
    runners = []
    original_run = StreamableHTTPSessionManager.run

    @asynccontextmanager
    async def paused_run(manager):
        runners.append(asyncio.current_task())
        entering.set()
        await release.wait()
        async with original_run(manager):
            yield

    monkeypatch.setattr(StreamableHTTPSessionManager, "run", paused_run)
    runtime.open_lifespan()
    first = asyncio.create_task(runtime.ensure_manager())
    await entering.wait()
    first.cancel()
    with pytest.raises(asyncio.CancelledError):
        await first

    if not shutdown_during_startup:
        release.set()
        a, b = await asyncio.gather(runtime.ensure_manager(), runtime.ensure_manager())
        assert a is b is app.state.mcp_session_manager
    await runtime.close_lifespan()
    assert len(runners) == 1
    assert runners[0].done()
    assert app.state.mcp_session_manager is None


async def test_failed_manager_startup_can_retry(monkeypatch):
    app = FastAPI()
    runtime = _LazyMCPSessionRuntime(app, Mock(), Mock())

    @asynccontextmanager
    async def failing_run(manager):
        raise RuntimeError("startup failed")
        yield

    runtime.open_lifespan()
    with monkeypatch.context() as patch:
        patch.setattr(StreamableHTTPSessionManager, "run", failing_run)
        with pytest.raises(RuntimeError, match="startup failed"):
            await runtime.ensure_manager()
    assert await runtime.ensure_manager() is app.state.mcp_session_manager
    await runtime.close_lifespan()
