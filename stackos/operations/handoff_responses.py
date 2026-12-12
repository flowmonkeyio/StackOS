"""Compact handoffs for ingress setup and leased agent requests."""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any


def _fields(data: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {key: copy.deepcopy(data[key]) for key in keys if key in data}


def _route_or_result(row: dict[str, Any]) -> dict[str, Any]:
    out = _fields(
        row,
        "provider_key",
        "profile_key",
        "profile_ref",
        "profile_resource_key",
        "ingress_path",
        "ingress_url",
        "local_url",
        "remote_status",
        "action_required",
        "status",
        "reason",
        "request_url",
        "notes",
    )
    if "next_action" in row:
        action = row["next_action"]
        out["next_action"] = (
            _fields(action, "kind", "title", "label", "instructions", "url", "provider_fields")
            if isinstance(action, dict)
            else None
        )
    return out


def compact_ingress(data: dict[str, Any], *, max_items: int) -> dict[str, Any]:
    """Keep readiness and repair evidence without driver config or arbitrary metadata."""
    out = _fields(data, "configured", "ready", "endpoint_fresh")
    endpoint = data.get("endpoint")
    if isinstance(endpoint, dict):
        out["endpoint"] = _fields(
            endpoint,
            "record_id",
            "project_id",
            "endpoint_ref",
            "key",
            "driver",
            "enabled",
            "status",
            "public_base_url",
            "local_base_url",
            "last_refreshed_at",
            "last_synced_at",
        )
        if "project_id" in endpoint:
            out["project_id"] = endpoint["project_id"]
    elif "endpoint" in data:
        out["endpoint"] = None
    for key in ("routes", "provider_results", "blocked_uses", "updated_profile_refs", "notes"):
        rows = data.get(key)
        if not isinstance(rows, list):
            continue
        page = rows[:max_items]
        if key in {"routes", "provider_results"}:
            out[key] = [_route_or_result(row) for row in page]
        elif key == "blocked_uses":
            out[key] = [
                _fields(
                    row,
                    "profile_key",
                    "profile_ref",
                    "provider_key",
                    "credential_ref",
                    "binding_state",
                    "repair_message",
                    "attention_required",
                    "attention_message",
                )
                for row in page
            ]
        else:
            out[key] = list(page)
        out[f"{key}_count"] = len(rows)
        if len(rows) > max_items:
            out[f"{key}_truncated"] = True
    return out


def compact_request_handoff(
    data: dict[str, Any], *, compact_text: Callable[[Any], Any]
) -> dict[str, Any]:
    """Preserve the returned lease and linked identities without copying the full plan."""
    request = data.get("request", data)
    summary = _fields(
        request,
        "id",
        "project_id",
        "request_key",
        "status",
        "attention_status",
        "claimed_by",
        "claimed_at",
        "claim_expires_at",
        "run_plan_id",
        "source_provider",
        "source_kind",
        "source_resource_key",
        "source_resource_record_id",
        "source_message_ref",
        "priority",
        "created_at",
        "updated_at",
    )
    if "request" not in data:
        for key in ("title", "body_preview"):
            if key in request:
                summary[key] = compact_text(request[key])
        return {**summary, **_fields(data, "claim_token")}

    return {
        **_fields(data, "claim_token"),
        "request": summary,
        "run_plan": _fields(
            data["run_plan"],
            "id",
            "project_id",
            "key",
            "status",
            "run_id",
            "template_key",
            "template_version",
        ),
    }
