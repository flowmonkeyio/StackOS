"""FastAPI dependencies — session, settings, pagination, etag.

Centralised so every router pulls its plumbing from the same place. The
session is yielded per-request from the engine on ``app.state``; the
engine itself is built once during the lifespan startup hook and shared
across all requests (SQLAlchemy owns its connection pool internally).

Tests can override these dependencies via FastAPI's ``app.dependency_overrides``
hook; the M2 test fixtures do exactly that to swap in an in-memory engine
+ a per-test session.
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache
from typing import Annotated, Any

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.engine import Engine
from sqlmodel import Session

from stackos.config import Settings
from stackos.execution_context import ExecutionContext, SurfaceKind, normalize_trace_id
from stackos.logging import request_id_var
from stackos.mcp.errors import ToolNotGrantedError
from stackos.operations.registry import OperationRegistry, build_operation_registry


@lru_cache(maxsize=1)
def _fallback_operation_registry() -> OperationRegistry:
    return build_operation_registry()


def _request_app_state(request: Request) -> Any | None:
    scope = getattr(request, "scope", None)
    app = scope.get("app") if isinstance(scope, dict) else getattr(request, "app", None)
    return getattr(app, "state", None)


def get_operation_registry(request: Request) -> OperationRegistry:
    """Resolve the per-app ``OperationRegistry`` from ``app.state``."""
    app_state = _request_app_state(request)
    if app_state is None:
        return _fallback_operation_registry()
    registry: OperationRegistry | None = getattr(app_state, "operation_registry", None)
    if registry is None:
        registry = build_operation_registry()
        app_state.operation_registry = registry
    return registry


def get_settings(request: Request) -> Settings:
    """Resolve the ``Settings`` from the FastAPI app state.

    The lifespan startup hook stashes the active ``Settings`` on
    ``app.state.settings`` so we don't re-read env at every request.
    """
    app_state = _request_app_state(request)
    settings: Settings | None = getattr(app_state, "settings", None)
    if settings is None:  # pragma: no cover — only triggers if lifespan didn't run
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="settings not initialised on app.state",
        )
    return settings


def get_engine(request: Request) -> Engine:
    """Resolve the SQLAlchemy ``Engine`` from app state."""
    app_state = _request_app_state(request)
    engine: Engine | None = getattr(app_state, "engine", None)
    if engine is None:  # pragma: no cover — only when lifespan failed
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="engine not initialised on app.state",
        )
    return engine


def build_request_execution_context(
    request: Request,
    session: Session | None = None,
    *,
    settings: Settings | None = None,
) -> ExecutionContext:
    """Build an explicit ``ExecutionContext`` from verified request auth state.

    Fails closed when running in server mode without a verified principal.
    """
    app_state = _request_app_state(request)
    active_settings = settings or getattr(app_state, "settings", None)
    headers = getattr(request, "headers", None)
    trace_id = normalize_trace_id(
        request_id_var.get(),
        headers.get("x-trace-id") if headers is not None else None,
        headers.get("x-request-id") if headers is not None else None,
    )
    url = getattr(request, "url", None)
    path = getattr(url, "path", "") or ""
    surface: SurfaceKind = "mcp" if path.startswith("/mcp") else "rest"
    state = getattr(request, "state", None)
    principal = getattr(state, "principal", None)
    connection_id = getattr(state, "local_runtime_connection_id", None)
    auth_scope = getattr(state, "auth_scope", None)

    if active_settings is not None and active_settings.process_role == "server":
        if principal is None:
            raise ToolNotGrantedError("verified environment principal required")
        env_id = active_settings.environment_id or principal.environment_id
        if principal.environment_id != env_id:
            raise ToolNotGrantedError("verified environment principal required")
        if connection_id is not None:
            return ExecutionContext.for_local_runtime(
                user_id=principal.user_id,
                environment_id=env_id,
                connection_id=connection_id,
                trace_id=trace_id,
                surface=surface,
                session=session,
                auth_scope=auth_scope if isinstance(auth_scope, str) else "local-runtime",
            )
        return ExecutionContext.for_verified_user(
            user_id=principal.user_id,
            environment_id=env_id,
            trace_id=trace_id,
            surface=surface,
            session=session,
            auth_scope=auth_scope if isinstance(auth_scope, str) else "verified-user",
        )

    if principal is not None:
        if connection_id is not None:
            return ExecutionContext.for_local_runtime(
                user_id=principal.user_id,
                environment_id=principal.environment_id,
                connection_id=connection_id,
                trace_id=trace_id,
                surface=surface,
                session=session,
                auth_scope=auth_scope if isinstance(auth_scope, str) else "local-runtime",
            )
        return ExecutionContext.for_verified_user(
            user_id=principal.user_id,
            environment_id=principal.environment_id,
            trace_id=trace_id,
            surface=surface,
            session=session,
            auth_scope=auth_scope if isinstance(auth_scope, str) else "verified-user",
        )

    return ExecutionContext.for_standalone(
        trace_id=trace_id,
        surface=surface,
        session=session,
        auth_scope=auth_scope if isinstance(auth_scope, str) else "daemon-admin",
    )


def get_session(request: Request, engine: Engine = Depends(get_engine)) -> Iterator[Session]:
    """Yield a per-request SQLModel ``Session``.

    Each request opens its own session bound to the shared engine. The
    ``with`` block guarantees ``close()`` runs even if the route raises;
    the repository layer drives ``commit()`` itself so we never autocommit
    on the dependency boundary (would defeat repo-level transaction
    semantics).
    """
    with Session(engine) as session:
        app_state = _request_app_state(request)
        session.info["operation_services"] = getattr(app_state, "operation_services", {})
        session.info["operation_registry"] = get_operation_registry(request)
        settings = getattr(app_state, "settings", None)
        principal = getattr(request.state, "principal", None)
        if settings is not None and settings.process_role == "server":
            session.info["server_environment_id"] = settings.environment_id
        if settings is None or settings.process_role != "server" or principal is not None:
            build_request_execution_context(request, session=session, settings=settings)
        else:
            session.info["user_principal"] = None
            session.info["local_runtime_connection_id"] = getattr(
                request.state, "local_runtime_connection_id", None
            )
        yield session


def get_execution_context(
    request: Request,
    session: Session = Depends(get_session),
) -> ExecutionContext:
    """Resolve the verified per-request ``ExecutionContext`` bound to ``session``."""
    return build_request_execution_context(request, session=session)


def get_if_match(if_match: Annotated[str | None, Header(alias="If-Match")] = None) -> str | None:
    """Read the ``If-Match`` header for optimistic concurrency.

    Routes that support optimistic concurrency can compare this raw value
    against their own row version or timestamp.
    """
    return if_match


__all__ = [
    "build_request_execution_context",
    "get_engine",
    "get_execution_context",
    "get_if_match",
    "get_operation_registry",
    "get_session",
    "get_settings",
]
