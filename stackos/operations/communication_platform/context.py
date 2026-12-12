"""Stored communication history query operation."""

from __future__ import annotations

from stackos.mcp.context import MCPContext
from stackos.mcp.streaming import ProgressEmitter
from stackos.repositories.base import ValidationError
from stackos.repositories.resources import ResourceRepository

from .constants import _CONTEXT_ALLOWED_FIELDS
from .schemas import (
    CommunicationContextMessageOut,
    CommunicationContextQueryInput,
    CommunicationContextQueryOut,
)
from .utils import _require_project, _select_context_fields


async def communication_context_query(
    inp: CommunicationContextQueryInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> CommunicationContextQueryOut:
    _require_project(ctx.session, inp.project_id)
    if inp.limit < 1 or inp.limit > 100:
        raise ValidationError("limit must be between 1 and 100")
    unsupported = sorted(set(inp.fields) - _CONTEXT_ALLOWED_FIELDS)
    if unsupported:
        raise ValidationError(
            "communicationContext.query fields are not supported",
            data={
                "fields": unsupported,
                "allowed_fields": sorted(_CONTEXT_ALLOWED_FIELDS),
            },
        )
    selected = ResourceRepository(ctx.session).latest_records(
        project_id=inp.project_id,
        plugin_slug="communications",
        resource_key="communication-message",
        limit=inp.limit,
        before_id=inp.before_record_id,
        exact_fields={
            ("provider_key",): inp.provider_key,
            ("profile_ref",): inp.profile_ref,
            ("profile_key",): inp.profile_key,
            ("surface_ref", "channel_ref"): inp.surface_ref or inp.channel_ref,
            ("thread_ref",): inp.thread_ref,
            ("direction",): inp.direction,
        },
    )
    return CommunicationContextQueryOut(
        project_id=inp.project_id,
        history_source=inp.history_source,
        items=[
            CommunicationContextMessageOut(
                record_id=record.id,
                created_at=record.created_at.isoformat(),
                updated_at=record.updated_at.isoformat(),
                fields=_select_context_fields(record.data_json or {}, inp.fields),
            )
            for record in selected
        ],
        filters={
            "provider_key": inp.provider_key,
            "profile_ref": inp.profile_ref,
            "profile_key": inp.profile_key,
            "surface_ref": inp.surface_ref,
            "channel_ref": inp.channel_ref,
            "thread_ref": inp.thread_ref,
            "direction": inp.direction,
            "before_record_id": inp.before_record_id,
        },
        notes=[
            "Only stored StackOS communication history is returned. Live provider history "
            "fetching must be implemented as explicit provider actions with provider scopes, "
            "pagination, rate-limit handling, and audit."
        ],
    )
