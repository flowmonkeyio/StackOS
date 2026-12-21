"""Tracker repository lazy compatibility imports."""

from __future__ import annotations

from importlib import import_module
from typing import Any

_EXPORTS: dict[str, str] = {
    "DEFAULT_TRACKER_KEY": "stackos.repositories.tracker.utils",
    "TrackerBriefOut": "stackos.repositories.tracker.schema",
    "TrackerChangedOut": "stackos.repositories.tracker.schema",
    "TrackerDependencyOut": "stackos.repositories.tracker.schema",
    "TrackerDependencyPreviewOut": "stackos.repositories.tracker.schema",
    "TrackerGraphEdgeOut": "stackos.repositories.tracker.schema",
    "TrackerGraphNodeOut": "stackos.repositories.tracker.schema",
    "TrackerGraphOut": "stackos.repositories.tracker.schema",
    "TrackerHistoryOut": "stackos.repositories.tracker.schema",
    "TrackerLaneOut": "stackos.repositories.tracker.schema",
    "TrackerLinkOut": "stackos.repositories.tracker.schema",
    "TrackerListIssueOut": "stackos.repositories.tracker.schema",
    "TrackerListItemResultOut": "stackos.repositories.tracker.schema",
    "TrackerMutationOut": "stackos.repositories.tracker.schema",
    "TrackerNextOut": "stackos.repositories.tracker.schema",
    "TrackerNotificationChangesOut": "stackos.repositories.tracker.schema",
    "TrackerPriorityOut": "stackos.repositories.tracker.schema",
    "TrackerReferenceOut": "stackos.repositories.tracker.schema",
    "TrackerReopenOut": "stackos.repositories.tracker.schema",
    "TrackerRepository": "stackos.repositories.tracker.repository",
    "TrackerSearchOut": "stackos.repositories.tracker.schema",
    "TrackerSnapshotOut": "stackos.repositories.tracker.schema",
    "TrackerStatusOut": "stackos.repositories.tracker.schema",
    "TrackerSummaryOut": "stackos.repositories.tracker.schema",
    "TrackerTaskBoardOut": "stackos.repositories.tracker.schema",
    "TrackerTaskContentOut": "stackos.repositories.tracker.schema",
    "TrackerTaskInputOut": "stackos.repositories.tracker.schema",
    "TrackerTaskOut": "stackos.repositories.tracker.schema",
    "TrackerTaskTicketSummaryOut": "stackos.repositories.tracker.schema",
    "TrackerTicketCountsOut": "stackos.repositories.tracker.schema",
    "TrackerTicketOut": "stackos.repositories.tracker.schema",
    "TrackerVerifyOut": "stackos.repositories.tracker.schema",
    "TrackerWorkflowHandoffOut": "stackos.repositories.tracker.schema",
}

__all__ = sorted(_EXPORTS)


def __getattr__(name: str) -> Any:
    try:
        module_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value
