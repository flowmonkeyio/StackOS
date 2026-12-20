"""Compatibility facade for the tracker repository implementation."""

from __future__ import annotations

from sqlmodel import Session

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
):
    """Canonical repository facade for tracker lifecycle and graph state."""

    def __init__(self, session: Session) -> None:
        self._s = session
        self._direct_write = False

    @classmethod
    def for_direct_write(cls, session: Session, project_id: int) -> TrackerRepository:
        """Check the current delivery owner and apply the edit in one writer transaction."""
        from stackos.repositories.projects import ProjectRepository

        ProjectRepository(session).require_available(project_id, reserve=True)
        repo = cls(session)
        repo._direct_write = True
        return repo


__all__ = ["TrackerRepository"]
