"""Sanitized auth-provider repository response models."""

from __future__ import annotations

from dataclasses import dataclass
from dataclasses import field as dataclass_field
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator

from stackos.db.models import Credential, IntegrationCredential


class AuthFieldOut(BaseModel):
    key: str
    label: str
    type: str = "text"
    secret: bool = False
    required: bool = False
    placeholder: str | None = None
    description: str | None = None
    options: list[dict[str, str]] | None = None


class PermissionVerificationOut(BaseModel):
    """Safe, manifest-owned grant evidence posture exposed to callers."""

    evidence_source: Literal["oauth_response", "provider_probe", "unavailable"]
    enforcement: Literal["local_required", "provider_enforced"]

    @model_validator(mode="after")
    def _reviewed_combination(self) -> PermissionVerificationOut:
        if (self.evidence_source, self.enforcement) not in {
            ("oauth_response", "local_required"),
            ("provider_probe", "local_required"),
            ("unavailable", "provider_enforced"),
            ("unavailable", "local_required"),
        }:
            raise ValueError(
                "permission_verification must use one of the reviewed evidence/enforcement "
                "combinations"
            )
        return self


class AuthMethodOut(BaseModel):
    key: str
    label: str
    auth_type: str
    description: str = ""
    interactive: bool = False
    permission_verification: PermissionVerificationOut | None = None
    payload_format: str = "json"
    payload_field: str | None = None
    fields: list[AuthFieldOut] = Field(default_factory=list)
    config: dict[str, Any] | None = None


class AuthMethodProbeContext(BaseModel):
    """Non-secret test context selected from the saved auth method."""

    auth_method_key: str
    permission_verification: PermissionVerificationOut | None = None


class AuthProbeAccountEvidence(BaseModel):
    """Safe account facts a documented provider probe may return."""

    provider_account_id: str | None = None
    display_name: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class AuthProbeEvidence(BaseModel):
    """Normalized safe evidence returned by a provider credential probe."""

    grants: list[str] | None = None
    account: AuthProbeAccountEvidence | None = None


class AuthProviderOut(BaseModel):
    id: int
    plugin_id: int | None
    plugin_slug: str | None
    key: str
    name: str
    description: str
    auth_type: str
    auth_methods: list[AuthMethodOut] = Field(default_factory=list)
    scopes: list[str]
    config_json: dict[str, Any] | None


class AuthTestOut(BaseModel):
    credential_ref: str
    provider_key: str
    ok: bool
    status: str
    summary: str
    checked_at: str
    retryable: bool = False
    next_action: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class AccountOut(BaseModel):
    credential_id: int
    credential_ref: str
    display_name: str
    provider_key: str
    auth_type: str
    auth_method_key: str
    status: str
    expires_at: datetime | None
    last_tested_at: datetime | None
    last_test: AuthTestOut | None = None
    revoked_at: datetime | None
    scopes: list[str]
    account: dict[str, Any] | None = None
    project_ids: list[int] = Field(default_factory=list)
    setup_required: bool = False


class AuthStatusOut(BaseModel):
    project_id: int | None
    provider_key: str | None
    providers: list[AuthProviderOut]
    accounts: list[AccountOut]
    summary_only: bool = False


class AccountAuthChallengeOut(BaseModel):
    """Safe projection of one current local-admin authorization challenge."""

    generation: int
    kind: str
    expires_at: datetime | None = None
    fields: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)
    qr_link: str | None = Field(default=None, repr=False)


class AccountAuthStatusOut(BaseModel):
    """Sanitized native or OAuth-independent Account authorization state."""

    credential_ref: str
    provider_key: str
    status: str
    generation: int | None = None
    challenge: AccountAuthChallengeOut | None = None
    updated_at: datetime | None = None
    repair_hint: str | None = None


class AccountSessionOut(BaseModel):
    """Agent-safe state of one project-attached Telegram Account session."""

    credential_ref: str
    provider_key: str = "telegram"
    desired_connected: bool
    connected: bool
    status: str
    project_ids: list[int] = Field(default_factory=list)
    affects_other_projects: bool = False
    next_action: str | None = None


class AuthStartOut(BaseModel):
    attach_project_id: int | None = None
    return_surface: str = "accounts"
    provider_key: str
    auth_type: str
    auth_method_key: str
    status: str
    setup_url: str | None = None
    authorization_url: str | None = None
    redirect_uri: str | None = None
    credential_ref: str | None = None
    expires_at: datetime | None = None
    challenge: AccountAuthChallengeOut | None = None


class OAuthCallbackOut(BaseModel):
    """Sanitized result used only to choose the local callback redirect."""

    attach_project_id: int | None = None
    return_surface: str = "accounts"
    provider_key: str | None = None
    credential_ref: str | None = None
    status: str


class AuthRevokeOut(BaseModel):
    credential_ref: str
    provider_key: str
    revoked_at: datetime
    status: str = "revoked"
    remote_logout_status: Literal["requested", "unconfirmed"] | None = None
    local_data_removed: bool | None = None


class AuthCredentialSetOut(AccountOut):
    """Sanitized result for a global Account write."""


class AuthCredentialEditOut(BaseModel):
    """Safe stored values for the existing provider-declared credential schema."""

    account: AccountOut
    values: dict[str, Any]
    secret_present: dict[str, bool]


@dataclass(frozen=True)
class ResolvedCredential:
    """Daemon-internal credential bundle for connector execution.

    The secret payload is intentionally hidden from repr. Callers must never
    serialize this object into MCP/REST responses or audit JSON.
    """

    credential: Credential
    integration: IntegrationCredential
    secret_payload: bytes = dataclass_field(repr=False)
    config_json: dict[str, Any] | None = dataclass_field(default=None, repr=False)

    @property
    def credential_ref(self) -> str:
        return self.credential.credential_ref

    @property
    def credential_id(self) -> int | None:
        return self.credential.id

    @property
    def provider_key(self) -> str:
        return self.credential.provider_key


class TelegramApplicationStatusOut(BaseModel):
    configured: bool
