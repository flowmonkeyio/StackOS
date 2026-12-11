"""Per-call MCP request scope.

Mirrors the REST request-id middleware (``stackos.api.errors``):
each MCP call resolves a small ``MCPContext`` dataclass holding the
fields every audit log line needs. The context is bound to a
``ContextVar`` so structlog's processor injects it into every log
record without explicit threading.

Building the context is a two-step process the dispatch layer drives:

1. ``build_context`` runs at the top of every ``call_tool`` handler.
   It extracts ``run_token``, ``project_id``, ``idempotency_key`` from
   the inbound arguments and resolves the run row + skill name via
   ``permissions.resolve_run_token``. The resulting ``MCPContext`` is
   stamped with a fresh request-id (UUID4).
2. The handler ``with bind_context(ctx)`` sets the ContextVar; on exit
   it restores the prior value (so nested calls in tests survive).

The context's ``session`` field is the **per-request SQLModel session**
the dispatch layer opens against the engine on ``app.state``. The
session lifecycle is owned by the dispatch layer, not by this module.
"""

from __future__ import annotations

import contextvars
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session

from stackos.auth import UserPrincipal
from stackos.db.models import Run
from stackos.execution_context import (
    ExecutionContext,
    _session_info_matches_context,
    execution_context_var,
    normalize_trace_id,
    resolve_session_and_context,
)
from stackos.logging import project_id_var, request_id_var, run_id_var
from stackos.mcp.permissions import resolve_run_token
from stackos.repositories.project_access import server_environment_id

# ContextVar bound for the lifetime of one tool call. The structlog
# processor reads this so logs emitted under a tool inherit the
# request-id / run-id / project-id without explicit binding.
mcp_context_var: contextvars.ContextVar[MCPContext | None] = contextvars.ContextVar(
    "mcp_context", default=None
)


@dataclass
class MCPContext:
    """Per-call request scope for an MCP tool handler.

    Fields:

    - ``request_id`` — correlation ID stamped at handler entry; reuses active
      ``request_id_var`` / ``ExecutionContext.trace_id`` when present.
    - ``run_token`` — value the caller passed in; ``None`` for
      system/UI calls.
    - ``run`` — the resolved ``Run`` row from
      ``permissions.resolve_run_token`` (or ``None``).
    - ``run_id`` — denormalised from ``run.id`` for log convenience.
    - ``project_id`` — caller-supplied; mutating tools propagate into
      ``WriteEnvelope.project_id``.
    - ``idempotency_key`` — caller-supplied; checked by the dispatcher
      against ``IdempotencyKeyRepository`` for mutating tools.
    - ``skill_name`` — resolved by ``resolve_run_token``; ``__system__``
      for direct REST/UI traffic, ``__test__`` for the test harness.
    - ``session`` — the SQLModel session bound to this request.
    - ``execution_context`` — canonical immutable ``ExecutionContext`` carrying
      ``trace_id`` and verified ``ExecutionActor``.
    """

    session: Session
    request_id: str
    run_token: str | None = None
    run: Run | None = None
    run_id: int | None = None
    project_id: int | None = None
    idempotency_key: str | None = None
    skill_name: str = "__system__"
    expected_etag: str | None = None
    principal: UserPrincipal | None = None
    extras: dict[str, Any] = field(default_factory=dict)
    execution_context: ExecutionContext | None = None
    _prior_session_context: ExecutionContext | None = field(default=None, repr=False, compare=False)
    _restore_session_context: bool = field(default=False, repr=False, compare=False)

    @property
    def trace_id(self) -> str:
        """Canonical correlation ID shared with HTTP/runtime/worker logs."""
        if self.execution_context is not None:
            return self.execution_context.trace_id
        return self.request_id

    @property
    def target(self) -> ExecutionContext | Session:
        """Return the live ``ExecutionContext`` when bound, else the raw session."""
        if (
            isinstance(self.execution_context, ExecutionContext)
            and self.execution_context.session is not None
        ):
            return self.execution_context
        return self.session

    def to_log_dict(self) -> dict[str, Any]:
        """Serialise the context for structlog binding."""
        return {
            "request_id": self.trace_id,
            "trace_id": self.trace_id,
            "run_id": self.run_id,
            "project_id": self.project_id,
            "skill_name": self.skill_name,
            "idempotency_key": self.idempotency_key,
        }


def context_target(ctx: Any) -> ExecutionContext | Session:
    """Return ``ctx.execution_context`` when attached to a session, else ``ctx.session``."""
    exec_ctx = getattr(ctx, "execution_context", None)
    if isinstance(exec_ctx, ExecutionContext) and exec_ctx.session is not None:
        return exec_ctx
    return ctx.session


def build_context(
    arguments: dict[str, Any] | None,
    session_or_ctx: Session | ExecutionContext,
) -> MCPContext:
    """Construct an ``MCPContext`` from raw tool arguments.

    Pulls the four cross-cutting fields from the inbound dict:

    - ``run_token`` (string)
    - ``project_id`` (int)
    - ``idempotency_key`` (string)
    - ``expected_etag`` (string)

    Resolves the run row + skill name; returns the populated context.
    Argument values are not popped — the per-tool ``MCPInput`` parser
    re-validates them with strict-extra ``forbid``, so the dispatcher
    leaves them in place.
    """
    session, existing_ctx = resolve_session_and_context(session_or_ctx)
    session_info = getattr(session, "info", None)
    raw_prior_ctx = (
        session_info.get("execution_context") if isinstance(session_info, dict) else None
    )
    prior_session_ctx = raw_prior_ctx if isinstance(raw_prior_ctx, ExecutionContext) else None
    args = dict(arguments or {})
    run_token = args.get("run_token")
    project_id = args.get("project_id")
    idempotency_key = args.get("idempotency_key")
    expected_etag = args.get("expected_etag")

    run, skill_name = resolve_run_token(run_token, session)
    resolved_run_id = run.id if run is not None else None
    normalized_project_id = int(project_id) if isinstance(project_id, int) else project_id
    safe_project_id = (
        normalized_project_id
        if type(normalized_project_id) is int and normalized_project_id > 0
        else None
    )

    trace_id = normalize_trace_id(
        existing_ctx.trace_id if existing_ctx is not None else None,
        request_id_var.get(),
    )
    principal = session.info.get("user_principal")
    sys_purpose = session.info.get("system_worker_purpose")
    env_id = server_environment_id(session)
    exec_ctx: ExecutionContext | None = None
    if existing_ctx is not None:
        exec_ctx = existing_ctx.with_scope(project_id=safe_project_id, run_id=resolved_run_id)
    elif isinstance(sys_purpose, str) and sys_purpose.strip():
        exec_ctx = ExecutionContext.for_system(
            purpose=sys_purpose.strip(),
            process_role="server" if env_id is not None else "standalone",
            environment_id=env_id,
            trace_id=trace_id,
            surface="mcp",
            session=session,
            project_id=safe_project_id,
            run_id=resolved_run_id,
        )
    elif isinstance(principal, UserPrincipal):
        conn_id = session.info.get("local_runtime_connection_id")
        if isinstance(conn_id, str) and conn_id:
            exec_ctx = ExecutionContext.for_local_runtime(
                user_id=principal.user_id,
                environment_id=principal.environment_id,
                connection_id=conn_id,
                trace_id=trace_id,
                surface="mcp",
                session=session,
                project_id=safe_project_id,
                run_id=resolved_run_id,
            )
        else:
            exec_ctx = ExecutionContext.for_verified_user(
                user_id=principal.user_id,
                environment_id=principal.environment_id,
                trace_id=trace_id,
                surface="mcp",
                session=session,
                project_id=safe_project_id,
                run_id=resolved_run_id,
            )
    elif env_id is None:
        exec_ctx = ExecutionContext.for_standalone(
            trace_id=trace_id,
            surface="mcp",
            session=session,
            project_id=safe_project_id,
            run_id=resolved_run_id,
        )

    return MCPContext(
        session=session,
        request_id=trace_id,
        run_token=run_token,
        run=run,
        run_id=resolved_run_id,
        project_id=normalized_project_id,
        idempotency_key=idempotency_key,
        skill_name=skill_name,
        expected_etag=expected_etag,
        principal=principal if isinstance(principal, UserPrincipal) else None,
        extras=dict(session.info.get("operation_services", {})),
        execution_context=exec_ctx,
        _prior_session_context=prior_session_ctx,
        _restore_session_context=True,
    )


@contextmanager
def bind_context(ctx: MCPContext) -> Iterator[MCPContext]:
    """Set MCP + execution correlation context-vars for the duration of a tool handler.

    Restores all prior tokens on exit (including exceptions and cancellation) so
    nested calls and concurrent tasks never cross-talk.
    """
    session_info = getattr(ctx.session, "info", None)
    if ctx._restore_session_context:
        prior_session_ctx = ctx._prior_session_context
    else:
        raw_prior = (
            session_info.get("execution_context") if isinstance(session_info, dict) else None
        )
        prior_session_ctx = raw_prior if isinstance(raw_prior, ExecutionContext) else None
    mcp_token = mcp_context_var.set(ctx)
    ec_token: contextvars.Token[ExecutionContext | None] | None = None
    if ctx.execution_context is not None:
        ec_token = execution_context_var.set(ctx.execution_context)
    req_token = request_id_var.set(ctx.trace_id)
    safe_project_id = ctx.project_id if type(ctx.project_id) is int and ctx.project_id > 0 else None
    proj_token = project_id_var.set(safe_project_id)
    run_token_var = run_id_var.set(str(ctx.run_id) if ctx.run_id is not None else None)
    try:
        yield ctx
    finally:
        if isinstance(session_info, dict):
            if prior_session_ctx is not None:
                if _session_info_matches_context(session_info, prior_session_ctx):
                    session_info["execution_context"] = prior_session_ctx
            elif ctx.execution_context is not None:
                current_session_ctx = session_info.get("execution_context")
                if (
                    isinstance(current_session_ctx, ExecutionContext)
                    and current_session_ctx.actor == ctx.execution_context.actor
                ):
                    session_info.pop("execution_context", None)
        run_id_var.reset(run_token_var)
        project_id_var.reset(proj_token)
        request_id_var.reset(req_token)
        if ec_token is not None:
            execution_context_var.reset(ec_token)
        mcp_context_var.reset(mcp_token)


def current_context() -> MCPContext | None:
    """Return the active ``MCPContext`` or ``None`` if outside a call."""
    return mcp_context_var.get()


__all__ = [
    "MCPContext",
    "bind_context",
    "build_context",
    "context_target",
    "current_context",
    "mcp_context_var",
]
