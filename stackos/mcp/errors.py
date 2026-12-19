"""RepositoryError → JSON-RPC error mapping for the MCP transport.

``map_repository_error`` converts a ``RepositoryError`` into
``(code, message, data)`` for the SDK. See ``stackos.api.errors`` for
the corresponding HTTP handlers.
"""

from __future__ import annotations

from typing import Any

from stackos.repositories.base import (
    BudgetExceededError,
    ConflictError,
    IdempotencyReplayError,
    NotFoundError,
    RepositoryError,
    ValidationError,
)

# ---------------------------------------------------------------------------
# JSON-RPC error codes.
# ---------------------------------------------------------------------------


# JSON-RPC 2.0 reserved range is -32768..-32000; project-specific codes
# live in -32099..-32000.
JSONRPC_VALIDATION = -32602
JSONRPC_NOT_FOUND = -32004
JSONRPC_FORBIDDEN = -32007
JSONRPC_CONFLICT = -32008
JSONRPC_INTEGRATION_DOWN = -32010
JSONRPC_RATE_LIMITED = -32011
JSONRPC_BUDGET = -32012
JSONRPC_INTERNAL = -32603
JSONRPC_METHOD_NOT_FOUND = -32601


# ---------------------------------------------------------------------------
# MCP-specific typed errors.
# ---------------------------------------------------------------------------


class ToolNotGrantedError(RepositoryError):
    """A missing tool grant maps to JSON-RPC -32007.

    ``permissions.check_grant`` includes ``tool``, ``skill`` and the
    ``allowed`` list in its error data.
    """

    code = JSONRPC_FORBIDDEN
    http_status = 403
    retryable = False


class MilestoneDeferralError(RepositoryError):
    """Report a deferred method as JSON-RPC -32601 (method not found)."""

    code = JSONRPC_METHOD_NOT_FOUND
    http_status = 501
    retryable = False


class IntegrationDownError(RepositoryError):
    """A provider failure maps to JSON-RPC -32010."""

    code = JSONRPC_INTEGRATION_DOWN
    http_status = 502
    retryable = True


class RateLimitedError(RepositoryError):
    """A provider rate limit maps to JSON-RPC -32011."""

    code = JSONRPC_RATE_LIMITED
    http_status = 429
    retryable = True


# ---------------------------------------------------------------------------
# Mapping helper.
# ---------------------------------------------------------------------------


def map_repository_error(exc: RepositoryError) -> tuple[int, str, dict[str, Any]]:
    """Return ``(code, message, data)`` for an MCP JSON-RPC error envelope.

    Mirrors ``stackos.api.errors`` semantics but emits JSON-RPC
    codes instead of HTTP statuses. The error ``message`` is the typed
    error class name (so clients can ``error.message in {"NotFoundError",
    ...}``); the human-readable string lives in ``data.detail``.
    """
    # Map specific MCP errors before their repository base classes.
    if isinstance(exc, MilestoneDeferralError):
        return JSONRPC_METHOD_NOT_FOUND, "MilestoneDeferralError", _splat(exc)
    if isinstance(exc, ToolNotGrantedError):
        return JSONRPC_FORBIDDEN, "ToolNotGrantedError", _splat(exc)
    if isinstance(exc, IntegrationDownError):  # pragma: no cover — M5 marker
        return JSONRPC_INTEGRATION_DOWN, "IntegrationDownError", _splat(exc)
    if isinstance(exc, RateLimitedError):  # pragma: no cover — M5 marker
        return JSONRPC_RATE_LIMITED, "RateLimitedError", _splat(exc)
    # Repository typed errors.
    if isinstance(exc, NotFoundError):
        return JSONRPC_NOT_FOUND, "NotFoundError", _splat(exc)
    if isinstance(exc, ConflictError):
        return JSONRPC_CONFLICT, "ConflictError", _splat(exc)
    if isinstance(exc, ValidationError):
        return JSONRPC_VALIDATION, "ValidationError", _splat(exc)
    if isinstance(exc, BudgetExceededError):
        return JSONRPC_BUDGET, "BudgetExceededError", _splat(exc)
    if isinstance(exc, IdempotencyReplayError):
        # Replay is flow control, not failure — caller short-circuits to
        # the cached envelope. Reaching this code path means a replay
        # leaked outside the idempotency dispatcher; treat it as conflict
        # so the client surfaces something rather than a silent error.
        return JSONRPC_CONFLICT, "IdempotencyReplayError", _splat(exc)
    # Catch-all: a generic ``RepositoryError`` is internal.
    return JSONRPC_INTERNAL, "RepositoryError", _splat(exc)


def _splat(exc: RepositoryError) -> dict[str, Any]:
    """Build the JSON-RPC ``data`` dict from a typed repository error."""
    payload: dict[str, Any] = dict(exc.data)
    payload["detail"] = exc.detail
    payload["retryable"] = exc.retryable
    return payload


__all__ = [
    "JSONRPC_BUDGET",
    "JSONRPC_CONFLICT",
    "JSONRPC_FORBIDDEN",
    "JSONRPC_INTEGRATION_DOWN",
    "JSONRPC_INTERNAL",
    "JSONRPC_METHOD_NOT_FOUND",
    "JSONRPC_NOT_FOUND",
    "JSONRPC_RATE_LIMITED",
    "JSONRPC_VALIDATION",
    "IntegrationDownError",
    "MilestoneDeferralError",
    "RateLimitedError",
    "ToolNotGrantedError",
    "map_repository_error",
]
