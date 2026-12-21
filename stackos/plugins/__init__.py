"""StackOS plugin manifest and catalog helpers."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from stackos.plugins.manifest import (
    ActionManifest,
    CapabilityManifest,
    PluginManifest,
    ProviderManifest,
    ResourceManifest,
    get_builtin_plugin_manifest_snapshot,
    load_plugin_manifest_file,
    load_plugin_manifest_files,
)

if TYPE_CHECKING:
    BUILTIN_PLUGIN_MANIFESTS: tuple[PluginManifest, ...]

__all__ = [
    "BUILTIN_PLUGIN_MANIFESTS",
    "ActionManifest",
    "CapabilityManifest",
    "PluginManifest",
    "ProviderManifest",
    "ResourceManifest",
    "load_plugin_manifest_file",
    "load_plugin_manifest_files",
]


def __getattr__(name: str) -> Any:
    if name == "BUILTIN_PLUGIN_MANIFESTS":
        return get_builtin_plugin_manifest_snapshot().manifests
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
