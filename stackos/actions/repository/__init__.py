"""Compatibility surface for the action repository package."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from stackos.action_availability import ActionAvailabilityOut

from .schema import (
    ActionCallAuditOut,
    ActionCallOut,
    ActionDescribeOut,
    ActionExecutionOut,
    ActionValidationOut,
)

if TYPE_CHECKING:
    from .repository import ActionRepository
    from .utils import _redact_for_audit


def __getattr__(name: str) -> Any:
    if name == "ActionRepository":
        from .repository import ActionRepository

        globals()[name] = ActionRepository
        return ActionRepository
    if name == "_redact_for_audit":
        from .utils import _redact_for_audit

        globals()[name] = _redact_for_audit
        return _redact_for_audit
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "ActionAvailabilityOut",
    "ActionCallAuditOut",
    "ActionCallOut",
    "ActionDescribeOut",
    "ActionExecutionOut",
    "ActionRepository",
    "ActionValidationOut",
    "_redact_for_audit",
]
