"""MCP tool registration and compatibility re-exports for ``sitemap`` operations."""

from __future__ import annotations

from stackos_connectors.connectors.sitemap.integration import fetch_sitemap_entries

from stackos.mcp.server import ToolRegistry
from stackos.operations.handlers.sitemap import (
    SitemapEntryOut,
    SitemapErrorOut,
    SitemapFetchInput,
    SitemapFetchOutput,
    _entry_to_wire,
    _error_to_wire,
    _sitemap_fetch,
)


def register(registry: ToolRegistry) -> None:
    """Register every ``sitemap.*`` tool."""
    from stackos.operations.adapters.mcp import register_mcp_operation_names

    register_mcp_operation_names(registry, ("sitemap.fetch",))


__all__ = [
    "SitemapEntryOut",
    "SitemapErrorOut",
    "SitemapFetchInput",
    "SitemapFetchOutput",
    "_entry_to_wire",
    "_error_to_wire",
    "_sitemap_fetch",
    "fetch_sitemap_entries",
    "register",
]
