"""MCP ``sitemap.fetch`` happy-path + validation tests."""

from __future__ import annotations

import pytest
from stackos_connectors.connectors.sitemap.integration import (
    SitemapEntry,
    SitemapFetchError,
    SitemapFetchResult,
)

from .conftest import MCPClient


@pytest.fixture(autouse=True)
def _stub_sitemap_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the helper with a deterministic stub.

    Real sitemap fetches against arbitrary external hosts are out of
    scope for an MCP wire-shape test; the helper itself has its own
    pytest-httpx unit tests.
    """

    async def _fake_fetch(
        urls: list[str],
        *,
        client: object | None = None,
        timeout_s: float = 15.0,
        max_index_depth: int = 2,
        max_entries: int = 5_000,
    ) -> SitemapFetchResult:
        entries: list[SitemapEntry] = []
        errors: list[SitemapFetchError] = []
        for u in urls:
            if "broken" in u:
                errors.append(SitemapFetchError(url=u, error="HTTP 404"))
                continue
            entries.append(
                SitemapEntry(
                    url=f"{u.rstrip('/')}/post-1",
                    lastmod="2026-02-01",
                    source_sitemap=u,
                )
            )
        return SitemapFetchResult(entries=entries, errors=errors)

    import stackos_connectors.connectors.sitemap.integration as helper_module

    import stackos.mcp.tools.sitemap as tool_module

    monkeypatch.setattr(helper_module, "fetch_sitemap_entries", _fake_fetch)
    monkeypatch.setattr(tool_module, "fetch_sitemap_entries", _fake_fetch)


def test_sitemap_fetch_returns_entries_and_errors(mcp_client: MCPClient) -> None:
    request = {
        "urls": [
            "https://good.example/sitemap.xml",
            "https://broken.example/sitemap.xml",
        ],
        "max_entries": 200,
    }
    payload = mcp_client.call_tool_structured("sitemap.fetch", {**request, "response_mode": "raw"})
    assert len(payload["entries"]) == 1
    assert payload["entries"][0]["url"].endswith("/post-1")
    assert payload["entries"][0]["lastmod"] == "2026-02-01"
    assert payload["entries"][0]["source_sitemap"] == ("https://good.example/sitemap.xml")
    assert len(payload["errors"]) == 1
    assert payload["errors"][0]["url"] == "https://broken.example/sitemap.xml"
    assert payload["errors"][0]["error"] == "HTTP 404"
    compact = mcp_client.call_tool_structured("sitemap.fetch", request)["data"]
    assert compact == {**payload, "entries_count": 1, "errors_count": 1}


def test_sitemap_compact_bounds_complete_rows_and_keeps_partial_failures(
    mcp_client: MCPClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def large_result(*args, **kwargs):
        return SitemapFetchResult(
            entries=[SitemapEntry(url=f"https://good.example/{index}") for index in range(26)],
            errors=[
                SitemapFetchError(url="https://broken.example/", error="HTTP 404"),
                SitemapFetchError(url="https://long.example/" + "x" * 10000, error="HTTP 503"),
            ],
        )

    monkeypatch.setattr("stackos.mcp.tools.sitemap.fetch_sitemap_entries", large_result)
    request = {"urls": ["https://good.example/index.xml"]}
    compact = mcp_client.call_tool_structured("sitemap.fetch", request)["data"]
    assert len(compact["entries"]) == 25
    assert compact["entries_count"] == 26
    assert compact["entries_truncated"] is True
    assert compact["errors"] == [{"url": "https://broken.example/", "error": "HTTP 404"}]
    assert compact["errors_count"] == 2
    assert compact["errors_truncated"] is True
    assert "response_mode=raw" in compact["recovery"]
    raw = mcp_client.call_tool_structured("sitemap.fetch", {**request, "response_mode": "raw"})
    assert compact["entries"] == raw["entries"][:25]
    assert len(raw["entries"]) == 26 and len(raw["errors"]) == 2


def test_sitemap_fetch_rejects_empty_url_list(mcp_client: MCPClient) -> None:
    """Empty list violates the min_length=1 contract."""
    error = mcp_client.call_tool_error("sitemap.fetch", {"urls": []})
    assert error.get("code") == -32602, error
