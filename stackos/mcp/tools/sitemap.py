"""``sitemap.*`` — daemon helper for URL discovery.

Agents can use ``sitemap.fetch`` to inspect one or more sitemap URLs and then
decide which plugin resource records, learnings, or external actions should be
created. The tool is read-shaped: it never writes project state and carries no
workflow decisions.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict, Field

from stackos.mcp.context import MCPContext
from stackos.mcp.contract import MCPInput
from stackos.mcp.server import ToolRegistry
from stackos.mcp.streaming import ProgressEmitter

if TYPE_CHECKING:
    from stackos_connectors.connectors.sitemap.integration import (
        SitemapEntry,
        SitemapFetchError,
    )

DEFAULT_TIMEOUT_S = 15.0
MAX_INDEX_DEPTH = 2
MAX_ENTRIES_PER_FETCH = 5000


def __getattr__(name: str) -> Any:
    if name == "httpx":
        import httpx as _httpx

        globals()[name] = _httpx
        return _httpx
    if name in {"SitemapEntry", "SitemapFetchError", "fetch_sitemap_entries"}:
        from stackos_connectors.connectors import sitemap as _sm
        from stackos_connectors.connectors.sitemap import integration as _sm_int

        _ = _sm
        value = getattr(_sm_int, name)
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _sym(name: str) -> Any:
    return getattr(sys.modules[__name__], name)


# ---------------------------------------------------------------------------
# Inputs / outputs.
# ---------------------------------------------------------------------------


class SitemapFetchInput(MCPInput):
    """Pass one or more sitemap URLs; receive parsed entries."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "urls": [
                    "https://example.com/sitemap.xml",
                    "https://other-competitor.com/sitemap.xml",
                ],
                "max_entries": 500,
            }
        },
    )

    urls: list[str] = Field(min_length=1, max_length=20)
    timeout_s: float = Field(default=DEFAULT_TIMEOUT_S, gt=0, le=60)
    max_index_depth: int = Field(default=MAX_INDEX_DEPTH, ge=0, le=4)
    max_entries: int = Field(default=MAX_ENTRIES_PER_FETCH, ge=1, le=20_000)


class SitemapEntryOut(BaseModel):
    """Wire-shape for one sitemap entry."""

    url: str
    lastmod: str | None = None
    changefreq: str | None = None
    priority: str | None = None
    source_sitemap: str | None = None


class SitemapErrorOut(BaseModel):
    """Wire-shape for a per-URL fetch failure."""

    url: str
    error: str


class SitemapFetchOutput(BaseModel):
    """Aggregate read result: entries plus per-source errors."""

    entries: list[SitemapEntryOut]
    errors: list[SitemapErrorOut]


# ---------------------------------------------------------------------------
# Conversion helpers.
# ---------------------------------------------------------------------------


def _entry_to_wire(entry: SitemapEntry) -> SitemapEntryOut:
    return SitemapEntryOut(
        url=entry.url,
        lastmod=entry.lastmod,
        changefreq=entry.changefreq,
        priority=entry.priority,
        source_sitemap=entry.source_sitemap,
    )


def _error_to_wire(err: SitemapFetchError) -> SitemapErrorOut:
    return SitemapErrorOut(url=err.url, error=err.error)


# ---------------------------------------------------------------------------
# Handler.
# ---------------------------------------------------------------------------


async def _sitemap_fetch(
    payload: SitemapFetchInput,
    _ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> SitemapFetchOutput:
    """Fetch every input URL, recurse into sitemap-indexes, return entries."""
    httpx_mod = _sym("httpx")
    async with httpx_mod.AsyncClient(
        timeout=payload.timeout_s,
        follow_redirects=True,
    ) as client:
        result = await _sym("fetch_sitemap_entries")(
            payload.urls,
            client=client,
            timeout_s=payload.timeout_s,
            max_index_depth=payload.max_index_depth,
            max_entries=payload.max_entries,
        )
    return SitemapFetchOutput(
        entries=[_entry_to_wire(e) for e in result.entries],
        errors=[_error_to_wire(err) for err in result.errors],
    )


# ---------------------------------------------------------------------------
# Registration.
# ---------------------------------------------------------------------------


def register(registry: ToolRegistry) -> None:
    """Register every ``sitemap.*`` tool."""
    from stackos.operations.adapters.mcp import register_mcp_operation_names

    register_mcp_operation_names(registry, ("sitemap.fetch",))


__all__ = ["register"]
