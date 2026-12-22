"""Input schemas for Account and Connection operations."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import ConfigDict, Field

from stackos.mcp.contract import MCPInput


class AccountListInput(MCPInput):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"example": {"provider_key": "firecrawl"}},
    )

    provider_key: str | None = None
    summary_only: bool = Field(
        default=False,
        description="Omit provider setup inventories; retain every safe Account readiness field.",
    )


class TelegramApplicationStatusInput(MCPInput):
    model_config = ConfigDict(extra="forbid")


class ConnectionListInput(MCPInput):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"example": {"project_id": 1, "provider_key": "firecrawl"}},
    )

    project_id: int
    provider_key: str | None = None
    summary_only: bool = Field(
        default=False,
        description="Omit provider setup inventories; retain every safe Account readiness field.",
    )


class AccountStartInput(MCPInput):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "provider_key": "google-analytics",
                "credential_ref": "cred_...",
                "attach_project_id": 1,
                "return_surface": "project-connections",
            }
        },
    )

    provider_key: str
    auth_method_key: str | None = None
    credential_ref: str | None = None
    attach_project_id: int | None = None
    return_surface: str = Field(
        default="accounts",
        pattern="^(accounts|project-connections)$",
    )
    authorization_mode: Literal["phone", "qr"] = "phone"


class AccountAuthorizationStatusInput(MCPInput):
    """Read one safe local-admin native authorization projection."""

    model_config = ConfigDict(extra="forbid")

    credential_ref: str


class AccountAuthorizationSubmitInput(MCPInput):
    """One write-only answer for a current native Account challenge."""

    model_config = ConfigDict(extra="forbid")

    credential_ref: str
    generation: int = Field(gt=0)
    answer: dict[str, Any] = Field(
        default_factory=dict,
        json_schema_extra={"writeOnly": True},
    )


class AccountAuthorizationCancelInput(MCPInput):
    """Cancel one exact native authorization generation."""

    model_config = ConfigDict(extra="forbid")

    credential_ref: str
    generation: int = Field(gt=0)


class AccountCreateInput(MCPInput):
    """Local-admin Account creation input; credential fields are write-only."""

    model_config = ConfigDict(extra="forbid")

    provider_key: str
    auth_method_key: str | None = None
    display_name: str = Field(min_length=1, max_length=200)
    fields: dict[str, Any] = Field(
        default_factory=dict,
        json_schema_extra={"writeOnly": True},
    )
    expires_at: datetime | None = None
    attach_project_id: int | None = None


class AccountGetInput(MCPInput):
    model_config = ConfigDict(extra="forbid")

    credential_ref: str


class AccountUpdateInput(MCPInput):
    """Local-admin Account edit input; supplied credential fields are write-only."""

    model_config = ConfigDict(extra="forbid")

    credential_ref: str
    fields: dict[str, Any] = Field(
        default_factory=dict,
        json_schema_extra={"writeOnly": True},
    )
    display_name: str | None = Field(default=None, min_length=1, max_length=200)


class AccountTestInput(MCPInput):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"example": {"project_id": 1, "credential_ref": "cred_..."}},
    )

    credential_ref: str
    project_id: int | None = Field(default=None, gt=0)


class AuthCallbackInput(MCPInput):
    """Transport-bound provider callback input; never exposed through MCP."""

    model_config = ConfigDict(extra="forbid")

    state: str
    code: str | None = None
    provider_error: str | None = None


class AccountRevokeInput(MCPInput):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"example": {"credential_ref": "cred_..."}},
    )

    credential_ref: str


class ConnectionAccountInput(MCPInput):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"example": {"project_id": 1, "credential_ref": "cred_..."}},
    )

    project_id: int
    credential_ref: str


class AccountSessionInput(MCPInput):
    """Control the one shared TDLib session through an attached project."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"example": {"project_id": 1, "credential_ref": "cred_..."}},
    )

    project_id: int = Field(gt=0)
    credential_ref: str


__all__ = [
    "AccountAuthorizationCancelInput",
    "AccountAuthorizationStatusInput",
    "AccountAuthorizationSubmitInput",
    "AccountCreateInput",
    "AccountGetInput",
    "AccountListInput",
    "AccountRevokeInput",
    "AccountSessionInput",
    "AccountStartInput",
    "AccountTestInput",
    "AccountUpdateInput",
    "AuthCallbackInput",
    "ConnectionAccountInput",
    "ConnectionListInput",
    "TelegramApplicationStatusInput",
]
