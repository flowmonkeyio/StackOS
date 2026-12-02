"""Shared constants and helpers for tracker repository modules."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime
from typing import Any

from stackos.artifacts import redact_secret_text
from stackos.db.models import TrackerItemStatus

DEFAULT_TRACKER_KEY = "default"
DEFAULT_LANES: tuple[tuple[str, str], ...] = (
    ("backlog", "Backlog"),
    ("planning", "Planning"),
    ("implementation", "Implementation"),
    ("verification", "Verification"),
    ("done", "Done"),
)
DEFAULT_PRIORITIES: tuple[tuple[str, str, int], ...] = (
    ("p0", "P0", 0),
    ("p1", "P1", 10),
    ("p2", "P2", 20),
    ("p3", "P3", 30),
)
BLOCKS_DEPENDENCY_TYPE = "blocks"
ACTIVATES_DEPENDENCY_TYPE = "activates"
TERMINAL_TRACKER_STATUSES = {
    TrackerItemStatus.COMPLETE,
    TrackerItemStatus.DEFERRED,
    TrackerItemStatus.ABORTED,
    TrackerItemStatus.FAILED,
    TrackerItemStatus.SKIPPED,
}
DEPENDENCY_PATCH_FIELDS = {
    "dependency_keys",
    "add_dependency_keys",
    "remove_dependency_keys",
}


def _utcnow() -> datetime:
    return datetime.now(tz=UTC).replace(tzinfo=None)


def content_request_sha256(
    *,
    project_id: int,
    task_key: str,
    expected_updated_at: datetime,
    description: str | None,
    additional_input: str | None,
    environment_id: str | None = None,
    user_id: str | None = None,
) -> str:
    """Canonical content intent; the standalone bytes remain unchanged."""
    expected = expected_updated_at
    if expected.tzinfo is not None:
        expected = expected.astimezone(UTC).replace(tzinfo=None)
    intent = {
        "project_id": project_id,
        "task_key": task_key,
        "expected_updated_at": expected.isoformat(),
        "description": description,
        "additional_input": additional_input,
    }
    if environment_id is not None and user_id is not None:
        intent["authenticated_identity"] = {"environment_id": environment_id, "user_id": user_id}
    return hashlib.sha256(
        json.dumps(intent, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def _jsonable(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if isinstance(value, tuple):
        return [_jsonable(v) for v in value]
    if isinstance(value, datetime):
        return value.isoformat()
    return value


def _clean_text(value: str | None) -> str:
    return redact_secret_text(str(value or "")).strip()


def _slug(value: str, *, fallback: str = "item", max_length: int = 80) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    if not cleaned:
        cleaned = fallback
    return cleaned[:max_length].strip("-") or fallback


def _status_value(value: TrackerItemStatus | str) -> TrackerItemStatus:
    if isinstance(value, TrackerItemStatus):
        return value
    return TrackerItemStatus(value)


def _is_terminal_tracker_status(value: TrackerItemStatus | str) -> bool:
    return _status_value(value) in TERMINAL_TRACKER_STATUSES


def _is_dependency_satisfied(
    dependency_type: str,
    dependency_status: TrackerItemStatus | str,
) -> bool:
    status = _status_value(dependency_status)
    if dependency_type == ACTIVATES_DEPENDENCY_TYPE:
        return status in {
            TrackerItemStatus.IN_PROGRESS,
            TrackerItemStatus.COMPLETE,
        }
    return status == TrackerItemStatus.COMPLETE


def _is_closed_tracker_scope(
    parent_status: TrackerItemStatus | str,
    child_statuses: list[TrackerItemStatus | str],
) -> bool:
    return _is_terminal_tracker_status(parent_status) and all(
        _is_terminal_tracker_status(status) for status in child_statuses
    )


def _required_id(value: int | None, entity: str) -> int:
    if value is None:
        raise RuntimeError(f"{entity} id is required after the row has been flushed")
    return value


__all__ = [
    "ACTIVATES_DEPENDENCY_TYPE",
    "BLOCKS_DEPENDENCY_TYPE",
    "DEFAULT_LANES",
    "DEFAULT_PRIORITIES",
    "DEFAULT_TRACKER_KEY",
    "DEPENDENCY_PATCH_FIELDS",
    "TERMINAL_TRACKER_STATUSES",
    "_clean_text",
    "_is_closed_tracker_scope",
    "_is_dependency_satisfied",
    "_is_terminal_tracker_status",
    "_jsonable",
    "_required_id",
    "_slug",
    "_status_value",
    "_utcnow",
]
