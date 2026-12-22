"""Pure Pydantic output contracts for runs, run steps, idempotency, and ownership."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict

from stackos.db.model_enums import RunKind, RunStatus, RunStepStatus


class RunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int | None
    kind: RunKind
    parent_run_id: int | None
    client_session_id: str | None
    started_at: datetime
    ended_at: datetime | None
    status: RunStatus
    error: str | None
    heartbeat_at: datetime | None
    last_step: str | None
    last_step_at: datetime | None
    metadata_json: dict[str, Any] | None


class RunStepOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    run_id: int
    step_index: int
    skill_name: str
    started_at: datetime | None
    ended_at: datetime | None
    status: RunStepStatus
    input_snapshot_json: dict[str, Any] | None
    output_snapshot_json: dict[str, Any] | None
    error: str | None
    cost_cents: int
    integration_calls_json: dict[str, Any] | None


class RunStepCallOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    run_step_id: int
    mcp_tool: str
    request_json: dict[str, Any] | None
    response_json: dict[str, Any] | None
    duration_ms: int | None
    error: str | None
    cost_cents: int


class IdempotencyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    tool_name: str
    idempotency_key: str
    run_id: int | None
    response_json: dict[str, Any] | None
    created_at: datetime


class WorkItemOwnershipOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    canonical_item_id: str
    owner_ref: str | None
    previous_owner_ref: str | None
    epoch: int
    revision: int
    scope_digest: str
    checkpoint_revision: int
    checkpoint_ref: str | None
    continuity_json: dict[str, Any]
    quiescence_ref: str | None
    quiescence_revision: int | None


class OwnershipAcquisitionOut(BaseModel):
    acquired: bool
    ownership: WorkItemOwnershipOut


class OwnershipAttemptOut(BaseModel):
    ownership: WorkItemOwnershipOut
    attempt: RunOut


__all__ = [
    "IdempotencyOut",
    "OwnershipAcquisitionOut",
    "OwnershipAttemptOut",
    "RunOut",
    "RunStepCallOut",
    "RunStepOut",
    "WorkItemOwnershipOut",
]
