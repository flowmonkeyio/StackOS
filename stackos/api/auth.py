"""User auth endpoints and standalone UI console token bootstrap.

Selected servers use the registration/session routes below and reject the
standalone bootstrap. The remaining bootstrap description applies to local mode.

The Vue UI ships in the same origin as the daemon, but JavaScript in the
browser cannot read the token file at ``~/.local/state/stackos/auth.token``
directly (file system access is blocked). This endpoint is the bridge: the
SPA fetches a derived console bearer token at boot via a same-origin GET and
then attaches ``Authorization: Bearer <token>`` to subsequent REST requests.

**Whitelist note (security trade-off; documented in docs/security.md):**

This endpoint is added to ``WHITELIST_PREFIXES`` in
``stackos.auth`` so the unauthenticated browser can reach it. The
upstream defenders are:

1. ``HostHeaderMiddleware`` rejects any request whose ``Host:`` header is
   not loopback (``localhost``, ``127.0.0.1``, ``[::1]``) with 421 — so a
   cross-origin browser fetch with a forged Host header is blocked.
2. ``CORSMiddleware`` is configured ``same-origin`` only — a different
   site cannot read the response from JavaScript even if it triggered the
   request.
3. The daemon binds to ``127.0.0.1`` only (the CLI rejects ``--host
   0.0.0.0``), so off-machine callers can't reach the port at all.

The residual exposure is *another local process on the same machine* that
can connect to ``127.0.0.1:5180`` — those processes can fetch the token
just by GETting this endpoint. This is a regression from the file-mode-0600
posture in that narrow case, accepted as the cost of admitting a browser
client. The token returned here is REST-only and limited to reads, read-only
operation calls, and provider-auth setup writes; the disk-backed daemon token
remains the agent/MCP token for all other mutations.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal, cast
from urllib.parse import parse_qs, urlencode

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from stackos.api.deps import get_execution_context, get_settings
from stackos.auth import ServerAuth, check_server_origin, session_cookie_name
from stackos.config import Settings
from stackos.execution_context import ExecutionContext
from stackos.logging import get_logger

_log = get_logger("stackos.auth")
router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def _safe_auth_reason(exc: HTTPException) -> str:
    if isinstance(exc.detail, dict) and isinstance(exc.detail.get("code"), str):
        return exc.detail["code"]
    return f"http_{exc.status_code}"


class UiTokenResponse(BaseModel):
    """Wire shape for ``GET /api/v1/auth/ui-token``."""

    token: str


@router.get("/ui-token", response_model=UiTokenResponse)
async def get_ui_token(request: Request) -> UiTokenResponse:
    """Return the browser's console bearer token to the same-origin Vue UI.

    The token is derived once at app boot in ``server.create_app`` and stored
    on ``request.app.state.ui_token``; we just hand it back. No I/O,
    no allocation, no logging of the token value.
    """
    if request.app.state.settings.process_role == "server":
        raise HTTPException(401, {"code": "sign_in_required"})
    token: str = request.app.state.ui_token
    return UiTokenResponse(token=token)


def get_server_auth(
    settings: Annotated[Settings, Depends(get_settings)],
    ctx: Annotated[ExecutionContext, Depends(get_execution_context)],
) -> ServerAuth:
    return ServerAuth(settings, ctx)


Auth = Annotated[ServerAuth, Depends(get_server_auth)]


class EmailInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)


class LoginInput(EmailInput):
    password: SecretStr


class VerificationInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    token_hash: SecretStr
    type: Literal["signup", "recovery"]


CallbackPurpose = Literal["signup", "recovery", "unknown"]
CallbackOutcome = Literal[
    "pending", "success", "expired_or_used", "invalid", "retry", "sign_in_required"
]
CallbackNextAction = Literal[
    "sign_in",
    "set_password",
    "continue",
    "continue_reset",
    "confirm_email",
    "retry_verification",
    "resend_verification",
    "request_recovery",
]


class AuthCallbackResult(BaseModel):
    """Safe presentation facts returned by auth verification endpoints."""

    purpose: CallbackPurpose
    outcome: CallbackOutcome
    next_action: CallbackNextAction
    retryable: bool


class AuthRegisterResponse(BaseModel):
    status: Literal["verification_pending"]


class AuthResendResponse(BaseModel):
    status: Literal["verification_pending"]


class AuthRecoverResponse(BaseModel):
    status: Literal["recovery_email_sent"]


class AuthSessionResponse(BaseModel):
    status: Literal["authenticated", "recovery_required"]
    user_id: str
    environment_id: str
    csrf_token: str
    client_mode: Literal["desktop-catalogue"] | None = None


class AuthVerifyResponse(AuthSessionResponse):
    callback: AuthCallbackResult


class AuthRefreshResponse(BaseModel):
    status: Literal["authenticated"]
    csrf_token: str
    client_mode: Literal["desktop-catalogue"] | None = None


class AuthLogoutResponse(BaseModel):
    status: Literal["signed_out"]
    provider_revoked: bool | None = None
    client_mode: Literal["desktop-catalogue"] | None = None


class AuthPasswordResetResponse(BaseModel):
    status: Literal["password_reset_sign_in_required"]


def _callback_result(purpose: CallbackPurpose, outcome: CallbackOutcome) -> AuthCallbackResult:
    """Safe presentation facts; the shared client owns rendering and app return."""
    action: CallbackNextAction
    if outcome == "sign_in_required":
        action = "sign_in"
    elif outcome == "success":
        action = "set_password" if purpose == "recovery" else "continue"
    elif outcome == "pending":
        action = "continue_reset" if purpose == "recovery" else "confirm_email"
    elif outcome == "retry":
        action = "retry_verification"
    else:
        fallback_actions: dict[CallbackPurpose, CallbackNextAction] = {
            "signup": "resend_verification",
            "recovery": "request_recovery",
            "unknown": "sign_in",
        }
        action = fallback_actions[purpose]
    return AuthCallbackResult(
        purpose=purpose,
        outcome=outcome,
        next_action=action,
        retryable=outcome == "retry",
    )


def _callback_redirect(
    purpose: CallbackPurpose,
    outcome: CallbackOutcome,
    token: str = "",
) -> RedirectResponse:
    query = {"auth": "callback", "purpose": purpose, "outcome": outcome}
    if token and outcome in {"pending", "retry"}:
        query["token_hash"] = token
    # No caller-controlled destination or credential handoff to another app.
    return RedirectResponse(
        "/sign-in?" + urlencode(query),
        status_code=303,
        headers={"Cache-Control": "no-store", "Content-Security-Policy": "frame-ancestors 'none'"},
    )


def _callback_error(
    exc: HTTPException, purpose: CallbackPurpose, *, verification_completed: bool
) -> dict[str, Any]:
    code = exc.detail.get("code") if isinstance(exc.detail, dict) else None
    outcome: CallbackOutcome = "invalid"
    if verification_completed and purpose == "signup":
        # Email confirmation succeeded; another confirmation email is not
        # needed just because this browser session could not be established.
        outcome = "sign_in_required"
    elif (
        verification_completed
        or exc.status_code == 503
        or code == "verification_expired_or_invalid"
    ):
        # GoTrue's otp_expired covers expiration and replay; do not invent a
        # separate token ledger or probe accounts to guess which happened.
        # A completed exchange consumes the link even if local session creation
        # fails. Provider unavailability can also hide a completed exchange.
        outcome = "expired_or_used"
    elif exc.status_code in {409, 429}:
        outcome = "retry"
    return _callback_result(purpose, outcome).model_dump(mode="json")


class PasswordInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    password: SecretStr


def _password(value: SecretStr) -> str:
    password = value.get_secret_value()
    if not 8 <= len(password) <= 1024:
        raise HTTPException(400, {"code": "password_length", "minimum": 8, "maximum": 1024})
    return password


@router.post("/register", response_model=AuthRegisterResponse)
async def register(body: LoginInput, auth: Auth) -> AuthRegisterResponse:
    try:
        await auth.call(
            "POST", "signup", payload={"email": body.email, "password": _password(body.password)}
        )
    except HTTPException as exc:
        _log.warning(
            "auth.register",
            outcome="failed",
            status_code=exc.status_code,
            reason_code=_safe_auth_reason(exc),
            environment_id=auth.settings.environment_id,
        )
        raise
    _log.info(
        "auth.register",
        outcome="ok",
        environment_id=auth.settings.environment_id,
    )
    # Signup never adopts existing StackOS records and never silently signs in,
    # including when an incorrectly configured provider auto-confirms email.
    return AuthRegisterResponse(status="verification_pending")


@router.post("/login", response_model=AuthSessionResponse, response_model_exclude_none=True)
async def login(
    body: LoginInput, request: Request, response: Response, auth: Auth
) -> AuthSessionResponse:
    try:
        tokens = await auth.call(
            "POST",
            "token?grant_type=password",
            payload={
                "email": body.email,
                "password": _password(body.password),
            },
        )
        result = await auth.create(
            tokens,
            response,
            previous_cookie=request.cookies.get(session_cookie_name(auth.settings)),
        )
    except HTTPException as exc:
        _log.warning(
            "auth.login",
            outcome="failed",
            status_code=exc.status_code,
            reason_code=_safe_auth_reason(exc),
            environment_id=auth.settings.environment_id,
        )
        raise
    session_out = AuthSessionResponse.model_validate(result)
    _log.info(
        "auth.login",
        outcome="ok",
        user_id=session_out.user_id,
        environment_id=session_out.environment_id,
        recovery=session_out.status == "recovery_required",
    )
    return session_out


@router.post("/resend", response_model=AuthResendResponse)
async def resend(body: EmailInput, auth: Auth) -> AuthResendResponse:
    try:
        await auth.call("POST", "resend", payload={"email": body.email, "type": "signup"})
    except HTTPException as exc:
        _log.warning(
            "auth.resend",
            outcome="failed",
            status_code=exc.status_code,
            reason_code=_safe_auth_reason(exc),
            environment_id=auth.settings.environment_id,
        )
        raise
    _log.info(
        "auth.resend",
        outcome="ok",
        environment_id=auth.settings.environment_id,
    )
    return AuthResendResponse(status="verification_pending")


@router.post("/recover", response_model=AuthRecoverResponse)
async def recover(body: EmailInput, auth: Auth) -> AuthRecoverResponse:
    try:
        await auth.call("POST", "recover", payload={"email": body.email})
    except HTTPException as exc:
        _log.warning(
            "auth.recover",
            outcome="failed",
            status_code=exc.status_code,
            reason_code=_safe_auth_reason(exc),
            environment_id=auth.settings.environment_id,
        )
        raise
    _log.info(
        "auth.recover",
        outcome="ok",
        environment_id=auth.settings.environment_id,
    )
    return AuthRecoverResponse(status="recovery_email_sent")


@router.post("/verify", response_model=AuthVerifyResponse, response_model_exclude_none=True)
async def verify(
    body: VerificationInput, request: Request, response: Response, auth: Auth
) -> AuthVerifyResponse:
    verification_completed = False
    try:
        if not 1 <= len(body.token_hash.get_secret_value()) <= 1024:
            raise HTTPException(400, {"code": "verification_invalid"})
        tokens = await auth.call(
            "POST",
            "verify",
            payload={
                "token_hash": body.token_hash.get_secret_value(),
                "type": body.type,
            },
        )
        verification_completed = True
        result = await auth.create(
            tokens,
            response,
            recovery=body.type == "recovery",
            previous_cookie=request.cookies.get(session_cookie_name(auth.settings)),
        )
    except HTTPException as exc:
        detail: dict[str, Any] = (
            dict(exc.detail) if isinstance(exc.detail, dict) else {"code": "verification_invalid"}
        )
        detail["callback"] = _callback_error(
            exc, body.type, verification_completed=verification_completed
        )
        detail["retryable"] = detail["callback"]["retryable"]
        _log.warning(
            "auth.verify",
            outcome="failed",
            purpose=body.type,
            status_code=exc.status_code,
            reason_code=_safe_auth_reason(exc),
            environment_id=auth.settings.environment_id,
        )
        raise HTTPException(exc.status_code, detail) from exc
    verified = AuthVerifyResponse.model_validate(
        {**result, "callback": _callback_result(body.type, "success")}
    )
    _log.info(
        "auth.verify",
        outcome="ok",
        purpose=body.type,
        user_id=verified.user_id,
        environment_id=verified.environment_id,
    )
    return verified


@router.get("/callback", response_class=RedirectResponse, status_code=303)
async def verification_callback(request: Request, auth: Auth) -> RedirectResponse:
    # A scanner may follow this redirect and load the shared UI, but GET never
    # exchanges the one-time code, creates a session or performs a password reset.
    token = request.query_params.get("token_hash", "")
    kind = request.query_params.get("type", "")
    if kind not in {"signup", "recovery"}:
        _log.warning(
            "auth.callback",
            outcome="failed",
            method="GET",
            purpose="unknown",
            callback_outcome="invalid",
            environment_id=auth.settings.environment_id,
        )
        return _callback_redirect("unknown", "invalid")
    purpose: Literal["signup", "recovery"] = "signup" if kind == "signup" else "recovery"
    if (
        not token
        or len(token) > 1024
        or len(request.query_params.getlist("type")) != 1
        or len(request.query_params.getlist("token_hash")) != 1
    ):
        _log.warning(
            "auth.callback",
            outcome="failed",
            method="GET",
            purpose=purpose,
            callback_outcome="invalid",
            environment_id=auth.settings.environment_id,
        )
        return _callback_redirect(purpose, "invalid")
    _log.info(
        "auth.callback",
        outcome="ok",
        method="GET",
        purpose=purpose,
        callback_outcome="pending",
        environment_id=auth.settings.environment_id,
    )
    return _callback_redirect(purpose, "pending", token)


@router.post("/callback")
async def consume_callback(request: Request, auth: Auth) -> Response:
    try:
        check_server_origin(request, auth.settings, required=True)
    except HTTPException as exc:
        _log.warning(
            "auth.callback",
            outcome="failed",
            method="POST",
            status_code=exc.status_code,
            reason_code=_safe_auth_reason(exc),
            environment_id=auth.settings.environment_id,
        )
        raise
    raw = await request.body()
    if len(raw) > 4096:
        _log.warning(
            "auth.callback",
            outcome="failed",
            method="POST",
            purpose="unknown",
            callback_outcome="invalid",
            environment_id=auth.settings.environment_id,
        )
        return _callback_redirect("unknown", "invalid")
    values = parse_qs(raw.decode("utf-8", errors="replace"))
    token, kind = values.get("token_hash", [""])[0], values.get("type", [""])[0]
    if kind not in {"signup", "recovery"}:
        _log.warning(
            "auth.callback",
            outcome="failed",
            method="POST",
            purpose="unknown",
            callback_outcome="invalid",
            environment_id=auth.settings.environment_id,
        )
        return _callback_redirect("unknown", "invalid")
    purpose: Literal["signup", "recovery"] = "signup" if kind == "signup" else "recovery"
    if (
        not token
        or len(token) > 1024
        or len(values.get("token_hash", [])) != 1
        or len(values.get("type", [])) != 1
    ):
        _log.warning(
            "auth.callback",
            outcome="failed",
            method="POST",
            purpose=purpose,
            callback_outcome="invalid",
            environment_id=auth.settings.environment_id,
        )
        return _callback_redirect(purpose, "invalid")
    response = _callback_redirect(purpose, "success")
    try:
        await verify(
            VerificationInput(token_hash=SecretStr(token), type=purpose), request, response, auth
        )
    except HTTPException as exc:
        # Preserve the producer's exchange-phase classification, rather than
        # inferring retryability again from the local failure's HTTP status.
        result = cast(dict[str, Any], exc.detail)["callback"]
        _log.warning(
            "auth.callback",
            outcome="failed",
            method="POST",
            purpose=purpose,
            callback_outcome=result["outcome"],
            environment_id=auth.settings.environment_id,
        )
        return _callback_redirect(purpose, result["outcome"], token)
    _log.info(
        "auth.callback",
        outcome="ok",
        method="POST",
        purpose=purpose,
        callback_outcome="success",
        environment_id=auth.settings.environment_id,
    )
    return response


@router.get("/session", response_model=AuthSessionResponse, response_model_exclude_none=True)
async def user_session(request: Request, auth: Auth) -> AuthSessionResponse:
    row = auth.resolve(request)
    return AuthSessionResponse(
        status="recovery_required" if row.recovery else "authenticated",
        user_id=row.user_id,
        environment_id=row.environment_id,
        csrf_token=auth.tokens(row)["csrf"],
    )


@router.post("/refresh", response_model=AuthRefreshResponse, response_model_exclude_none=True)
async def refresh(request: Request, auth: Auth) -> AuthRefreshResponse:
    try:
        row = auth.resolve(request, lock=True)
        auth.csrf(request, row)
        await auth.renew(row)
        csrf_token = auth.tokens(row)["csrf"]
    except HTTPException as exc:
        _log.warning(
            "auth.refresh",
            outcome="failed",
            status_code=exc.status_code,
            reason_code=_safe_auth_reason(exc),
            environment_id=auth.settings.environment_id,
        )
        raise
    _log.info(
        "auth.refresh",
        outcome="ok",
        user_id=row.user_id,
        environment_id=row.environment_id,
    )
    return AuthRefreshResponse(status="authenticated", csrf_token=csrf_token)


@router.post("/logout", response_model=AuthLogoutResponse, response_model_exclude_none=True)
async def logout(request: Request, response: Response, auth: Auth) -> AuthLogoutResponse:
    try:
        row = auth.resolve(request, lock=True)
        auth.csrf(request, row)
        saved = auth.tokens(row)
        user_id = row.user_id
        environment_id = row.environment_id
        auth.invalidate_principal_token(str(saved.get("access_token") or ""))
        auth.sessions.delete_row(row)
    except HTTPException as exc:
        _log.warning(
            "auth.logout",
            outcome="failed",
            status_code=exc.status_code,
            reason_code=_safe_auth_reason(exc),
            environment_id=auth.settings.environment_id,
        )
        raise
    response.delete_cookie(
        session_cookie_name(auth.settings), path="/", httponly=True, samesite="strict"
    )
    remote_revoked = True
    try:
        await auth.call("POST", "logout?scope=local", access_token=saved["access_token"])
    except HTTPException:
        remote_revoked = False
    _log.info(
        "auth.logout",
        outcome="ok",
        user_id=user_id,
        environment_id=environment_id,
        provider_revoked=remote_revoked,
    )
    return AuthLogoutResponse(status="signed_out", provider_revoked=remote_revoked)


@router.post("/password", response_model=AuthPasswordResetResponse)
async def reset_password(
    body: PasswordInput, request: Request, response: Response, auth: Auth
) -> AuthPasswordResetResponse:
    try:
        row = auth.resolve(request, lock=True)
        auth.csrf(request, row)
        if not row.recovery:
            raise HTTPException(403, {"code": "recovery_required"})
        user_id = row.user_id
        environment_id = row.environment_id
        auth.sessions.lock_for_user(
            user_id=user_id,
            environment_id=environment_id,
        )
        await auth.call(
            "PUT",
            "user",
            payload={"password": _password(body.password)},
            access_token=auth.tokens(row)["access_token"],
        )
        auth.invalidate_principal_user(user_id)
        revoked_sessions = auth.sessions.delete_for_user(
            user_id=user_id,
            environment_id=environment_id,
        )
    except HTTPException as exc:
        _log.warning(
            "auth.password_reset",
            outcome="failed",
            status_code=exc.status_code,
            reason_code=_safe_auth_reason(exc),
            environment_id=auth.settings.environment_id,
        )
        raise
    response.delete_cookie(
        session_cookie_name(auth.settings), path="/", httponly=True, samesite="strict"
    )
    _log.info(
        "auth.password_reset",
        outcome="ok",
        user_id=user_id,
        environment_id=environment_id,
        revoked_sessions=revoked_sessions,
    )
    return AuthPasswordResetResponse(status="password_reset_sign_in_required")
