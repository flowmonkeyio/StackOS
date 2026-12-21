"""StackOS plugin manifest schema and built-in manifests."""

from __future__ import annotations

import hashlib
import re
import threading
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

import yaml
from pydantic import AliasChoices, BaseModel, ConfigDict, Field, field_validator, model_validator

from stackos.provider_setup import find_provider_setup_secret_paths

if TYPE_CHECKING:
    BUILTIN_PLUGIN_MANIFESTS: tuple[PluginManifest, ...]


def get_default_client() -> Any:
    from stackos_connectors import get_default_client as _get_default_client

    return _get_default_client()


_KEY_RE = re.compile(r"^[a-z][a-z0-9_]*(?:[-.][a-z0-9_]+)*$")
_DEFAULT_PLUGIN_DISPLAY_ORDER = {
    "engineering": 10,
    "communications": 20,
    "gtm": 30,
    "media-buying": 40,
    "publishing": 50,
    "seo": 60,
    "core": 900,
    "utils": 910,
}


def _validate_key(value: str) -> str:
    if not _KEY_RE.match(value):
        raise ValueError("must be lowercase snake/kebab/dotted identifier")
    return value


class CapabilityManifest(BaseModel):
    """Capability metadata contributed by a plugin."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    key: str = Field(min_length=1, max_length=160)
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    kind: str = Field(default="domain", max_length=80)
    config: dict[str, Any] | None = None

    @field_validator("key")
    @classmethod
    def _key(cls, value: str) -> str:
        return _validate_key(value)


class AuthFieldManifest(BaseModel):
    """One field in a provider-owned credential setup contract."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=160)
    label: str = Field(min_length=1, max_length=200)
    type: str = Field(default="text", max_length=40)
    secret: bool = False
    required: bool = False
    placeholder: str | None = None
    description: str | None = None
    options: list[dict[str, str]] | None = None

    @field_validator("key")
    @classmethod
    def _key(cls, value: str) -> str:
        return _validate_key(value)


class PermissionVerificationManifest(BaseModel):
    """Reviewed source and enforcement posture for an auth method's grants."""

    model_config = ConfigDict(extra="forbid")

    evidence_source: Literal["oauth_response", "provider_probe", "unavailable"]
    enforcement: Literal["local_required", "provider_enforced"]

    @model_validator(mode="after")
    def _reviewed_combination(self) -> PermissionVerificationManifest:
        allowed = {
            ("oauth_response", "local_required"),
            ("provider_probe", "local_required"),
            ("unavailable", "provider_enforced"),
            ("unavailable", "local_required"),
        }
        if (self.evidence_source, self.enforcement) not in allowed:
            raise ValueError(
                "permission_verification must use one of the reviewed evidence/enforcement "
                "combinations"
            )
        return self


class AuthMethodManifest(BaseModel):
    """Credential setup method contributed by a provider."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=160)
    label: str = Field(min_length=1, max_length=200)
    auth_type: str = Field(default="none", max_length=80)
    description: str = ""
    interactive: bool = False
    permission_verification: PermissionVerificationManifest | None = None
    payload_format: str = Field(default="json", max_length=40)
    payload_field: str | None = Field(default=None, max_length=160)
    fields: list[AuthFieldManifest] = Field(default_factory=list)
    config: dict[str, Any] | None = None

    @field_validator("key", "payload_field")
    @classmethod
    def _keys(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_key(value)


class ProviderManifest(BaseModel):
    """Provider metadata contributed by a plugin."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=160)
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    auth_type: str = Field(default="none", max_length=80)
    auth_catalog_ref: str | None = Field(default=None, exclude=True)
    auth_methods: list[AuthMethodManifest] = Field(default_factory=list)
    config: dict[str, Any] | None = None

    @model_validator(mode="before")
    @classmethod
    def _canonical_auth_catalog(cls, value: Any) -> Any:
        """Expand package facts once; the host contributes only additive policy/context."""
        if not isinstance(value, dict) or "auth_catalog_ref" not in value:
            return value
        result = dict(value)
        ref = result["auth_catalog_ref"]
        if not isinstance(ref, str) or ref != result.get("key"):
            raise ValueError("auth_catalog_ref must match the provider key")
        catalogs = get_default_client().registry.connector_metadata
        if ref not in catalogs:
            if ref == "cfobooth":
                # The public 0.2.8 pin predates this optional companion provider.
                # Only absent metadata qualifies; malformed existing metadata fails.
                result["auth_type"] = "api_key"
                result["auth_methods"] = []
                result["config"] = {
                    "enabled": False,
                    "unavailable_reason": (
                        "CFOBooth requires the companion native connector package"
                    ),
                    "setup": {
                        "credential_label": "CFOBooth API key",
                        "setup_note": "The installed connector package does not provide CFOBooth.",
                        "verified_at": "2026-11-15",
                    },
                }
                return result
            raise ValueError("auth_catalog_ref does not name a packaged connector")
        from stackos_connectors.contracts import thaw

        metadata = thaw(catalogs[ref])
        if not isinstance(metadata, dict):
            raise ValueError("auth_catalog_ref must name valid native metadata")
        methods = metadata.get("auth_methods", [])
        if not isinstance(methods, list) or not methods:
            raise ValueError("auth_catalog_ref must declare native auth methods")
        method_keys = {method["key"] for method in methods}
        overlays: dict[str, dict[str, Any]] = {}
        raw_overlays = result.get("auth_methods", [])
        if not isinstance(raw_overlays, list):
            raise ValueError("catalog auth overlays must be a list")
        for overlay in raw_overlays:
            if not isinstance(overlay, dict) or set(overlay) - {
                "key",
                "fields",
                "permission_verification",
                "field_order",
            }:
                raise ValueError("catalog auth overlays may only append fields and enforcement")
            key = overlay.get("key")
            if not isinstance(key, str) or key not in method_keys or key in overlays:
                raise ValueError("catalog auth overlay method is unknown or duplicated")
            overlays[key] = overlay
        expanded = []
        for method in methods:
            setup = method["setup"]
            output = {
                name: setup[name]
                for name in (
                    "label",
                    "auth_type",
                    "description",
                    "interactive",
                    "fields",
                    "config",
                )
                if name in setup
            }
            output.update(
                key=method["key"],
                payload_format=method.get("payload_format", "json"),
                payload_field=method.get("payload_field"),
            )
            overlay = overlays.get(method["key"], {})
            fields = list(output.get("fields", []))
            field_keys = {field["key"] for field in fields}
            for field in overlay.get("fields", []):
                if not isinstance(field, dict) or field.get("key") in field_keys:
                    raise ValueError("host auth fields cannot duplicate or replace catalog fields")
                field_keys.add(field.get("key"))
                fields.append(field)
            output["fields"] = fields
            if "field_order" in overlay:
                order = overlay["field_order"]
                if (
                    not isinstance(order, list)
                    or not all(isinstance(key, str) for key in order)
                    or len(order) != len(field_keys)
                    or set(order) != field_keys
                ):
                    raise ValueError(
                        "field_order must contain each expanded field key exactly once"
                    )
                by_key = {field["key"]: field for field in fields}
                output["fields"] = [by_key[key] for key in order]
            enforcement = overlay.get("permission_verification")
            if enforcement is not None:
                if not isinstance(enforcement, dict) or set(enforcement) != {"enforcement"}:
                    raise ValueError("host permission overlay may only declare enforcement")
                if "evidence_source" not in method:
                    raise ValueError("catalog method declares no permission evidence source")
                output["permission_verification"] = {
                    "evidence_source": method["evidence_source"],
                    **enforcement,
                }
            expanded.append(output)
        auth_types = {method.get("auth_type", "none") for method in expanded}
        auth_type = metadata.get("auth_type")
        if auth_type is None and len(auth_types) == 1:
            auth_type = next(iter(auth_types))
        elif auth_type is None:
            # The provider's aggregate category groups methods in the host UI;
            # each method's transport/auth type still comes from the catalog.
            auth_type = result.get("auth_type")
        if "auth_type" in result and result["auth_type"] != auth_type:
            raise ValueError("host cannot replace catalog provider auth_type")
        result["auth_type"] = auth_type
        result["auth_methods"] = expanded
        config = dict(metadata.get("config", {}))
        if "setup" in metadata:
            setup = dict(metadata["setup"])
            for name in ("docs", "scopes"):
                if name in setup:
                    config.setdefault(name, setup.pop(name))
            config.setdefault("setup", setup)
        # The first declared method is the catalog's stable default presentation.
        # Reuse that guidance when the provider has no separate setup note.
        setup = config.setdefault("setup", {})
        if not setup.get("setup_note") and expanded:
            setup["setup_note"] = expanded[0].get("description", "")
        host_config = result.get("config") or {}
        if not isinstance(host_config, dict):
            raise ValueError("host auth configuration overlay must be an object")
        for name, overlay in host_config.items():
            if name == "setup":
                if not isinstance(overlay, dict) or set(overlay) - {
                    "callback_url",
                    "callback_note",
                    "local_setup_label",
                    "local_setup_note",
                    "url_confidence",
                    "repair_note",
                }:
                    raise ValueError(
                        "host setup overlay may only declare local setup/callback facts"
                    )
                setup = dict(config.get("setup", {}))
                for field, data in overlay.items():
                    if field == "url_confidence":
                        if not isinstance(data, dict) or set(data) - {"callback_url"}:
                            raise ValueError("host cannot replace provider URL confidence")
                        setup[field] = {**setup.get(field, {}), **data}
                    elif field in setup:
                        raise ValueError("host cannot replace provider setup facts")
                    else:
                        setup[field] = data
                config[name] = setup
            elif name == "scope_bundles":
                if not isinstance(overlay, dict):
                    raise ValueError("host scope bundle overlay must be keyed by declared bundle")
                bundles = config.get("scope_bundles", {})
                for key, data in overlay.items():
                    if (
                        key not in bundles
                        or not isinstance(data, dict)
                        or set(data) != {"readiness_group"}
                    ):
                        raise ValueError("host scope bundle overlay may only add readiness_group")
                    bundles[key] = {**bundles[key], **data}
                config[name] = bundles
            elif name in config or name in {"scopes", "auth_protocol", "auth_implementation"}:
                raise ValueError("host cannot replace catalog provider configuration")
            elif name in {
                "readiness_groups",
                "connection_category",
                "setup_note",
            }:
                config[name] = overlay
            else:
                raise ValueError("unknown host-only auth configuration overlay")
        result["config"] = config
        return result

    @field_validator("key")
    @classmethod
    def _key(cls, value: str) -> str:
        return _validate_key(value)

    @field_validator("config")
    @classmethod
    def _config(cls, value: dict[str, Any] | None) -> dict[str, Any] | None:
        if value is None:
            return None
        secret_paths = find_provider_setup_secret_paths(value.get("setup"), path="$.setup")
        if secret_paths:
            raise ValueError(
                "provider config.setup contains unsupported or secret-like fields: "
                + ", ".join(secret_paths[:8])
            )
        return value


class ActionManifest(BaseModel):
    """Action catalog metadata.

    D02 stores static action schemas only. Execution and credential resolution
    are later deliverables and must be grant-gated.
    """

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=160)
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    provider: str | None = Field(default=None, max_length=160)
    capability: str | None = Field(default=None, max_length=160)
    risk_level: str = Field(default="read", max_length=40)
    input_schema: dict[str, Any] = Field(default_factory=dict)
    output_schema: dict[str, Any] = Field(default_factory=dict)
    config: dict[str, Any] | None = None

    @field_validator("key", "provider", "capability")
    @classmethod
    def _keys(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _validate_key(value)


class ResourceManifest(BaseModel):
    """Resource schema contributed by a plugin."""

    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=160)
    name: str = Field(min_length=1, max_length=200)
    description: str = ""
    schema_data: dict[str, Any] = Field(
        default_factory=dict,
        validation_alias=AliasChoices("schema", "schema_data"),
        serialization_alias="schema",
    )
    ui_schema: dict[str, Any] | None = None
    config: dict[str, Any] | None = None

    @field_validator("key")
    @classmethod
    def _key(cls, value: str) -> str:
        return _validate_key(value)


class PluginManifest(BaseModel):
    """Top-level StackOS plugin manifest."""

    model_config = ConfigDict(extra="forbid")

    slug: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=200)
    version: str = Field(default="0.1.0", max_length=40)
    description: str = ""
    display_order: int = Field(default=500, ge=0, le=10_000)
    source: str = Field(default="builtin", max_length=40)
    capabilities: list[CapabilityManifest] = Field(default_factory=list)
    providers: list[ProviderManifest] = Field(default_factory=list)
    actions: list[ActionManifest] = Field(default_factory=list)
    resources: list[ResourceManifest] = Field(default_factory=list)
    ui: dict[str, Any] | None = None
    config: dict[str, Any] | None = None

    @field_validator("slug")
    @classmethod
    def _slug(cls, value: str) -> str:
        return _validate_key(value)

    @model_validator(mode="after")
    def _action_references(self) -> PluginManifest:
        provider_keys = {provider.key for provider in self.providers}
        capability_keys = {capability.key for capability in self.capabilities}
        for action in self.actions:
            if action.provider is not None and action.provider not in provider_keys:
                raise ValueError(
                    f'action "{action.key}" references unknown provider "{action.provider}"'
                )
            if action.capability is not None and action.capability not in capability_keys:
                raise ValueError(
                    f'action "{action.key}" references unknown capability "{action.capability}"'
                )
        return self


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _plugin_manifest_paths() -> list[Path]:
    root = _repo_root() / "plugins"
    if not root.is_dir():
        return []
    return sorted(path for path in root.glob("*/plugin.yaml") if path.is_file())


def _bundled_plugin_manifest_nodes() -> list[Traversable]:
    root = resources.files("stackos").joinpath("_assets").joinpath("plugins")
    if not root.is_dir():
        return []
    return sorted(
        [
            plugin_dir.joinpath("plugin.yaml")
            for plugin_dir in root.iterdir()
            if plugin_dir.is_dir() and plugin_dir.joinpath("plugin.yaml").is_file()
        ],
        key=lambda node: str(node),
    )


_YAML_LOADER = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def load_plugin_manifest_file(path: Path) -> PluginManifest:
    raw = yaml.load(path.read_text(encoding="utf-8"), Loader=_YAML_LOADER)
    if not isinstance(raw, dict):
        raise ValueError(f"plugin manifest must be a YAML object: {path}")
    return PluginManifest.model_validate(raw)


def _load_plugin_manifest_node(node: Traversable) -> PluginManifest:
    raw = yaml.load(node.read_text(encoding="utf-8"), Loader=_YAML_LOADER)
    if not isinstance(raw, dict):
        raise ValueError(f"plugin manifest must be a YAML object: {node}")
    return PluginManifest.model_validate(raw)


def load_plugin_manifest_files() -> tuple[PluginManifest, ...]:
    bundled = [_load_plugin_manifest_node(node) for node in _bundled_plugin_manifest_nodes()]
    clone = [load_plugin_manifest_file(path) for path in _plugin_manifest_paths()]
    manifests = {manifest.slug: manifest for manifest in bundled}
    manifests.update({manifest.slug: manifest for manifest in clone})
    return tuple(
        sorted(
            manifests.values(),
            key=lambda manifest: plugin_sort_key(
                manifest.slug,
                manifest.model_dump(mode="json", by_alias=True),
            ),
        )
    )


def plugin_display_order(
    slug: str | None,
    manifest_json: dict[str, Any] | None = None,
) -> int:
    if manifest_json is not None:
        raw = manifest_json.get("display_order")
        if isinstance(raw, int):
            return raw
        if isinstance(raw, str) and raw.isdecimal():
            return int(raw)
    if slug is not None and slug in _DEFAULT_PLUGIN_DISPLAY_ORDER:
        return _DEFAULT_PLUGIN_DISPLAY_ORDER[slug]
    return 500


def plugin_sort_key(
    slug: str | None,
    manifest_json: dict[str, Any] | None = None,
) -> tuple[int, str]:
    return (plugin_display_order(slug, manifest_json), slug or "")


def _combined_builtin_plugin_manifests() -> tuple[PluginManifest, ...]:
    from stackos.plugins._builtin_code_manifests import CODE_PLUGIN_MANIFESTS

    manifests = {manifest.slug: manifest for manifest in CODE_PLUGIN_MANIFESTS}
    manifests.update({manifest.slug: manifest for manifest in load_plugin_manifest_files()})
    return tuple(
        sorted(
            manifests.values(),
            key=lambda manifest: plugin_sort_key(
                manifest.slug,
                {"display_order": manifest.display_order},
            ),
        )
    )


@dataclass(frozen=True)
class BuiltinPluginManifestSnapshot:
    """One internally consistent generation of built-in plugin manifests."""

    generation: str
    manifests: tuple[PluginManifest, ...]


_BUILTIN_PLUGIN_MANIFEST_SNAPSHOT: BuiltinPluginManifestSnapshot | None = None
_BUILTIN_PLUGIN_MANIFEST_LOCK = threading.Lock()


def _clone_plugin_manifest_generation() -> str:
    """Fingerprint editable clone manifests without reparsing them on every catalog read."""
    digest = hashlib.sha256()
    for path in _plugin_manifest_paths():
        stat = path.stat()
        for value in (path.resolve(), stat.st_mtime_ns, stat.st_size):
            digest.update(str(value).encode("utf-8"))
            digest.update(b"\0")
    return digest.hexdigest()


def get_builtin_plugin_manifest_snapshot() -> BuiltinPluginManifestSnapshot:
    """Return current manifests, reloading editable sources when their generation changes.

    Code-defined and wheel-bundled manifests change with a process/package restart. Clone
    ``plugins/*/plugin.yaml`` files are the supported live-edit surface and override bundled
    manifests, so their file generation is the cache invalidation boundary.
    """
    global _BUILTIN_PLUGIN_MANIFEST_SNAPSHOT

    generation = _clone_plugin_manifest_generation()
    cached = _BUILTIN_PLUGIN_MANIFEST_SNAPSHOT
    if cached is not None and cached.generation == generation:
        return cached
    with _BUILTIN_PLUGIN_MANIFEST_LOCK:
        cached = _BUILTIN_PLUGIN_MANIFEST_SNAPSHOT
        if cached is not None and cached.generation == generation:
            return cached
        snapshot = BuiltinPluginManifestSnapshot(
            generation=generation,
            manifests=_combined_builtin_plugin_manifests(),
        )
        _BUILTIN_PLUGIN_MANIFEST_SNAPSHOT = snapshot
        return snapshot


def __getattr__(name: str) -> Any:
    if name == "BUILTIN_PLUGIN_MANIFESTS":
        return get_builtin_plugin_manifest_snapshot().manifests
    if name == "_CODE_PLUGIN_MANIFESTS":
        from stackos.plugins._builtin_code_manifests import CODE_PLUGIN_MANIFESTS

        return CODE_PLUGIN_MANIFESTS
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "BUILTIN_PLUGIN_MANIFESTS",
    "ActionManifest",
    "BuiltinPluginManifestSnapshot",
    "CapabilityManifest",
    "PluginManifest",
    "ProviderManifest",
    "ResourceManifest",
    "get_builtin_plugin_manifest_snapshot",
    "load_plugin_manifest_file",
    "load_plugin_manifest_files",
    "plugin_sort_key",
]
