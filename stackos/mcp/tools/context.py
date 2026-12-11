"""MCP tool registration and compatibility re-exports for ``context`` operations."""

from __future__ import annotations

from stackos.mcp.server import ToolRegistry
from stackos.operations.handlers.context import (
    ContextQueryInput,
    ContextSnapshotInput,
    ContextTimelineInput,
    DecisionQueryInput,
    DecisionRecordInput,
    ExperimentCreateInput,
    ExperimentDecisionInput,
    ExperimentObservationInput,
    ExperimentQueryInput,
    LearningCreateInput,
    LearningQueryInput,
    LearningUpdateInput,
    _context_query,
    _context_snapshot,
    _context_timeline,
    _decision_query,
    _decision_record,
    _experiment_create,
    _experiment_query,
    _experiment_record_decision,
    _experiment_record_observation,
    _learning_create,
    _learning_query,
    _learning_update,
)


def register(registry: ToolRegistry) -> None:
    from stackos.operations.adapters.mcp import register_mcp_operation_names

    register_mcp_operation_names(
        registry,
        (
            "context.query",
            "context.timeline",
            "context.snapshot",
            "learning.query",
            "learning.create",
            "learning.update",
            "experiment.query",
            "experiment.create",
            "experiment.recordObservation",
            "experiment.recordDecision",
            "decision.query",
            "decision.record",
        ),
    )


__all__ = [
    "ContextQueryInput",
    "ContextSnapshotInput",
    "ContextTimelineInput",
    "DecisionQueryInput",
    "DecisionRecordInput",
    "ExperimentCreateInput",
    "ExperimentDecisionInput",
    "ExperimentObservationInput",
    "ExperimentQueryInput",
    "LearningCreateInput",
    "LearningQueryInput",
    "LearningUpdateInput",
    "_context_query",
    "_context_snapshot",
    "_context_timeline",
    "_decision_query",
    "_decision_record",
    "_experiment_create",
    "_experiment_query",
    "_experiment_record_decision",
    "_experiment_record_observation",
    "_learning_create",
    "_learning_query",
    "_learning_update",
    "register",
]
