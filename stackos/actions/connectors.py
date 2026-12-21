"""Connector adapter contract for StackOS generic actions."""

from __future__ import annotations

import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from stackos.auth_providers import ResolvedCredential
from stackos.repositories.base import NotFoundError

ActionProgressCallback = Callable[[dict[str, Any]], None]


class ActionValidationIssue(BaseModel):
    """Machine-readable validation issue for an action payload."""

    path: str
    message: str
    code: str = "validation_error"


@dataclass(frozen=True)
class ActionConnectorRequest:
    """In-process request sent to a connector adapter.

    ``credential_ref`` is safe Account identity for validation without secret
    resolution. ``credential`` may contain decrypted secret material and stays
    in-process rather than being serialized into an agent response.
    """

    project_id: int
    plugin_slug: str
    action_key: str
    action_ref: str
    provider_key: str | None
    operation: str
    input_json: dict[str, Any] = field(repr=False)
    config_json: Mapping[str, Any]
    provider_context_json: dict[str, Any] = field(default_factory=dict)
    credential_ref: str | None = None
    credential: ResolvedCredential | None = field(default=None, repr=False)
    asset_dir: Path | None = None
    session: Any | None = field(default=None, repr=False)
    dry_run: bool = False
    idempotency_key: str | None = field(default=None, repr=False)
    action_call_id: int | None = field(default=None, repr=False)
    attempt_ref: str | None = field(default=None, repr=False)
    correlation_ref: str | None = field(default=None, repr=False)
    delivery_item_id: int | None = field(default=None, repr=False)
    progress_callback: ActionProgressCallback | None = field(
        default=None,
        repr=False,
        compare=False,
    )
    # Authoritative persisted manifest schema, supplied by the action repository.
    # Adapters may pass it to native validation without storing a second copy.
    input_schema_json: Mapping[str, Any] | None = field(default=None, repr=False)


class ActionConnectorResult(BaseModel):
    """Connector return value before StackOS redaction/audit wrapping."""

    model_config = ConfigDict(extra="forbid")

    output_json: dict[str, Any] = Field(default_factory=dict)
    metadata_json: dict[str, Any] | None = None
    cost_cents: int = 0


class ActionConnectorError(Exception):
    """Connector failure with structured, redaction-ready provider output.

    Connectors should raise this when a provider returned a real response that
    agents can use for diagnosis, such as HTTP 429/403/500 bodies. The executor
    records ``output_json`` on the failed action call and surfaces the same
    redacted provider fields in the operation error envelope.
    """

    def __init__(
        self,
        detail: str,
        *,
        provider_status_code: int | None = None,
        provider_error: Any | None = None,
        output_json: dict[str, Any] | None = None,
        metadata_json: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(detail)
        self.detail = detail
        self.provider_status_code = provider_status_code
        self.provider_error = provider_error
        self.output_json = output_json or _provider_failure_output(
            provider_status_code=provider_status_code,
            provider_error=provider_error,
        )
        self.metadata_json = metadata_json or {}


def _provider_failure_output(
    *,
    provider_status_code: int | None,
    provider_error: Any | None,
) -> dict[str, Any]:
    output: dict[str, Any] = {"status": "failed"}
    if provider_status_code is not None:
        output["provider_status_code"] = provider_status_code
    if provider_error is not None:
        output["provider_error"] = provider_error
    return output


class ActionConnector(Protocol):
    """Small, decision-free adapter API used by the generic executor."""

    key: str

    def validate(self, request: ActionConnectorRequest) -> list[ActionValidationIssue]:
        """Return connector-specific payload issues without making provider calls."""
        ...

    def estimate_cost_cents(self, request: ActionConnectorRequest) -> int:
        """Return the best pre-call cost estimate in cents."""
        ...

    async def execute(self, request: ActionConnectorRequest) -> ActionConnectorResult:
        """Perform the requested operation with the already-resolved credential."""
        ...


class ActionConnectorRegistry:
    """In-memory connector registry owned by the daemon process."""

    def __init__(
        self,
        *,
        fallback: ActionConnectorRegistry | None = None,
        initializer: Callable[[ActionConnectorRegistry], None] | None = None,
    ) -> None:
        self._lock = threading.RLock()
        self._connectors: dict[str, ActionConnector] = {}
        self._lazy_factories: dict[str, Callable[[], ActionConnector]] = {}
        self._fallback = fallback
        self._initializer = initializer
        self._initialized = initializer is None

    def _ensure_initialized(self) -> None:
        with self._lock:
            if not self._initialized:
                init = self._initializer
                if init is not None:
                    init(self)
                self._initializer = None
                self._initialized = True

    def register(self, connector: ActionConnector) -> None:
        if not connector.key:
            raise ValueError("connector key is required")
        with self._lock:
            self._lazy_factories.pop(connector.key, None)
            self._connectors[connector.key] = connector

    def register_lazy(self, key: str, factory: Callable[[], ActionConnector]) -> None:
        if not key:
            raise ValueError("connector key is required")
        with self._lock:
            self._connectors.pop(key, None)
            self._lazy_factories[key] = factory

    def _materialize_locked(self, key: str) -> ActionConnector | None:
        connector = self._connectors.get(key)
        if connector is not None:
            return connector
        factory = self._lazy_factories.get(key)
        if factory is None:
            return None
        connector = factory()
        if connector.key != key:
            raise ValueError(
                f"lazy connector factory registered under {key!r} returned key {connector.key!r}"
            )
        self._connectors[key] = connector
        self._lazy_factories.pop(key, None)
        return connector

    def get(self, key: str) -> ActionConnector:
        connector = self._connectors.get(key)
        if connector is not None:
            return connector
        with self._lock:
            connector = self._materialize_locked(key)
            if connector is not None:
                return connector
            if not self._initialized:
                self._ensure_initialized()
                connector = self._materialize_locked(key)
                if connector is not None:
                    return connector
            fallback = self._fallback
        if fallback is not None:
            return fallback.get(key)
        raise NotFoundError(f"action connector {key!r} is not registered")

    def list_keys(self) -> list[str]:
        with self._lock:
            self._ensure_initialized()
            keys = set(self._connectors) | set(self._lazy_factories)
            fallback = self._fallback
        if fallback is not None:
            keys |= set(fallback.list_keys())
        return sorted(keys)


DEFAULT_ACTION_CONNECTORS = ActionConnectorRegistry()


__all__ = [
    "DEFAULT_ACTION_CONNECTORS",
    "ActionConnector",
    "ActionConnectorError",
    "ActionConnectorRegistry",
    "ActionConnectorRequest",
    "ActionConnectorResult",
    "ActionProgressCallback",
    "ActionValidationIssue",
]
