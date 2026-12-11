"""Canonical auth-provider repository facade."""

from __future__ import annotations

from sqlmodel import Session

from stackos.execution_context import ExecutionContext
from stackos.repositories.base import BaseRepository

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
    BaseRepository,
):
    """Auth-provider facade that never returns encrypted payloads or plaintext secrets."""

    def __init__(self, session_or_ctx: Session | ExecutionContext) -> None:
        super().__init__(session_or_ctx)
