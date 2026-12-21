"""Host account-probe routing to native clients and explicit host compositions."""

from __future__ import annotations

from importlib import import_module
from typing import Any

_INTEGRATION_SPECS: dict[str, tuple[str, str]] = {
    "aignc": ("stackos_connectors.connectors.aignc.integration", "AigncIntegration"),
    "dataforseo": ("stackos_connectors.connectors.dataforseo.integration", "DataForSeoIntegration"),
    "alibaba-wan": (
        "stackos_connectors.connectors.alibaba_wan.integration",
        "AlibabaWanIntegration",
    ),
    "serper": ("stackos_connectors.connectors.serper.integration", "SerperIntegration"),
    "shopify": ("stackos_connectors.connectors.shopify.integration", "ShopifyIntegration"),
    "firecrawl": ("stackos_connectors.connectors.firecrawl.integration", "FirecrawlIntegration"),
    "ftp": ("stackos_connectors.connectors.ftp.integration", "FtpIntegration"),
    "aws-s3": ("stackos_connectors.connectors.aws_s3.integration", "S3Integration"),
    "cloudflare": ("stackos_connectors.connectors.cloudflare.integration", "CloudflareIntegration"),
    "openai-images": (
        "stackos_connectors.connectors.openai_images.integration",
        "OpenAIImagesIntegration",
    ),
    "xai-imagine": (
        "stackos_connectors.connectors.xai_imagine.integration",
        "XAIImagineIntegration",
    ),
    "reve": ("stackos_connectors.connectors.reve.integration", "ReveImagesIntegration"),
    "google-gemini-image": (
        "stackos_connectors.connectors.google_gemini_image.integration",
        "GoogleGeminiImageIntegration",
    ),
    "google-veo": ("stackos_connectors.connectors.google_veo.integration", "GoogleVeoIntegration"),
    "ideogram": (
        "stackos_connectors.connectors.ideogram.integration",
        "IdeogramImagesIntegration",
    ),
    "kling": ("stackos_connectors.connectors.kling_video.integration", "KlingVideoIntegration"),
    "linear": ("stackos_connectors.connectors.linear.integration", "LinearIntegration"),
    "byteplus-ark": ("stackos_connectors.shared.byteplus.ark", "BytePlusArkIntegration"),
    "openrouter": ("stackos_connectors.connectors.openrouter.integration", "OpenRouterIntegration"),
    "reddit": ("stackos_connectors.connectors.reddit.integration", "RedditIntegration"),
    "google-paa": ("stackos.integrations.google_paa", "GooglePaaIntegration"),
    "jina": ("stackos_connectors.connectors.jina.integration", "JinaReaderIntegration"),
    "ahrefs": ("stackos_connectors.connectors.ahrefs.integration", "AhrefsIntegration"),
    "google-search-console": (
        "stackos_connectors.connectors.google_search_console.integration",
        "GoogleSearchConsoleIntegration",
    ),
    "google-indexing": (
        "stackos_connectors.connectors.google_indexing.integration",
        "GoogleIndexingIntegration",
    ),
    "google-analytics": (
        "stackos_connectors.connectors.google_analytics.integration",
        "GoogleAnalyticsIntegration",
    ),
    "google-tag-manager": (
        "stackos_connectors.connectors.google_tag_manager.integration",
        "GoogleTagManagerIntegration",
    ),
    "hubspot": ("stackos_connectors.connectors.hubspot.integration", "HubSpotIntegration"),
    "pipedrive": ("stackos_connectors.connectors.pipedrive.integration", "PipedriveIntegration"),
    "quickbooks-online": (
        "stackos_connectors.connectors.quickbooks_online.integration",
        "QuickBooksIntegration",
    ),
    "salesloft": ("stackos_connectors.connectors.salesloft.integration", "SalesloftIntegration"),
    "wordpress": ("stackos_connectors.connectors.wordpress.integration", "WordPressIntegration"),
    "ghost": ("stackos_connectors.connectors.ghost.integration", "GhostIntegration"),
    "trackbooth": ("stackos_connectors.connectors.trackbooth.integration", "TrackboothIntegration"),
    "slack-bot": ("stackos_connectors.connectors.slack_bot.integration", "SlackBotIntegration"),
    "smtp": ("stackos_connectors.connectors.smtp.integration", "SmtpIntegration"),
    "imap": ("stackos_connectors.connectors.imap.integration", "ImapIntegration"),
    "stripe": ("stackos_connectors.connectors.stripe.integration", "StripeIntegration"),
}

_LOADED_INTEGRATIONS: dict[str, type[Any]] = {}


def _load_integration(kind: str) -> type[Any] | None:
    if "REGISTRY" in globals():
        return globals()["REGISTRY"].get(kind)
    cached = _LOADED_INTEGRATIONS.get(kind)
    if cached is not None:
        return cached
    spec = _INTEGRATION_SPECS.get(kind)
    if spec is None:
        return None
    module_name, attr_name = spec
    cls: type[Any] = getattr(import_module(module_name), attr_name)
    _LOADED_INTEGRATIONS[kind] = cls
    return cls


def integration_class_for(kind: str) -> type[Any] | None:
    """Return the existing account-probe implementation for a provider key."""
    return _load_integration(kind)


def __getattr__(name: str) -> Any:
    if name == "REGISTRY":
        registry = {kind: _load_integration(kind) for kind in _INTEGRATION_SPECS}
        globals()["REGISTRY"] = registry
        return registry
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = ["REGISTRY", "integration_class_for"]
