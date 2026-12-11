"""Compatibility facade for the tracker repository implementation."""

from __future__ import annotations

from sqlmodel import Session

from stackos.execution_context import ExecutionContext
from stackos.repositories.base import BaseRepository
from stackos.repositories.tracker.bulk import TrackerBulkMixin
from stackos.repositories.tracker.events import TrackerEventMixin
from stackos.repositories.tracker.graph import TrackerGraphMixin
from stackos.repositories.tracker.mirrors import TrackerMirrorMixin
from stackos.repositories.tracker.mutations import TrackerMutationMixin
from stackos.repositories.tracker.queries import TrackerQueryMixin
from stackos.repositories.tracker.relations import TrackerRelationsMixin
from stackos.repositories.tracker.setup import TrackerSetupMixin
from stackos.repositories.tracker.task_activity import TaskActivityMixin
from stackos.repositories.tracker.task_results import TaskResultsMixin


class TrackerRepository(
    TaskActivityMixin,
    TaskResultsMixin,
    TrackerMirrorMixin,
    TrackerBulkMixin,
    TrackerMutationMixin,
    TrackerEventMixin,
    TrackerQueryMixin,
    TrackerGraphMixin,
    TrackerRelationsMixin,
    TrackerSetupMixin,
    BaseRepository,
):
    """Canonical repository facade for tracker lifecycle and graph state."""

    def __init__(self, session_or_ctx: Session | ExecutionContext) -> None:
        super().__init__(session_or_ctx)


__all__ = ["TrackerRepository"]
