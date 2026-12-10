"""Secret-safe projection of validation failures and correlation ID checks."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

_SAFE_REQUEST_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,127}", re.ASCII)


def is_safe_request_id(value: str) -> bool:
    """Whether a correlation ID is one bounded safe ASCII token (1..128 chars)."""
    return isinstance(value, str) and _SAFE_REQUEST_ID.fullmatch(value) is not None


def safe_validation_errors(errors: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Keep only structural diagnostics; never echo submitted values or context."""

    projected: list[dict[str, Any]] = []
    for error in errors:
        loc = error.get("loc", ())
        projected.append(
            {
                "loc": list(loc) if isinstance(loc, tuple | list) else [str(loc)],
                "type": str(error.get("type") or "validation_error"),
                "msg": str(error.get("msg") or "Invalid value"),
            }
        )
    return projected


__all__ = ["_SAFE_REQUEST_ID", "is_safe_request_id", "safe_validation_errors"]
