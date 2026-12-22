"""Pure Pydantic contracts for the StackOS agent request queue."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from stackos.db.model_enums import AgentRequestAttentionStatus, AgentRequestStatus
from stackos.repositories.run_plan_views import RunPlanOut


class AgentRequestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    request_key: str
    title: str
    body_preview: str
    source_provider: str | None
    source_kind: str | None
    source_resource_key: str | None
    source_resource_record_id: int | None
    source_message_ref: str | None
    priority: int
    status: AgentRequestStatus
    attention_status: AgentRequestAttentionStatus
    claimed_by: str | None
    claimed_at: datetime | None
    claim_expires_at: datetime | None
    run_plan_id: int | None
    completed_at: datetime | None
    ignored_at: datetime | None
    metadata_json: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime


class AgentRequestClaimOut(AgentRequestOut):
    claim_token: str = Field(min_length=1)


class AgentRequestPrepareRunPlanOut(BaseModel):
    request: AgentRequestOut
    run_plan: RunPlanOut
    claim_token: str = Field(min_length=1)


__all__ = [
    "AgentRequestClaimOut",
    "AgentRequestOut",
    "AgentRequestPrepareRunPlanOut",
]
