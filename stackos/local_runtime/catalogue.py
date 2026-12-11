"""Finite same-origin desktop catalogue adapter; application data stays upstream."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable, Iterable
from typing import Any, Literal, NoReturn

import httpx
from fastapi import FastAPI, HTTPException, Request
from starlette.responses import JSONResponse, Response

from stackos.config import Settings
from stackos.execution_context import normalize_trace_id
from stackos.local_runtime.connection import LocalConnectionStore
from stackos.local_runtime.server_session import (
    CONTENT_PATH,
    SCHEDULE_PATHS,
    WORK_OPERATION_PATHS,
    ServerSession,
    SessionFailure,
    catalogue_content_arguments,
    catalogue_schedule_arguments,
    catalogue_work_arguments,
    catalogue_work_operation_arguments,
    parse_catalogue_artifact_file_path,
)
from stackos.logging import request_id_var
from stackos.validation_errors import is_safe_request_id

CLIENT_MODE = "desktop-catalogue"
AUTH_PATH = "/api/v1/auth/"
WORK_PATH: Literal["/api/v1/operations/tracker.get/call"] = "/api/v1/operations/tracker.get/call"


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate json key")
        result[key] = value
    return result


def _require_single_csrf(request: Request) -> None:
    if len(request.headers.getlist("x-csrf-token")) != 1:
        raise HTTPException(401, {"code": "session_invalid_sign_in_required"})


def _cookie_secret_tokens(raw_cookie: str) -> list[str]:
    tokens: list[str] = []
    if raw_cookie:
        tokens.append(raw_cookie)
    for segment in raw_cookie.split(";"):
        part = segment.strip()
        if not part:
            continue
        tokens.append(part)
        _, sep, cookie_val = part.partition("=")
        if sep:
            cleaned = cookie_val.strip()
            if cleaned:
                tokens.append(cleaned)
    return tokens


def _inbound_correlation_id(
    request: Request,
    *,
    settings: Settings | None = None,
    extra_secrets: Iterable[str] = (),
) -> str | None:
    candidates: list[str] = []
    for header_name in ("x-trace-id", "x-request-id"):
        values = request.headers.getlist(header_name)
        if len(values) == 1 and is_safe_request_id(values[0]):
            candidates.append(values[0])
    if not candidates:
        return None

    secrets: list[str] = []
    for value in request.headers.getlist("x-csrf-token"):
        if value:
            secrets.append(value)
        stripped = value.strip()
        if stripped:
            secrets.append(stripped)
    for value in request.headers.getlist("authorization"):
        if value:
            secrets.append(value)
        stripped = value.strip()
        if stripped:
            secrets.append(stripped)
        scheme_token = value.partition(" ")[2].strip()
        if scheme_token:
            secrets.append(scheme_token)
    for value in request.headers.getlist("cookie"):
        secrets.extend(_cookie_secret_tokens(value))

    scope = getattr(request, "scope", None)
    app = scope.get("app") if isinstance(scope, dict) else getattr(request, "app", None)
    app_state = getattr(app, "state", None)
    if app_state is not None:
        for attr in ("token", "ui_token"):
            token_val = getattr(app_state, attr, None)
            if isinstance(token_val, str) and token_val:
                secrets.append(token_val)

    active_settings = settings or (
        getattr(app_state, "settings", None) if app_state is not None else None
    )
    if isinstance(active_settings, Settings):
        try:
            for binding in LocalConnectionStore(active_settings.state_dir).load_all():
                cred = binding.credential.get_secret_value()
                if cred:
                    secrets.append(cred)
        except Exception:
            pass
        try:
            saved = ServerSession(active_settings).snapshot()
            if saved is not None:
                secrets.extend(_cookie_secret_tokens(saved.cookie.get_secret_value()))
                saved_csrf = saved.csrf_token.get_secret_value()
                if saved_csrf:
                    secrets.append(saved_csrf)
        except Exception:
            pass

    for extra in extra_secrets:
        if isinstance(extra, str) and extra:
            secrets.append(extra)

    filtered_secrets = [sec for sec in dict.fromkeys(secrets) if sec]
    for candidate in candidates:
        if not any(sec in candidate for sec in filtered_secrets):
            return candidate
    return None


def mount_catalogue(app: FastAPI, settings: Settings) -> None:
    selected = ServerSession(settings)
    origin = f"http://{settings.host}:{settings.port}"
    methods = {
        AUTH_PATH + "ui-token": "GET",
        AUTH_PATH + "session": "GET",
        AUTH_PATH + "login": "POST",
        AUTH_PATH + "refresh": "POST",
        AUTH_PATH + "logout": "POST",
        "/api/v1/projects": "GET",
        WORK_PATH: "POST",
        CONTENT_PATH: "POST",
        **dict.fromkeys(SCHEDULE_PATHS, "POST"),
        **dict.fromkeys(WORK_OPERATION_PATHS, "POST"),
    }

    @app.middleware("http")
    async def presentation_boundary(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # Native health/availability retain their existing independent admission.
        if request.url.path in {"/api/v1/health", "/api/v1/desktop/availability"}:
            return await call_next(request)
        headers = {"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"}

        def denied(status: int, code: str) -> JSONResponse:
            return JSONResponse(
                {"detail": {"code": code, "client_mode": CLIENT_MODE}},
                status_code=status,
                headers=headers,
            )

        if (
            len(request.headers.getlist("host")) != 1
            or len(request.headers.getlist("origin")) > 1
            or request.headers.get("host") != f"{settings.host}:{settings.port}"
            or request.url.scheme != "http"
        ):
            return denied(421, "local_target_required")
        if request.headers.get("origin") not in (None, origin) or (
            request.method not in {"GET", "HEAD"} and request.headers.get("origin") != origin
        ):
            return denied(403, "local_origin_required")
        if request.url.path.startswith(("/api/", "/mcp")):
            expected_method = (
                "GET"
                if parse_catalogue_artifact_file_path(request.url.path) is not None
                else methods.get(request.url.path)
            )
            if (
                expected_method != request.method
                or request.scope.get("raw_path", b"").decode("ascii", errors="replace")
                != request.url.path
            ):
                return denied(404, "route_not_available")
            if request.url.path not in {
                AUTH_PATH + "login",
                WORK_PATH,
                CONTENT_PATH,
                *SCHEDULE_PATHS,
                *WORK_OPERATION_PATHS,
            } and (
                request.headers.get("content-length", "0") != "0"
                or "transfer-encoding" in request.headers
            ):
                return denied(400, "body_not_available")
            if any(key.startswith("x-forwarded-") for key in request.headers) or any(
                key in request.headers
                for key in (
                    "authorization",
                    "cookie",
                    "forwarded",
                    "x-forwarded-host",
                    "x-forwarded-proto",
                )
            ):
                return denied(403, "caller_credentials_denied")
            if request.url.path != "/api/v1/projects" and request.url.query:
                return denied(400, "query_not_available")
        trace_id = normalize_trace_id(_inbound_correlation_id(request, settings=settings))
        token = request_id_var.set(trace_id)
        try:
            response = await call_next(request)
        finally:
            request_id_var.reset(token)
        response.headers.update(headers)
        if not getattr(request.state, "catalogue_omit_request_id", False):
            response.headers.setdefault("X-Request-Id", trace_id)
        response.headers.setdefault("X-Trace-Id", trace_id)
        return response

    def invoke(
        action: str,
        request: Request,
        params: dict | None = None,
    ) -> dict | JSONResponse:
        try:
            csrf = request.headers.get("x-csrf-token")
            if action in SCHEDULE_PATHS or action in WORK_OPERATION_PATHS:
                body = selected.data_request("POST", action, csrf=csrf, params=params)
                return body
            if action == "projects" or action == "work" or action == "content":
                method: Literal["GET", "POST"]
                path: Literal[
                    "/api/v1/projects",
                    "/api/v1/operations/tracker.get/call",
                    "/api/v1/operations/tracker.updateTaskContent/call",
                ]
                method, path = (
                    ("GET", "/api/v1/projects") if action == "projects" else ("POST", WORK_PATH)
                )
                if action == "content":
                    path = CONTENT_PATH
                body = selected.data_request(method, path, csrf=csrf, params=params)
            elif action in {"session", "refresh", "logout"}:
                if action == "session":
                    body = selected.catalogue_request("session", csrf=csrf)
                elif action == "refresh":
                    body = selected.catalogue_request("refresh", csrf=csrf)
                else:
                    body = selected.catalogue_request("logout", csrf=csrf)
            else:
                raise ValueError("unsupported catalogue request")
            return (
                {**body, "client_mode": CLIENT_MODE}
                if action not in {"projects", "work", "content"}
                else body
            )
        except SessionFailure as exc:
            if exc.body is not None:
                if not exc.request_id:
                    request.state.catalogue_omit_request_id = True
                return JSONResponse(
                    exc.body,
                    status_code=exc.status,
                    headers={"x-request-id": exc.request_id} if exc.request_id else {},
                )
            raise HTTPException(exc.status, {"code": exc.code}) from None
        except (ValueError, OSError):
            raise HTTPException(401, {"code": "session_invalid_sign_in_required"}) from None
        except httpx.HTTPError:
            raise HTTPException(503, {"code": "server_unavailable", "retryable": True}) from None

    async def automation(request: Request) -> dict[str, Any] | JSONResponse:
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise HTTPException(400, {"code": "invalid_automation_input"})
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > 512 * 1024:
                raise HTTPException(413, {"code": "invalid_automation_input"})
        try:
            args = catalogue_schedule_arguments(
                request.url.path, json.loads(data, object_pairs_hook=_unique_object)
            )
        except (ValueError, UnicodeError, TypeError):
            raise HTTPException(400, {"code": "invalid_automation_input"}) from None
        _require_single_csrf(request)
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(invoke, request.url.path, request, args)

    for path in SCHEDULE_PATHS:
        app.add_api_route(path, automation, methods=["POST"], response_model=None)

    async def work_operation(request: Request) -> dict[str, Any] | JSONResponse:
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise HTTPException(400, {"code": "invalid_work_input"})
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > 512 * 1024:
                raise HTTPException(413, {"code": "invalid_work_input"})
        try:
            args = catalogue_work_operation_arguments(
                request.url.path, json.loads(data, object_pairs_hook=_unique_object)
            )
        except (ValueError, UnicodeError, TypeError):
            raise HTTPException(400, {"code": "invalid_work_input"}) from None
        _require_single_csrf(request)
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(invoke, request.url.path, request, args)

    for path in WORK_OPERATION_PATHS:
        app.add_api_route(path, work_operation, methods=["POST"], response_model=None)

    @app.get(AUTH_PATH + "ui-token", response_model=None)
    def bootstrap() -> NoReturn:
        raise HTTPException(401, {"code": "sign_in_required", "client_mode": CLIENT_MODE})

    @app.post(WORK_PATH, response_model=None)
    async def work(request: Request) -> dict[str, Any] | JSONResponse:
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise HTTPException(400, {"code": "invalid_work_input"})
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > 65536:
                raise HTTPException(413, {"code": "invalid_work_input"})
        try:
            args = catalogue_work_arguments(json.loads(data, object_pairs_hook=_unique_object))
        except (ValueError, UnicodeError, TypeError):
            raise HTTPException(400, {"code": "invalid_work_input"}) from None
        _require_single_csrf(request)
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(invoke, "work", request, args)

    @app.post(CONTENT_PATH, response_model=None)
    async def content(request: Request) -> dict[str, Any] | JSONResponse:
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise HTTPException(400, {"code": "invalid_content_input"})
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > 512 * 1024:
                raise HTTPException(413, {"code": "invalid_content_input"})
        try:
            args = catalogue_content_arguments(json.loads(data, object_pairs_hook=_unique_object))
        except (ValueError, UnicodeError, TypeError):
            raise HTTPException(400, {"code": "invalid_content_input"}) from None
        _require_single_csrf(request)
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(invoke, "content", request, args)

    @app.get(AUTH_PATH + "session", response_model=None)
    def session(request: Request) -> dict[str, Any] | JSONResponse:
        return invoke("session", request)

    @app.post(AUTH_PATH + "login", response_model=None)
    async def login(request: Request) -> dict[str, Any]:
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            raise HTTPException(400, {"code": "invalid_login_input"})
        data = bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data) > 8192:
                raise HTTPException(413, {"code": "invalid_login_input"})
        try:
            body = json.loads(data, object_pairs_hook=_unique_object)
            if (
                not isinstance(body, dict)
                or set(body) != {"email", "password"}
                or not all(isinstance(v, str) for v in body.values())
            ):
                raise ValueError
            if not 3 <= len(body["email"]) <= 254 or not 1 <= len(body["password"]) <= 4096:
                raise ValueError
        except (ValueError, UnicodeError):
            raise HTTPException(400, {"code": "invalid_login_input"}) from None
        from starlette.concurrency import run_in_threadpool

        try:
            identity = await run_in_threadpool(selected.login, body["email"], body["password"])
            return {**identity, "client_mode": CLIENT_MODE}
        except SessionFailure as exc:
            raise HTTPException(exc.status, {"code": exc.code}) from None
        except (ValueError, OSError):
            raise HTTPException(401, {"code": "session_invalid_sign_in_required"}) from None
        except httpx.HTTPError:
            raise HTTPException(503, {"code": "server_unavailable", "retryable": True}) from None

    @app.post(AUTH_PATH + "refresh", response_model=None)
    def refresh(request: Request) -> dict[str, Any] | JSONResponse:
        _require_single_csrf(request)
        return invoke("refresh", request)

    @app.post(AUTH_PATH + "logout", response_model=None)
    def logout(request: Request) -> dict[str, Any] | JSONResponse:
        _require_single_csrf(request)
        return invoke("logout", request)

    def invoke_file(request: Request) -> Response:
        try:
            csrf = request.headers.get("x-csrf-token")
            downloaded = selected.file_request(request.url.path, csrf=csrf)
            return Response(
                content=downloaded.content,
                status_code=200,
                media_type=downloaded.media_type,
                headers=downloaded.headers,
            )
        except SessionFailure as exc:
            if exc.body is not None:
                if not exc.request_id:
                    request.state.catalogue_omit_request_id = True
                return JSONResponse(
                    exc.body,
                    status_code=exc.status,
                    headers={"x-request-id": exc.request_id} if exc.request_id else {},
                )
            raise HTTPException(exc.status, {"code": exc.code}) from None
        except (ValueError, OSError):
            raise HTTPException(401, {"code": "session_invalid_sign_in_required"}) from None
        except httpx.HTTPError:
            raise HTTPException(503, {"code": "server_unavailable", "retryable": True}) from None

    @app.get("/api/v1/projects/{project_id}/files/artifact/{artifact_id}", response_model=None)
    async def artifact_file(request: Request, project_id: str, artifact_id: str) -> Response:
        parsed = parse_catalogue_artifact_file_path(request.url.path)
        if parsed is None or (str(parsed[0]), str(parsed[1])) != (project_id, artifact_id):
            raise HTTPException(404, {"code": "route_not_available"})
        if await request.body():
            raise HTTPException(400, {"code": "body_not_available"})
        _require_single_csrf(request)
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(invoke_file, request)

    @app.get("/api/v1/projects", response_model=None)
    async def projects(request: Request) -> dict[str, Any] | JSONResponse:
        pairs = list(request.query_params.multi_items())
        params = dict(pairs)
        try:
            if len(params) != len(pairs) or set(params) - {"limit", "after", "active_only"}:
                raise ValueError
            for name, low, high in (("limit", 1, 200), ("after", 0, 2**63 - 1)):
                if name in params and (
                    not params[name].isascii()
                    or not params[name].isdigit()
                    or not low <= int(params[name]) <= high
                ):
                    raise ValueError
            if "active_only" in params and params["active_only"] not in {"true", "false"}:
                raise ValueError
            if await request.body():
                raise ValueError
        except ValueError:
            raise HTTPException(400, {"code": "invalid_project_query"}) from None
        _require_single_csrf(request)
        from starlette.concurrency import run_in_threadpool

        return await run_in_threadpool(invoke, "projects", request, params)
