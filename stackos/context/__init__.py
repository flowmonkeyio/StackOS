"""StackOS project memory primitives."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from stackos.context.repository.schema import (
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
    from stackos.context.repository import ContextRepository


def __getattr__(name: str) -> Any:
    if name == "ContextRepository":
        from stackos.context.repository import ContextRepository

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
