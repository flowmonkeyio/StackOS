"""Local MCP host registration lifecycle."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .bridge import MCP_SERVER_NAME, resolve_bridge_command, token_preflight
    from .result import AgentRunResult, HostMcpResult
    from .service import (
        HostMcpAggregate,
        inspect_all,
        inspect_host,
        register_host,
        remove_all,
        remove_host,
        repair_all,
        run_agent,
    )

_LAZY_EXPORTS: dict[str, str] = {
    "MCP_SERVER_NAME": "stackos.host_mcp.bridge",
    "resolve_bridge_command": "stackos.host_mcp.bridge",
    "token_preflight": "stackos.host_mcp.bridge",
    "AgentRunResult": "stackos.host_mcp.result",
    "HostMcpResult": "stackos.host_mcp.result",
    "HostMcpAggregate": "stackos.host_mcp.service",
    "inspect_all": "stackos.host_mcp.service",
    "inspect_host": "stackos.host_mcp.service",
    "register_host": "stackos.host_mcp.service",
    "remove_all": "stackos.host_mcp.service",
    "remove_host": "stackos.host_mcp.service",
    "repair_all": "stackos.host_mcp.service",
    "run_agent": "stackos.host_mcp.service",
}


def __getattr__(name: str) -> Any:
    try:
        module_name = _LAZY_EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


__all__ = [
    "MCP_SERVER_NAME",
    "AgentRunResult",
    "HostMcpAggregate",
    "HostMcpResult",
    "inspect_all",
    "inspect_host",
    "register_host",
    "remove_all",
    "remove_host",
    "repair_all",
    "resolve_bridge_command",
    "run_agent",
    "token_preflight",
]
