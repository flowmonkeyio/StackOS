"""MCP tool registration and compatibility re-exports for ``meta`` operations."""

from __future__ import annotations

from stackos.mcp.server import ToolRegistry
from stackos.operations.handlers.meta import (
    MetaEnumsInput,
    _meta_enums,
)


def register(registry: ToolRegistry) -> None:
    """Register every ``meta.*`` tool."""
    from stackos.operations.adapters.mcp import register_mcp_operation_names

    register_mcp_operation_names(registry, ("meta.enums",))


__all__ = [
    "MetaEnumsInput",
    "_meta_enums",
    "register",
]
