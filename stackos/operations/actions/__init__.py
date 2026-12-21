"""StackOS action operation registrations."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

from .schemas import (
    ActionDescribeInput,
    ActionExecuteInput,
    ActionListInput,
    ActionListItemOut,
    ActionListOut,
    ActionRunInput,
    ActionRunOut,
    ActionValidateInput,
)
from .specs import operation_specs

if TYPE_CHECKING:
    from .discovery import action_describe, action_list, action_validate
    from .execution import (
        _approval_ref_for_action,
        _compact_action_output,
        action_execute,
        action_run,
    )

_LAZY_EXPORTS: dict[str, str] = {
    "action_describe": "stackos.operations.actions.discovery",
    "action_list": "stackos.operations.actions.discovery",
    "action_validate": "stackos.operations.actions.discovery",
    "_approval_ref_for_action": "stackos.operations.actions.execution",
    "_compact_action_output": "stackos.operations.actions.execution",
    "action_execute": "stackos.operations.actions.execution",
    "action_run": "stackos.operations.actions.execution",
}


def __getattr__(name: str) -> Any:
    try:
        module_name = _LAZY_EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


__all__ = [
    "ActionDescribeInput",
    "ActionExecuteInput",
    "ActionListInput",
    "ActionListItemOut",
    "ActionListOut",
    "ActionRunInput",
    "ActionRunOut",
    "ActionValidateInput",
    "_approval_ref_for_action",
    "_compact_action_output",
    "action_describe",
    "action_execute",
    "action_list",
    "action_run",
    "action_validate",
    "operation_specs",
]
