import json
from copy import deepcopy

from stackos.agent_responses import compact_tracker_search, compact_tracker_snapshot


def test_compact_empty_usage_drops_only_repeated_empty_field_coverage():
    fields = {"total": {"measured_attempts": 0, "unavailable_attempts": 0, "status": "empty"}}
    metrics = {
        "launch_attempts": 0,
        "samples": [],
        "reported_usage": {"total": 0},
        "coverage": {"usage_status": "empty", "classification_status": "empty", "fields": fields},
    }
    original = deepcopy(metrics)

    def project(stats, **extra):
        snapshot = {"tasks": [{"key": "owner", "agent_stats": stats, **extra}]}
        return compact_tracker_snapshot(snapshot)["tasks"][0]["agent_stats"]

    empty = project(metrics)
    assert "fields" not in empty["coverage"]
    assert empty["reported_usage"] == {"total": 0}
    assert empty["available_sample_count"] == 0
    assert metrics == original
    for stats, extra in (
        ({**metrics, "samples": [{"at": "now"}]}, {}),
        ({**metrics, "last_execution": {"invocation_id": "last"}}, {}),
        (metrics, {"active_execution": {"invocation_id": "live"}}),
        (metrics, {"work_duration": {"live": [{"invocation_id": "live"}]}}),
    ):
        assert project(stats, **extra)["coverage"]["fields"] == fields
    for status, total in (("complete", 0), ("unavailable", None)):
        usage = {
            "launch_attempts": 1,
            "reported_usage": {"total": total},
            "coverage": {"usage_status": status, "fields": {"total": {"status": status}}},
        }
        projected = project(usage)
        assert projected["coverage"] == usage["coverage"]
        assert projected["reported_usage"] == usage["reported_usage"]


def test_compact_search_omits_nested_history_preserving_authoritative_usage():
    metrics = {
        "reported_usage": {"input": None, "output": 7, "total": None},
        "coverage": {"usage_status": "partial", "fields": {"input": {"status": "unavailable"}}},
        "last_execution": {"invocation_id": "actual", "ticket_key": "ticket"},
        "launch_attempts": 3,
        "recorded_reviewer_rejects": 1,
        "samples": [{"at": "now", "intervals": [{"start": "x", "end": "y"}] * 300}] * 120,
    }
    tasks = [
        {
            "key": f"task-{i}",
            "title": "Task",
            "status": "in-progress",
            "goal": "x" * 100000,
            "description": "y" * 100000,
            "agent_stats": metrics,
        }
        for i in range(10)
    ]
    data = {
        "project_id": 1,
        "query": "task",
        "task_count": 10,
        "ticket_count": 0,
        "tasks": tasks,
        "tickets": [],
    }
    original = deepcopy(data)
    result = compact_tracker_search(data)
    assert len(json.dumps(result).encode()) < 30_000
    for task in result["tasks"]:
        stats = task["agent_stats"]
        assert "samples" not in stats
        assert stats["samples_included"] is False
        assert stats["available_sample_count"] == 120
        for field in (
            "reported_usage",
            "coverage",
            "last_execution",
            "launch_attempts",
            "recorded_reviewer_rejects",
        ):
            assert stats[field] == metrics[field]
        assert task["status"] == "in-progress"
        assert task["usage_detail"]["arguments"]["task_key"] == task["key"]
        assert "goal" not in task and "description" not in task
    assert data == original
    ui = {**data, "projection": "ui"}
    assert compact_tracker_snapshot(ui) == ui


def test_explicit_page_keeps_all_members_and_completeness_metadata():
    data = {
        "tracker": {"project_id": 1},
        "tasks": [{"key": f"t-{i}"} for i in range(40)],
        "tickets": [],
        "scope_complete": False,
        "page": {
            "entity_kind": "tasks",
            "returned_count": 40,
            "total_matching": 80,
            "has_more": True,
            "next_cursor": "cursor",
        },
    }
    result = compact_tracker_snapshot(data)
    assert len(result["tasks"]) == 40
    assert result["page"] == data["page"]
    assert result["scope_complete"] is False
    assert not result.get("truncated")
