"""Canonical auth-provider repository facade."""

from __future__ import annotations

from sqlmodel import Session

from stackos.execution_context import ExecutionContext, resolve_session_and_context

from .credentials import CredentialStorageMixin
from .events import CredentialEventMixin
from .oauth import OAuthLifecycleMixin
from .providers import ProviderMetadataMixin
from .resolution import CredentialResolutionMixin
from .status import CredentialStatusMixin
from .telegram import TelegramAuthorizationMixin
from .testing import CredentialTestingMixin


class AuthRepository(
    TelegramAuthorizationMixin,
    OAuthLifecycleMixin,
    ProviderMetadataMixin,
    CredentialStatusMixin,
    CredentialStorageMixin,
    CredentialTestingMixin,
    CredentialResolutionMixin,
    CredentialEventMixin,
):
    """Auth-provider facade that never returns encrypted payloads or plaintext secrets."""

    def __init__(self, session_or_ctx: Session | ExecutionContext) -> None:
        self._s, self._ctx = resolve_session_and_context(session_or_ctx)
