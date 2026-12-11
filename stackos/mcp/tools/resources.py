"""MCP tool registration and compatibility re-exports for ``resources`` operations."""

from __future__ import annotations

from stackos.mcp.server import ToolRegistry
from stackos.operations.handlers.resources import (
    ResourceGetInput,
    ResourceQueryInput,
    ResourceUpsertInput,
    _resource_get,
    _resource_query,
    _resource_upsert,
)


def register(registry: ToolRegistry) -> None:
    from stackos.operations.adapters.mcp import register_mcp_operation_names

    register_mcp_operation_names(
        registry,
        ("resource.get", "resource.query", "resource.upsert"),
    )


__all__ = [
    "ResourceGetInput",
    "ResourceQueryInput",
    "ResourceUpsertInput",
    "_resource_get",
    "_resource_query",
    "_resource_upsert",
    "register",
]
