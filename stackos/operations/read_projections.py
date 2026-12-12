"""Compact cost, budget and sitemap reads that need their own result fields."""

from __future__ import annotations

import copy
import json
from itertools import islice
from typing import Any

_ROW_LIMIT = 25
_SITEMAP_GROUP_BYTES = 8192


def compact_cost(data: dict[str, Any]) -> dict[str, Any]:
    # The category breakdown is keyed by RunKind. Only project cardinality
    # varies without a bound. Preserve totals from the full aggregation.
    out = {key: copy.deepcopy(value) for key, value in data.items() if key != "by_project"}
    projects = data.get("by_project")
    if isinstance(projects, dict):
        out["by_project"] = copy.deepcopy(dict(islice(projects.items(), _ROW_LIMIT)))
        out["by_project_count"] = len(projects)
        if len(projects) > _ROW_LIMIT:
            out["by_project_truncated"] = True
            out["by_project_recovery"] = (
                "Use cost.queryProject with project_id and the same month for one project, "
                "or cost.queryAll with response_mode=raw for all projects."
            )
    return out


def compact_budget_list(payload: dict[str, Any]) -> dict[str, Any]:
    # IntegrationBudgetOut has a fixed set of scalar fields. Keep the spend,
    # reset, alert and rate information alongside each monthly limit.
    rows = payload["items"]
    out: dict[str, Any] = {
        "ok": True,
        "operation": "budget.list",
        "status": "success",
        "count": min(len(rows), _ROW_LIMIT),
        "items": copy.deepcopy(rows[:_ROW_LIMIT]),
        "total_estimate": len(rows),
    }
    if len(rows) > _ROW_LIMIT:
        out["items_truncated"] = True
        out["items_recovery"] = (
            "Use budget.queryProject with project_id and kind for one limit, "
            "or budget.list with response_mode=raw for the full list."
        )
    return out


def compact_sitemap(data: dict[str, Any]) -> dict[str, Any]:
    # URLs and upstream error strings can be arbitrarily long. Return complete
    # rows only and reserve independent space for partial-failure diagnostics.
    out: dict[str, Any] = {}
    for field in ("entries", "errors"):
        rows = data.get(field, [])
        visible = []
        remaining = _SITEMAP_GROUP_BYTES
        for row in rows[:_ROW_LIMIT]:
            remaining -= len(json.dumps(row).encode("utf-8")) + 2
            if remaining < 0:
                break
            visible.append(copy.deepcopy(row))
        out[field] = visible
        out[f"{field}_count"] = len(rows)
        if len(visible) != len(rows):
            out[f"{field}_truncated"] = True
            out["recovery"] = (
                "Repeat sitemap.fetch with the same inputs and response_mode=raw to read all "
                "returned entries and errors. This fetches the sitemap again."
            )
    return out
