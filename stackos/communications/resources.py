"""Shared communication resource lookup helpers."""

from __future__ import annotations

from sqlmodel import Session

from stackos.db.models import ResourceRecord
from stackos.execution_context import ExecutionContext, resolve_session_and_context
from stackos.repositories.resources import ResourceRepository


def communication_record_by_external_id(
    session: Session | ExecutionContext,
    *,
    project_id: int,
    resource_key: str,
    external_id: str,
) -> ResourceRecord | None:
    """Resolve one communications resource record by external id."""
    raw_session, ctx = resolve_session_and_context(session)
    target: Session | ExecutionContext = ctx if ctx is not None else raw_session
    return ResourceRepository(target).find_record_by_external_id(
        project_id=project_id,
        plugin_slug="communications",
        resource_key=resource_key,
        external_id=external_id,
    )
