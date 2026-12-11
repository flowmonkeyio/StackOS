"""MCP tool registration and compatibility re-exports for ``guides`` operations."""

from __future__ import annotations

from stackos.mcp.server import ToolRegistry
from stackos.operations.handlers.guides import (
    GETTING_STARTED_GUIDE_URL,
    GETTING_STARTED_MARKDOWN_URL,
    GettingStartedGuideInput,
    GettingStartedGuideOutput,
)


def register(registry: ToolRegistry) -> None:
    """Register public guide retrieval operations."""
    from stackos.operations.adapters.mcp import register_mcp_operation_names

    register_mcp_operation_names(registry, ("guide.gettingStarted",))


__all__ = [
    "GETTING_STARTED_GUIDE_URL",
    "GETTING_STARTED_MARKDOWN_URL",
    "GettingStartedGuideInput",
    "GettingStartedGuideOutput",
    "register",
]
