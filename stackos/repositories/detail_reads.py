"""Canonical JSON bytes shared by scoped read operations."""

import hashlib
import json
from typing import Any

from stackos.repositories.base import ValidationError


def json_detail_page(
    value: Any,
    *,
    offset: int,
    limit: int,
    expected_sha256: str | None,
    changed_reason: str,
) -> dict[str, Any]:
    """Page a selected value, without cutting across a UTF-8 code point."""
    raw = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    if expected_sha256 and expected_sha256 != digest:
        raise ValidationError(
            "Selected detail changed; restart at offset zero",
            data={"reason": changed_reason, "current_sha256": digest},
        )
    if offset >= len(raw) or (offset and raw[offset] & 0xC0 == 0x80):
        raise ValidationError("detail_offset_bytes is outside the value or not a UTF-8 boundary")
    end = min(offset + limit, len(raw))
    while end < len(raw) and raw[end] & 0xC0 == 0x80:
        end -= 1
    return {
        "content_part": raw[offset:end].decode("utf-8"),
        "offset_bytes": offset,
        "returned_bytes": end - offset,
        "total_bytes": len(raw),
        "sha256": digest,
        "next_offset_bytes": end if end < len(raw) else None,
        "has_more": end < len(raw),
        "value_complete": offset == 0 and end == len(raw),
    }
