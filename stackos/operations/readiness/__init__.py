"""Scoped readiness checks for agent workflow/action execution."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from .schemas import ReadinessCheckInput, ReadinessCheckOut
from .specs import operation_specs

if TYPE_CHECKING:
    from .action import readiness_check


def __getattr__(name: str) -> Any:
    if name == "readiness_check":
        from .action import readiness_check

        globals()[name] = readiness_check
        return readiness_check
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ReadinessCheckInput",
    "ReadinessCheckOut",
    "operation_specs",
    "readiness_check",
]
