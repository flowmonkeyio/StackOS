"""StackOS protocol-neutral operation registry."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from stackos.operations.registry import OperationRegistry, build_operation_registry
    from stackos.operations.spec import OperationSpec

_EXPORTS: dict[str, str] = {
    "OperationRegistry": "stackos.operations.registry",
    "OperationSpec": "stackos.operations.spec",
    "build_operation_registry": "stackos.operations.registry",
}

__all__ = ["OperationRegistry", "OperationSpec", "build_operation_registry"]


def __getattr__(name: str) -> Any:
    try:
        module_name = _EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value
