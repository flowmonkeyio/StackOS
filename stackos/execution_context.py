"""Explicit execution correlation (`trace_id`) and verified execution authority (`actor`).

This leaf module owns the canonical immutable context carried across HTTP, MCP,
CLI, worker, scheduler, and system maintenance boundaries. Correlation IDs are
strictly separated from verified authority: a matching ``trace_id`` never grants
permission, and server-role actors must carry a non-empty ``environment_id``
without standalone-admin fallback.
"""

from __future__ import annotations

import concurrent.futures
import contextvars
import sys
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, Literal

from sqlalchemy.exc import UnboundExecutionError
from sqlmodel import Session

from stackos.db.connection import engine_server_environment_id
from stackos.logging import project_id_var, request_id_var, run_id_var
from stackos.validation_errors import is_safe_request_id

if TYPE_CHECKING:
    from stackos.auth import UserPrincipal

ActorKind = Literal[
    "verified_user",
    "local_runtime",
    "standalone_admin",
    "system_worker",
    "webhook_ingress",
    "public_auth",
]
ProcessRole = Literal["standalone", "server", "runtime"]
SurfaceKind = Literal["rest", "mcp", "cli", "worker", "scheduler", "system", "webhook"]

_VALID_ACTOR_KINDS: frozenset[str] = frozenset(
    {
        "verified_user",
        "local_runtime",
        "standalone_admin",
        "system_worker",
        "webhook_ingress",
        "public_auth",
    }
)
_VALID_PROCESS_ROLES: frozenset[str] = frozenset({"standalone", "server", "runtime"})
_VALID_SURFACES: frozenset[str] = frozenset(
    {"rest", "mcp", "cli", "worker", "scheduler", "system", "webhook"}
)


def normalize_trace_id(*candidates: str | None) -> str:
    """Return the first bounded safe ASCII correlation ID, or mint a UUID4."""
    for candidate in candidates:
        if isinstance(candidate, str) and is_safe_request_id(candidate):
            return candidate
    return str(uuid.uuid4())


def _non_empty(value: str | None) -> bool:
    return isinstance(value, str) and bool(value.strip())


@dataclass(frozen=True)
class ExecutionActor:
    """Verified caller/worker identity; never derived from unvalidated payloads."""

    kind: ActorKind
    process_role: ProcessRole
    environment_id: str | None = None
    user_id: str | None = None
    connection_id: str | None = None
    system_purpose: str | None = None
    webhook_provider: str | None = None

    def __post_init__(self) -> None:
        if self.kind not in _VALID_ACTOR_KINDS:
            raise ValueError(f"unsupported actor kind: {self.kind!r}")
        if self.process_role not in _VALID_PROCESS_ROLES:
            raise ValueError(f"unsupported process role: {self.process_role!r}")

        if self.process_role == "server":
            if not _non_empty(self.environment_id):
                raise ValueError("server actor requires a non-empty environment_id")
            if self.kind == "standalone_admin":
                raise ValueError("server actor cannot use kind='standalone_admin'")

        if self.kind == "verified_user":
            if not _non_empty(self.user_id):
                raise ValueError("verified_user actor requires a non-empty user_id")
            if not _non_empty(self.environment_id):
                raise ValueError("verified_user actor requires a non-empty environment_id")
            if (
                self.connection_id is not None
                or self.system_purpose is not None
                or self.webhook_provider is not None
            ):
                raise ValueError(
                    "verified_user actor cannot set connection_id, system_purpose, "
                    "or webhook_provider"
                )
        elif self.kind == "local_runtime":
            if not _non_empty(self.user_id) or not _non_empty(self.connection_id):
                raise ValueError("local_runtime actor requires non-empty user_id and connection_id")
            if not _non_empty(self.environment_id):
                raise ValueError("local_runtime actor requires a non-empty environment_id")
            if self.system_purpose is not None or self.webhook_provider is not None:
                raise ValueError(
                    "local_runtime actor cannot set system_purpose or webhook_provider"
                )
        elif self.kind == "system_worker":
            if not _non_empty(self.system_purpose):
                raise ValueError("system_worker actor requires a non-empty system_purpose")
            if (
                self.user_id is not None
                or self.connection_id is not None
                or self.webhook_provider is not None
            ):
                raise ValueError(
                    "system_worker actor cannot set user_id, connection_id, or webhook_provider"
                )
        elif self.kind == "standalone_admin":
            if (
                self.user_id is not None
                or self.connection_id is not None
                or self.system_purpose is not None
                or self.webhook_provider is not None
            ):
                raise ValueError(
                    "standalone_admin actor cannot set user_id, connection_id, "
                    "system_purpose, or webhook_provider"
                )
        elif self.kind == "webhook_ingress":
            if not _non_empty(self.webhook_provider):
                raise ValueError("webhook_ingress actor requires a non-empty webhook_provider")
            if (
                self.user_id is not None
                or self.connection_id is not None
                or self.system_purpose is not None
            ):
                raise ValueError(
                    "webhook_ingress actor cannot set user_id, connection_id, or system_purpose"
                )
        elif self.kind == "public_auth":
            if (
                self.user_id is not None
                or self.connection_id is not None
                or self.system_purpose is not None
                or self.webhook_provider is not None
            ):
                raise ValueError(
                    "public_auth actor cannot set user_id, connection_id, "
                    "system_purpose, or webhook_provider"
                )

    @property
    def principal(self) -> UserPrincipal | None:
        """Return the verified ``UserPrincipal`` when both user and environment are set."""
        if self.user_id and self.environment_id:
            from stackos.auth import UserPrincipal

            return UserPrincipal(self.user_id, self.environment_id)
        return None


@dataclass(frozen=True)
class ExecutionContext:
    """Explicit correlation, verified authority, surface, and optional DB session."""

    trace_id: str
    actor: ExecutionActor
    surface: SurfaceKind
    session: Session | None = None
    project_id: int | None = None
    run_id: int | None = None
    auth_scope: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.trace_id, str) or not is_safe_request_id(self.trace_id):
            raise ValueError("ExecutionContext.trace_id must be a safe correlation ID")
        if self.surface not in _VALID_SURFACES:
            raise ValueError(f"unsupported surface: {self.surface!r}")
        if self.project_id is not None and (
            isinstance(self.project_id, bool) or not isinstance(self.project_id, int)
        ):
            raise ValueError("ExecutionContext.project_id must be an int or None")
        if self.run_id is not None and (
            isinstance(self.run_id, bool) or not isinstance(self.run_id, int)
        ):
            raise ValueError("ExecutionContext.run_id must be an int or None")
        if self.session is not None:
            self._validate_and_stamp_session(self.session)

    def _validate_and_stamp_session(self, session: Session) -> None:
        """Enforce server-session role/env invariants and stamp ``session.info``."""
        get_bind = getattr(session, "get_bind", None)
        if callable(get_bind):
            try:
                bind = get_bind()
            except UnboundExecutionError:
                bind = None
        else:
            bind = None
        bind_env = engine_server_environment_id(bind)
        info = getattr(session, "info", None)
        info_env = info.get("server_environment_id") if isinstance(info, dict) else None
        existing_server_env = bind_env or (
            info_env if isinstance(info_env, str) and info_env else None
        )
        if existing_server_env is not None and (
            self.actor.process_role != "server" or self.actor.environment_id != existing_server_env
        ):
            raise ValueError(
                "cannot bind ExecutionContext with mismatched role or environment "
                "to a server session"
            )
        if isinstance(info, dict):
            info["execution_context"] = self
            info["_execution_actor_kind"] = self.actor.kind
            info["user_principal"] = self.actor.principal
            info["local_runtime_connection_id"] = self.actor.connection_id
            info["system_worker_purpose"] = self.actor.system_purpose
            if self.actor.process_role == "server":
                info["server_environment_id"] = self.actor.environment_id
            else:
                info.pop("server_environment_id", None)

    @classmethod
    def for_verified_user(
        cls,
        *,
        user_id: str,
        environment_id: str,
        trace_id: str | None = None,
        surface: SurfaceKind = "rest",
        session: Session | None = None,
        project_id: int | None = None,
        run_id: int | None = None,
        auth_scope: str | None = "verified-user",
        process_role: ProcessRole = "server",
    ) -> ExecutionContext:
        ctx = cls(
            trace_id=normalize_trace_id(trace_id),
            actor=ExecutionActor(
                kind="verified_user",
                process_role=process_role,
                environment_id=environment_id,
                user_id=user_id,
            ),
            surface=surface,
            session=None,
            project_id=project_id,
            run_id=run_id,
            auth_scope=auth_scope,
        )
        return ctx.with_session(session) if session is not None else ctx

    @classmethod
    def for_local_runtime(
        cls,
        *,
        user_id: str,
        environment_id: str,
        connection_id: str,
        trace_id: str | None = None,
        surface: SurfaceKind = "rest",
        session: Session | None = None,
        project_id: int | None = None,
        run_id: int | None = None,
        auth_scope: str | None = "local-runtime",
        process_role: ProcessRole = "server",
    ) -> ExecutionContext:
        ctx = cls(
            trace_id=normalize_trace_id(trace_id),
            actor=ExecutionActor(
                kind="local_runtime",
                process_role=process_role,
                environment_id=environment_id,
                user_id=user_id,
                connection_id=connection_id,
            ),
            surface=surface,
            session=None,
            project_id=project_id,
            run_id=run_id,
            auth_scope=auth_scope,
        )
        return ctx.with_session(session) if session is not None else ctx

    @classmethod
    def for_standalone(
        cls,
        *,
        trace_id: str | None = None,
        surface: SurfaceKind = "rest",
        session: Session | None = None,
        project_id: int | None = None,
        run_id: int | None = None,
        auth_scope: str | None = "daemon-admin",
    ) -> ExecutionContext:
        ctx = cls(
            trace_id=normalize_trace_id(trace_id),
            actor=ExecutionActor(
                kind="standalone_admin",
                process_role="standalone",
            ),
            surface=surface,
            session=None,
            project_id=project_id,
            run_id=run_id,
            auth_scope=auth_scope,
        )
        return ctx.with_session(session) if session is not None else ctx

    @classmethod
    def for_system(
        cls,
        *,
        purpose: str,
        process_role: ProcessRole = "standalone",
        environment_id: str | None = None,
        trace_id: str | None = None,
        surface: SurfaceKind = "system",
        session: Session | None = None,
        project_id: int | None = None,
        run_id: int | None = None,
        auth_scope: str | None = None,
    ) -> ExecutionContext:
        ctx = cls(
            trace_id=normalize_trace_id(trace_id),
            actor=ExecutionActor(
                kind="system_worker",
                process_role=process_role,
                environment_id=environment_id,
                system_purpose=purpose,
            ),
            surface=surface,
            session=None,
            project_id=project_id,
            run_id=run_id,
            auth_scope=auth_scope,
        )
        return ctx.with_session(session) if session is not None else ctx

    @classmethod
    def for_webhook_ingress(
        cls,
        *,
        provider: str,
        process_role: ProcessRole = "standalone",
        environment_id: str | None = None,
        trace_id: str | None = None,
        surface: SurfaceKind = "webhook",
        session: Session | None = None,
        project_id: int | None = None,
        auth_scope: str | None = None,
    ) -> ExecutionContext:
        ctx = cls(
            trace_id=normalize_trace_id(trace_id),
            actor=ExecutionActor(
                kind="webhook_ingress",
                process_role=process_role,
                environment_id=environment_id,
                webhook_provider=provider,
            ),
            surface=surface,
            session=None,
            project_id=project_id,
            run_id=None,
            auth_scope=auth_scope if auth_scope is not None else f"webhook:{provider}",
        )
        return ctx.with_session(session) if session is not None else ctx

    @classmethod
    def for_public_auth(
        cls,
        *,
        process_role: ProcessRole = "server",
        environment_id: str | None = None,
        trace_id: str | None = None,
        surface: SurfaceKind = "rest",
        session: Session | None = None,
        auth_scope: str | None = "public-auth",
    ) -> ExecutionContext:
        ctx = cls(
            trace_id=normalize_trace_id(trace_id),
            actor=ExecutionActor(
                kind="public_auth",
                process_role=process_role,
                environment_id=environment_id,
            ),
            surface=surface,
            session=None,
            project_id=None,
            run_id=None,
            auth_scope=auth_scope,
        )
        return ctx.with_session(session) if session is not None else ctx

    def with_session(self, session: Session) -> ExecutionContext:
        """Return a copy bound to ``session`` and stamp ``session.info`` consistently."""
        return replace(self, session=session)

    def without_session(self) -> ExecutionContext:
        """Return a copy detached from any SQLAlchemy ``Session``."""
        if self.session is None:
            return self
        return replace(self, session=None)

    def with_scope(
        self,
        *,
        project_id: int | None = None,
        run_id: int | None = None,
    ) -> ExecutionContext:
        """Return a copy with narrowed ``project_id`` and/or ``run_id`` scope."""
        return replace(
            self,
            project_id=self.project_id if project_id is None else project_id,
            run_id=self.run_id if run_id is None else run_id,
        )

    def with_trace_id(self, trace_id: str) -> ExecutionContext:
        """Return a copy carrying a normalized replacement ``trace_id``."""
        return replace(self, trace_id=normalize_trace_id(trace_id))

    def require_session(self) -> Session:
        """Return the bound SQLModel ``Session`` or raise if absent."""
        if self.session is None:
            raise RuntimeError("ExecutionContext has no bound database session")
        return self.session


execution_context_var: contextvars.ContextVar[ExecutionContext | None] = contextvars.ContextVar(
    "execution_context", default=None
)


def current_execution_context() -> ExecutionContext | None:
    """Return the active ``ExecutionContext`` or ``None`` if outside a bound scope."""
    return execution_context_var.get()


@contextmanager
def bind_execution_context(ctx: ExecutionContext) -> Iterator[ExecutionContext]:
    """Bind ``ctx`` and its correlation vars for the block; always restore on exit."""
    ec_token = execution_context_var.set(ctx)
    req_token = request_id_var.set(ctx.trace_id)
    proj_token = project_id_var.set(ctx.project_id)
    run_token = run_id_var.set(str(ctx.run_id) if ctx.run_id is not None else None)
    try:
        yield ctx
    finally:
        run_id_var.reset(run_token)
        project_id_var.reset(proj_token)
        request_id_var.reset(req_token)
        execution_context_var.reset(ec_token)


def _session_info_matches_context(info: dict[str, Any], ctx: ExecutionContext) -> bool:
    """Return True when ``session.info`` has not been mutated away from ``ctx``."""
    if info.get("_execution_actor_kind", ctx.actor.kind) != ctx.actor.kind:
        return False
    if info.get("user_principal") != ctx.actor.principal:
        return False
    if info.get("local_runtime_connection_id") != ctx.actor.connection_id:
        return False
    if info.get("system_worker_purpose") != ctx.actor.system_purpose:
        return False
    expected_env = ctx.actor.environment_id if ctx.actor.process_role == "server" else None
    return info.get("server_environment_id") == expected_env


def resolve_session_and_context(
    session_or_ctx: Session | ExecutionContext,
) -> tuple[Session, ExecutionContext | None]:
    """Extract ``(session, execution_context)`` from either ``Session`` or ``ExecutionContext``."""
    if isinstance(session_or_ctx, ExecutionContext):
        return session_or_ctx.require_session(), session_or_ctx
    info = getattr(session_or_ctx, "info", None)
    if not isinstance(info, dict):
        return session_or_ctx, None
    existing = info.get("execution_context")
    if not isinstance(existing, ExecutionContext):
        return session_or_ctx, None
    if not _session_info_matches_context(info, existing):
        info.pop("execution_context", None)
        return session_or_ctx, None
    return session_or_ctx, existing


def run_with_execution_context[T](
    ctx: ExecutionContext | None,
    fn: Callable[..., T],
    *args: Any,
    **kwargs: Any,
) -> T:
    """Execute ``fn(*args, **kwargs)`` under ``ctx`` when provided."""
    if ctx is not None:
        with bind_execution_context(ctx):
            return fn(*args, **kwargs)
    return fn(*args, **kwargs)


def spawn_context_thread(
    *,
    target: Callable[..., Any],
    args: tuple[Any, ...] = (),
    kwargs: dict[str, Any] | None = None,
    name: str | None = None,
    daemon: bool | None = None,
    ctx: ExecutionContext | None = None,
    thread_cls: Any = threading.Thread,
) -> Any:
    """Create a ``Thread`` that propagates ``ExecutionContext`` and correlation vars."""
    captured_ctx = ctx if ctx is not None else current_execution_context()
    if captured_ctx is not None:
        captured_ctx = captured_ctx.without_session()
    captured_request_id = request_id_var.get()
    captured_project_id = project_id_var.get()
    captured_run_id = run_id_var.get()
    call_kwargs = dict(kwargs) if kwargs is not None else {}

    def _runner() -> None:
        mcp_module = sys.modules.get("stackos.mcp.context")
        mcp_var = getattr(mcp_module, "mcp_context_var", None) if mcp_module is not None else None
        mcp_token = mcp_var.set(None) if mcp_var is not None else None
        try:
            if captured_ctx is not None:
                with bind_execution_context(captured_ctx):
                    target(*args, **call_kwargs)
                return
            req_token = (
                request_id_var.set(captured_request_id) if captured_request_id is not None else None
            )
            proj_token = (
                project_id_var.set(captured_project_id) if captured_project_id is not None else None
            )
            run_token = run_id_var.set(captured_run_id) if captured_run_id is not None else None
            try:
                target(*args, **call_kwargs)
            finally:
                if run_token is not None:
                    run_id_var.reset(run_token)
                if proj_token is not None:
                    project_id_var.reset(proj_token)
                if req_token is not None:
                    request_id_var.reset(req_token)
        finally:
            if mcp_var is not None and mcp_token is not None:
                mcp_var.reset(mcp_token)

    return thread_cls(target=_runner, name=name, daemon=daemon)


class ContextThreadPoolExecutor(concurrent.futures.ThreadPoolExecutor):
    """``ThreadPoolExecutor`` that copies the submitting thread's ``contextvars``."""

    def submit[**P, T](
        self,
        fn: Callable[P, T],
        /,
        *args: P.args,
        **kwargs: P.kwargs,
    ) -> concurrent.futures.Future[T]:
        copied = contextvars.copy_context()

        def _invoke() -> T:
            ec = execution_context_var.get()
            if ec is not None and ec.session is not None:
                execution_context_var.set(ec.without_session())
            mcp_module = sys.modules.get("stackos.mcp.context")
            mcp_var = (
                getattr(mcp_module, "mcp_context_var", None) if mcp_module is not None else None
            )
            if mcp_var is not None and mcp_var.get() is not None:
                mcp_var.set(None)
            return fn(*args, **kwargs)

        def _run() -> T:
            return copied.run(_invoke)

        return super().submit(_run)


__all__ = [
    "ActorKind",
    "ContextThreadPoolExecutor",
    "ExecutionActor",
    "ExecutionContext",
    "ProcessRole",
    "SurfaceKind",
    "bind_execution_context",
    "current_execution_context",
    "execution_context_var",
    "is_safe_request_id",
    "normalize_trace_id",
    "resolve_session_and_context",
    "run_with_execution_context",
    "spawn_context_thread",
]
