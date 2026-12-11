"""Compatibility wrapper delegating task capacity persistence to ``TaskCapacityRepository``."""

from __future__ import annotations

from sqlmodel import Session

from stackos.execution_context import ExecutionContext
from stackos.repositories.task_capacity import (
    DEFAULT_TASK_CAPACITY,
    MAX_CAPACITY_UPDATES,
    MAX_TASK_CAPACITY,
    TaskCapacityRepository,
)


def configured_limit(session: Session | ExecutionContext, project_id: int) -> int:
    return TaskCapacityRepository(session).configured_limit(project_id)


def save_limits(session: Session | ExecutionContext, updates: dict[int, int]) -> list[int]:
    """Commit only changed rows together. The caller drains after this returns."""
    return TaskCapacityRepository(session).save_limits(updates)


__all__ = [
    "DEFAULT_TASK_CAPACITY",
    "MAX_CAPACITY_UPDATES",
    "MAX_TASK_CAPACITY",
    "TaskCapacityRepository",
    "configured_limit",
    "save_limits",
]
