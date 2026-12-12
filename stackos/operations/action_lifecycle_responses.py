"""Keep durable delivery evidence without echoing the sealed payload or message bodies."""

from __future__ import annotations

from typing import Any

_DIAGNOSTICS = {
    "status",
    "state",
    "phase",
    "reason",
    "error",
    "code",
    "provider_error",
    "provider_executed",
    "retry_safe",
    "retry_after_seconds",
    "retry_scope",
    "outcome_unknown",
    "account_restricted",
    "receipt_processing_failed",
    "sender_selection_changed",
    "partial",
    "success",
}


def _receipt(value: dict[str, Any]) -> dict[str, Any]:
    # Provider results may include full native messages. Keep diagnostic
    # scalars, exact IDs and ordered evidence of partial effects only.
    out: dict[str, Any] = {}
    for key, item in value.items():
        if key in _DIAGNOSTICS or key.endswith(("_id", "_ref", "_code")):
            if not isinstance(item, dict | list):
                out[key] = item
        elif key.endswith(("_ids", "_refs")) and isinstance(item, list):
            out[key] = [ref for ref in item if isinstance(ref, str | int)]
        elif key == "provider_receipts" and isinstance(item, dict):
            out[key] = {
                ref: _receipt(receipt) for ref, receipt in item.items() if isinstance(receipt, dict)
            }
        elif key in {"failures", "confirmed_messages"} and isinstance(item, list):
            out[key] = [_receipt(receipt) for receipt in item if isinstance(receipt, dict)]
    return out


def compact_durable_item(item: dict[str, Any]) -> dict[str, Any]:
    # The repository computes can_retry using the entire attempt history,
    # expiry and other items' holds. A single receipt's retry_safe is weaker.
    out = {
        key: value
        for key, value in item.items()
        if key != "input_json" and value is not None and not isinstance(value, dict | list)
    }
    for key in ("progress_json", "result_json"):
        if isinstance(receipt := item.get(key), dict):
            out[key] = _receipt(receipt)
            if out[key] != receipt:
                out["receipt_details_omitted"] = True
    return out
