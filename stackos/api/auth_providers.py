"""StackOS generic auth provider REST routes."""

from __future__ import annotations

from datetime import datetime
from html import escape
from typing import Annotated, Any, Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Body, Depends, Query, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import Session

from stackos.api.deps import get_execution_context, get_settings
from stackos.api.envelopes import WriteResponse
from stackos.auth_providers import (
    AccountAuthStatusOut,
    AccountOut,
    AccountSessionOut,
    AuthCredentialEditOut,
    AuthCredentialSetOut,
    AuthProviderOut,
    AuthRepository,
    AuthRevokeOut,
    AuthStartOut,
    AuthStatusOut,
    AuthTestOut,
)
from stackos.config import Settings
from stackos.execution_context import ExecutionContext, resolve_session_and_context
from stackos.logging import get_logger
from stackos.operations.auth_handlers import TelegramApplicationStatusOut
from stackos.operations.dispatcher import OperationDispatcher
from stackos.operations.registry import build_operation_registry
from stackos.repositories.base import RepositoryError
from stackos.repositories.project_access import user_principal

_log = get_logger("stackos.auth.oauth")
router = APIRouter(prefix="/api/v1", tags=["auth-providers"])


@router.get("/auth/telegram/application", response_model=TelegramApplicationStatusOut)
async def auth_telegram_application_status(
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> TelegramApplicationStatusOut:
    """Expose only whether the daemon has a shared TDLib application."""
    payload = await _dispatch_auth_operation(
        "account.application.status", {}, session=ctx, settings=settings
    )
    return TelegramApplicationStatusOut.model_validate(payload)


async def _dispatch_auth_operation(
    name: str,
    arguments: dict[str, Any],
    *,
    session: Session | ExecutionContext,
    settings: Settings,
) -> dict[str, Any]:
    """Execute an exact auth REST route through its registered operation contract."""
    raw_session, ctx = resolve_session_and_context(session)
    target: ExecutionContext | Session = ctx if ctx is not None else raw_session
    registry = raw_session.info.get("operation_registry")
    if registry is None:
        registry = build_operation_registry()
    principal = user_principal(target)
    result = await OperationDispatcher(registry).dispatch(
        name,
        {**arguments, "response_mode": "raw"},
        session=target,
        surface="rest",
        settings=settings,
        trusted_local_admin=principal is None,
        auth_scope="verified-user" if principal is not None else None,
    )
    return result.payload


class AuthStartRequest(BaseModel):
    """Local-admin setup request. It never carries a secret."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={"example": {"auth_method_key": "oauth2", "credential_ref": "cred_..."}},
    )

    auth_method_key: str | None = None
    credential_ref: str | None = None
    attach_project_id: int | None = None
    return_surface: str = Field(
        default="accounts",
        pattern="^(accounts|project-connections)$",
    )
    authorization_mode: Literal["phone", "qr"] = "phone"


class AuthAuthorizationSubmitRequest(BaseModel):
    """A write-only local-admin answer for a native Account challenge."""

    model_config = ConfigDict(extra="forbid")

    generation: int = Field(gt=0)
    answer: dict[str, Any] = Field(
        default_factory=dict,
        json_schema_extra={"writeOnly": True},
    )


class AuthCredentialSetRequest(BaseModel):
    """Global Account write. The response never includes secrets."""

    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "auth_method_key": "api_key",
                "display_name": "Production",
                "fields": {"api_key": "provider-secret"},
            }
        },
    )

    auth_method_key: str | None = None
    display_name: str = Field(min_length=1, max_length=200)
    fields: dict[str, Any] = Field(default_factory=dict)
    expires_at: datetime | None = None
    attach_project_id: int | None = None


class AuthCredentialUpdateRequest(BaseModel):
    """Credential fields for the existing provider auth method."""

    model_config = ConfigDict(extra="forbid")

    fields: dict[str, Any] = Field(default_factory=dict)
    display_name: str | None = Field(default=None, min_length=1, max_length=200)


@router.get("/auth/providers", response_model=list[AuthProviderOut])
async def list_auth_providers(
    provider_key: str | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> list[AuthProviderOut]:
    """List provider auth metadata synced from StackOS plugin manifests."""
    return AuthRepository(ctx).list_providers(provider_key=provider_key)


@router.get("/auth/accounts", response_model=AuthStatusOut)
async def list_accounts(
    provider_key: str | None = Query(default=None),
    summary_only: bool = Query(default=False),
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> AuthStatusOut:
    """Return the sanitized global Account inventory."""
    payload = await _dispatch_auth_operation(
        "account.list",
        {"provider_key": provider_key, "summary_only": summary_only},
        session=ctx,
        settings=settings,
    )
    return AuthStatusOut.model_validate(payload)


@router.get(
    "/projects/{project_id}/connections/accounts",
    response_model=AuthStatusOut,
)
async def list_project_connections(
    project_id: int,
    provider_key: str | None = Query(default=None),
    summary_only: bool = Query(default=False),
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> AuthStatusOut:
    """Return Accounts explicitly attached to one project."""
    payload = await _dispatch_auth_operation(
        "connection.list",
        {"project_id": project_id, "provider_key": provider_key, "summary_only": summary_only},
        session=ctx,
        settings=settings,
    )
    return AuthStatusOut.model_validate(payload)


@router.get(
    "/projects/{project_id}/connections/accounts/{credential_ref}/session",
    response_model=AccountSessionOut,
)
async def auth_account_session_status(
    project_id: int,
    credential_ref: str,
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> AccountSessionOut:
    """Inspect one attached Account's requested and live TDLib session state."""
    payload = await _dispatch_auth_operation(
        "account.session.status",
        {"project_id": project_id, "credential_ref": credential_ref},
        session=ctx,
        settings=settings,
    )
    return AccountSessionOut.model_validate(payload)


@router.post(
    "/projects/{project_id}/connections/accounts/{credential_ref}/session/connect",
    response_model=WriteResponse[AccountSessionOut],
)
async def auth_account_session_connect(
    project_id: int,
    credential_ref: str,
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> WriteResponse[AccountSessionOut]:
    """Apply one explicit connect command to a project-attached shared Account."""
    payload = await _dispatch_auth_operation(
        "account.session.connect",
        {"project_id": project_id, "credential_ref": credential_ref},
        session=ctx,
        settings=settings,
    )
    return WriteResponse[AccountSessionOut].model_validate(payload)


@router.post(
    "/projects/{project_id}/connections/accounts/{credential_ref}/session/disconnect",
    response_model=WriteResponse[AccountSessionOut],
)
async def auth_account_session_disconnect(
    project_id: int,
    credential_ref: str,
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> WriteResponse[AccountSessionOut]:
    """Apply one explicit disconnect command to every project using this Account."""
    payload = await _dispatch_auth_operation(
        "account.session.disconnect",
        {"project_id": project_id, "credential_ref": credential_ref},
        session=ctx,
        settings=settings,
    )
    return WriteResponse[AccountSessionOut].model_validate(payload)


@router.post(
    "/auth/accounts/{provider_key}/start",
    response_model=WriteResponse[AuthStartOut],
    status_code=status.HTTP_200_OK,
)
async def auth_start(
    provider_key: str,
    body: AuthStartRequest | None = Body(default=None),
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> WriteResponse[AuthStartOut]:
    """Start a local-human setup flow without accepting or returning secrets."""
    payload = await _dispatch_auth_operation(
        "account.start",
        {
            "provider_key": provider_key,
            "auth_method_key": body.auth_method_key if body is not None else None,
            "credential_ref": body.credential_ref if body is not None else None,
            "attach_project_id": body.attach_project_id if body is not None else None,
            "return_surface": body.return_surface if body is not None else "accounts",
            "authorization_mode": body.authorization_mode if body is not None else "phone",
        },
        session=ctx,
        settings=settings,
    )
    return WriteResponse[AuthStartOut].model_validate(payload)


@router.get(
    "/auth/accounts/{credential_ref}/authorization",
    response_model=AccountAuthStatusOut,
)
async def auth_authorization_status(
    credential_ref: str,
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> AccountAuthStatusOut:
    """Read the safe generation-fenced native authorization state."""
    payload = await _dispatch_auth_operation(
        "account.authorization.status",
        {"credential_ref": credential_ref},
        session=ctx,
        settings=settings,
    )
    return AccountAuthStatusOut.model_validate(payload)


@router.post(
    "/auth/accounts/{credential_ref}/authorization",
    response_model=WriteResponse[AccountAuthStatusOut],
)
async def auth_authorization_submit(
    credential_ref: str,
    body: AuthAuthorizationSubmitRequest,
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> WriteResponse[AccountAuthStatusOut]:
    """Submit one write-only native authorization answer."""
    payload = await _dispatch_auth_operation(
        "account.authorization.submit",
        {
            "credential_ref": credential_ref,
            "generation": body.generation,
            "answer": body.answer,
        },
        session=ctx,
        settings=settings,
    )
    return WriteResponse[AccountAuthStatusOut].model_validate(payload)


@router.delete(
    "/auth/accounts/{credential_ref}/authorization",
    response_model=WriteResponse[AccountAuthStatusOut],
)
async def auth_authorization_cancel(
    credential_ref: str,
    generation: int = Query(gt=0),
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> WriteResponse[AccountAuthStatusOut]:
    """Fence and cancel one native authorization generation."""
    payload = await _dispatch_auth_operation(
        "account.authorization.cancel",
        {"credential_ref": credential_ref, "generation": generation},
        session=ctx,
        settings=settings,
    )
    return WriteResponse[AccountAuthStatusOut].model_validate(payload)


@router.get(
    "/auth/oauth/callback",
    response_class=RedirectResponse,
    status_code=status.HTTP_303_SEE_OTHER,
)
@router.get("/auth/oauth/complete", response_class=RedirectResponse, include_in_schema=False)
async def auth_oauth_callback(
    request: Request,
    state_value: str | None = Query(default=None, alias="state", max_length=512),
    code: str | None = Query(default=None, max_length=4096),
    provider_error: str | None = Query(default=None, alias="error", max_length=200),
    realm_ids: list[Annotated[str, Field(max_length=32)]] | None = Query(
        default=None, alias="realmId", max_length=2
    ),
    _error_description: str | None = Query(
        default=None,
        alias="error_description",
        max_length=4096,
    ),
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> Response:
    """Complete one bound OAuth transaction and immediately leave the callback URL."""

    if settings.process_role == "server" and request.url.path.endswith("/callback"):
        # Strict cookies do not accompany cross-site provider redirects. Land
        # without consuming anything, then make a deliberate same-origin hop
        # with the owner's normal authenticated session. No provider code is
        # exchanged until the repository verifies the transaction's owner.
        query_values: list[tuple[str, str]] = []
        for key, value in (("state", state_value), ("code", code), ("error", provider_error)):
            if value is not None:
                query_values.append((key, value))
        query_values.extend(("realmId", value) for value in realm_ids or [])
        target = "/api/v1/auth/oauth/complete?" + urlencode(query_values)
        return HTMLResponse(
            "<!doctype html><html><head><title>Continue Account connection</title></head>"
            "<body><p>Continue with the StackOS user who started this Account connection.</p>"
            f'<a href="{escape(target, quote=True)}">Continue Account connection</a></body></html>',
            headers={
                "Cache-Control": "no-store",
                "Referrer-Policy": "no-referrer",
                "Content-Security-Policy": (
                    "default-src 'none'; frame-ancestors 'none'; base-uri 'none'"
                ),
                "X-Content-Type-Options": "nosniff",
            },
        )
    result = None
    err_type: str | None = None
    if state_value is not None:
        session = ctx.require_session()
        try:
            result = await AuthRepository(ctx).complete_oauth_callback(
                state=state_value,
                code=code,
                provider_error=provider_error,
                realm_ids=realm_ids,
                settings=settings,
            )
        except RepositoryError as exc:
            err_type = type(exc).__name__
            session.rollback()
        except Exception as exc:
            # Provider/library exceptions are deliberately collapsed here.
            err_type = type(exc).__name__
            session.rollback()
    callback_status = result.status if result is not None else "error"
    if callback_status not in {
        "connected",
        "authorization-denied",
        "repair-required",
        "stale-attempt",
    }:
        callback_status = "error"
    status_label = {
        "authorization-denied": "denied",
        "repair-required": "repair-required",
        "stale-attempt": "expired",
    }.get(callback_status, callback_status)
    provider_key = result.provider_key if result is not None else None
    if err_type is not None or status_label == "error":
        _log.warning(
            "auth.oauth.callback",
            outcome=status_label,
            provider_key=provider_key,
            error_type=err_type or ("missing_state" if state_value is None else None),
        )
    else:
        _log.info(
            "auth.oauth.callback",
            outcome=status_label,
            provider_key=provider_key,
        )
    query: dict[str, str] = {"oauth_status": status_label}
    if result is not None and result.provider_key is not None:
        query["provider_key"] = result.provider_key
    origin = (
        settings.server_url
        if settings.process_role == "server"
        else (f"http://{settings.host}:{settings.port}")
    )
    if (
        result is not None
        and result.return_surface == "project-connections"
        and result.attach_project_id is not None
    ):
        destination = f"{origin}/projects/{result.attach_project_id}/connections?{urlencode(query)}"
    else:
        destination = f"{origin}/accounts?{urlencode(query)}"
    return RedirectResponse(
        destination,
        status_code=status.HTTP_303_SEE_OTHER,
        headers={
            "Cache-Control": "no-store",
            "Pragma": "no-cache",
            "Referrer-Policy": "no-referrer",
            "Content-Security-Policy": "default-src 'none'",
        },
    )


@router.post(
    "/auth/accounts/{provider_key}",
    response_model=WriteResponse[AuthCredentialSetOut],
    status_code=status.HTTP_201_CREATED,
)
async def auth_store_credential(
    provider_key: str,
    body: AuthCredentialSetRequest,
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> WriteResponse[AuthCredentialSetOut]:
    """Create a reusable Account through the local-admin auth surface."""
    payload = await _dispatch_auth_operation(
        "account.create",
        {
            "provider_key": provider_key,
            "auth_method_key": body.auth_method_key,
            "display_name": body.display_name,
            "fields": body.fields,
            "expires_at": body.expires_at,
            "attach_project_id": body.attach_project_id,
        },
        session=ctx,
        settings=settings,
    )
    return WriteResponse[AuthCredentialSetOut].model_validate(payload)


@router.get(
    "/auth/accounts/{credential_ref}",
    response_model=AuthCredentialEditOut,
)
async def auth_get_credential(
    credential_ref: str,
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> AuthCredentialEditOut:
    """Return editable non-secret values and secret-presence flags."""
    payload = await _dispatch_auth_operation(
        "account.get",
        {"credential_ref": credential_ref},
        session=ctx,
        settings=settings,
    )
    return AuthCredentialEditOut.model_validate(payload)


@router.patch(
    "/auth/accounts/{credential_ref}",
    response_model=WriteResponse[AuthCredentialSetOut],
)
async def auth_update_credential(
    credential_ref: str,
    body: AuthCredentialUpdateRequest,
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> WriteResponse[AuthCredentialSetOut]:
    """Update safe fields and explicitly supplied secrets without exposing either."""
    payload = await _dispatch_auth_operation(
        "account.update",
        {
            "credential_ref": credential_ref,
            "fields": body.fields,
            "display_name": body.display_name,
        },
        session=ctx,
        settings=settings,
    )
    return WriteResponse[AuthCredentialSetOut].model_validate(payload)


@router.post(
    "/auth/accounts/{credential_ref}/test",
    response_model=WriteResponse[AuthTestOut],
)
async def auth_test(
    credential_ref: str,
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> WriteResponse[AuthTestOut]:
    """Run a sanitized provider credential test without returning secrets."""
    payload = await _dispatch_auth_operation(
        "account.test",
        {"credential_ref": credential_ref},
        session=ctx,
        settings=settings,
    )
    return WriteResponse[AuthTestOut].model_validate(payload)


@router.post(
    "/auth/accounts/{credential_ref}/revoke",
    response_model=WriteResponse[AuthRevokeOut],
)
async def auth_revoke(
    credential_ref: str,
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> WriteResponse[AuthRevokeOut]:
    """Revoke a provider credential through the local-admin REST surface."""
    payload = await _dispatch_auth_operation(
        "account.revoke",
        {"credential_ref": credential_ref},
        session=ctx,
        settings=settings,
    )
    return WriteResponse[AuthRevokeOut].model_validate(payload)


@router.post(
    "/projects/{project_id}/connections/accounts/{credential_ref}",
    response_model=WriteResponse[AccountOut],
)
async def attach_account(
    project_id: int,
    credential_ref: str,
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> WriteResponse[AccountOut]:
    """Attach one global Account to a project Connection."""
    payload = await _dispatch_auth_operation(
        "connection.attach",
        {"project_id": project_id, "credential_ref": credential_ref},
        session=ctx,
        settings=settings,
    )
    return WriteResponse[AccountOut].model_validate(payload)


@router.delete(
    "/projects/{project_id}/connections/accounts/{credential_ref}",
    response_model=WriteResponse[AccountOut],
)
async def detach_account(
    project_id: int,
    credential_ref: str,
    settings: Settings = Depends(get_settings),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> WriteResponse[AccountOut]:
    """Detach an Account without revoking or deleting it."""
    payload = await _dispatch_auth_operation(
        "connection.detach",
        {"project_id": project_id, "credential_ref": credential_ref},
        session=ctx,
        settings=settings,
    )
    return WriteResponse[AccountOut].model_validate(payload)


__all__ = ["router"]
