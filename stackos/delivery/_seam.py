"""Shared live-facade lookup so extracted delivery modules honor monkeypatch seams."""

from __future__ import annotations

import sys
from typing import Any, cast

_MISSING = object()


def facade_attr[T](name: str, default: T) -> Any:
    """Return ``getattr(stackos.task_delivery, name)`` when loaded, else ``default``."""
    facade = sys.modules.get("stackos.task_delivery")
    if facade is not None and hasattr(facade, name):
        return getattr(facade, name)
    return default


def resolve_seam[T](default: T, *facade_names: str) -> T:
    """Return a monkeypatched attribute from ``stackos.task_delivery`` if any alias changed."""
    facade = sys.modules.get("stackos.task_delivery")
    if facade is not None:
        originals: dict[str, Any] = getattr(facade, "_FACADE_ORIGINALS", {})
        for name in facade_names:
            candidate = getattr(facade, name, _MISSING)
            if candidate is _MISSING:
                continue
            baseline = originals.get(name, default)
            if candidate is not baseline:
                return cast(T, candidate)
    return default


def facade_module() -> Any:
    """Import and return ``stackos.task_delivery`` lazily without module-level cycles."""
    import stackos.task_delivery as task_delivery

    return task_delivery
