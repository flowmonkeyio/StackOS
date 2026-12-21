"""Compatibility surface for the context repository package."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .schema import (
    ContextIndexEntryOut,
    ContextItemOut,
    ContextPageOut,
    ContextQueryOut,
    ContextSnapshotOut,
    DecisionOut,
    ExperimentObservationOut,
    ExperimentOut,
    ExperimentVariantOut,
    LearningOut,
    MetricSnapshotOut,
    ProjectEventOut,
)

if TYPE_CHECKING:
    from .repository import ContextRepository


def __getattr__(name: str) -> Any:
    if name == "ContextRepository":
        from .repository import ContextRepository

        globals()[name] = ContextRepository
        return ContextRepository
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ContextIndexEntryOut",
    "ContextItemOut",
    "ContextPageOut",
    "ContextQueryOut",
    "ContextRepository",
    "ContextSnapshotOut",
    "DecisionOut",
    "ExperimentObservationOut",
    "ExperimentOut",
    "ExperimentVariantOut",
    "LearningOut",
    "MetricSnapshotOut",
    "ProjectEventOut",
]
