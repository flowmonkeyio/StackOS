"""MCP tool registration and compatibility re-exports for ``plugins`` operations."""

from __future__ import annotations

from stackos.mcp.server import ToolRegistry
from stackos.operations.handlers.plugins import (
    CapabilityDescribeInput,
    CapabilityListInput,
    CatalogDescribeInput,
    CatalogListInput,
    PluginDescribeInput,
    PluginDisableInput,
    PluginEnableInput,
    PluginListInput,
    ProviderDescribeInput,
    ProviderListInput,
    _capability_describe,
    _capability_list,
    _catalog_describe,
    _catalog_list,
    _plugin_disable,
    _plugin_enable,
    _plugin_list,
    _provider_describe,
    _provider_list,
)


def register(registry: ToolRegistry) -> None:
    from stackos.operations.adapters.mcp import register_mcp_operation_names

    register_mcp_operation_names(
        registry,
        (
            "plugin.list",
            "plugin.enable",
            "plugin.disable",
            "catalog.list",
            "catalog.describe",
            "integration.list",
            "capability.list",
            "capability.describe",
            "provider.list",
            "provider.describe",
        ),
    )


__all__ = [
    "CapabilityDescribeInput",
    "CapabilityListInput",
    "CatalogDescribeInput",
    "CatalogListInput",
    "PluginDescribeInput",
    "PluginDisableInput",
    "PluginEnableInput",
    "PluginListInput",
    "ProviderDescribeInput",
    "ProviderListInput",
    "_capability_describe",
    "_capability_list",
    "_catalog_describe",
    "_catalog_list",
    "_plugin_disable",
    "_plugin_enable",
    "_plugin_list",
    "_provider_describe",
    "_provider_list",
    "register",
]
