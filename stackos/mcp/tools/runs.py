"""MCP tool registration and compatibility re-exports for ``runs`` operations."""

from __future__ import annotations

from stackos.mcp.server import ToolRegistry
from stackos.operations.handlers.runs import (
    RunAbortInput,
    RunChildrenInput,
    RunCostInput,
    RunFinishInput,
    RunGetInput,
    RunHeartbeatInput,
    RunListInput,
    RunStartInput,
    RunStartOutput,
    RunStepCallListInput,
    RunStepCallRecordInput,
    RunStepInsertInput,
    RunStepListInput,
    _generate_run_token,
    _run_abort,
    _run_children,
    _run_cost,
    _run_finish,
    _run_get,
    _run_heartbeat,
    _run_list,
    _run_start,
    _run_step_call_list,
    _run_step_call_record,
    _run_step_insert,
    _run_step_list,
)


def register(registry: ToolRegistry) -> None:
    """Register every run.* tool."""
    from stackos.operations.adapters.mcp import register_mcp_operation_names

    register_mcp_operation_names(
        registry,
        (
            "run.start",
            "run.finish",
            "run.heartbeat",
            "run.abort",
            "run.list",
            "run.get",
            "run.children",
            "run.cost",
            "run.insertStep",
            "run.listSteps",
            "run.recordStepCall",
            "run.listStepCalls",
            "run.ownerResolve",
            "run.ownerGet",
            "run.ownerAcquire",
            "run.ownerCheckpoint",
            "run.ownerStop",
            "run.ownerReassign",
            "run.ownerConsume",
            "run.ownerRecordAttempt",
        ),
    )


__all__ = [
    "RunAbortInput",
    "RunChildrenInput",
    "RunCostInput",
    "RunFinishInput",
    "RunGetInput",
    "RunHeartbeatInput",
    "RunListInput",
    "RunStartInput",
    "RunStartOutput",
    "RunStepCallListInput",
    "RunStepCallRecordInput",
    "RunStepInsertInput",
    "RunStepListInput",
    "_generate_run_token",
    "_run_abort",
    "_run_children",
    "_run_cost",
    "_run_finish",
    "_run_get",
    "_run_heartbeat",
    "_run_list",
    "_run_start",
    "_run_step_call_list",
    "_run_step_call_record",
    "_run_step_insert",
    "_run_step_list",
    "register",
]
