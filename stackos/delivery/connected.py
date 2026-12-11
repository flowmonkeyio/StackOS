"""Connected-computer invocation handoff, observation, startup fencing, and reconciliation."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

from sqlmodel import Session, col, select

from stackos.db.json_expressions import json_text
from stackos.db.model_runtime import LocalRuntimeConnection
from stackos.db.models import Project, TrackerTask
from stackos.delivery._seam import facade_module, resolve_seam
from stackos.execution_context import (
    ExecutionContext,
    current_execution_context,
    resolve_session_and_context,
)
from stackos.host_mcp.agent_execution import managed_launch_lock
from stackos.host_mcp.result import AgentRunResult
from stackos.host_mcp.service import ActiveInvocation, run_agent
from stackos.local_runtime.exchange import InvocationExchange, InvocationHandoff, NativeLaunch
from stackos.logging import get_logger, request_id_var
from stackos.repositories.base import ConflictError
from stackos.repositories.project_access import (
    project_owner_filter,
    system_environment_id,
    user_principal,
)
from stackos.repositories.tracker import TrackerRepository

_log = get_logger("stackos.delivery")


def connection_execution_state(
    session_or_ctx: Session | ExecutionContext,
    connection: LocalRuntimeConnection,
    exchange: InvocationExchange,
) -> dict[str, Any]:
    """Join transport and durable uncertainty at one publication/retirement boundary."""
    session, _ctx = resolve_session_and_context(session_or_ctx)
    # Publication persists its marker before offering the handoff. Readers must
    # not join either half of that transition to a different exchange snapshot.
    # Keep the existing order: managed_launch_lock, then exchange._lock.
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    with lock:
        observed = exchange.snapshot(connection)
        unresolved: list[dict[str, Any]] = []
        for task in session.exec(
            select(TrackerTask).where(TrackerTask.project_id == connection.project_id)
        ).all():
            state = (task.metadata_json or {}).get("delivery", {})
            if state.get("connection_id") != connection.id:
                continue
            invocation_id = state.get("uncertain_invocation")
            if (
                state.get("needs_attention")
                or (invocation_id and invocation_id != observed["invocation_id"])
                or (invocation_id and observed["needs_attention"])
                or (invocation_id and state.get("status") == "stopped")
            ):
                unresolved.append(
                    {
                        "task_key": task.key,
                        "handoff_id": state.get("handoff_id"),
                        "invocation_id": invocation_id,
                    }
                )
        if unresolved:
            observed.update(connection_state="needs_attention", needs_attention=True)
            if observed["invocation_id"] is None:
                observed["last_known_state"] = "unknown"
        observed["unresolved_tasks"] = unresolved
        observed["needed_action"] = (
            "Confirm the native outcome and that owned work has stopped; reconcile explicitly."
            if observed["needs_attention"]
            else "Restore the connection and wait for the retained result; do not relaunch."
            if observed["connection_state"] == "disconnected"
            else None
        )
        return observed


def mark_interrupted_connected_deliveries(session_or_ctx: Session | ExecutionContext) -> int:
    """Startup fences lost controllers; it does not infer or change agent outcomes."""
    td = facade_module()
    session, _ctx = resolve_session_and_context(session_or_ctx)
    principal = user_principal(session_or_ctx)
    sys_env = system_environment_id(session_or_ctx)
    repo = TrackerRepository(session_or_ctx)
    stmt = select(TrackerTask).where(
        col(TrackerTask.metadata_json).is_not(None),
        json_text(col(TrackerTask.metadata_json), "delivery", "connection_id").is_not(None),
        json_text(col(TrackerTask.metadata_json), "delivery", "connection_id") != "",
        json_text(col(TrackerTask.metadata_json), "delivery", "status").in_(("queued", "running")),
    )
    if principal is not None or sys_env is not None:
        stmt = stmt.join(Project, col(Project.id) == col(TrackerTask.project_id)).where(
            project_owner_filter(session_or_ctx)
        )
    changed = 0
    for task in session.exec(stmt).all():
        state = (task.metadata_json or {}).get("delivery", {})
        if state.get("connection_id") and state.get("status") in {"queued", "running"}:
            td._update_delivery(
                repo,
                task.project_id,
                task.key,
                status="stopped",
                needs_attention=True,
                reason="Server restarted; confirm native outcome before explicit reconciliation",
            )
            changed += 1
    if changed > 0:
        _log.warning("delivery.interrupted_fenced", fenced_count=changed)
    return changed


def reconcile_connected_delivery(
    session_or_ctx: Session | ExecutionContext,
    connection: LocalRuntimeConnection,
    exchange: InvocationExchange,
    *,
    task_key: str,
    handoff_id: str,
    invocation_id: str | None,
    outcome_note: str,
) -> dict[str, Any]:
    """Owner-attested release of an admission fence, never ticket acceptance."""
    session, ctx = resolve_session_and_context(session_or_ctx)
    target: Session | ExecutionContext = ctx if ctx is not None else session
    td = facade_module()
    lock = resolve_seam(managed_launch_lock, "managed_launch_lock")
    with lock:
        repo = TrackerRepository(target)
        task = td._task(repo, connection.project_id, task_key)
        state = (task.metadata_json or {}).get("delivery", {})
        if (
            state.get("connection_id") != connection.id
            or state.get("handoff_id") != handoff_id
            or state.get("uncertain_invocation") != invocation_id
            or state.get("status") != "stopped"
            or not (state.get("needs_attention") or invocation_id)
        ):
            raise ConflictError("Task outcome/identity changed or controller still active")
        exchange.reconcile(connection, invocation_id)
        td._update_delivery(
            repo,
            connection.project_id,
            task_key,
            uncertain_invocation=None,
            needs_attention=False,
            reconciliation={
                "invocation_id": invocation_id,
                "handoff_id": handoff_id,
                "outcome_note": outcome_note,
                "confirmed_stopped": True,
                "confirmed_at": datetime.now(UTC).isoformat(),
                "confirmed_by": connection.owner_user_id,
            },
        )
        _log.info(
            "delivery.reconciled",
            project_id=connection.project_id,
            task_id=task.id,
            connection_id=connection.id,
            outcome="reconciled",
        )
        return {"task_key": task_key, "connection_id": connection.id, "reconciled": True}


def run_connected_agent(
    host_key: str,
    project_dir: str | Path | None,
    instructions: str,
    prompt: str,
    output_schema: dict[str, Any],
    *,
    session_factory: Callable[[], Session],
    connection_id: str,
    exchange: InvocationExchange,
    candidate: dict[str, str] | None,
    handoffs: list[tuple[LocalRuntimeConnection, ActiveInvocation, InvocationHandoff]],
    **kwargs: Any,
) -> AgentRunResult:
    """Transport one existing controller invocation; no local lifecycle decisions."""
    td = facade_module()
    agent_runner = cast(Callable[..., AgentRunResult], resolve_seam(run_agent, "run_agent"))

    def transport(call: ActiveInvocation) -> AgentRunResult:
        from stackos.repositories.workspaces import LocalRuntimeConnectionRepository

        scope = call.scope
        assert scope.project_id is not None and scope.task_key is not None
        project_id = scope.project_id
        task_key = scope.task_key
        with session_factory() as session:
            _, conn_ctx = resolve_session_and_context(session)
            connection = LocalRuntimeConnectionRepository(
                conn_ctx if conn_ctx is not None else session
            ).owned(project_id, connection_id)
            session.expunge(connection)

        def before_offer() -> None:
            with session_factory() as session:
                _, offer_ctx = resolve_session_and_context(session)
                td._update_delivery(
                    TrackerRepository(offer_ctx if offer_ctx is not None else session),
                    project_id,
                    task_key,
                    uncertain_invocation=call.invocation_id,
                )

        active_ctx = current_execution_context()
        trace_id = (
            (active_ctx.trace_id if active_ctx is not None else None)
            or (conn_ctx.trace_id if conn_ctx is not None else None)
            or request_id_var.get()
        )
        return exchange.invoke(
            connection,
            call,
            NativeLaunch(
                instructions=instructions,
                prompt=prompt,
                output_schema=output_schema,
                sandbox=kwargs.get("sandbox", "workspace-write"),
                resume_thread_id=kwargs.get("resume_thread_id"),
                candidate=candidate or None,
                provider=kwargs.get("provider"),
                profile=kwargs.get("profile"),
                model_reasoning_effort=kwargs.get("model_reasoning_effort"),
                native_settings=kwargs.get("native_settings"),
            ),
            launch_allowed=kwargs["launch_allowed"],
            before_offer=before_offer,
            on_offer=lambda handoff: handoffs.append((connection, call, handoff)),
            trace_id=trace_id,
        )

    result: AgentRunResult = agent_runner(
        host_key,
        project_dir,
        instructions,
        prompt,
        output_schema,
        invocation_transport=transport,
        **kwargs,
    )
    return result


__all__ = [
    "connection_execution_state",
    "mark_interrupted_connected_deliveries",
    "reconcile_connected_delivery",
    "run_connected_agent",
]
