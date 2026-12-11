"""Closed server REST admission over the shared persisted project boundary."""

from __future__ import annotations

import re
import time
from collections.abc import Iterable

from fastapi import HTTPException, Request
from sqlmodel import Session

from stackos.api.deps import _request_path, build_request_execution_context, get_operation_registry
from stackos.config import Settings
from stackos.execution_context import ExecutionContext, resolve_session_and_context
from stackos.operations.access_policy import OperationAccessEvaluator
from stackos.repositories.base import RepositoryError
from stackos.repositories.project_access import (
    authorize_project_refs,
    require_project,
)

_PROJECT_READ = re.compile(
    r"/api/v1/projects/(?P<project_id>[1-9][0-9]*)(?:/"
    r"(?:runs|run-plans|resource-records|artifacts|schedules|action-calls|"
    r"workflow-template-extensions|"
    r"workflow-templates(?:/[^/]+(?:/extension)?)?|"
    r"context/(?:timeline(?:/stream)?|snapshots)|learnings|experiments(?:/observations)?|decisions))?"
)
_CHILD_READ = re.compile(
    r"/api/v1/(?:(?:runs/(?P<run_id>[1-9][0-9]*)(?:/children)?)|"
    r"(?:run-plans/(?P<run_plan_id>[1-9][0-9]*))|"
    r"(?:resource-records/(?P<record_id>[1-9][0-9]*)))"
)
_OPERATION_CALL = re.compile(r"/api/v1/operations/(?P<operation_name>[^/]+)/call")
_OPERATION_CATALOG = re.compile(r"/api/v1/operations(?:/[A-Za-z][A-Za-z0-9_.]*)?")
_ACCOUNT_ROUTE = re.compile(
    r"/api/v1/(?:auth/providers|auth/accounts(?:/[^/]+(?:/(?:start|test|revoke))?)?"
    r"|projects/[1-9][0-9]*/connections/accounts(?:/[^/]+)?)"
)
_FILE_READ = re.compile(
    r"/api/v1/projects/(?P<project_id>[1-9][0-9]*)/files/"
    r"(?:(?:artifact/(?P<artifact_id>[1-9][0-9]*))|"
    r"(?:action-output/(?P<action_call_id>[1-9][0-9]*)))"
)
_FILE_UPLOAD = re.compile(r"/api/v1/projects/(?P<project_id>[1-9][0-9]*)/files/upload")
_ARTIFACT_READ = re.compile(r"/api/v1/artifacts(?:/(?P<artifact_id>[1-9][0-9]*))?")
_CATALOG_READ = re.compile(
    r"/api/v1/(?:plugins(?:/[^/]+)?|catalog(?:/[^/]+)?|capabilities|providers|resources|"
    r"actions(?:/[^/]+)?)"
)


def bind_user_session(
    session_or_ctx: Session | ExecutionContext,
    request: Request,
    settings: Settings,
) -> ExecutionContext | None:
    """Attach the request's verified ``ExecutionContext`` onto ``session``."""
    from stackos.auth import webhook_provider_for_path

    session, _existing = resolve_session_and_context(session_or_ctx)
    principal = getattr(request.state, "principal", None)
    existing_ctx = getattr(request.state, "execution_context", None)
    auth_scope = getattr(request.state, "auth_scope", None)
    is_server = settings.process_role == "server"
    is_public_or_webhook = (
        (
            isinstance(existing_ctx, ExecutionContext)
            and (
                existing_ctx.actor.kind == "public_auth"
                or (not is_server and existing_ctx.actor.kind == "webhook_ingress")
            )
        )
        or auth_scope == "public-auth"
        or (not is_server and webhook_provider_for_path(_request_path(request)) is not None)
    )
    if is_server:
        session.info["server_environment_id"] = settings.environment_id
    if not is_server or principal is not None or is_public_or_webhook:
        return build_request_execution_context(request, session=session, settings=settings)
    session.info["user_principal"] = None
    session.info["local_runtime_connection_id"] = getattr(
        request.state, "local_runtime_connection_id", None
    )
    session.info.pop("execution_context", None)
    session.info.pop("system_worker_purpose", None)
    return None


def authorize_request(
    session_or_ctx: Session | ExecutionContext, request: Request, settings: Settings
) -> None:
    bound_ctx = bind_user_session(session_or_ctx, request, settings)
    target: Session | ExecutionContext = bound_ctx if bound_ctx is not None else session_or_ctx
    path, method = _request_path(request), getattr(request, "method", "")
    if method == "POST" and (op_match := _OPERATION_CALL.fullmatch(path)) is not None:
        registry = get_operation_registry(request)
        OperationAccessEvaluator(registry).admit_http_operation(
            op_match.group("operation_name"),
            auth_scope=getattr(request.state, "auth_scope", None),
            settings=settings,
        )
        return
    if path in {"/mcp", "/mcp/"}:
        return  # MCP binds this verified request to the shared operation dispatcher.
    if method in {"GET", "HEAD"} and _OPERATION_CATALOG.fullmatch(path):
        return  # Contract metadata, also consumed by existing CLI discovery.
    if _ACCOUNT_ROUTE.fullmatch(path) or path == "/api/v1/auth/oauth/complete":
        return  # Exact auth routes dispatch; repository owns both Account and project checks.
    if path == "/api/v1/projects" and method in {"GET", "POST"}:
        return
    if path == "/api/v1/context/timeline/stream" and method == "GET":
        return  # Each poll rechecks login and scopes events/usage to owned projects.
    if method == "POST" and (upload_match := _FILE_UPLOAD.fullmatch(path)) is not None:
        try:
            authorize_project_refs(target, upload_match.groupdict())
        except RepositoryError as exc:
            raise HTTPException(exc.http_status, {"code": "project_access_denied"}) from None
        return
    catalog_match = _CATALOG_READ.fullmatch(path) if method in {"GET", "HEAD"} else None
    match = (
        (
            _PROJECT_READ.fullmatch(path)
            or _CHILD_READ.fullmatch(path)
            or _FILE_READ.fullmatch(path)
            or _ARTIFACT_READ.fullmatch(path)
            or catalog_match
        )
        if method in {"GET", "HEAD"}
        else None
    )
    if match is None:
        raise HTTPException(403, {"code": "owner_boundary_required"})
    try:
        values = dict(request.query_params)
        # Reject duplicate control IDs rather than choosing a different value
        # from FastAPI's query parser. Path identity always owns its field.
        for key in request.query_params:
            if key.endswith("_id") and len(request.query_params.getlist(key)) != 1:
                raise HTTPException(422, {"code": "ambiguous_identifier"})
        if catalog_match is not None and "project_id" not in request.query_params:
            raise HTTPException(403, {"code": "project_access_denied"})
        values.update({key: value for key, value in match.groupdict().items() if value is not None})
        authorize_project_refs(target, values)
    except RepositoryError as exc:
        raise HTTPException(exc.http_status, {"code": "project_access_denied"}) from None


async def authorize_stream_poll(
    session_or_ctx: Session | ExecutionContext,
    request: Request,
    project_id: int | None,
    *,
    project_ids: Iterable[int] = (),
) -> bool:
    """Recheck current session, provider revocation, and owner before each poll."""
    settings = request.app.state.settings
    if settings.process_role != "server":
        return True
    from stackos.auth import ServerAuth
    from stackos.repositories.user_sessions import UserSessionRepository

    bound_ctx = bind_user_session(session_or_ctx, request, settings)
    target: Session | ExecutionContext = bound_ctx if bound_ctx is not None else session_or_ctx
    try:
        row = UserSessionRepository(target).get_by_digest(request.state.user_session_digest)
        if row is None or row.expires_at <= time.time() or row.recovery:
            return False
        principal = request.state.principal
        if (
            row.user_id != principal.user_id
            or row.environment_id != principal.environment_id
            or row.server_origin != settings.server_url
        ):
            return False
        auth = ServerAuth(settings, target)
        if await auth.principal(auth.tokens(row)["access_token"]) != principal:
            return False
        required = set(project_ids)
        if project_id is not None:
            required.add(project_id)
        for required_id in required:
            require_project(target, required_id)
        return True
    except (HTTPException, RepositoryError):
        return False
