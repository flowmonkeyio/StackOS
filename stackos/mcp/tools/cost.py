"""MCP tool registration and compatibility re-exports for ``cost`` operations."""

from __future__ import annotations

from stackos.mcp.server import ToolRegistry
from stackos.operations.handlers.cost import (
    CostQueryAllInput,
    CostQueryProjectInput,
    _cost_query_all,
    _cost_query_project,
)


def register(registry: ToolRegistry) -> None:
    """Register cost.* tools."""
    from stackos.operations.adapters.mcp import register_mcp_operation_names

    register_mcp_operation_names(registry, ("cost.queryProject", "cost.queryAll"))


__all__ = [
    "CostQueryAllInput",
    "CostQueryProjectInput",
    "_cost_query_all",
    "_cost_query_project",
    "register",
]
