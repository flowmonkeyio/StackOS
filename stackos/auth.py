"""Standalone bearer authentication and selected-server user sessions.

Standalone uses a token at `state_dir/auth.token`, generated on first start.
Selected servers use provider-verified, environment-bound opaque sessions and
never accept standalone bootstrap/admin authority. Public health probes need
neither credential.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import stat
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from sqlmodel import Session
from starlette.requests import ClientDisconnect
from starlette.responses import Response
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stackos.config import Settings
from stackos.crypto import CryptoError, decrypt, encrypt, load_seed
from stackos.db.model_auth import UserSession
from stackos.execution_context import (
    ExecutionContext,
    SurfaceKind,
    bind_execution_context,
    normalize_trace_id,
    resolve_session_and_context,
)
from stackos.logging import get_logger, request_id_var
from stackos.repositories.user_sessions import UserSessionRepository

_log = get_logger("stackos.auth")

# Bearer-token enforcement is scoped to API surfaces only. The browser must
# be able to load the static UI bundle (`/`, `/assets/*`, `/favicon.ico`)
# *without* a token — the HTML/JS shell is harmless on its own; subsequent
# `/api/v1/*` calls from the loaded UI carry the token via fetch headers
# (token plumbing per D5; full UI flow lands in M2/M3). OpenAPI/docs paths
# (`/api/openapi.json`, `/api/docs`) are also public for local-dev ergonomics
# — they expose schema only, never grant access.
PROTECTED_PREFIXES: tuple[str, ...] = ("/api/v1", "/mcp")

# Inside the protected surfaces, these paths bypass the bearer-token check.
# Each entry is justified below; do NOT add to this list without an explicit
# threat-model note and same-origin/Host-check coverage.
#
# - ``/api/v1/health``: ``doctor`` probes liveness *before* it has resolved
#   the token (e.g., when diagnosing token-related failures themselves).
# - ``/api/v1/auth/ui-token``: the same-origin Vue UI cannot read the token
#   file from the browser, so it fetches a derived console token at boot via
#   this endpoint. The HostHeaderMiddleware (loopback-only) and CORSMiddleware
#   (same-origin) form the upstream guard. Trade-off documented in
#   ``docs/security.md`` and in ``stackos/api/auth.py``.
# - ``/api/v1/ingress/slack``: Slack Events API and Interactivity requests
#   cannot carry the daemon bearer token. The route verifies Slack's
#   `X-Slack-Signature` HMAC against the encrypted Slack signing secret and
#   checks the replay-window timestamp before it writes communication resources
#   or agent requests. HostHeaderMiddleware permits tunnel/deployed Host headers
#   only on provider ingress paths; every non-ingress API path remains
#   loopback-host guarded.
# - ``/api/v1/ingress/hubspot``: HubSpot webhooks and custom workflow-action
#   requests cannot carry the daemon token. The route validates HubSpot's v3
#   timestamped HMAC or documented workflow-action v2 signature against the
#   encrypted OAuth app secret before writing events or agent requests.
WHITELIST_PREFIXES: tuple[str, ...] = (
    "/api/v1/health",
    "/api/v1/auth/ui-token",
    "/api/v1/ingress/slack",
    "/api/v1/ingress/hubspot",
)
_OAUTH_CALLBACK_PATH = "/api/v1/auth/oauth/callback"

_TOKEN_BYTES = 32
_REQUIRED_MODE = 0o600
_UI_TOKEN_MESSAGE = b"stackos-ui-console-v1"
_UI_SAFE_METHODS: frozenset[str] = frozenset({"GET", "HEAD", "OPTIONS"})


class TokenFileError(RuntimeError):
    """Raised when the auth token file exists but has the wrong permissions.

    We refuse to start the daemon rather than silently fix the mode — a
    too-wide token file is a "wrong machine, wrong user, or wrong umask"
    signal worth surfacing to the operator.
    """


def _file_mode_bits(path: Path) -> int:
    """Return the permission bits of `path`, masked to standard rwx triplets."""
    return stat.S_IMODE(path.stat().st_mode)


def ensure_token(token_path: Path) -> str:
    """Return the bearer token at `token_path`, generating it if absent.

    On generation: 32 bytes from `os.urandom`, urlsafe-base64 encoded, written
    with mode 0600 via `os.open(O_CREAT|O_EXCL, 0o600)` so we never race a
    co-tenant into reading a freshly-created world-readable file.

    On existing file: refuse if the mode is anything other than 0600 — the
    operator has likely run a `chmod` or restored from a sloppy backup; the
    daemon must not paper over that.
    """
    if token_path.exists():
        mode = _file_mode_bits(token_path)
        if mode != _REQUIRED_MODE:
            raise TokenFileError(
                f"auth token at {token_path} has mode {oct(mode)}; expected {oct(_REQUIRED_MODE)}"
            )
        return token_path.read_text(encoding="utf-8").strip()

    # Atomic create-and-restrict; defends against TOCTOU.
    token_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(
        token_path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL,
        _REQUIRED_MODE,
    )
    try:
        token = secrets.token_urlsafe(_TOKEN_BYTES)
        os.write(fd, token.encode("utf-8"))
    finally:
        os.close(fd)
    # `os.open` honours umask on some platforms — re-chmod to be sure.
    os.chmod(token_path, _REQUIRED_MODE)
    return token


def derive_ui_token(token: str) -> str:
    """Derive the browser's console bearer token from the daemon token.

    The daemon token remains the write-capable local-admin token stored on disk.
    The derived UI token is what ``/api/v1/auth/ui-token`` returns; middleware
    accepts it only for safe REST reads, read-only operation calls, project
    creation setup, narrow provider-auth/setup writes, and explicit local
    console operations such as task status updates.
    """
    digest = hmac.new(token.encode("utf-8"), _UI_TOKEN_MESSAGE, hashlib.sha256).digest()
    encoded = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return f"ui_console_{encoded}"


def requires_auth(path: str) -> bool:
    """Return True if `path` must carry a valid bearer token.

    True only for protected API surfaces (`/api/v1/*`, `/mcp/*`) minus the
    explicit whitelist. Everything else — static UI, openapi.json, docs UI —
    passes through without auth.
    """
    for whitelisted in WHITELIST_PREFIXES:
        if path == whitelisted or path.startswith(whitelisted + "/"):
            return False
    for protected in PROTECTED_PREFIXES:
        if path == protected or path.startswith(protected + "/"):
            return True
    return False


def _allows_ui_read(path: str, method: str) -> bool:
    """Return True when a UI token may read this request."""
    if method.upper() not in _UI_SAFE_METHODS:
        return False
    return path == "/api/v1" or path.startswith("/api/v1/")


def _allows_ui_read_operation_call(
    path: str, method: str, *, registry: object | None = None
) -> bool:
    """Return True for POST transport calls whose operation spec is read-only."""
    if method.upper() != "POST":
        return False
    segments = path.strip("/").split("/")
    if (
        len(segments) != 5
        or segments[:3] != ["api", "v1", "operations"]
        or segments[4] != "call"
        or not segments[3]
    ):
        return False

    from stackos.operations.registry import OperationRegistry, build_operation_registry
    from stackos.repositories.base import NotFoundError

    active_registry = (
        registry if isinstance(registry, OperationRegistry) else build_operation_registry()
    )
    try:
        spec = active_registry.get(segments[3], surface="rest")
    except NotFoundError:
        return False
    return spec.read_only


def _allows_ui_console_operation_call(
    path: str, method: str, *, registry: object | None = None
) -> bool:
    """Return True when the operation's REST contract is explicitly browser-safe."""
    if method.upper() != "POST":
        return False
    segments = path.strip("/").split("/")
    if (
        len(segments) != 5
        or segments[:3] != ["api", "v1", "operations"]
        or segments[4] != "call"
        or not segments[3]
    ):
        return False
    from stackos.operations.registry import OperationRegistry, build_operation_registry
    from stackos.repositories.base import NotFoundError

    active_registry = (
        registry if isinstance(registry, OperationRegistry) else build_operation_registry()
    )
    try:
        spec = active_registry.get(segments[3], surface="rest")
    except NotFoundError:
        return False
    return spec.surfaces.rest.browser_safe


def _allows_ui_auth_setup(path: str, method: str) -> bool:
    """Return True for the only local-admin writes the browser may perform.

    The browser never receives the daemon token and cannot access MCP. The
    console token can manage global Account setup and explicit project
    Connection attachments. This closed method/path matcher must change with
    the registered auth operation surface; namespace-prefix authorization is
    deliberately forbidden.
    """
    method = method.upper()
    segments = path.strip("/").split("/")
    if segments[:4] == ["api", "v1", "auth", "accounts"]:
        if len(segments) == 5:
            return method in {"POST", "PATCH"}
        if len(segments) == 6 and segments[5] in {"start", "test", "revoke"}:
            return method == "POST"
        if len(segments) == 6 and segments[5] == "authorization":
            return method in {"POST", "DELETE"}
        return False
    if (
        len(segments) == 9
        and segments[:3] == ["api", "v1", "projects"]
        and segments[3].isdigit()
        and segments[4:6] == ["connections", "accounts"]
        and bool(segments[6])
        and segments[7] == "session"
        and segments[8] in {"connect", "disconnect"}
    ):
        return method == "POST"
    return (
        len(segments) == 7
        and segments[:3] == ["api", "v1", "projects"]
        and segments[3].isdigit()
        and segments[4:6] == ["connections", "accounts"]
        and method in {"POST", "DELETE"}
    )


def _allows_ui_project_setup(path: str, method: str) -> bool:
    """Return True for the local browser's project creation setup mutation."""
    return method.upper() == "POST" and path == "/api/v1/projects"


def _allows_ui_plugin_enable(path: str, method: str) -> bool:
    """Allow only explicit enablement of an installed plugin in a positive project."""
    segments = path.split("/")
    return (
        method.upper() == "POST"
        and len(segments) == 8
        and segments[:4] == ["", "api", "v1", "projects"]
        and segments[4].isascii()
        and segments[4].isdigit()
        and bool(segments[4].lstrip("0"))
        and segments[5] == "plugins"
        and bool(segments[6])
        and segments[7] == "enable"
    )


def _ui_scope_for_request(path: str, method: str, *, registry: object | None = None) -> str | None:
    if _allows_ui_read(path, method):
        return "ui-read"
    if _allows_ui_read_operation_call(path, method, registry=registry):
        return "ui-read-operation"
    if _allows_ui_console_operation_call(path, method, registry=registry):
        return "ui-console-operation"
    if _allows_ui_project_setup(path, method):
        return "ui-project-setup"
    if _allows_ui_plugin_enable(path, method):
        return "ui-plugin-enable"
    if _allows_ui_auth_setup(path, method):
        return "ui-auth-setup"
    return None


_SERVER_PUBLIC_AUTH_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/v1/auth/callback"),
        ("GET", "/api/v1/auth/oauth/callback"),
        *(
            ("POST", f"/api/v1/auth/{name}")
            for name in ("register", "login", "verify", "callback", "resend", "recover")
        ),
    }
)


def webhook_provider_for_path(path: str) -> str | None:
    """Return the webhook provider key for Slack/HubSpot ingress paths, else None."""
    if path == "/api/v1/ingress/slack" or path.startswith("/api/v1/ingress/slack/"):
        return "slack"
    if path == "/api/v1/ingress/hubspot" or path.startswith("/api/v1/ingress/hubspot/"):
        return "hubspot"
    return None


def _request_trace_id(request: Request) -> str:
    return normalize_trace_id(
        request_id_var.get(),
        request.headers.get("x-trace-id"),
        request.headers.get("x-request-id"),
    )


def _wrap_send_headers(send: Send, extra_headers: dict[str, str]) -> Send:
    lower_keys = {key.lower().encode("latin-1") for key in extra_headers}
    encoded_extra = [
        (key.lower().encode("latin-1"), value.encode("latin-1"))
        for key, value in extra_headers.items()
    ]

    async def send_with_headers(message: Message) -> None:
        if message["type"] == "http.response.start":
            raw_headers = list(message.get("headers", ()))
            filtered = [(k, v) for k, v in raw_headers if k.lower() not in lower_keys]
            filtered.extend(encoded_extra)
            message = {**message, "headers": filtered}
        await send(message)

    return send_with_headers


class BearerTokenMiddleware:
    """Pure ASGI middleware enforcing standalone bearer tokens and server user sessions.

    The daemon token is write-capable local-admin authority used by REST callers
    and the local MCP bridge process. The bridge does not reveal that token to
    agents; agent workflow execution is gated inside MCP by run-plan grants.
    The UI token is REST-only and limited to reads, read-only operation calls,
    setup writes, and explicit local-console writes needed by the product UI.
    It cannot access MCP or general mutation routes.
    Token values are supplied at construction time so middleware setup never
    re-reads the file at request time. Token rotation requires a daemon restart,
    which matches the spec (rotation runs via `make install`).

    Because this middleware is pure ASGI rather than Starlette's
    ``BaseHTTPMiddleware``, ``bind_execution_context`` stays active across the
    entire downstream lifetime, including ``StreamingResponse`` / SSE body
    generators, ``FileResponse`` streaming, and ``BackgroundTask`` callbacks.
    """

    def __init__(self, app: ASGIApp, *, token: str, ui_token: str | None = None) -> None:
        self.app = app
        self._token = token
        self._ui_token = (
            ui_token if ui_token is not None else (derive_ui_token(token) if token else "")
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Verify request authority and bind ``ExecutionContext`` for the full ASGI call."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request = Request(scope, receive)
        app_obj = scope.get("app")
        app_state = getattr(app_obj, "state", None)
        settings = getattr(app_state, "settings", None)
        if settings is not None and settings.process_role == "server":
            await _server_dispatch(self.app, scope, receive, send, request, settings)
            return

        path = request.url.path
        webhook_provider = webhook_provider_for_path(path)
        if webhook_provider is not None:
            webhook_ctx = ExecutionContext.for_webhook_ingress(
                provider=webhook_provider,
                process_role="standalone",
                trace_id=_request_trace_id(request),
            )
            request.state.auth_scope = webhook_ctx.auth_scope
            request.state.execution_context = webhook_ctx
            with bind_execution_context(webhook_ctx):
                await self.app(scope, receive, send)
            return

        if request.method == "GET" and path == _OAUTH_CALLBACK_PATH:
            # This exact route is authorized by the short-lived, bound,
            # one-time OAuth transaction. No other method/path inherits it.
            oauth_ctx = ExecutionContext.for_public_auth(
                process_role="standalone",
                trace_id=_request_trace_id(request),
                surface="rest",
            )
            request.state.auth_scope = oauth_ctx.auth_scope
            request.state.execution_context = oauth_ctx
            with bind_execution_context(oauth_ctx):
                await self.app(scope, receive, send)
            return

        if not requires_auth(path):
            await self.app(scope, receive, send)
            return

        header = request.headers.get("authorization", "")
        scheme, _, value = header.partition(" ")
        if scheme.lower() != "bearer" or not value:
            _log.warning(
                "auth.denied",
                reason_code="missing_bearer_token",
                status_code=401,
                method=request.method,
                path=path,
            )
            response = JSONResponse(
                {"detail": "missing bearer token"},
                status_code=401,
                headers={"www-authenticate": 'Bearer realm="stackos"'},
            )
            await response(scope, receive, send)
            return

        surface: SurfaceKind = "mcp" if path.startswith("/mcp") else "rest"
        if self._token and secrets.compare_digest(value, self._token):
            request.state.auth_scope = "daemon-admin"
            ctx = ExecutionContext.for_standalone(
                trace_id=_request_trace_id(request),
                surface=surface,
                auth_scope="daemon-admin",
            )
            request.state.execution_context = ctx
            with bind_execution_context(ctx):
                await self.app(scope, receive, send)
            return

        if self._ui_token and secrets.compare_digest(value, self._ui_token):
            registry = getattr(app_state, "operation_registry", None)
            ui_scope = _ui_scope_for_request(path, request.method, registry=registry)
            if ui_scope is None:
                _log.warning(
                    "auth.denied",
                    reason_code="ui_scope_denied",
                    status_code=403,
                    method=request.method,
                    path=path,
                )
                response = JSONResponse(
                    {
                        "detail": (
                            "UI token can only read REST data, call read-only or explicitly "
                            "browser-safe operations, create projects, enable installed plugins "
                            "without configuration changes, and manage provider "
                            "auth setup; use the daemon token for other mutations"
                        )
                    },
                    status_code=403,
                )
                await response(scope, receive, send)
                return
            downstream_receive: Receive = receive
            if ui_scope == "ui-plugin-enable":
                # Authorize the actual body, not the lossy Pydantic projection:
                # unknown keys and even config_json:null are outside UI authority.
                try:
                    body = await request.body()
                except ClientDisconnect:
                    return
                try:
                    empty = not body or json.loads(body) == {}
                except (ValueError, UnicodeDecodeError):
                    empty = False
                if not empty:
                    _log.warning(
                        "auth.denied",
                        reason_code="ui_plugin_enable_body_denied",
                        status_code=403,
                        method=request.method,
                        path=path,
                    )
                    response = JSONResponse(
                        {"detail": "UI plugin enablement accepts only an absent body or {}"},
                        status_code=403,
                    )
                    await response(scope, receive, send)
                    return
                body_replayed = False

                async def replay_receive() -> Message:
                    nonlocal body_replayed
                    if not body_replayed:
                        body_replayed = True
                        return {"type": "http.request", "body": body, "more_body": False}
                    return await receive()

                downstream_receive = replay_receive

            request.state.auth_scope = ui_scope
            ctx = ExecutionContext.for_standalone(
                trace_id=_request_trace_id(request),
                surface=surface,
                auth_scope=ui_scope,
            )
            request.state.execution_context = ctx
            with bind_execution_context(ctx):
                await self.app(scope, downstream_receive, send)
            return

        _log.warning(
            "auth.denied",
            reason_code="invalid_bearer_token",
            status_code=401,
            method=request.method,
            path=path,
        )
        response = JSONResponse(
            {"detail": "invalid bearer token"},
            status_code=401,
            headers={"www-authenticate": 'Bearer realm="stackos"'},
        )
        await response(scope, receive, send)


@dataclass(frozen=True)
class UserPrincipal:
    """Provider-verified identity, never a caller-supplied owner ID."""

    user_id: str
    environment_id: str


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class _PrincipalVerifyCache:
    """Bounded, thread-safe short-TTL cache for Supabase principal verifications."""

    def __init__(self, *, max_entries: int = 512) -> None:
        self._max_entries = max_entries
        self._lock = threading.Lock()
        self._entries: OrderedDict[str, tuple[float, UserPrincipal]] = OrderedDict()

    @staticmethod
    def key(
        *,
        environment_id: str,
        server_url: str,
        supabase_url: str,
        access_token: str,
    ) -> str:
        raw = f"{environment_id}\0{server_url}\0{supabase_url}\0{access_token}"
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def get(self, cache_key: str) -> UserPrincipal | None:
        now = time.monotonic()
        with self._lock:
            entry = self._entries.get(cache_key)
            if entry is None:
                return None
            expires_at, principal = entry
            if expires_at <= now:
                self._entries.pop(cache_key, None)
                return None
            self._entries.move_to_end(cache_key)
            return principal

    def put(self, cache_key: str, principal: UserPrincipal, *, ttl_seconds: float) -> None:
        if ttl_seconds <= 0:
            return
        expires_at = time.monotonic() + ttl_seconds
        with self._lock:
            self._entries[cache_key] = (expires_at, principal)
            self._entries.move_to_end(cache_key)
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)

    def invalidate_key(self, cache_key: str) -> None:
        with self._lock:
            self._entries.pop(cache_key, None)

    def invalidate_user(self, *, environment_id: str, user_id: str) -> None:
        with self._lock:
            stale = [
                key
                for key, (_exp, principal) in self._entries.items()
                if principal.environment_id == environment_id and principal.user_id == user_id
            ]
            for key in stale:
                self._entries.pop(key, None)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()


_PRINCIPAL_VERIFY_CACHE = _PrincipalVerifyCache(max_entries=512)


def clear_principal_verify_cache() -> None:
    """Clear all cached Supabase principal verifications."""
    _PRINCIPAL_VERIFY_CACHE.clear()


def session_cookie_name(settings: Settings) -> str:
    # Cookies ignore ports. Bind both the name and persisted credential to the
    # exact selected origin, even when two environments share 127.0.0.1.
    return "stackos_session_" + _digest(f"{settings.environment_id}:{settings.server_url}")[:24]


class ServerAuth:
    """Supabase transport and minimal server session ownership."""

    def __init__(
        self,
        settings: Settings,
        session_or_ctx: Session | ExecutionContext,
    ) -> None:
        if settings.process_role != "server":
            raise HTTPException(404, "user authentication requires the selected server")
        self.settings = settings
        self.session, self._ctx = resolve_session_and_context(session_or_ctx)
        self.sessions = UserSessionRepository(session_or_ctx)

    def _principal_cache_key(self, access_token: str) -> str:
        return _PrincipalVerifyCache.key(
            environment_id=self.settings.environment_id or "",
            server_url=self.settings.server_url or "",
            supabase_url=self.settings.supabase_url or "",
            access_token=access_token,
        )

    def invalidate_principal_token(self, access_token: str) -> None:
        if access_token:
            _PRINCIPAL_VERIFY_CACHE.invalidate_key(self._principal_cache_key(access_token))

    def invalidate_principal_user(self, user_id: str) -> None:
        _PRINCIPAL_VERIFY_CACHE.invalidate_user(
            environment_id=self.settings.environment_id or "",
            user_id=user_id,
        )

    async def call(
        self,
        method: str,
        path: str,
        *,
        payload: dict[str, Any] | None = None,
        access_token: str | None = None,
    ) -> dict[str, Any]:
        assert self.settings.supabase_anon_key is not None
        headers = {"apikey": self.settings.supabase_anon_key.get_secret_value()}
        if access_token:
            headers["Authorization"] = f"Bearer {access_token}"
        try:
            async with httpx.AsyncClient(
                timeout=10, follow_redirects=False, trust_env=False
            ) as client:
                response = await client.request(
                    method,
                    f"{self.settings.supabase_url}/auth/v1/{path}",
                    headers=headers,
                    json=payload,
                )
            if not response.is_success:
                code = "authentication_failed"
                if response.status_code == 429:
                    raise HTTPException(429, {"code": "retry_later", "retryable": True})
                if response.status_code >= 500:
                    raise HTTPException(503, {"code": "auth_unavailable", "retryable": True})
                if path.startswith("token"):
                    code = "sign_in_failed_or_email_unverified"
                if path == "verify":
                    try:
                        error = response.json()
                    except ValueError:
                        error = {}
                    code = (
                        "verification_expired_or_invalid"
                        if (isinstance(error, dict) and error.get("error_code") == "otp_expired")
                        else "verification_invalid"
                    )
                raise HTTPException(401, {"code": code, "retryable": False})
            result = response.json() if response.content else {}
            if not isinstance(result, dict):
                raise ValueError("unexpected Auth response")
            return result
        except (httpx.HTTPError, ValueError) as exc:
            raise HTTPException(503, {"code": "auth_unavailable", "retryable": True}) from exc

    async def principal(self, access_token: str, *, bypass_cache: bool = False) -> UserPrincipal:
        ttl = self.settings.auth_verify_cache_ttl_seconds
        cache_key: str | None = None
        if ttl > 0 and not bypass_cache and access_token:
            cache_key = self._principal_cache_key(access_token)
            cached = _PRINCIPAL_VERIFY_CACHE.get(cache_key)
            if cached is not None:
                return cached
        user = await self.call("GET", "user", access_token=access_token)
        try:
            user_id = str(UUID(user["id"]))
            if not user.get("email_confirmed_at"):
                raise ValueError("email not verified")
        except (KeyError, ValueError, TypeError) as exc:
            raise HTTPException(401, {"code": "email_verification_required"}) from exc
        verified = UserPrincipal(user_id, self.settings.environment_id or "")
        if cache_key is not None:
            _PRINCIPAL_VERIFY_CACHE.put(cache_key, verified, ttl_seconds=ttl)
        return verified

    def tokens(self, row: UserSession) -> dict[str, Any]:
        try:
            return json.loads(
                decrypt(
                    row.encrypted_payload,
                    nonce=row.nonce,
                    project_id=None,
                    kind=f"user-session:{row.environment_id}:{row.server_origin}:{row.token_digest}",
                    seed=load_seed(self.settings.seed_path),
                )
            )
        except (CryptoError, ValueError) as exc:
            raise HTTPException(401, {"code": "session_invalid_sign_in_required"}) from exc

    def _encrypt_tokens(
        self,
        *,
        environment_id: str,
        server_origin: str,
        token_digest: str,
        tokens: dict[str, Any],
    ) -> tuple[bytes, bytes]:
        return encrypt(
            json.dumps(tokens).encode(),
            project_id=None,
            kind=f"user-session:{environment_id}:{server_origin}:{token_digest}",
            seed=load_seed(self.settings.seed_path),
        )

    def save_tokens(self, row: UserSession, tokens: dict[str, Any]) -> None:
        encrypted_payload, nonce = self._encrypt_tokens(
            environment_id=row.environment_id,
            server_origin=row.server_origin,
            token_digest=row.token_digest,
            tokens=tokens,
        )
        self.sessions.update_tokens(row, encrypted_payload=encrypted_payload, nonce=nonce)

    async def renew(self, row: UserSession) -> UserPrincipal:
        """Rotate credentials for an already resolved, locked server session."""
        saved = self.tokens(row)
        old_access_token = saved.get("access_token", "")
        if isinstance(old_access_token, str) and old_access_token:
            self.invalidate_principal_token(old_access_token)
        tokens = await self.call(
            "POST",
            "token?grant_type=refresh_token",
            payload={"refresh_token": saved["refresh_token"]},
        )
        principal = await self.principal(tokens.get("access_token", ""), bypass_cache=True)
        if principal.user_id != row.user_id:
            raise HTTPException(401, {"code": "session_invalid"})
        if row.expires_at <= time.time():
            raise HTTPException(401, {"code": "session_expired_or_invalid"})
        self.save_tokens(
            row,
            {
                "access_token": tokens["access_token"],
                "refresh_token": tokens["refresh_token"],
                "csrf": saved["csrf"],
            },
        )
        return principal

    async def create(
        self,
        tokens: dict[str, Any],
        response: Response,
        *,
        recovery: bool = False,
        previous_cookie: str | None = None,
    ) -> dict[str, Any]:
        principal = await self.principal(tokens.get("access_token", ""), bypass_cache=True)
        if not tokens.get("refresh_token"):
            raise HTTPException(401, {"code": "session_missing"})
        opaque, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        token_digest = _digest(opaque)
        server_origin = self.settings.server_url or ""
        encrypted_payload, nonce = self._encrypt_tokens(
            environment_id=principal.environment_id,
            server_origin=server_origin,
            token_digest=token_digest,
            tokens={
                "access_token": tokens["access_token"],
                "refresh_token": tokens["refresh_token"],
                "csrf": csrf,
            },
        )
        self.sessions.create(
            token_digest=token_digest,
            environment_id=principal.environment_id,
            server_origin=server_origin,
            user_id=principal.user_id,
            csrf_digest=_digest(csrf),
            encrypted_payload=encrypted_payload,
            nonce=nonce,
            expires_at=int(time.time()) + (900 if recovery else 604800),
            recovery=recovery,
            replace_digest=_digest(previous_cookie) if previous_cookie else None,
        )
        response.set_cookie(
            session_cookie_name(self.settings),
            opaque,
            httponly=True,
            secure=(self.settings.server_url or "").startswith("https:"),
            samesite="strict",
            max_age=900 if recovery else 604800,
            path="/",
        )
        return {
            "status": "recovery_required" if recovery else "authenticated",
            "user_id": principal.user_id,
            "environment_id": principal.environment_id,
            "csrf_token": csrf,
        }

    def resolve(self, request: Request, *, lock: bool = False) -> UserSession:
        value = request.cookies.get(session_cookie_name(self.settings), "")
        token_digest = _digest(value)
        if lock:
            rows = self.sessions.lock_by_digest(token_digest)
            row = rows[0] if rows else None
        else:
            row = self.sessions.get_by_digest(token_digest)
        if (
            row is None
            or row.environment_id != self.settings.environment_id
            or row.server_origin != self.settings.server_url
            or row.expires_at <= time.time()
        ):
            raise HTTPException(401, {"code": "session_expired_or_invalid"})
        return row

    def csrf(self, request: Request, row: UserSession) -> None:
        check_server_origin(request, self.settings, required=True)
        if not secrets.compare_digest(
            _digest(request.headers.get("x-csrf-token", "")), row.csrf_digest
        ):
            raise HTTPException(403, {"code": "csrf_failed"})


def check_server_origin(request: Request, settings: Settings, *, required: bool) -> None:
    origin = request.headers.get("origin")
    if (
        (required or origin is not None) and origin != settings.server_url
    ) or f"{request.url.scheme}://{request.url.netloc}" != settings.server_url:
        raise HTTPException(403, {"code": "origin_failed"})


async def _server_dispatch(
    app: ASGIApp,
    scope: Scope,
    receive: Receive,
    send: Send,
    request: Request,
    settings: Settings,
) -> None:
    """No local-admin/bootstrap fallback in a selected online environment."""
    path, method = request.url.path, request.method
    if not (path.startswith(("/api/", "/mcp", "/generated-assets"))):
        if path == "/sign-in":
            # The shared callback UI inherits the old confirmation page's
            # framing and query-referrer boundaries without separate HTML.
            wrapped_send = _wrap_send_headers(
                send,
                {
                    "Cache-Control": "no-store",
                    "Referrer-Policy": "strict-origin",
                    "Content-Security-Policy": "frame-ancestors 'none'",
                },
            )
            await app(scope, receive, wrapped_send)
            return
        await app(scope, receive, send)
        return

    api_send = (
        _wrap_send_headers(
            send,
            {
                "Cache-Control": "no-store",
                # Chromium makes form Origin null under no-referrer. Sending
                # only the origin preserves CSRF enforcement without the code.
                "Referrer-Policy": (
                    "strict-origin"
                    if (method, path) == ("GET", "/api/v1/auth/callback")
                    else "no-referrer"
                ),
            },
        )
        if path.startswith("/api/v1/")
        else send
    )

    dispatch_ctx: ExecutionContext | None = None
    try:
        check_server_origin(request, settings, required=method not in {"GET", "HEAD", "OPTIONS"})
        trace_id = _request_trace_id(request)
        surface: SurfaceKind = "mcp" if path.startswith("/mcp") else "rest"
        if (method, path) == ("GET", "/api/v1/health"):
            dispatch_ctx = None
        elif (method, path) in _SERVER_PUBLIC_AUTH_ROUTES:
            public_ctx = ExecutionContext.for_public_auth(
                process_role="server",
                environment_id=settings.environment_id,
                trace_id=trace_id,
                surface=surface,
            )
            request.state.auth_scope = public_ctx.auth_scope
            request.state.execution_context = public_ctx
            dispatch_ctx = public_ctx
        elif request.headers.get("Authorization", "").startswith("Bearer stackos_runtime_"):
            # A computer credential is never a user session or local-admin token.
            # Admit only its finite operation set, even when cookies are also sent.
            from stackos.operations.local_runtime import RUNTIME_OPERATIONS
            from stackos.repositories.base import RepositoryError
            from stackos.repositories.workspaces import LocalRuntimeConnectionRepository

            allowed_paths = {f"/api/v1/operations/{name}/call" for name in RUNTIME_OPERATIONS}
            from stackos.operations.desktop import AVAILABILITY_PATH

            allowed_paths.add(AVAILABILITY_PATH)
            if method != "POST" or path not in allowed_paths:
                raise HTTPException(403, {"code": "runtime_scope_denied"})
            with Session(request.app.state.engine) as session:
                auth_ctx = ExecutionContext.for_public_auth(
                    process_role="server",
                    environment_id=settings.environment_id,
                    trace_id=trace_id,
                    surface=surface,
                    session=session,
                )
                try:
                    runtime_connection = LocalRuntimeConnectionRepository(auth_ctx).authenticate(
                        request.headers["Authorization"][7:],
                        environment_id=settings.environment_id or "",
                        server_origin=settings.server_url or "",
                    )
                except RepositoryError:
                    raise HTTPException(401, {"code": "connection_unavailable"}) from None
                request.state.principal = UserPrincipal(
                    runtime_connection.owner_user_id, runtime_connection.environment_id
                )
                request.state.local_runtime_connection_id = runtime_connection.id
                request.state.auth_scope = "local-runtime"
            runtime_ctx = ExecutionContext.for_local_runtime(
                user_id=runtime_connection.owner_user_id,
                environment_id=runtime_connection.environment_id,
                connection_id=runtime_connection.id,
                trace_id=trace_id,
                surface=surface,
                auth_scope="local-runtime",
            )
            request.state.execution_context = runtime_ctx
            dispatch_ctx = runtime_ctx
        elif path == "/api/v1/auth/ui-token":
            raise HTTPException(401, {"code": "sign_in_required"})
        else:
            with Session(request.app.state.engine) as session:
                auth_lookup_ctx = ExecutionContext.for_public_auth(
                    process_role="server",
                    environment_id=settings.environment_id,
                    trace_id=trace_id,
                    surface=surface,
                    session=session,
                )
                auth = ServerAuth(settings, auth_lookup_ctx)
                row = auth.resolve(request)
                user_ctx = ExecutionContext.for_verified_user(
                    user_id=row.user_id,
                    environment_id=row.environment_id,
                    trace_id=trace_id,
                    surface=surface,
                    auth_scope="verified-user",
                )
                request.state.execution_context = user_ctx
                if method not in {"GET", "HEAD", "OPTIONS"}:
                    auth.csrf(request, row)
                # Refresh/logout must remain usable after the access JWT expires;
                # auth.resolve already verified the environment-bound session cookie.
                if path in {"/api/v1/auth/refresh", "/api/v1/auth/logout"}:
                    principal = UserPrincipal(row.user_id, row.environment_id)
                    request.state.principal = principal
                else:
                    access_token = auth.tokens(row)["access_token"]
                    try:
                        principal = await auth.principal(access_token)
                    except HTTPException as exc:
                        if (
                            (method, path) != ("GET", "/api/v1/auth/session")
                            or exc.status_code != 401
                            or not isinstance(exc.detail, dict)
                            or exc.detail.get("code") != "authentication_failed"
                        ):
                            raise
                        # A fresh document has no CSRF yet. Maintain only its
                        # existing cookie-bound session before returning bootstrap
                        # identity/CSRF; business writes and explicit refresh still
                        # require the existing exact-Origin and CSRF checks.
                        row = auth.resolve(request, lock=True)
                        principal = await auth.renew(row)
                    request.state.principal = principal
                    user_ctx = ExecutionContext.for_verified_user(
                        user_id=principal.user_id,
                        environment_id=principal.environment_id,
                        trace_id=trace_id,
                        surface=surface,
                        auth_scope="verified-user",
                    )
                    request.state.execution_context = user_ctx
                    if request.state.principal.user_id != row.user_id:
                        raise HTTPException(401, {"code": "session_invalid"})
                request.state.auth_scope = "verified-user"
                if row.recovery and path not in {
                    "/api/v1/auth/password",
                    "/api/v1/auth/logout",
                    "/api/v1/auth/session",
                }:
                    raise HTTPException(403, {"code": "password_reset_required"})
                request.state.user_session_digest = row.token_digest
                if path not in {
                    f"/api/v1/auth/{name}"
                    for name in (
                        "session",
                        "refresh",
                        "logout",
                        "password",
                    )
                }:
                    from stackos.api.project_access import authorize_request

                    authorize_request(user_ctx.with_session(session), request, settings)
            dispatch_ctx = user_ctx
    except HTTPException as exc:
        reason_code = (
            exc.detail.get("code")
            if isinstance(exc.detail, dict) and isinstance(exc.detail.get("code"), str)
            else f"http_{exc.status_code}"
        )
        denied_ctx = getattr(request.state, "execution_context", None)
        if isinstance(denied_ctx, ExecutionContext):
            with bind_execution_context(denied_ctx):
                _log.warning(
                    "auth.denied",
                    reason_code=reason_code,
                    status_code=exc.status_code,
                    method=method,
                    path=path,
                )
        else:
            _log.warning(
                "auth.denied",
                reason_code=reason_code,
                status_code=exc.status_code,
                method=method,
                path=path,
            )
        error_headers = {
            k: v for k, v in (exc.headers or {}).items() if k.lower() != "cache-control"
        }
        error_headers["Cache-Control"] = "no-store"
        response = JSONResponse(
            {"detail": exc.detail},
            status_code=exc.status_code,
            headers=error_headers,
        )
        await response(scope, receive, api_send)
        return

    if dispatch_ctx is not None:
        with bind_execution_context(dispatch_ctx):
            await app(scope, receive, api_send)
    else:
        await app(scope, receive, api_send)
