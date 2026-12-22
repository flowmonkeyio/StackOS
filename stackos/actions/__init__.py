"""StackOS generic action execution foundation."""

from __future__ import annotations

from collections.abc import Callable
from importlib import import_module
from typing import TYPE_CHECKING, Any

from stackos.actions.connectors import (
    DEFAULT_ACTION_CONNECTORS,
    ActionConnector,
    ActionConnectorError,
    ActionConnectorRegistry,
    ActionConnectorRequest,
    ActionConnectorResult,
    ActionValidationIssue,
)
from stackos.actions.repository.schema import (
    ActionCallAuditOut,
    ActionCallOut,
    ActionDescribeOut,
    ActionExecutionOut,
    ActionValidationOut,
)

if TYPE_CHECKING:
    from stackos.action_availability import (
        ActionAvailabilityOut,
        ActionExposureOut,
        build_action_availability,
        build_action_exposure,
    )
    from stackos.actions.manifest import (
        ACTION_MANIFEST_SCHEMA_VERSION,
        ExecutableActionManifest,
        parse_action_manifest,
    )
    from stackos.actions.repository import ActionRepository

_LAZY_MODULE_EXPORTS: dict[str, tuple[str, str]] = {
    "ACTION_MANIFEST_SCHEMA_VERSION": (
        "stackos.actions.manifest",
        "ACTION_MANIFEST_SCHEMA_VERSION",
    ),
    "ActionAvailabilityOut": ("stackos.action_availability", "ActionAvailabilityOut"),
    "ActionExposureOut": ("stackos.action_availability", "ActionExposureOut"),
    "ActionRepository": ("stackos.actions.repository", "ActionRepository"),
    "ExecutableActionManifest": ("stackos.actions.manifest", "ExecutableActionManifest"),
    "build_action_availability": ("stackos.action_availability", "build_action_availability"),
    "build_action_exposure": ("stackos.action_availability", "build_action_exposure"),
    "parse_action_manifest": ("stackos.actions.manifest", "parse_action_manifest"),
}

_CONNECTOR_EXPORTS: dict[str, tuple[str, str]] = {
    "AhrefsActionConnector": ("stackos.actions.ahrefs", "AhrefsActionConnector"),
    "AigncActionConnector": ("stackos.actions.aignc", "AigncActionConnector"),
    "AlibabaWanVideoActionConnector": (
        "stackos.actions.alibaba_wan",
        "AlibabaWanVideoActionConnector",
    ),
    "BrandingActionConnector": ("stackos.actions.branding", "BrandingActionConnector"),
    "BytePlusSeedanceVideoActionConnector": (
        "stackos.actions.byteplus_seedance",
        "BytePlusSeedanceVideoActionConnector",
    ),
    "BytePlusSeedreamImageActionConnector": (
        "stackos.actions.byteplus_seedream",
        "BytePlusSeedreamImageActionConnector",
    ),
    "CFOBoothActionConnector": ("stackos.actions.cfobooth", "CFOBoothActionConnector"),
    "ElevenLabsActionConnector": ("stackos.actions.elevenlabs", "ElevenLabsActionConnector"),
    "GoogleGeminiImageActionConnector": (
        "stackos.actions.google_gemini_image",
        "GoogleGeminiImageActionConnector",
    ),
    "GoogleVeoVideoActionConnector": (
        "stackos.actions.google_veo",
        "GoogleVeoVideoActionConnector",
    ),
    "HttpActionConnector": ("stackos.actions.http", "HttpActionConnector"),
    "HubSpotActionConnector": ("stackos.actions.hubspot", "HubSpotActionConnector"),
    "IdeogramImagesActionConnector": (
        "stackos.actions.ideogram_images",
        "IdeogramImagesActionConnector",
    ),
    "ImapActionConnector": ("stackos.actions.imap", "ImapActionConnector"),
    "KlingVideoActionConnector": ("stackos.actions.kling_video", "KlingVideoActionConnector"),
    "LinearActionConnector": ("stackos.actions.linear", "LinearActionConnector"),
    "MockProviderActionConnector": (
        "stackos.actions.mock_provider",
        "MockProviderActionConnector",
    ),
    "OpenAIImagesActionConnector": (
        "stackos.actions.openai_images",
        "OpenAIImagesActionConnector",
    ),
    "PackageActionConnector": ("stackos.actions.package_bridge", "PackageActionConnector"),
    "ReveImagesActionConnector": ("stackos.actions.reve_images", "ReveImagesActionConnector"),
    "ShopifyActionConnector": ("stackos.actions.shopify", "ShopifyActionConnector"),
    "SlackBotActionConnector": ("stackos.actions.slack_bot", "SlackBotActionConnector"),
    "SmtpActionConnector": ("stackos.actions.smtp", "SmtpActionConnector"),
    "StripeActionConnector": ("stackos.actions.stripe", "StripeActionConnector"),
    "TelegramActionConnector": ("stackos.actions.telegram", "TelegramActionConnector"),
    "TrackboothActionConnector": ("stackos.actions.trackbooth", "TrackboothActionConnector"),
    "XAIImagineActionConnector": ("stackos.actions.xai_imagine", "XAIImagineActionConnector"),
}

_CLASS_CONNECTOR_SPECS: tuple[tuple[str, str, str], ...] = (
    ("openai-images", "stackos.actions.openai_images", "OpenAIImagesActionConnector"),
    ("aignc", "stackos.actions.aignc", "AigncActionConnector"),
    ("alibaba-wan", "stackos.actions.alibaba_wan", "AlibabaWanVideoActionConnector"),
    ("xai-imagine", "stackos.actions.xai_imagine", "XAIImagineActionConnector"),
    ("reve", "stackos.actions.reve_images", "ReveImagesActionConnector"),
    (
        "google-gemini-image",
        "stackos.actions.google_gemini_image",
        "GoogleGeminiImageActionConnector",
    ),
    ("google-veo", "stackos.actions.google_veo", "GoogleVeoVideoActionConnector"),
    ("ideogram", "stackos.actions.ideogram_images", "IdeogramImagesActionConnector"),
    ("kling-video", "stackos.actions.kling_video", "KlingVideoActionConnector"),
    ("linear", "stackos.actions.linear", "LinearActionConnector"),
    (
        "byteplus-seedream",
        "stackos.actions.byteplus_seedream",
        "BytePlusSeedreamImageActionConnector",
    ),
    (
        "byteplus-seedance",
        "stackos.actions.byteplus_seedance",
        "BytePlusSeedanceVideoActionConnector",
    ),
    ("ahrefs", "stackos.actions.ahrefs", "AhrefsActionConnector"),
    ("http", "stackos.actions.http", "HttpActionConnector"),
    ("hubspot", "stackos.actions.hubspot", "HubSpotActionConnector"),
    ("branding", "stackos.actions.branding", "BrandingActionConnector"),
    ("telegram", "stackos.actions.telegram", "TelegramActionConnector"),
    ("trackbooth", "stackos.actions.trackbooth", "TrackboothActionConnector"),
    ("shopify", "stackos.actions.shopify", "ShopifyActionConnector"),
    ("slack-bot", "stackos.actions.slack_bot", "SlackBotActionConnector"),
    ("smtp", "stackos.actions.smtp", "SmtpActionConnector"),
    ("imap", "stackos.actions.imap", "ImapActionConnector"),
    ("stripe", "stackos.actions.stripe", "StripeActionConnector"),
    ("mock-provider", "stackos.actions.mock_provider", "MockProviderActionConnector"),
    ("elevenlabs", "stackos.actions.elevenlabs", "ElevenLabsActionConnector"),
)

_PACKAGE_CONNECTOR_KEYS: tuple[str, ...] = (
    "apollo",
    "clay",
    "cloudflare",
    "dataforseo",
    "firecrawl",
    "ftp",
    "ghost",
    "google-ads",
    "google-analytics",
    "google-indexing",
    "google-search-console",
    "google-tag-manager",
    "google-workspace",
    "jina",
    "meta-ads",
    "microsoft-365",
    "outreach",
    "pipedrive",
    "quickbooks-online",
    "reddit",
    "aws-s3",
    "salesforce",
    "salesloft",
    "serper",
    "sitemap",
    "taboola",
    "wordpress",
)


def _instantiate_connector(module_name: str, class_name: str) -> ActionConnector:
    cls = getattr(import_module(module_name), class_name)
    connector: ActionConnector = cls()
    return connector


def _instantiate_package_connector(provider_key: str) -> ActionConnector:
    from stackos.actions.package_bridge import PackageActionConnector

    return PackageActionConnector(provider_key)


def _class_connector_factory(module_name: str, class_name: str) -> Callable[[], ActionConnector]:
    def _build() -> ActionConnector:
        return _instantiate_connector(module_name, class_name)

    return _build


def _package_connector_factory(provider_key: str) -> Callable[[], ActionConnector]:
    def _build() -> ActionConnector:
        return _instantiate_package_connector(provider_key)

    return _build


def _populate_default_action_connectors(registry: ActionConnectorRegistry) -> None:
    from stackos_connectors import get_default_client

    for key, mod_name, cls_name in _CLASS_CONNECTOR_SPECS:
        if key not in registry._connectors and key not in registry._lazy_factories:
            registry.register_lazy(key, _class_connector_factory(mod_name, cls_name))
    if (
        "cfobooth" in get_default_client().registry.connector_metadata
        and "cfobooth" not in registry._connectors
        and "cfobooth" not in registry._lazy_factories
    ):
        registry.register_lazy(
            "cfobooth",
            _class_connector_factory("stackos.actions.cfobooth", "CFOBoothActionConnector"),
        )
    for provider_key in _PACKAGE_CONNECTOR_KEYS:
        if (
            provider_key not in registry._connectors
            and provider_key not in registry._lazy_factories
        ):
            registry.register_lazy(provider_key, _package_connector_factory(provider_key))


DEFAULT_ACTION_CONNECTORS._initializer = _populate_default_action_connectors
DEFAULT_ACTION_CONNECTORS._initialized = False


def __getattr__(name: str) -> Any:
    spec = _LAZY_MODULE_EXPORTS.get(name) or _CONNECTOR_EXPORTS.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attr_name = spec
    value = getattr(import_module(module_name), attr_name)
    globals()[name] = value
    return value


__all__ = [
    "ACTION_MANIFEST_SCHEMA_VERSION",
    "DEFAULT_ACTION_CONNECTORS",
    "ActionAvailabilityOut",
    "ActionCallAuditOut",
    "ActionCallOut",
    "ActionConnector",
    "ActionConnectorError",
    "ActionConnectorRegistry",
    "ActionConnectorRequest",
    "ActionConnectorResult",
    "ActionDescribeOut",
    "ActionExecutionOut",
    "ActionExposureOut",
    "ActionRepository",
    "ActionValidationIssue",
    "ActionValidationOut",
    "AhrefsActionConnector",
    "AigncActionConnector",
    "AlibabaWanVideoActionConnector",
    "BrandingActionConnector",
    "BytePlusSeedanceVideoActionConnector",
    "BytePlusSeedreamImageActionConnector",
    "ExecutableActionManifest",
    "GoogleGeminiImageActionConnector",
    "GoogleVeoVideoActionConnector",
    "HttpActionConnector",
    "HubSpotActionConnector",
    "IdeogramImagesActionConnector",
    "ImapActionConnector",
    "KlingVideoActionConnector",
    "LinearActionConnector",
    "MockProviderActionConnector",
    "OpenAIImagesActionConnector",
    "ReveImagesActionConnector",
    "ShopifyActionConnector",
    "SlackBotActionConnector",
    "SmtpActionConnector",
    "StripeActionConnector",
    "TelegramActionConnector",
    "TrackboothActionConnector",
    "XAIImagineActionConnector",
    "build_action_availability",
    "build_action_exposure",
    "parse_action_manifest",
]
