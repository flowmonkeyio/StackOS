"""Agent-facing compact response helpers."""

from __future__ import annotations

from copy import deepcopy
from enum import Enum
from typing import Any

from pydantic import BaseModel

_TERMINAL_TRACKER_STATUSES = {"complete", "deferred", "aborted", "failed", "skipped"}


def compact_catalog(value: dict[str, Any], *, inventory: bool = False) -> dict[str, Any]:
    """Summarize plugin contributions without embedding manifests or action schemas."""
    limit = 25
    entries = _as_list(value.get("plugins"))
    plugins = []
    for entry in entries[:limit]:
        item = _as_dict(entry)
        plugin = _as_dict(item.get("plugin"))
        summary = {
            key: plugin.get(key) for key in ("slug", "name", "version", "enabled_for_project")
        }
        largest_truncated = 0
        for field in ("capabilities", "providers", "resources", "actions"):
            rows = _as_list(item.get(field))
            size = 5 if inventory and field == "actions" else limit
            summary[f"{field}_count"] = len(rows)
            if field == "actions":
                summary[field] = [
                    {
                        "action_ref": row.get("action_ref"),
                        "provider_key": row.get("provider_key"),
                        "capability_key": row.get("capability_key"),
                        "risk_level": row.get("risk_level"),
                        "status": _as_dict(row.get("availability")).get("status"),
                    }
                    for row in rows[:size]
                    if isinstance(row, dict)
                ]
            else:
                summary[field] = [row.get("key") for row in rows[:size] if isinstance(row, dict)]
            if len(rows) > size:
                summary[f"{field}_truncated"] = True
                largest_truncated = max(largest_truncated, len(rows))
        if largest_truncated:
            slug = plugin.get("slug")
            if largest_truncated <= limit:
                summary["recovery"] = (
                    f"Call catalog.describe with plugin_slug={slug!r} and response_mode=compact."
                )
            else:
                # A raw per-plugin manifest can itself exceed the stdio wire limit.
                owners = {
                    "actions": "action.list with include_unavailable_integrations=true",
                    "capabilities": "capability.list",
                    "providers": "provider.list",
                    "resources": "resource.query",
                }
                summary["recovery"] = (
                    f"Use plugin_slug={slug!r} on "
                    + ", ".join(v for k, v in owners.items() if summary.get(f"{k}_truncated"))
                    + "."
                )
        plugins.append(summary)
    out: dict[str, Any] = {"plugins": plugins, "plugins_count": len(entries)}
    if len(entries) > limit:
        out["plugins_truncated"] = True
        out["plugins_recovery"] = (
            "Use plugin.list to find a slug, then catalog.describe with that plugin_slug."
        )
    return out


def compact_tracker_brief(value: Any) -> dict[str, Any]:
    data = _as_dict(value)
    ticket = _as_dict(data.get("ticket"))
    task = _as_dict(data.get("task"))
    return _drop_empty(
        {
            "project_id": _clean(ticket.get("project_id") or task.get("project_id")),
            "ticket": compact_tracker_ticket(ticket),
            "task": compact_tracker_task(task),
            "dependencies": [
                compact_tracker_ticket(item)
                for item in _as_list(data.get("dependencies"))
                if isinstance(item, dict | BaseModel)
            ],
            "dependents": [
                compact_tracker_ticket(item)
                for item in _as_list(data.get("dependents"))
                if isinstance(item, dict | BaseModel)
            ],
            "references": [
                _compact_mapping(item, ("ref_type", "ref", "title"))
                for item in _as_list(data.get("references"))
                if isinstance(item, dict | BaseModel)
            ],
            "links": [
                _compact_mapping(
                    item,
                    (
                        "link_kind",
                        "ref",
                        "title",
                        "run_plan_id",
                        "run_plan_step_id",
                        "run_id",
                        "agent_request_id",
                    ),
                )
                for item in _as_list(data.get("links"))
                if isinstance(item, dict | BaseModel)
            ],
            "workflow_handoff": _compact_mapping(
                data.get("workflow_handoff"),
                (
                    "run_plan_id",
                    "run_plan_step_id",
                    "run_id",
                    "step_id",
                    "run_plan_key",
                    "template_key",
                    "next_operations",
                ),
            ),
            "suggested_next_actions": _as_list(data.get("suggested_next_actions")),
        }
    )


def compact_tracker_status(value: Any) -> dict[str, Any]:
    data = _as_dict(value)
    tracker = _as_dict(data.get("tracker"))
    task_counts = _clean(data.get("task_counts"))
    ticket_counts = _clean(data.get("ticket_counts"))
    ready_ticket_count = _clean(data.get("ready_ticket_count"))
    blocked_ticket_count = _clean(data.get("blocked_ticket_count"))
    in_progress_ticket_count = _clean(data.get("in_progress_ticket_count"))
    return _drop_empty(
        {
            "project_id": _clean(data.get("project_id") or tracker.get("project_id")),
            "tracker_id": _clean(data.get("tracker_id") or tracker.get("id")),
            "rev": _clean(data.get("rev") or tracker.get("rev")),
            "summary": _tracker_status_summary(
                task_counts=task_counts,
                ticket_counts=ticket_counts,
                ready_ticket_count=ready_ticket_count,
                blocked_ticket_count=blocked_ticket_count,
                in_progress_ticket_count=in_progress_ticket_count,
            ),
            "task_counts": task_counts,
            "ticket_counts": ticket_counts,
            "ready_ticket_count": ready_ticket_count,
            "blocked_ticket_count": blocked_ticket_count,
            "in_progress_ticket_count": in_progress_ticket_count,
        }
    )


def compact_tracker_snapshot(value: Any) -> dict[str, Any]:
    data = _as_dict(value)
    if data.get("kind") == "tracker_detail":
        return data
    if data.get("projection") == "ui":
        # UI discovery is deliberately complete; metric demand owns its heavy bound.
        return data
    tracker = _as_dict(data.get("tracker"))
    tasks = _as_list(data.get("tasks"))
    tickets = _as_list(data.get("tickets"))
    dependencies = _as_list(data.get("dependencies"))
    links = _as_list(data.get("links"))
    graph = _as_dict(data.get("graph"))
    nodes = _as_list(graph.get("nodes"))
    edges = _as_list(graph.get("edges"))
    page = _as_dict(data.get("page"))
    task_limit = len(tasks) if page else 12
    ticket_limit = len(tickets) if page else 25
    truncated = {
        key: value
        for key, value in {
            "tasks": len(tasks) > task_limit,
            "tickets": len(tickets) > ticket_limit,
        }.items()
        if value
    }
    return _drop_empty(
        {
            "project_id": _clean(tracker.get("project_id")),
            "tracker_id": _clean(tracker.get("id")),
            "rev": _clean(tracker.get("rev")),
            "page": page,
            "scope_complete": bool(data.get("scope_complete", True)) and not truncated,
            "task_count": len(tasks),
            "ticket_count": len(tickets),
            "dependency_count": len(dependencies),
            "link_count": len(links),
            "tasks": [
                compact_tracker_snapshot_task(item)
                for item in tasks[:task_limit]
                if isinstance(item, dict | BaseModel)
            ],
            "tickets": [
                compact_tracker_snapshot_ticket(item)
                for item in tickets[:ticket_limit]
                if isinstance(item, dict | BaseModel)
            ],
            "graph": _drop_empty(
                {
                    "node_count": len(nodes),
                    "edge_count": len(edges),
                    "warnings": _compact_graph_warnings(graph.get("warnings")),
                }
            ),
            "truncated": truncated,
            "next_actions": [
                (
                    "Use tracker.get with task_key, ticket_keys, statuses, or "
                    "include_graph=false for a narrower snapshot."
                ),
                (
                    "Use tracker.brief for one ticket when dependency, reference, "
                    "and handoff context is needed."
                ),
            ]
            if truncated
            else [],
        }
    )


def compact_tracker_next(value: Any) -> dict[str, Any]:
    data = _as_dict(value)
    return _drop_empty(
        {
            "tickets": [
                compact_tracker_ticket(item)
                for item in _as_list(data.get("tickets"))
                if isinstance(item, dict | BaseModel)
            ],
            "blocked": [
                compact_tracker_ticket(item)
                for item in _as_list(data.get("blocked"))
                if isinstance(item, dict | BaseModel)
            ],
            "explanation": _clean(data.get("explanation")),
        }
    )


def compact_tracker_verify(value: Any) -> dict[str, Any]:
    data = _as_dict(value)
    return _drop_empty(
        {
            "ticket": compact_tracker_ticket(data.get("ticket")),
            "ready": _clean(data.get("ready")),
            "checks": [
                _compact_mapping(item, ("key", "passed", "detail"))
                for item in _as_list(data.get("checks"))
                if isinstance(item, dict | BaseModel)
            ],
            "suggested_next_actions": _as_list(data.get("suggested_next_actions")),
        }
    )


def compact_tracker_history_page(value: Any) -> dict[str, Any]:
    data = _as_dict(value)
    return _drop_empty(
        {
            "items": [
                compact_tracker_history_item(item)
                for item in _as_list(data.get("items"))
                if isinstance(item, dict | BaseModel)
            ],
            "next_cursor": _clean(data.get("next_cursor")),
            "total_estimate": _clean(data.get("total_estimate")),
        }
    )


def compact_tracker_changed(value: Any) -> dict[str, Any]:
    data = _as_dict(value)
    if data.get("projection") == "notifications":
        return data  # Already a bounded typed projection; retain its paging contract.
    return _drop_empty(
        {
            "since_rev": _clean(data.get("since_rev")),
            "current_rev": _clean(data.get("current_rev")),
            "next_cursor": _clean(data.get("next_cursor")),
            "changes": [
                compact_tracker_history_item(item)
                for item in _as_list(data.get("changes"))
                if isinstance(item, dict | BaseModel)
            ],
        }
    )


def compact_tracker_search(value: Any) -> dict[str, Any]:
    data = _as_dict(value)
    return _drop_empty(
        {
            "project_id": _clean(data.get("project_id")),
            "query": _clean(data.get("query")),
            "task_count": _clean(data.get("task_count")),
            "ticket_count": _clean(data.get("ticket_count")),
            "tasks": [
                compact_tracker_snapshot_task(item)
                for item in _as_list(data.get("tasks"))
                if isinstance(item, dict | BaseModel)
            ],
            "tickets": [
                compact_tracker_snapshot_ticket(item)
                for item in _as_list(data.get("tickets"))
                if isinstance(item, dict | BaseModel)
            ],
        }
    )


def compact_tracker_history_item(value: Any) -> dict[str, Any]:
    return _compact_mapping(
        value,
        (
            "id",
            "rev",
            "actor",
            "change_kind",
            "entity_kind",
            "entity_key",
            "summary",
            "created_at",
        ),
    )


def compact_tracker_task(value: Any) -> dict[str, Any]:
    data = _as_dict(value)
    source = _as_dict(data.get("source_json"))
    ticket_summary = _as_dict(data.get("ticket_summary"))
    result = _compact_mapping(
        data,
        (
            "key",
            "title",
            "goal",
            "description",
            "status",
            "priority_key",
            "lane_key",
            "board_column",
            "owner",
            "task_type",
            "source_kind",
        ),
    )
    result.update(
        _drop_empty(
            {
                "template_key": _clean(source.get("template_key")),
                "run_plan_key": _clean(source.get("run_plan_key")),
                "run_plan_id": _clean(source.get("run_plan_id")),
            }
        )
    )
    if ticket_summary:
        result["ticket_summary"] = _compact_mapping(
            ticket_summary,
            (
                "total_count",
                "terminal_count",
                "in_progress_count",
                "blocked_count",
                "status_counts",
                "assignees",
            ),
        )
    _add_completion_evidence_flag(result, data)
    _add_agent_stats(result, data)
    _add_delivery_state(result, data)
    return result


def compact_tracker_snapshot_task(value: Any) -> dict[str, Any]:
    data = _as_dict(value)
    source = _as_dict(data.get("source_json"))
    ticket_summary = _as_dict(data.get("ticket_summary"))
    result = _compact_mapping(
        data,
        (
            "key",
            "title",
            "status",
            "priority_key",
            "lane_key",
            "board_column",
            "owner",
            "task_type",
            "source_kind",
        ),
    )
    result.update(
        _drop_empty(
            {
                "template_key": _clean(source.get("template_key")),
                "run_plan_key": _clean(source.get("run_plan_key")),
                "run_plan_id": _clean(source.get("run_plan_id")),
            }
        )
    )
    if ticket_summary:
        result["ticket_summary"] = _compact_mapping(
            ticket_summary,
            (
                "total_count",
                "terminal_count",
                "in_progress_count",
                "blocked_count",
                "status_counts",
                "assignees",
            ),
        )
    _add_completion_evidence_flag(result, data)
    _add_agent_stats(result, data)
    _add_delivery_state(result, data)
    return result


def _add_delivery_state(result: dict[str, Any], source: dict[str, Any]) -> None:
    from stackos.repositories.tracker.schema import TaskDeliveryStateOut, TaskDeliveryStopContextOut

    delivery = source.get("delivery")
    if not isinstance(delivery, dict):
        return
    context = TaskDeliveryStopContextOut.from_value(delivery.get("stop_context"))
    try:
        public = TaskDeliveryStateOut.model_validate(
            {
                **delivery,
                "reason": TaskDeliveryStateOut.safe_reason(delivery.get("reason"))
                if delivery.get("status") in {"stopped", "manual", "paused", "pausing"}
                else None,
                "stop_context": context if delivery.get("status") == "stopped" else None,
            }
        )
    except ValueError:
        return
    result["delivery"] = public.model_dump(mode="json")


def compact_tracker_ticket(value: Any) -> dict[str, Any]:
    result = _compact_mapping(
        value,
        (
            "key",
            "title",
            "status",
            "task_key",
            "parent_ticket_key",
            "priority_key",
            "lane_key",
            "assignee",
            "blocked_by",
            "blocker_reason",
            "dependency_keys",
            "outcome",
            "run_plan_id",
            "run_plan_step_id",
            "run_id",
            "agent_request_id",
            "reference_count",
            "link_count",
        ),
    )
    for key in ("reference_count", "link_count"):
        if result.get(key) == 0:
            result.pop(key)
    _add_completion_evidence_flag(result, _as_dict(value))
    _add_agent_stats(result, _as_dict(value))
    return result


def compact_tracker_snapshot_ticket(value: Any) -> dict[str, Any]:
    result = _compact_mapping(
        value,
        (
            "key",
            "title",
            "status",
            "task_key",
            "parent_ticket_key",
            "priority_key",
            "lane_key",
            "assignee",
            "blocked_by",
            "blocker_reason",
            "dependency_keys",
            "run_plan_id",
            "run_plan_step_id",
            "run_id",
            "agent_request_id",
            "reference_count",
            "link_count",
        ),
    )
    for key in ("reference_count", "link_count"):
        if result.get(key) == 0:
            result.pop(key)
    _add_completion_evidence_flag(result, _as_dict(value))
    _add_agent_stats(result, _as_dict(value))
    return result


def _add_agent_stats(result: dict[str, Any], source: dict[str, Any]) -> None:
    duration = _as_dict(source.get("work_duration"))
    if duration:
        result["work_duration"] = deepcopy(duration)
    metrics = _as_dict(source.get("agent_stats"))
    if metrics:
        # This typed safe projection needs its nulls: unknown usage is not zero.
        summary = deepcopy({key: value for key, value in metrics.items() if key != "samples"})
        summary["samples_included"] = False
        summary["available_sample_count"] = len(_as_list(metrics.get("samples")))
        coverage = _as_dict(summary.get("coverage"))
        # With no attempts every field repeats the same empty denominator.
        # Preserve the additive totals and make measured zero distinguishable.
        if (
            coverage.get("usage_status") == coverage.get("classification_status") == "empty"
            and metrics.get("launch_attempts") == 0
            and not metrics.get("samples")
            and not metrics.get("last_execution")
            and not source.get("active_execution")
            and not duration.get("live")
            and all(
                row == {"status": "empty", "measured_attempts": 0, "unavailable_attempts": 0}
                for row in _as_dict(coverage.get("fields")).values()
            )
        ):
            coverage.pop("fields", None)
        result["agent_stats"] = summary
        arguments = {
            "task_key": source.get("task_key") or source.get("key"),
            "include_graph": False,
            "detail_field": "agent_stats",
        }
        if isinstance(source.get("project_id"), int):
            arguments["project_id"] = source["project_id"]
        if source.get("task_key"):
            arguments["ticket_keys"] = [source.get("key")]
        else:
            arguments["task_index_only"] = True
        result["usage_detail"] = {"tool_name": "tracker.get", "arguments": arguments}


def _add_completion_evidence_flag(result: dict[str, Any], source: dict[str, Any]) -> None:
    status = result.get("status")
    if isinstance(status, str) and status in _TERMINAL_TRACKER_STATUSES:
        result["completion_evidence_present"] = bool(source.get("completion_evidence_json"))


def _compact_mapping(value: Any, keys: tuple[str, ...]) -> dict[str, Any]:
    data = _as_dict(value)
    return _drop_empty({key: _clean(data.get(key)) for key in keys})


def _compact_graph_warnings(value: Any) -> list[Any]:
    warnings = [_clean(item) for item in _as_list(value)]
    warnings = [item for item in warnings if isinstance(item, str) and item]
    workflow_warnings = [item for item in warnings if "workflow" in item.lower()]
    other_warnings = [item for item in warnings if "workflow" not in item.lower()]
    return [*workflow_warnings, *other_warnings][:8]


def _tracker_status_summary(
    *,
    task_counts: Any,
    ticket_counts: Any,
    ready_ticket_count: Any,
    blocked_ticket_count: Any,
    in_progress_ticket_count: Any,
) -> dict[str, Any]:
    task_counts = task_counts if isinstance(task_counts, dict) else {}
    ticket_counts = ticket_counts if isinstance(ticket_counts, dict) else {}
    return _drop_empty(
        {
            "tasks": _status_count_summary(task_counts),
            "tickets": _status_count_summary(
                ticket_counts,
                extra={
                    "ready": ready_ticket_count,
                    "blocked": blocked_ticket_count,
                    "in_progress": in_progress_ticket_count,
                },
            ),
        }
    )


def _status_count_summary(
    counts: dict[str, Any],
    *,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    normalized = {str(key).replace("-", "_"): _int_or_zero(value) for key, value in counts.items()}
    total = sum(normalized.values())
    terminal = sum(
        normalized.get(key, 0) for key in ("complete", "deferred", "aborted", "failed", "skipped")
    )
    summary = {
        "total": total,
        "active": max(total - terminal, 0),
        "done": terminal,
        **normalized,
    }
    for key, value in (extra or {}).items():
        summary[key] = _int_or_zero(value)
    return summary


def _int_or_zero(value: Any) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _as_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


def _clean(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, dict):
        return _drop_empty({str(key): _clean(item) for key, item in value.items()})
    if isinstance(value, list):
        return [_clean(item) for item in value if not _is_empty(_clean(item))]
    return value


def _drop_empty(data: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in data.items() if not _is_empty(value)}


def _is_empty(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


__all__ = [
    "compact_catalog",
    "compact_tracker_brief",
    "compact_tracker_changed",
    "compact_tracker_history_item",
    "compact_tracker_history_page",
    "compact_tracker_next",
    "compact_tracker_search",
    "compact_tracker_snapshot",
    "compact_tracker_snapshot_task",
    "compact_tracker_snapshot_ticket",
    "compact_tracker_status",
    "compact_tracker_task",
    "compact_tracker_ticket",
    "compact_tracker_verify",
]
