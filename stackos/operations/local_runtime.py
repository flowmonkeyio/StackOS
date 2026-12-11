"""Finite computer authorization and identified host invocation exchange."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel

from stackos.db.model_runtime import LocalRuntimeConnection
from stackos.host_mcp.agent_execution import managed_launch_lock
from stackos.host_mcp.service import AgentExecutionScope
from stackos.local_runtime.exchange import InvocationCommand, InvocationReport
from stackos.logging import get_logger
from stackos.mcp.context import MCPContext, context_target
from stackos.mcp.contract import MCPInput
from stackos.mcp.streaming import ProgressEmitter
from stackos.operations.access_policy import ServerAccessPolicy
from stackos.operations.spec import (
    OperationExample,
    OperationHandler,
    OperationResponsePolicy,
    OperationSpec,
    OperationSurface,
    OperationSurfaces,
)
from stackos.repositories.base import ValidationError
from stackos.repositories.workspaces import LocalRuntimeConnectionRepository

_log = get_logger("stackos.local_runtime")

SETUP_OPERATIONS = frozenset(
    {
        "localRuntime.authorize",
        "localRuntime.list",
        "localRuntime.status",
        "localRuntime.revoke",
        "localRuntime.reconcile",
    }
)
EXCHANGE_OPERATIONS = frozenset({"localRuntime.poll", "localRuntime.report"})
CONNECTION_OPERATIONS = SETUP_OPERATIONS | EXCHANGE_OPERATIONS
RUNTIME_OPERATIONS = frozenset({"localRuntime.status", "localRuntime.revoke"}) | EXCHANGE_OPERATIONS

LocalRuntimeConnectionStatus = Literal["authorized", "revoked", "expired"]
LocalRuntimeExecutionState = Literal["connected", "disconnected", "needs_attention"]
LocalRuntimeLastKnownState = Literal["pending", "dispatched", "completed", "stopped", "unknown"]
LocalRuntimePollState = Literal[
    "idle", "unknown", "stop", "launch", "pending", "dispatched", "completed", "stopped"
]
LocalRuntimeReportState = Literal["completed", "unknown", "stopped"]


class ConnectionInput(MCPInput):
    project_id: int = Field(gt=0)


class ConnectionRefInput(ConnectionInput):
    connection_id: str = Field(min_length=36, max_length=36)


class PollInput(ConnectionRefInput):
    invocation_id: str | None = Field(default=None, min_length=1, max_length=64)


class ReportInput(ConnectionRefInput):
    report: InvocationReport


class ReconcileInput(ConnectionRefInput):
    task_key: str = Field(min_length=1)
    handoff_id: str = Field(min_length=1)
    invocation_id: str | None = Field(min_length=1, max_length=64)
    confirmed_stopped: Literal[True]
    outcome_note: str = Field(min_length=1, max_length=2000)


class LocalRuntimeConnectionPublicOut(BaseModel):
    connection_id: str
    project_id: int
    user_id: str
    environment_id: str
    server_url: str
    expires_at: float
    status: LocalRuntimeConnectionStatus


class LocalRuntimeAuthorizeOut(LocalRuntimeConnectionPublicOut):
    credential: str


class LocalRuntimeUnresolvedTaskOut(BaseModel):
    task_key: str
    handoff_id: str | None = None
    invocation_id: str | None = None


class LocalRuntimeConnectionStatusOut(LocalRuntimeConnectionPublicOut):
    connection_state: LocalRuntimeExecutionState
    needs_attention: bool
    last_seen_at: float | None = None
    invocation_id: str | None = None
    last_known_state: LocalRuntimeLastKnownState | None = None
    unresolved_tasks: list[LocalRuntimeUnresolvedTaskOut] = Field(default_factory=list)
    needed_action: str | None = None


class LocalRuntimeListOut(BaseModel):
    items: list[LocalRuntimeConnectionStatusOut]


class LocalRuntimeRevokeOut(LocalRuntimeConnectionPublicOut):
    pass


class LocalRuntimeReconcileOut(BaseModel):
    task_key: str
    connection_id: str
    reconciled: Literal[True]


class LocalRuntimePollIdleOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: Literal["idle", "unknown"]
    needs_attention: bool


class LocalRuntimePollStatusOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: Literal["pending", "dispatched", "completed", "stopped", "unknown"]
    needs_attention: bool
    invocation_id: str
    scope: AgentExecutionScope


class LocalRuntimePollStopOut(BaseModel):
    model_config = ConfigDict(extra="forbid")

    state: Literal["stop"]
    needs_attention: bool
    invocation_id: str
    attempt: int


class LocalRuntimePollLaunchOut(InvocationCommand):
    pass


LocalRuntimePollVariant = (
    LocalRuntimePollIdleOut
    | LocalRuntimePollStatusOut
    | LocalRuntimePollStopOut
    | LocalRuntimePollLaunchOut
)


class LocalRuntimePollOut(RootModel[LocalRuntimePollVariant]):
    pass


class LocalRuntimeReportOut(BaseModel):
    invocation_id: str
    state: LocalRuntimeReportState
    replayed: bool


async def authorize(
    inp: ConnectionInput, ctx: MCPContext, _emit: ProgressEmitter
) -> LocalRuntimeAuthorizeOut:
    raw = LocalRuntimeConnectionRepository(context_target(ctx)).authorize(
        inp.project_id, ctx.extras["settings"].server_url
    )
    return LocalRuntimeAuthorizeOut.model_validate(raw)


async def list_connections(
    inp: ConnectionInput, ctx: MCPContext, _emit: ProgressEmitter
) -> LocalRuntimeListOut:
    repo = LocalRuntimeConnectionRepository(context_target(ctx))
    rows = repo.list_rows(inp.project_id)
    return LocalRuntimeListOut(
        items=[
            LocalRuntimeConnectionStatusOut.model_validate(
                repo.public(row) | _execution_state(ctx, row)
            )
            for row in rows
        ]
    )


def _execution_state(ctx: MCPContext, row: LocalRuntimeConnection) -> dict[str, Any]:
    from stackos.task_delivery import connection_execution_state

    return connection_execution_state(context_target(ctx), row, ctx.extras["local_invocations"])


async def status(
    inp: ConnectionRefInput, ctx: MCPContext, _emit: ProgressEmitter
) -> LocalRuntimeConnectionStatusOut:
    repo = LocalRuntimeConnectionRepository(context_target(ctx))
    row = repo.owned(inp.project_id, inp.connection_id)
    if row.server_origin != ctx.extras["settings"].server_url:
        raise ValidationError("connection belongs to another server")
    return LocalRuntimeConnectionStatusOut.model_validate(
        repo.public(row) | _execution_state(ctx, row)
    )


async def reconcile(
    inp: ReconcileInput, ctx: MCPContext, _emit: ProgressEmitter
) -> LocalRuntimeReconcileOut:
    from stackos.task_delivery import reconcile_connected_delivery

    if ctx.extras.get("auth_scope") == "local-runtime":
        raise ValidationError("Verified owner confirmation required")
    row = LocalRuntimeConnectionRepository(context_target(ctx)).owned(
        inp.project_id, inp.connection_id
    )
    if row.server_origin != ctx.extras["settings"].server_url:
        raise ValidationError("connection belongs to another server")
    raw = reconcile_connected_delivery(
        context_target(ctx),
        row,
        ctx.extras["local_invocations"],
        task_key=inp.task_key,
        handoff_id=inp.handoff_id,
        invocation_id=inp.invocation_id,
        outcome_note=inp.outcome_note,
    )
    _log.info(
        "local_runtime.connection.reconciled",
        project_id=row.project_id,
        connection_id=row.id,
        status=LocalRuntimeConnectionRepository.public(row)["status"],
    )
    return LocalRuntimeReconcileOut.model_validate(raw)


async def revoke(
    inp: ConnectionRefInput, ctx: MCPContext, _emit: ProgressEmitter
) -> LocalRuntimeRevokeOut:
    raw = LocalRuntimeConnectionRepository(context_target(ctx)).revoke(
        inp.project_id, inp.connection_id
    )
    return LocalRuntimeRevokeOut.model_validate(raw)


def _exchange_connection(inp: ConnectionRefInput, ctx: MCPContext) -> LocalRuntimeConnection:
    if ctx.extras.get("auth_scope") != "local-runtime":
        raise ValidationError("invocation exchange requires the bound computer credential")
    row = LocalRuntimeConnectionRepository(context_target(ctx)).owned(
        inp.project_id, inp.connection_id
    )
    if (
        row.server_origin != ctx.extras["settings"].server_url
        or LocalRuntimeConnectionRepository.public(row)["status"] != "authorized"
    ):
        raise ValidationError("computer authorization is unavailable")
    return row


async def poll(inp: PollInput, ctx: MCPContext, _emit: ProgressEmitter) -> LocalRuntimePollVariant:
    row = _exchange_connection(inp, ctx)
    # Keep the dispatch decision in the same publication/retirement boundary as
    # its observation. Neither call waits for native work or stop confirmation.
    with managed_launch_lock:
        observed = _execution_state(ctx, row)
        raw = ctx.extras["local_invocations"].poll(
            row, inp.invocation_id, allow_dispatch=not observed["unresolved_tasks"]
        )
    return LocalRuntimePollOut.model_validate(raw).root


async def report(
    inp: ReportInput, ctx: MCPContext, _emit: ProgressEmitter
) -> LocalRuntimeReportOut:
    raw = ctx.extras["local_invocations"].report(_exchange_connection(inp, ctx), inp.report)
    return LocalRuntimeReportOut.model_validate(raw)


def operation_specs() -> list[OperationSpec]:
    definitions: tuple[tuple[str, OperationHandler, type[MCPInput], type[BaseModel], bool], ...] = (
        ("authorize", authorize, ConnectionInput, LocalRuntimeAuthorizeOut, True),
        ("list", list_connections, ConnectionInput, LocalRuntimeListOut, False),
        ("status", status, ConnectionRefInput, LocalRuntimeConnectionStatusOut, False),
        ("revoke", revoke, ConnectionRefInput, LocalRuntimeRevokeOut, True),
        ("reconcile", reconcile, ReconcileInput, LocalRuntimeReconcileOut, True),
        ("poll", poll, PollInput, LocalRuntimePollOut, True),
        ("report", report, ReportInput, LocalRuntimeReportOut, True),
    )
    specs: list[OperationSpec] = []
    for name, handler, model, output_model, mutating in definitions:
        full_name = f"localRuntime.{name}"
        specs.append(
            OperationSpec(
                name=full_name,
                summary=f"{name.capitalize()} one bound computer's invocation."
                if full_name in EXCHANGE_OPERATIONS
                else f"{name.capitalize()} one owned project's computer authorization.",
                input_model=model,
                output_model=output_model,
                handler=handler,
                surfaces=OperationSurfaces(
                    rest=OperationSurface(
                        enabled=True,
                        browser_safe=full_name not in EXCHANGE_OPERATIONS,
                        path=f"/api/v1/operations/{full_name}/call",
                    )
                ),
                purpose="Confirm a stopped exact task/invocation after inspecting its outcome; "
                "clear admission uncertainty without accepting results or starting work."
                if name == "reconcile"
                else "Exchange an identified invocation without arbitrary tool or file RPC."
                if full_name in EXCHANGE_OPERATIONS
                else "Authorize a local runtime without granting server filesystem access.",
                prerequisites=(
                    "Verified owner; stopped controller; exact unresolved task/handoff/invocation; "
                    "native outcome inspected and no active owned work.",
                )
                if name == "reconcile"
                else ("Bound computer credential; existing controller-owned invocation.",)
                if full_name in EXCHANGE_OPERATIONS
                else ("Verified server owner session; existing private project.",),
                returns=(
                    "Task/connection identity and reconciled=true; ticket evidence unchanged.",
                )
                if name == "reconcile"
                else (
                    "Identity, state and needs_attention; one launch or exact owned stop intent.",
                    "Terminal result/stop outcome; exact duplicates replay; conflicts refuse.",
                )
                if full_name in EXCHANGE_OPERATIONS
                else (
                    "Safe owner/environment/project/connection identity and status.",
                    "Authorize returns a scoped credential once; store only on this computer.",
                ),
                examples=(
                    OperationExample(
                        title="Owned project",
                        arguments={"project_id": 1}
                        | (
                            {
                                "task_key": "existing-task",
                                "handoff_id": "existing-handoff",
                                "invocation_id": "existing-host-invocation",
                                "confirmed_stopped": True,
                                "outcome_note": "Confirmed stopped; inspected native outcome.",
                            }
                            if name == "reconcile"
                            else {}
                        )
                        | (
                            {"connection_id": "00000000-0000-0000-0000-000000000001"}
                            if issubclass(model, ConnectionRefInput)
                            else {}
                        )
                        | (
                            {
                                "report": {
                                    "invocation_id": "existing-host-invocation",
                                    "attempt": 1,
                                    "state": "unknown",
                                }
                            }
                            if name == "report"
                            else {}
                        ),
                    ),
                ),
                mutating=mutating,
                grant_policy="verified-owner-connection",
                secret_policy="scoped-runtime-credential"
                if name == "authorize"
                else "no-secret-output",
                idempotency_policy="handler",
                server_access=ServerAccessPolicy(
                    mode="runtime_exchange"
                    if full_name in EXCHANGE_OPERATIONS
                    else "runtime_shared"
                    if name in {"status", "revoke"}
                    else "direct_owner_only",
                    forbid_run_token=True,
                    require_direct_rest=True,
                    forbid_idempotency_and_etag=True,
                    local_runtime_connection=True,
                ),
                response_policy=OperationResponsePolicy(
                    default_mode="raw",
                    allowed_modes=("raw",),
                    raw_only_reason="Keep invocation identity, replay and uncertainty visible."
                    if full_name in EXCHANGE_OPERATIONS
                    else "Return connection identity; never replay credentials.",
                ),
            )
        )
    return specs
