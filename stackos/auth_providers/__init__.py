"""StackOS auth provider boundary."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from stackos.auth_providers.repository import (
    AccountAuthChallengeOut,
    AccountAuthStatusOut,
    AccountOut,
    AccountSessionOut,
    AuthCredentialEditOut,
    AuthCredentialSetOut,
    AuthFieldOut,
    AuthMethodOut,
    AuthProviderOut,
    AuthRevokeOut,
    AuthStartOut,
    AuthStatusOut,
    AuthTestOut,
    OAuthCallbackOut,
    ResolvedCredential,
    TelegramApplicationStatusOut,
)

if TYPE_CHECKING:
    from stackos.auth_providers.repository import AuthRepository as AuthRepository

__all__ = [
    "AccountAuthChallengeOut",
    "AccountAuthStatusOut",
    "AccountOut",
    "AccountSessionOut",
    "AuthCredentialEditOut",
    "AuthCredentialSetOut",
    "AuthFieldOut",
    "AuthMethodOut",
    "AuthProviderOut",
    "AuthRepository",
    "AuthRevokeOut",
    "AuthStartOut",
    "AuthStatusOut",
    "AuthTestOut",
    "OAuthCallbackOut",
    "ResolvedCredential",
    "TelegramApplicationStatusOut",
]


def __getattr__(name: str) -> Any:
    if name == "AuthRepository":
        from stackos.auth_providers.repository import AuthRepository

        globals()[name] = AuthRepository
        return AuthRepository
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
