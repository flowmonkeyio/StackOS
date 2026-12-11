"""Shared communication resource lookup helpers."""

from __future__ import annotations

from sqlmodel import Session, col, select

from stackos.db.models import Plugin, Resource, ResourceRecord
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
    ResourceRepository(target).list_resources(
        plugin_slug="communications",
        project_id=project_id,
    )
    return raw_session.exec(
        select(ResourceRecord)
        .join(Resource, col(ResourceRecord.resource_id) == col(Resource.id))
        .join(Plugin, col(Resource.plugin_id) == col(Plugin.id))
        .where(
            col(ResourceRecord.project_id) == project_id,
            col(ResourceRecord.external_id) == external_id,
            col(Resource.key) == resource_key,
            col(Plugin.slug) == "communications",
        )
    ).first()
