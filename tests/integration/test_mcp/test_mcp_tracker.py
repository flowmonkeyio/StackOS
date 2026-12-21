"""MCP parity tests for project task tracker operations."""

from __future__ import annotations

from copy import deepcopy

import pytest
from sqlmodel import Session, select

from stackos.db.models import TaskTrackerLane
from tests.integration.test_repositories.test_agent_statistics import _receipt, _repaired
from tests.integration.test_repositories.test_tracker import (
    _seed_ticket_create_state,
    _ticket_create_state,
)

from .conftest import MCPClient


@pytest.mark.parametrize("mode", ["compact", "raw", "ack"])
@pytest.mark.parametrize("single", [True, False])
def test_ticket_create_preview_then_apply_preserves_dependencies(
    mcp_client: MCPClient, seeded_project: dict, mode: str, single: bool
) -> None:
    project_id = int(seeded_project["data"]["id"])
    engine = mcp_client.test_client.app.state.engine
    with Session(engine) as session:
        _seed_ticket_create_state(session, project_id)
    before = _ticket_create_state(engine, project_id)
    args = {"project_id": project_id, "task_key": "atomic", "response_mode": mode}
    ticket = {"key": "candidate", "title": "Candidate"}
    if single:
        preview = mcp_client.call_tool_structured(
            "tracker.createTicket", {**args, **ticket, "dry_run": True}
        )
        assert _ticket_create_state(engine, project_id) == before
        assert (preview.get("refs") or preview["data"])["dry_run"] is True
    for dependency in ("missing", "existing"):
        payload = (
            {**args, **ticket, "dependency_keys": [dependency]}
            if single
            else {
                **args,
                "tickets_json": [ticket],
                "dependencies_json": [
                    {"ticket_key": "candidate", "depends_on_ticket_key": dependency}
                ],
            }
        )
        preview = mcp_client.call_tool_structured(
            "tracker.createTicket", {**payload, "dry_run": True}
        )
        assert _ticket_create_state(engine, project_id) == before
        data = preview.get("refs") or preview["data"]
        assert data["dry_run"] is True
        assert data["valid"] is (dependency == "existing")
        if dependency == "missing":
            assert data["errors"][0]["field"] == "dependency_keys"
            assert "missing" in data["errors"][0]["message"]

    created = mcp_client.call_tool_structured("tracker.createTicket", payload)
    assert (created.get("refs") or created["data"])["dry_run"] is False
    after = _ticket_create_state(engine, project_id)
    existing, candidate = after["TrackerTicket"]
    assert candidate["key"] == "candidate"
    (edge,) = after["TrackerTicketDependency"]
    assert (edge["ticket_id"], edge["depends_on_ticket_id"]) == (candidate["id"], existing["id"])
    assert after["TaskTracker"][0]["rev"] > before["TaskTracker"][0]["rev"]


@pytest.mark.parametrize("mode", ["compact", "raw", "ack"])
def test_ticket_create_rejects_misplaced_dependencies(
    mcp_client: MCPClient, seeded_project: dict, mode: str
) -> None:
    project_id = int(seeded_project["data"]["id"])
    engine = mcp_client.test_client.app.state.engine
    with Session(engine) as session:
        _seed_ticket_create_state(session, project_id)
    before = _ticket_create_state(engine, project_id)
    ticket = {"key": "candidate", "title": "Candidate"}
    edges = [{"ticket_key": "candidate", "depends_on_ticket_key": "existing"}]
    for fields in (
        {**ticket, "dependencies_json": edges},
        {"tickets_json": [ticket], "dependency_keys": ["existing"]},
        {"tickets_json": [{**ticket, "dependencies_json": edges}]},
    ):
        for dry_run in (True, False):
            error = mcp_client.call_tool_error(
                "tracker.createTicket",
                {
                    "project_id": project_id,
                    "task_key": "atomic",
                    "dry_run": dry_run,
                    "response_mode": mode,
                    **fields,
                },
            )
            assert _ticket_create_state(engine, project_id) == before
            assert error["code"] == -32602
            message = error["data"]["errors"][0]["msg"]
            assert "dependency_keys" in message and "dependencies_json" in message


def test_ticket_create_preview_does_not_initialize_tracker(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    project_id = int(seeded_project["data"]["id"])
    engine = mcp_client.test_client.app.state.engine
    before = _ticket_create_state(engine, project_id)
    assert not before["TaskTracker"]
    ticket = {"key": "candidate", "title": "Candidate"}
    preview = mcp_client.call_tool_structured(
        "tracker.createTicket",
        {"project_id": project_id, "task_key": "missing", **ticket, "dry_run": True},
    )
    assert preview["data"]["dry_run"] is True
    assert preview["data"]["valid"] is False
    assert _ticket_create_state(engine, project_id) == before
    request = {"project_id": project_id, "step_id": "deliver", "dry_run": True}
    error = mcp_client.call_tool_error(
        "tracker.createTicket",
        {**request, **ticket, "run_plan_id": 999, "idempotency_key": "missing-plan"},
    )
    assert _ticket_create_state(engine, project_id) == before
    assert "run plan not found" in error["data"]["detail"]


def test_ticket_create_preview_does_not_repair_workflow_lane(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    project_id = int(seeded_project["data"]["id"])
    engine = mcp_client.test_client.app.state.engine
    ticket = {"key": "candidate", "title": "Candidate"}
    plan = mcp_client.call_tool_structured(
        "runPlan.create", {"project_id": project_id, "run_plan_json": _workflow_step_plan_json()}
    )
    request = {
        "project_id": project_id,
        "run_plan_id": plan["data"]["id"],
        "step_id": "deliver",
        "dry_run": True,
    }
    backlog = select(TaskTrackerLane).where(TaskTrackerLane.key == "backlog")
    with Session(engine) as session:
        session.delete(session.exec(backlog).one())
        session.commit()
    before = _ticket_create_state(engine, project_id)
    for fields in ({"tickets_json": [ticket]}, ticket):
        preview = mcp_client.call_tool_structured("tracker.createTicket", {**request, **fields})
        with Session(engine) as session:
            assert session.exec(backlog).first() is None
        assert _ticket_create_state(engine, project_id) == before
        assert preview["data"]["dry_run"] is preview["data"]["valid"] is True


@pytest.mark.parametrize("mode", ["raw", "compact", "ack"])
@pytest.mark.parametrize("single", [True, False])
def test_ticket_create_preview_requires_workflow_attachment(
    mcp_client: MCPClient, seeded_project: dict, mode: str, single: bool
) -> None:
    project_id = int(seeded_project["data"]["id"])
    engine = mcp_client.test_client.app.state.engine
    plan = mcp_client.call_tool_structured(
        "runPlan.create", {"project_id": project_id, "run_plan_json": _workflow_step_plan_json()}
    )
    plan_id = plan["data"]["id"]
    task_key = f"workflow-{plan_id}"
    ticket = {"key": "child", "title": "Child", "dependency_keys": [f"{task_key}-deliver"]}
    args = {
        "project_id": project_id,
        "task_key": task_key,
        "response_mode": mode,
        **(ticket if single else {"tickets_json": [ticket]}),
    }
    before = _ticket_create_state(engine, project_id)
    preview = mcp_client.call_tool_structured("tracker.createTicket", {**args, "dry_run": True})
    assert _ticket_create_state(engine, project_id) == before
    error = mcp_client.call_tool_error("tracker.createTicket", args)
    assert error["code"] == -32602
    assert error["data"]["required_fields"] == ["run_plan_id", "step_id"]
    assert _ticket_create_state(engine, project_id) == before
    data = preview.get("refs") or preview["data"]
    assert data["dry_run"] is True and data["valid"] is False
    (issue,) = data["errors"]
    assert (issue["index"], issue["key"], issue["field"]) == (0, "child", "run_plan_id")
    assert all(field in issue["message"] for field in error["data"]["required_fields"])

    attached = {**args, "run_plan_id": plan_id, "step_id": "deliver"}
    valid = mcp_client.call_tool_structured("tracker.createTicket", {**attached, "dry_run": True})
    assert (valid.get("refs") or valid["data"])["valid"] is True
    assert _ticket_create_state(engine, project_id) == before
    created = mcp_client.call_tool_structured("tracker.createTicket", attached)
    assert (created.get("refs") or created["data"])["dry_run"] is False
    after = _ticket_create_state(engine, project_id)
    parent, child = after["TrackerTicket"]
    assert child["parent_ticket_id"] == parent["id"]
    assert child["run_plan_step_id"] == parent["run_plan_step_id"]
    (edge,) = after["TrackerTicketDependency"]
    assert (edge["ticket_id"], edge["depends_on_ticket_id"]) == (child["id"], parent["id"])


@pytest.mark.parametrize("mode", ["raw", "compact", "ack"])
@pytest.mark.parametrize("bad_index", [0, 1])
def test_ticket_create_missing_ref_is_actionable_and_atomic(
    mcp_client: MCPClient, seeded_project: dict, mode: str, bad_index: int
) -> None:
    project_id = int(seeded_project["data"]["id"])
    engine = mcp_client.test_client.app.state.engine
    with Session(engine) as session:
        _seed_ticket_create_state(session, project_id)
    baseline = _ticket_create_state(engine, project_id)
    tickets = [
        {
            "key": "new-a",
            "title": "A",
            "dependency_keys": ["existing"],
            "references_json": [{"ref": "source-a"}],
        },
        {
            "key": "new-b",
            "title": "B",
            "parent_ticket_key": "new-a",
            "dependency_keys": ["new-a"],
            "references_json": [{"ref": "source-b"}],
        },
    ]
    tickets[bad_index]["references_json"].append({"path": "missing-ref"})
    observed = []
    for dry_run in (True, False):
        response = mcp_client.call_tool_structured(
            "tracker.createTicket",
            {
                "project_id": project_id,
                "task_key": "atomic",
                "tickets_json": tickets,
                "dry_run": dry_run,
                "response_mode": mode,
                "idempotency_key": f"invalid-{mode}-{bad_index}-{dry_run}",
            },
        )
        observed.append(response)
        assert _ticket_create_state(engine, project_id) == baseline
    for response in observed:
        data = response["data"]
        assert data["valid"] is False
        assert data["errors"] == [
            {
                "index": bad_index,
                "key": tickets[bad_index]["key"],
                "field": "references_json[1].ref",
                "message": "ticket reference ref is required",
            }
        ]
        assert data["rev"] == baseline["TaskTracker"][0]["rev"]
        assert not data.get("tickets")


@pytest.mark.parametrize("mode", ["raw", "compact", "ack"])
@pytest.mark.parametrize("single", [False, True])
def test_ticket_create_late_failure_cannot_leak_through_idempotency_cleanup(
    mcp_client: MCPClient, seeded_project: dict, mode: str, single: bool
) -> None:
    project_id = int(seeded_project["data"]["id"])
    engine = mcp_client.test_client.app.state.engine
    with Session(engine) as session:
        _seed_ticket_create_state(session, project_id)
    baseline = _ticket_create_state(engine, project_id)
    args = (
        {
            "key": "new-single",
            "title": "Single",
            "dependency_keys": ["existing"],
            "references_json": [{"ref": "first"}, {"path": "missing-ref"}],
        }
        if single
        else {
            "tickets_json": [
                {
                    "key": "cycle-a",
                    "dependency_keys": ["cycle-b"],
                    "references_json": [{"ref": "valid"}],
                },
                {"key": "cycle-b", "dependency_keys": ["cycle-a"]},
            ],
        }
    )
    error = mcp_client.call_tool_error(
        "tracker.createTicket",
        {
            "project_id": project_id,
            "task_key": "atomic",
            **args,
            "response_mode": mode,
            "idempotency_key": f"late-{mode}-{single}",
        },
    )
    assert error["code"] == (-32602 if single else -32008)
    assert ("ref is required" if single else "cycle") in error["data"]["detail"]
    assert _ticket_create_state(engine, project_id) == baseline


def test_ticket_create_valid_graph_ack_then_raw_replay_is_exactly_once(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    project_id = int(seeded_project["data"]["id"])
    engine = mcp_client.test_client.app.state.engine
    with Session(engine) as session:
        _seed_ticket_create_state(session, project_id)
    args = {
        "project_id": project_id,
        "task_key": "atomic",
        "idempotency_key": "valid-graph",
        "tickets_json": [
            {
                "key": "new-a",
                "title": "Research",
                "dependency_keys": ["existing"],
                "references_json": [
                    {
                        "ref": 123,
                        "type": "source",
                        "title": "Evidence",
                        "metadata_json": {"keep": True},
                    }
                ],
            },
            {
                "key": "new-b",
                "title": "Report",
                "parent_ticket_key": "new-a",
                "dependency_keys": ["new-a"],
                "references_json": [{"ref": "source-b"}],
            },
        ],
    }
    invalid = deepcopy(args)
    invalid["tickets_json"][1]["references_json"] = [{"path": "missing-ref"}]
    preview = mcp_client.call_tool_structured(
        "tracker.createTicket",
        {**invalid, "dry_run": True, "idempotency_key": "invalid-preview", "response_mode": "raw"},
    )
    assert preview["data"]["valid"] is False
    # A corrected payload uses a fresh intent, then raw replay recovers the saved ACK result.
    ack = mcp_client.call_tool_structured("tracker.createTicket", {**args, "response_mode": "ack"})
    assert ack["ok"] is True
    assert "data" not in ack
    before_replay = _ticket_create_state(engine, project_id)
    raw = mcp_client.call_tool_structured("tracker.createTicket", {**args, "response_mode": "raw"})
    assert raw["idempotency_replay"] is True
    assert raw["data"]["valid"] is True
    assert {t["key"] for t in raw["data"]["tickets"]} == {"new-a", "new-b"}
    assert {(d["ticket_key"], d["depends_on_ticket_key"]) for d in raw["data"]["dependencies"]} == {
        ("new-a", "existing"),
        ("new-b", "new-a"),
    }
    assert _ticket_create_state(engine, project_id) == before_replay
    assert len(before_replay["TrackerTicket"]) == 3
    references = before_replay["TrackerTicketReference"]
    assert len(references) == 3
    assert references[1]["ref"] == "123"
    assert references[1]["ref_type"] == "source"
    assert references[1]["metadata_json"] == {"keep": True}
    assert raw["data"]["tickets"][1]["parent_ticket_key"] == "new-a"


@pytest.mark.parametrize("single", [False, True])
def test_ticket_create_cannot_use_another_projects_dependency(
    mcp_client: MCPClient, seeded_project: dict, single: bool
) -> None:
    project_id = int(seeded_project["data"]["id"])
    other = mcp_client.call_tool_structured(
        "project.create", {"slug": "other", "name": "Other", "domain": "other.example"}
    )
    other_id = int(other["data"]["id"])
    engine = mcp_client.test_client.app.state.engine
    with Session(engine) as session:
        _seed_ticket_create_state(session, project_id)
        _seed_ticket_create_state(session, other_id)
    mcp_client.call_tool_structured(
        "tracker.createTicket",
        {
            "project_id": other_id,
            "task_key": "atomic",
            "key": "foreign-only",
            "title": "Foreign",
        },
    )
    baseline = {pid: _ticket_create_state(engine, pid) for pid in (project_id, other_id)}
    ticket = {"key": "new", "title": "New", "dependency_keys": ["foreign-only"]}
    result = mcp_client.call_tool_structured(
        "tracker.createTicket",
        {
            "project_id": project_id,
            "task_key": "atomic",
            "response_mode": "raw",
            "idempotency_key": f"foreign-{single}",
            **(ticket if single else {"tickets_json": [ticket]}),
        },
    )
    if single:
        assert result["code"] == -32004
    else:
        assert result["data"]["valid"] is False
        assert result["data"]["errors"][0]["field"] == "dependency_keys"
    assert {pid: _ticket_create_state(engine, pid) for pid in baseline} == baseline


def test_task_inspection_mcp_is_scoped_and_preserves_canonical_read_pages(
    mcp_client, seeded_project
):
    project_id = int(seeded_project["data"]["id"])
    mcp_client.call_tool_structured(
        "tracker.createTask", {"project_id": project_id, "key": "inspection", "title": "Inspection"}
    )
    mcp_client.call_tool_structured(
        "tracker.updateTask",
        {
            "project_id": project_id,
            "task_key": "inspection",
            "patch_json": {"status": "in-progress"},
        },
    )
    for operation in ("tracker.taskActivity", "tracker.taskResults"):
        pages = []
        for mode in ("compact", "raw"):
            page = mcp_client.call_tool_structured(
                operation,
                {"project_id": project_id, "task_key": "inspection", "response_mode": mode},
            )
            page = page.get("data", page)
            assert page["task_key"] == "inspection"
            assert page["project_id"] == project_id
            assert "coverage" in page and "warnings" in page and "next_cursor" in page
            pages.append(page)
        assert pages[0] == pages[1]
        if operation == "tracker.taskActivity":
            assert any(item["kind"] == "tracker.task.status_changed" for item in pages[0]["items"])
        else:
            assert pages[0]["items"] == []


def _workflow_step_plan_json() -> dict:
    return {
        "schema_version": "stackos.run-plan.v1",
        "key": "tracker.workflow-step.run",
        "title": "Tracker workflow step",
        "steps": [{"id": "deliver", "title": "Deliver"}],
    }


@pytest.mark.parametrize("column", ["todo", "stopped"])
def test_compact_task_views_keep_canonical_board_column(
    mcp_client: MCPClient, seeded_project: dict, column: str
) -> None:
    from stackos.repositories.tracker import TrackerRepository
    from tests.integration.test_repositories.test_tracker_board_membership import delivery

    project_id = seeded_project["data"]["id"]
    with Session(mcp_client.test_client.app.state.engine) as session:
        repo = TrackerRepository(session)
        repo.create_task(
            project_id=project_id,
            key="sample",
            title="Sample",
            lane_key="implementation",
            metadata_json=delivery("stopped") if column == "stopped" else None,
        )
        repo.create_ticket(project_id=project_id, task_key="sample", key="child", title="Child")
    for operation, args in (
        ("tracker.get", {"task_key": "sample", "include_graph": False}),
        ("tracker.brief", {"ticket_key": "child"}),
        ("tracker.search", {"query": "sample"}),
    ):
        scope = {"project_id": project_id, **args}
        raw = mcp_client.call_tool_structured(operation, {**scope, "response_mode": "raw"})
        compact = mcp_client.call_tool_structured(operation, scope)
        raw = raw.get("data", raw)
        compact = compact.get("data", compact)
        original = raw["task"] if operation == "tracker.brief" else raw["tasks"][0]
        task = compact["task"] if operation == "tracker.brief" else compact["tasks"][0]
        assert task["board_column"] == original["board_column"] == column
        assert task["lane_key"] == original["lane_key"] == "implementation"
        if operation == "tracker.get":
            stats = task["agent_stats"]
            assert stats["coverage"]["usage_status"] == "empty"
            assert "fields" not in stats["coverage"]
            assert original["agent_stats"]["coverage"]["fields"]
            assert stats["reported_usage"] == original["agent_stats"]["reported_usage"]
            assert stats["launch_attempts"] == 0


def test_tracker_mcp_metrics_match_task_ticket_and_project_scopes(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    project_id = int(seeded_project["data"]["id"])
    mcp_client.call_tool_structured(
        "tracker.createTask",
        {
            "project_id": project_id,
            "key": "metrics",
            "title": "Metrics",
        },
    )
    for key, automatic in (
        ("repaired", _repaired()),
        ("zero", {"attempt": 1, "delivery": _receipt(total=0)}),
        ("unknown", {"attempt": 1, "delivery": {"launch": {"model": "unknown"}}}),
    ):
        mcp_client.call_tool_structured(
            "tracker.createTicket",
            {
                "project_id": project_id,
                "task_key": "metrics",
                "key": key,
                "title": key,
            },
        )
        mcp_client.call_tool_structured(
            "tracker.updateTicket",
            {
                "project_id": project_id,
                "ticket_key": key,
                "patch_json": {"completion_evidence_json": {"automatic_delivery": automatic}},
            },
        )
    expected = mcp_client.call_tool_structured(
        "tracker.agentStats",
        {
            "project_id": project_id,
        },
    )["data"]["totals"]
    for mode in ("raw", "compact"):
        expected_usage = (
            expected
            if mode == "raw"
            else {
                **{key: value for key, value in expected.items() if key != "samples"},
                "samples_included": False,
                "available_sample_count": len(expected["samples"]),
            }
        )
        index = mcp_client.call_tool_structured(
            "tracker.get",
            {
                "project_id": project_id,
                "task_index_only": True,
                "include_graph": False,
                "response_mode": mode,
            },
        )
        index = index.get("data", index)
        focused = mcp_client.call_tool_structured(
            "tracker.get",
            {
                "project_id": project_id,
                "task_key": "metrics",
                "ticket_keys": ["repaired"],
                "include_graph": True,
                "response_mode": mode,
            },
        )
        focused = focused.get("data", focused)
        assert index["tasks"][0]["agent_stats"] == expected_usage
        assert focused["tasks"][0]["agent_stats"] == expected_usage
        assert focused["tickets"][0]["agent_stats"]["reported_usage"]["total"] == 100
        brief = mcp_client.call_tool_structured(
            "tracker.brief",
            {
                "project_id": project_id,
                "ticket_key": "unknown",
                "response_mode": mode,
            },
        )
        brief = brief.get("data", brief)
        assert brief["task"]["agent_stats"] == expected_usage
        assert brief["ticket"]["agent_stats"]["reported_usage"]["total"] is None
        assert brief["ticket"]["agent_stats"]["coverage"]["usage_status"] == "unavailable"


def test_tracker_pages_and_detail_chunks_cross_canonical_mcp_surface(mcp_client, seeded_project):
    from stackos.repositories.tracker import TrackerRepository

    project_id = int(seeded_project["data"]["id"])
    with Session(mcp_client.test_client.app.state.engine) as session:
        repo = TrackerRepository(session)
        for key in ("bounded-a", "bounded-b", "bounded-c"):
            repo.create_task(
                project_id=project_id, key=key, title=key, context_json={"text": "😀" * 10}
            )
    args = {
        "project_id": project_id,
        "task_index_only": True,
        "include_graph": False,
        "page_size": 2,
        "response_mode": "compact",
    }
    first = mcp_client.call_tool_structured("tracker.get", args)
    first = first.get("data", first)
    assert first["page"]["total_matching"] == 3
    assert len(first["tasks"]) == 2
    second = mcp_client.call_tool_structured(
        "tracker.get", {**args, "page_cursor": first["page"]["next_cursor"]}
    )
    second = second.get("data", second)
    assert second["page"]["has_more"] is False
    assert second["scope_complete"] is False
    for mode in ("raw", "compact"):
        detail = mcp_client.call_tool_structured(
            "tracker.get",
            {
                "project_id": project_id,
                "task_key": "bounded-a",
                "task_index_only": True,
                "include_graph": False,
                "detail_field": "context_json",
                "detail_max_bytes": 4,
                "response_mode": mode,
            },
        )
        detail = detail.get("data", detail)
        assert detail["kind"] == "tracker_detail"
        assert detail["has_more"] is True
        assert 0 < detail["returned_bytes"] <= 4


def test_tracker_guides_scoped_detail_and_existing_ticket_edge_repairs(mcp_client, seeded_project):
    project_id = int(seeded_project["data"]["id"])
    engine = mcp_client.test_client.app.state.engine
    with Session(engine) as session:
        _seed_ticket_create_state(session, project_id)
    before = _ticket_create_state(engine, project_id)
    args = {"project_id": project_id, "task_key": "atomic"}
    for request, terms in (
        ({"page_size": 51}, ["50"]),
        ({"page_size": 10, "projection": "ui"}, ["projection=full", "include_graph=false"]),
        ({"projection": "ui", "run_plan_id": 1}, ["projection=full"]),
        ({"projection": "ui", "task_key": None}, ["task_index_only=true", "include_graph=false"]),
        ({"page_size": 10, "task_key": None}, ["task_key", "task_index_only=true"]),
        ({"page_size": 10, "task_index_only": True, "run_plan_id": 1}, ["task_index_only=false"]),
        ({"detail_field": "context_json"}, ["task_key", "ticket_keys"]),
        ({"ticket_keys": ["existing"], "detail_field": "graph"}, ["completion_evidence_json"]),
    ):
        error = mcp_client.call_tool_error(
            "tracker.get", {**args, "include_graph": False, **request}
        )
        assert error["code"] == -32602
        assert all(term in str(error["data"]) for term in terms)
    wrong_brief = mcp_client.call_tool_error(
        "tracker.brief", {"project_id": project_id, "ticket_id": before["TrackerTicket"][0]["id"]}
    )
    assert wrong_brief["code"] == -32602
    assert "ticket_key" in str(wrong_brief["data"])
    for dry_run in (True, False):
        out = mcp_client.call_tool_structured(
            "tracker.createTicket",
            {
                **args,
                "tickets_json": [{"key": "new", "title": "New"}],
                "dependencies_json": [{"ticket_key": "existing", "depends_on_ticket_key": "new"}],
                "dry_run": dry_run,
            },
        )
        message = out["data"]["errors"][0]["message"]
        assert "tracker.updateTicket" in message and "patch_json.add_dependency_keys" in message
        assert _ticket_create_state(engine, project_id) == before


def _workflow_two_step_plan_json() -> dict:
    return {
        "schema_version": "stackos.run-plan.v1",
        "key": "tracker.workflow-spine.run",
        "title": "Tracker workflow spine",
        "steps": [
            {"id": "deliver", "title": "Deliver"},
            {"id": "verify", "title": "Verify", "depends_on": ["deliver"]},
        ],
    }


def test_tracker_reopen_mcp_returns_safe_refs_without_controller_token(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    project_id = int(seeded_project["data"]["id"])
    plan = mcp_client.call_tool_structured(
        "runPlan.create",
        {"project_id": project_id, "run_plan_json": _workflow_two_step_plan_json()},
    )
    plan_id = plan["data"]["id"]
    started = mcp_client.call_tool_structured(
        "runPlan.start", {"project_id": project_id, "run_plan_id": plan_id}
    )
    token = started["data"]["run_token"]
    for mode in ("raw", "compact", "ack"):
        reopened = mcp_client.call_tool_structured(
            "tracker.reopen",
            {
                "project_id": project_id,
                "run_plan_id": plan_id,
                "step_id": "deliver",
                "reason": "Scoped correction",
                "response_mode": mode,
            },
        )
        data = reopened.get("refs", reopened.get("data"))
        assert data["run_plan_id"] == plan_id
        assert data["run_id"] == started["data"]["run_id"]
        assert data["reopened_step_id"] == "deliver"
        assert data["reset_step_ids"] == ["deliver", "verify"]
        assert data.get("run_token") is None
        assert token not in str(reopened)
    controller = mcp_client.call_tool_structured(
        "runPlan.reopen",
        {
            "project_id": project_id,
            "run_plan_id": plan_id,
            "step_id": "deliver",
            "reason": "Controller resume",
            "response_mode": "raw",
        },
    )
    assert controller["data"]["run_token"] == token


def test_tracker_operations_are_registered(mcp_client: MCPClient) -> None:
    listed_tools = mcp_client.list_tools()
    tools = {tool["name"] for tool in listed_tools}

    assert {
        "tracker.status",
        "tracker.get",
        "tracker.next",
        "tracker.blockers",
        "tracker.brief",
        "tracker.why",
        "tracker.execute",
        "tracker.verify",
        "tracker.history",
        "tracker.changed",
        "tracker.search",
        "tracker.createTask",
        "tracker.createTicket",
        "tracker.updateTask",
        "tracker.updateTicket",
        "tracker.patch",
        "tracker.rejectTask",
        "tracker.reopen",
        "tracker.pick",
        "tracker.release",
        "tracker.linkRunPlan",
    } <= tools
    by_name = {tool["name"]: tool for tool in listed_tools}
    create_props = by_name["tracker.createTicket"]["inputSchema"]["properties"]
    update_props = by_name["tracker.updateTicket"]["inputSchema"]["properties"]
    reject_props = by_name["tracker.rejectTask"]["inputSchema"]["properties"]
    reopen_props = by_name["tracker.reopen"]["inputSchema"]["properties"]
    assert {"tickets_json", "dependencies_json", "dry_run", "run_plan_id", "step_id"} <= set(
        create_props
    )
    assert "does not add dependency edges" in create_props["run_plan_id"]["description"]
    assert "Attachment is containment/linkage only" in create_props["step_id"]["description"]
    assert "one ticket or a ticket list" in create_props["dry_run"]["description"]
    assert "tickets_json" in create_props["dependencies_json"]["description"]
    assert "dependencies_json" in create_props["dependency_keys"]["description"]
    assert {"updates_json", "dry_run"} <= set(update_props)
    assert {"task_key", "run_plan_id", "reason"} <= set(reject_props)
    assert {"task_key", "run_plan_id", "run_id", "step_id", "reason"} <= set(reopen_props)


def test_correction_intent_mcp_roundtrip_preserves_context_and_validation_errors(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    project_id = int(seeded_project["data"]["id"])
    mcp_client.call_tool_structured(
        "tracker.createTask", {"project_id": project_id, "key": "proof", "title": "Proof"}
    )
    mcp_client.call_tool_structured(
        "tracker.createTicket",
        {"project_id": project_id, "task_key": "proof", "key": "proof", "title": "Proof"},
    )
    context = {
        "keep": "input",
        "correction": {
            "work_intent": "evidence_only",
            "candidate_commit_sha": "a" * 40,
            "target_attempt": 5,
        },
    }
    for mode in ("compact", "raw"):
        mcp_client.call_tool_structured(
            "tracker.updateTicket",
            {
                "project_id": project_id,
                "ticket_key": "proof",
                "response_mode": mode,
                "patch_json": {"context_json": context},
            },
        )
        invalid = mcp_client.call_tool(
            "tracker.updateTicket",
            {
                "project_id": project_id,
                "ticket_key": "proof",
                "response_mode": mode,
                "patch_json": {
                    "title": "Invalid",
                    "context_json": {
                        "correction": {**context["correction"], "target_attempt": "5"},
                    },
                },
            },
        )
        assert invalid["result"]["isError"] is True
        assert "correction" in str(invalid)
        brief = mcp_client.call_tool_structured(
            "tracker.brief",
            {"project_id": project_id, "ticket_key": "proof", "response_mode": "raw"},
        )
        assert brief["ticket"]["context_json"] == context
        assert brief["ticket"]["title"] == "Proof"


def test_tracker_mcp_vertical_slice(mcp_client: MCPClient, seeded_project: dict) -> None:
    project_id = int(seeded_project["data"]["id"])

    created_task = mcp_client.call_tool_structured(
        "tracker.createTask",
        {
            "project_id": project_id,
            "key": "mcp-tracker",
            "title": "MCP tracker",
            "created_by": "mcp-test",
        },
    )
    assert created_task["data"]["task"]["key"] == "mcp-tracker"

    created_ticket = mcp_client.call_tool_structured(
        "tracker.createTicket",
        {
            "project_id": project_id,
            "task_key": "mcp-tracker",
            "key": "mcp-ticket",
            "title": "MCP ticket",
            "created_by": "mcp-test",
        },
    )
    assert created_ticket["data"]["ticket"]["key"] == "mcp-ticket"

    next_work = mcp_client.call_tool_structured("tracker.next", {"project_id": project_id})
    assert [ticket["key"] for ticket in next_work["data"]["tickets"]] == ["mcp-ticket"]
    assert "project_id" not in next_work["data"]["tickets"][0]

    status = mcp_client.call_tool_structured("tracker.status", {"project_id": project_id})
    assert status["data"]["tracker_id"]
    assert "tracker" not in status["data"]

    picked = mcp_client.call_tool_structured(
        "tracker.pick",
        {
            "project_id": project_id,
            "ticket_key": "mcp-ticket",
            "assignee": "codex",
        },
    )
    assert picked["data"]["ticket"]["status"] == "in-progress"
    assert picked["data"]["ticket"]["assignee"] == "codex"

    brief = mcp_client.call_tool_structured(
        "tracker.brief",
        {"project_id": project_id, "ticket_key": "mcp-ticket"},
    )
    assert brief["data"]["ticket"]["key"] == "mcp-ticket"
    assert brief["data"]["task"]["key"] == "mcp-tracker"
    assert "project_id" not in brief["data"]["ticket"]
    assert "created_at" not in brief["data"]["ticket"]

    full_brief = mcp_client.call_tool_structured(
        "tracker.brief",
        {"project_id": project_id, "ticket_key": "mcp-ticket", "response_mode": "standard"},
    )
    assert full_brief["ticket"]["project_id"] == project_id
    assert full_brief["ticket"]["created_at"]

    history = mcp_client.call_tool_structured(
        "tracker.history",
        {"project_id": project_id, "limit": 5},
    )
    assert history["items"]
    assert "summary" in history["items"][0]
    assert "patch_json" not in history["items"][0]

    full_history = mcp_client.call_tool_structured(
        "tracker.history",
        {"project_id": project_id, "limit": 5, "response_mode": "standard"},
    )
    assert "patch_json" in full_history["items"][0]

    changed = mcp_client.call_tool_structured(
        "tracker.changed",
        {"project_id": project_id, "since_rev": 0, "limit": 5},
    )
    assert changed["data"]["changes"]
    assert "before_json" not in changed["data"]["changes"][0]
    first = mcp_client.call_tool_structured(
        "tracker.changed",
        {"project_id": project_id, "since_rev": 0, "limit": 1},
    )["data"]
    assert first["next_cursor"] == first["changes"][0]["rev"] < first["current_rev"]
    remaining = mcp_client.call_tool_structured(
        "tracker.changed",
        {
            "project_id": project_id,
            "since_rev": first["next_cursor"],
            "limit": 200,
            "response_mode": "raw",
        },
    )
    assert remaining["changes"][0]["rev"] == changed["data"]["changes"][1]["rev"]
    assert remaining["next_cursor"] is None

    searched = mcp_client.call_tool_structured(
        "tracker.search",
        {"project_id": project_id, "query": "mcp-ticket"},
    )
    assert searched["project_id"] == project_id
    assert [ticket["key"] for ticket in searched["data"]["tickets"]] == ["mcp-ticket"]
    assert searched["data"]["query"] == "mcp-ticket"
    assert searched["data"]["ticket_count"] == 1
    assert "project_id" not in searched["data"]["tickets"][0]

    empty_search = mcp_client.call_tool_structured(
        "tracker.search",
        {"project_id": project_id, "query": "not-a-real-ticket"},
    )
    assert empty_search["project_id"] == project_id
    assert empty_search["data"] == {
        "project_id": project_id,
        "query": "not-a-real-ticket",
        "task_count": 0,
        "ticket_count": 0,
    }


def test_tracker_status_compact_includes_project_pulse(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    project_id = int(seeded_project["data"]["id"])
    mcp_client.call_tool_structured(
        "tracker.createTask",
        {
            "project_id": project_id,
            "key": "status-pulse",
            "title": "Status pulse",
            "created_by": "mcp-test",
        },
    )
    mcp_client.call_tool_structured(
        "tracker.createTicket",
        {
            "project_id": project_id,
            "task_key": "status-pulse",
            "key": "status-pulse-ticket",
            "title": "Status pulse ticket",
            "created_by": "mcp-test",
        },
    )

    status = mcp_client.call_tool_structured("tracker.status", {"project_id": project_id})

    assert status["data"]["summary"]["tasks"]["total"] == 1
    assert status["data"]["summary"]["tasks"]["active"] == 1
    assert status["data"]["summary"]["tickets"]["total"] == 1
    assert status["data"]["summary"]["tickets"]["ready"] == 1
    assert status["data"]["task_counts"]["not-started"] == 1


def test_tracker_create_ticket_can_target_workflow_step(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = int(seeded_project["data"]["id"])
    plan = mcp_client.call_tool_structured(
        "runPlan.create",
        {"project_id": project_id, "run_plan_json": _workflow_step_plan_json()},
    )
    run_plan_id = int(plan["data"]["id"])
    workflow_task_key = f"workflow-{run_plan_id}"
    workflow_step_ticket_key = f"{workflow_task_key}-deliver"

    created = mcp_client.call_tool_structured(
        "tracker.createTicket",
        {
            "project_id": project_id,
            "run_plan_id": run_plan_id,
            "step_id": "deliver",
            "key": "workflow-child-single",
            "title": "Single child ticket",
            "source_json": {"chat_ref": "slack:thread:123"},
            "created_by": "mcp-test",
            "response_mode": "raw",
        },
    )

    assert created["data"]["task"]["key"] == workflow_task_key
    assert created["data"]["ticket"]["parent_ticket_key"] == workflow_step_ticket_key
    assert created["data"]["ticket"]["run_plan_id"] == run_plan_id
    assert created["data"]["ticket"]["run_plan_step_id"] is not None
    assert created["data"]["ticket"]["source_json"]["chat_ref"] == "slack:thread:123"
    assert created["data"]["ticket"]["source_json"]["step_id"] == "deliver"
    detached_verify = mcp_client.call_tool_structured(
        "tracker.verify",
        {"project_id": project_id, "ticket_key": "workflow-child-single"},
    )
    detached_checks = {check["key"]: check for check in detached_verify["data"]["checks"]}
    assert detached_checks["workflow-step-child-bridge"]["passed"] is False
    assert detached_checks["workflow-child-reachable-from-step"]["passed"] is False
    detached_step_verify = mcp_client.call_tool_structured(
        "tracker.verify",
        {"project_id": project_id, "ticket_key": workflow_step_ticket_key},
    )
    detached_step_checks = {check["key"]: check for check in detached_step_verify["data"]["checks"]}
    assert detached_step_checks["workflow-step-child-bridge"]["passed"] is False
    assert detached_step_checks["workflow-step-children-reachable"]["passed"] is False
    assert detached_step_checks["workflow-step-open-children"]["passed"] is False
    detached_snapshot = mcp_client.call_tool_structured(
        "tracker.get",
        {
            "project_id": project_id,
            "task_key": workflow_task_key,
            "response_mode": "raw",
        },
    )
    assert any(
        "Attachment is containment only" in warning
        for warning in detached_snapshot["graph"]["warnings"]
    )

    list_payload = {
        "project_id": project_id,
        "run_plan_id": run_plan_id,
        "step_id": "deliver",
        "tickets_json": [
            {
                "key": "workflow-child-a",
                "title": "Child A",
                "dependency_keys": [workflow_step_ticket_key],
            },
            {
                "key": "workflow-child-b",
                "title": "Child B",
                "dependency_keys": ["workflow-child-a"],
            },
        ],
        "created_by": "mcp-test",
        "response_mode": "raw",
    }
    dry_run = mcp_client.call_tool_structured(
        "tracker.createTicket",
        {**list_payload, "dry_run": True},
    )
    imported = mcp_client.call_tool_structured("tracker.createTicket", list_payload)

    assert dry_run["data"]["valid"] is True
    assert imported["data"]["task"]["key"] == workflow_task_key
    assert [ticket["parent_ticket_key"] for ticket in imported["data"]["tickets"]] == [
        workflow_step_ticket_key,
        workflow_step_ticket_key,
    ]
    assert imported["data"]["tickets"][0]["run_plan_id"] == run_plan_id
    assert imported["data"]["tickets"][0]["source_json"]["step_id"] == "deliver"
    dependency_pairs = {
        (item["ticket_key"], item["depends_on_ticket_key"])
        for item in imported["data"]["dependencies"]
    }
    assert ("workflow-child-a", workflow_step_ticket_key) in dependency_pairs
    assert ("workflow-child-b", "workflow-child-a") in dependency_pairs


def test_tracker_next_omits_tickets_under_completed_workflow_task(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = int(seeded_project["data"]["id"])
    plan = mcp_client.call_tool_structured(
        "runPlan.create",
        {"project_id": project_id, "run_plan_json": _workflow_step_plan_json()},
    )
    run_plan_id = int(plan["data"]["id"])
    workflow_task_key = f"workflow-{run_plan_id}"
    workflow_step_ticket_key = f"{workflow_task_key}-deliver"
    mcp_client.call_tool_structured(
        "tracker.createTicket",
        {
            "project_id": project_id,
            "run_plan_id": run_plan_id,
            "step_id": "deliver",
            "key": "closed-workflow-child",
            "title": "Open child under completed workflow",
            "dependency_keys": [workflow_step_ticket_key],
        },
    )
    started = mcp_client.call_tool_structured(
        "runPlan.start",
        {"project_id": project_id, "run_plan_id": run_plan_id},
    )
    run_token = started["data"]["run_token"]
    mcp_client.call_tool_structured(
        "runPlan.claimStep",
        {"run_plan_id": run_plan_id, "step_id": "deliver", "run_token": run_token},
    )
    mcp_client.call_tool_structured(
        "runPlan.recordStep",
        {
            "run_plan_id": run_plan_id,
            "step_id": "deliver",
            "status": "success",
            "run_token": run_token,
        },
    )

    tracker = mcp_client.call_tool_structured(
        "tracker.get",
        {"project_id": project_id, "task_key": workflow_task_key, "response_mode": "raw"},
    )
    next_work = mcp_client.call_tool_structured("tracker.next", {"project_id": project_id})

    assert tracker["tasks"][0]["status"] == "complete"
    assert "closed-workflow-child" not in [
        ticket["key"] for ticket in next_work["data"].get("tickets", [])
    ]


def test_tracker_brief_handoff_reflects_running_run_plan_step(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = int(seeded_project["data"]["id"])
    plan = mcp_client.call_tool_structured(
        "runPlan.create",
        {"project_id": project_id, "run_plan_json": _workflow_step_plan_json()},
    )
    run_plan_id = int(plan["data"]["id"])
    workflow_step_ticket_key = f"workflow-{run_plan_id}-deliver"
    started = mcp_client.call_tool_structured(
        "runPlan.start",
        {"project_id": project_id, "run_plan_id": run_plan_id},
    )
    run_token = started["data"]["run_token"]

    pending_brief = mcp_client.call_tool_structured(
        "tracker.brief",
        {"project_id": project_id, "ticket_key": workflow_step_ticket_key},
    )
    mcp_client.call_tool_structured(
        "runPlan.claimStep",
        {"run_plan_id": run_plan_id, "step_id": "deliver", "run_token": run_token},
    )
    running_brief = mcp_client.call_tool_structured(
        "tracker.brief",
        {"project_id": project_id, "ticket_key": workflow_step_ticket_key},
    )

    execution = mcp_client.call_tool_structured(
        "tracker.execute",
        {
            "project_id": project_id,
            "ticket_key": workflow_step_ticket_key,
            "response_mode": "compact",
        },
    )
    for field in ("workflow_handoff", "suggested_next_actions"):
        assert execution["data"][field] == running_brief["data"][field]
    assert "runPlan.claimStep" in pending_brief["data"]["workflow_handoff"]["next_operations"]
    assert "runPlan.recordStep" in running_brief["data"]["workflow_handoff"]["next_operations"]
    assert "runPlan.claimStep" not in running_brief["data"]["workflow_handoff"]["next_operations"]
    assert "already running" in running_brief["data"]["suggested_next_actions"][0]


def test_manual_child_brief_never_routes_to_its_workflow_step(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    project_id = seeded_project["data"]["id"]

    def call(tool, **arguments):
        return mcp_client.call_tool_structured(tool, {"project_id": project_id, **arguments})

    plan = _workflow_step_plan_json()
    plan["steps"][0]["success_criteria"] = ["Confirm the delivery"]
    plan_id = call("runPlan.create", run_plan_json=plan)["data"]["id"]
    parent = f"workflow-{plan_id}-deliver"
    started = call("runPlan.start", run_plan_id=plan_id)
    mcp_client.call_tool_structured(
        "runPlan.claimStep",
        {"run_plan_id": plan_id, "step_id": "deliver", "run_token": started["data"]["run_token"]},
    )
    mirror = call("tracker.brief", ticket_key=parent)["data"]
    assert "runPlan.recordStep" in mirror["workflow_handoff"]["next_operations"]
    assert "runPlan.claimStep" not in mirror["workflow_handoff"]["next_operations"]
    checked = call("tracker.verify", ticket_key=parent)["data"]
    assert checked["ready"]
    assert checked["suggested_next_actions"] == mirror["suggested_next_actions"]
    call(
        "tracker.createTicket",
        run_plan_id=plan_id,
        step_id="deliver",
        tickets_json=[
            {"key": "child", "title": "Carry out work", "dependency_keys": [parent]},
            {
                "key": "dependent",
                "title": "Check work",
                "dependency_keys": ["child"],
                "blocker_reason": "Missing fixture",
            },
        ],
    )
    for operation in ("tracker.brief", "tracker.why", "tracker.execute"):
        for mode in ("raw", "compact"):
            response = call(operation, ticket_key="child", response_mode=mode)
            brief = response if mode == "raw" else response["data"]
            assert brief["ticket"]["run_plan_id"] == plan_id
            assert not brief.get("workflow_handoff")
            actions = " ".join(brief["suggested_next_actions"])
            assert "tracker.updateTicket" in actions
            assert "runPlan." not in actions
    blocked = call("tracker.verify", ticket_key="dependent")["data"]
    assert not blocked["ready"]
    assert any("child" in action for action in blocked["suggested_next_actions"])
    assert any("definition_of_done_json" in a for a in blocked["suggested_next_actions"])
    assert any("Missing fixture" in a for a in blocked["suggested_next_actions"])
    pending = call("tracker.verify", ticket_key=parent)["data"]
    assert not pending["ready"]
    assert all("recordStep" not in a for a in pending["suggested_next_actions"])
    assert all("outside" not in c["detail"] for c in pending["checks"] if c["passed"])


def test_reviewed_child_requires_real_receipt_at_public_write_boundaries(
    mcp_client: MCPClient, seeded_project: dict
) -> None:
    project_id = seeded_project["data"]["id"]

    def call(tool, **arguments):
        return mcp_client.call_tool_structured(tool, {"project_id": project_id, **arguments})

    plan = _workflow_step_plan_json()
    plan["steps"][0]["policy_refs"] = ["require_child_review"]
    plan_id = call("runPlan.create", run_plan_json=plan)["data"]["id"]
    started = call("runPlan.start", run_plan_id=plan_id)
    mcp_client.call_tool_structured(
        "runPlan.claimStep",
        {"run_plan_id": plan_id, "step_id": "deliver", "run_token": started["data"]["run_token"]},
    )
    basis = {"candidate_revision": "abc123", "author": "builder", "contract_revision": "r1"}
    call(
        "tracker.createTicket",
        run_plan_id=plan_id,
        step_id="deliver",
        key="child",
        title="Save a note",
        dependency_keys=[f"workflow-{plan_id}-deliver"],
        definition_of_done_json=["Read it back"],
        context_json={"review_basis": basis},
    )
    call("tracker.updateTicket", ticket_key="child", patch_json={"status": "in-progress"})
    invalid = {
        "status": "complete",
        "completion_evidence_json": {
            "automatic_delivery": {
                phase: {"validated_outcome": "success"} for phase in ("delivery", "review")
            }
        },
    }
    for operation, payload in (
        ("tracker.patch", {"patch_json": {"tickets": {"child": invalid}}}),
        ("tracker.updateTicket", {"ticket_key": "child", "patch_json": invalid, "dry_run": True}),
        ("tracker.updateTicket", {"ticket_key": "child", "patch_json": invalid}),
        (
            "tracker.updateTicket",
            {"ticket_key": "child", "patch_json": {**invalid, "_runner_accepted": True}},
        ),
    ):
        error = mcp_client.call_tool_error(operation, {"project_id": project_id, **payload})
        assert error["code"] == -32602
    failure = call("tracker.verify", ticket_key="child")["data"]
    assert not failure["ready"]
    assert [check["key"] for check in failure["checks"] if not check["passed"]] == [
        "independent-review"
    ]
    review = {
        "ticket_key": "child",
        "basis": basis,
        "reviewer": "tester",
        "decision": "approved",
        "checks": [
            {
                "criterion": "Read it back",
                "executed": True,
                "status": "passed",
                "environment": "test",
                "evidence_refs": ["test-log"],
            }
        ],
    }
    call(
        "tracker.updateTicket",
        ticket_key="child",
        patch_json={"completion_evidence_json": {"independent_review": review}},
    )
    assert call("tracker.verify", ticket_key="child")["data"]["ready"]
    call("tracker.patch", patch_json={"tickets": {"child": {"status": "complete"}}})
    saved = call("tracker.brief", ticket_key="child", response_mode="raw")["ticket"]
    assert saved["status"] == "complete"
    assert saved["completion_evidence_json"] == {"independent_review": review}


def test_tracker_verify_flags_workflow_gate_children_that_bypass_delivery(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = int(seeded_project["data"]["id"])
    plan = mcp_client.call_tool_structured(
        "runPlan.create",
        {"project_id": project_id, "run_plan_json": _workflow_two_step_plan_json()},
    )
    run_plan_id = int(plan["data"]["id"])
    workflow_task_key = f"workflow-{run_plan_id}"
    deliver_step_key = f"{workflow_task_key}-deliver"

    mcp_client.call_tool_structured(
        "tracker.createTicket",
        {
            "project_id": project_id,
            "run_plan_id": run_plan_id,
            "step_id": "deliver",
            "tickets_json": [
                {
                    "key": "workflow-spine-impl-a",
                    "title": "Implement customer fix A",
                    "dependency_keys": [deliver_step_key],
                },
                {
                    "key": "workflow-spine-impl-b",
                    "title": "Implement customer fix B",
                    "dependency_keys": [deliver_step_key],
                },
                {
                    "key": "workflow-spine-signoff",
                    "title": "Signoff evidence",
                    "lane_key": "review",
                    "dependency_keys": ["workflow-spine-impl-a"],
                },
            ],
            "created_by": "mcp-test",
            "response_mode": "raw",
        },
    )

    signoff_verify = mcp_client.call_tool_structured(
        "tracker.verify",
        {"project_id": project_id, "ticket_key": "workflow-spine-signoff"},
    )
    signoff_checks = {check["key"]: check for check in signoff_verify["data"]["checks"]}
    assert signoff_checks["workflow-child-reachable-from-step"]["passed"] is True
    assert signoff_checks["workflow-child-gate-contained"]["passed"] is False

    deliver_verify = mcp_client.call_tool_structured(
        "tracker.verify",
        {"project_id": project_id, "ticket_key": deliver_step_key},
    )
    deliver_checks = {check["key"]: check for check in deliver_verify["data"]["checks"]}
    assert deliver_checks["workflow-step-gate-children-contained"]["passed"] is False

    snapshot = mcp_client.call_tool_structured(
        "tracker.get",
        {
            "project_id": project_id,
            "task_key": workflow_task_key,
            "response_mode": "raw",
        },
    )
    assert any("can bypass delivery work" in warning for warning in snapshot["graph"]["warnings"])


def test_tracker_verify_flags_workflow_terminal_child_handoffs(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = int(seeded_project["data"]["id"])
    plan = mcp_client.call_tool_structured(
        "runPlan.create",
        {"project_id": project_id, "run_plan_json": _workflow_two_step_plan_json()},
    )
    run_plan_id = int(plan["data"]["id"])
    workflow_task_key = f"workflow-{run_plan_id}"
    deliver_step_key = f"{workflow_task_key}-deliver"
    verify_step_key = f"{workflow_task_key}-verify"

    mcp_client.call_tool_structured(
        "tracker.createTicket",
        {
            "project_id": project_id,
            "run_plan_id": run_plan_id,
            "step_id": "deliver",
            "tickets_json": [
                {
                    "key": "workflow-handoff-impl",
                    "title": "Implement customer fix",
                    "dependency_keys": [deliver_step_key],
                },
                {
                    "key": "workflow-handoff-signoff",
                    "title": "Signoff evidence",
                    "lane_key": "review",
                    "dependency_keys": ["workflow-handoff-impl"],
                },
            ],
            "created_by": "mcp-test",
            "response_mode": "raw",
        },
    )

    missing_handoff = mcp_client.call_tool_structured(
        "tracker.verify",
        {"project_id": project_id, "ticket_key": verify_step_key},
    )
    missing_checks = {check["key"]: check for check in missing_handoff["data"]["checks"]}
    assert missing_checks["workflow-next-step-terminal-children"]["passed"] is False
    assert (
        "workflow-handoff-signoff"
        in missing_checks["workflow-next-step-terminal-children"]["detail"]
    )

    snapshot = mcp_client.call_tool_structured(
        "tracker.get",
        {
            "project_id": project_id,
            "task_key": workflow_task_key,
            "response_mode": "raw",
        },
    )
    assert any(
        "terminal child tickets" in warning and verify_step_key in warning
        for warning in snapshot["graph"]["warnings"]
    )

    mcp_client.call_tool_structured(
        "tracker.updateTicket",
        {
            "project_id": project_id,
            "ticket_key": verify_step_key,
            "patch_json": {"add_dependency_keys": ["workflow-handoff-signoff"]},
            "actor": "mcp-test",
            "response_mode": "raw",
        },
    )
    repaired_handoff = mcp_client.call_tool_structured(
        "tracker.verify",
        {"project_id": project_id, "ticket_key": verify_step_key},
    )
    repaired_checks = {check["key"]: check for check in repaired_handoff["data"]["checks"]}
    assert repaired_checks["workflow-next-step-terminal-children"]["passed"] is True

    open_step = mcp_client.call_tool_structured(
        "tracker.verify",
        {"project_id": project_id, "ticket_key": deliver_step_key},
    )
    open_step_checks = {check["key"]: check for check in open_step["data"]["checks"]}
    assert open_step_checks["workflow-step-open-children"]["passed"] is False

    mcp_client.call_tool_structured(
        "tracker.updateTicket",
        {
            "project_id": project_id,
            "ticket_key": deliver_step_key,
            "patch_json": {"status": "complete"},
            "actor": "mcp-test",
            "response_mode": "raw",
        },
    )
    completed_step = mcp_client.call_tool_structured(
        "tracker.verify",
        {"project_id": project_id, "ticket_key": deliver_step_key},
    )
    completed_checks = {check["key"]: check for check in completed_step["data"]["checks"]}
    assert completed_checks["workflow-step-open-children"]["passed"] is False


def test_tracker_mcp_create_get_update_accept_ticket_lists(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = int(seeded_project["data"]["id"])

    mcp_client.call_tool_structured(
        "tracker.createTask",
        {
            "project_id": project_id,
            "key": "mcp-ticket-list",
            "title": "MCP ticket list",
            "created_by": "mcp-test",
        },
    )
    list_payload = {
        "project_id": project_id,
        "task_key": "mcp-ticket-list",
        "tickets_json": [
            {
                "key": "mcp-ticket-list-schema",
                "title": "Schema contract",
                "completion_evidence_json": {"changed_files": ["stackos/operations/tracker.py"]},
            },
            {
                "key": "mcp-ticket-list-ui",
                "title": "UI review",
                "dependency_keys": ["mcp-ticket-list-schema"],
            },
            {
                "key": "mcp-ticket-list-docs",
                "title": "Docs review",
            },
        ],
        "created_by": "mcp-test",
        "response_mode": "raw",
    }

    dry_run = mcp_client.call_tool_structured(
        "tracker.createTicket",
        {**list_payload, "dry_run": True},
    )
    assert dry_run["data"]["dry_run"] is True
    assert dry_run["data"]["valid"] is True
    assert [result["action"] for result in dry_run["data"]["results"]] == [
        "validated",
        "validated",
        "validated",
    ]

    empty_review = mcp_client.call_tool_structured(
        "tracker.get",
        {
            "project_id": project_id,
            "task_key": "mcp-ticket-list",
            "include_graph": False,
            "response_mode": "raw",
        },
    )
    assert empty_review["tickets"] == []

    imported = mcp_client.call_tool_structured("tracker.createTicket", list_payload)
    assert imported["data"]["valid"] is True
    assert [ticket["key"] for ticket in imported["data"]["tickets"]] == [
        "mcp-ticket-list-schema",
        "mcp-ticket-list-ui",
        "mcp-ticket-list-docs",
    ]
    assert imported["data"]["dependencies"][0]["depends_on_ticket_key"] == "mcp-ticket-list-schema"

    change = {
        "ticket_key": "mcp-ticket-list-ui",
        "patch_json": {
            "add_dependency_keys": ["mcp-ticket-list-docs"],
            "remove_dependency_keys": ["mcp-ticket-list-schema"],
        },
    }
    request = {"project_id": project_id, "dry_run": True}
    preview = mcp_client.call_tool_structured(
        "tracker.updateTicket", {**request, **change, "response_mode": "raw"}
    )
    assert preview["data"]["dry_run"] is True
    assert preview["data"]["valid"] is True
    assert preview["data"]["dependency_preview"]["added_dependency_keys"] == [
        "mcp-ticket-list-docs"
    ]
    assert preview["data"]["dependency_preview"]["removed_dependency_keys"] == [
        "mcp-ticket-list-schema"
    ]
    expected = preview["data"]["dependency_preview"]
    single = mcp_client.call_tool_structured("tracker.updateTicket", {**request, **change})["data"]
    assert single["dependency_preview"] == expected
    assert single["results"][0]["dependency_preview"] == expected
    batch = mcp_client.call_tool_structured(
        "tracker.updateTicket",
        {
            **request,
            "updates_json": [
                change,
                {
                    "ticket_key": "mcp-ticket-list-docs",
                    "patch_json": {"add_dependency_keys": ["mcp-ticket-list-schema"]},
                },
            ],
        },
    )["data"]
    assert batch["valid"] is True and batch["dry_run"] is True
    assert batch["results"][0]["dependency_preview"] == expected
    assert batch["results"][1]["dependency_preview"]["final_dependency_keys"] == [
        "mcp-ticket-list-schema"
    ]

    review = mcp_client.call_tool_structured(
        "tracker.get",
        {
            "project_id": project_id,
            "task_key": "mcp-ticket-list",
            "ticket_keys": ["mcp-ticket-list-ui"],
            "include_graph": False,
            "response_mode": "raw",
        },
    )
    assert [ticket["key"] for ticket in review["tickets"]] == ["mcp-ticket-list-ui"]

    updated = mcp_client.call_tool_structured(
        "tracker.updateTicket",
        {
            "project_id": project_id,
            "updates_json": [
                {
                    "ticket_key": "mcp-ticket-list-schema",
                    "patch_json": {
                        "status": "complete",
                        "completion_evidence_json": {
                            "changed_files": ["stackos/repositories/tracker.py"],
                            "summary": "Bulk list path verified.",
                        },
                    },
                },
                {
                    "ticket_key": "mcp-ticket-list-ui",
                    "patch_json": {
                        "assignee": "codex",
                        "add_dependency_keys": ["mcp-ticket-list-docs"],
                        "remove_dependency_keys": ["mcp-ticket-list-schema"],
                    },
                },
            ],
            "actor": "mcp-test",
        },
    )
    assert updated["data"]["valid"] is True
    assert [result["action"] for result in updated["data"]["results"]] == ["updated", "updated"]

    snapshot = mcp_client.call_tool_structured(
        "tracker.get",
        {
            "project_id": project_id,
            "task_key": "mcp-ticket-list",
            "include_graph": False,
            "response_mode": "raw",
        },
    )
    by_key = {ticket["key"]: ticket for ticket in snapshot["tickets"]}
    assert by_key["mcp-ticket-list-schema"]["completion_evidence_json"]["summary"] == (
        "Bulk list path verified."
    )
    assert by_key["mcp-ticket-list-ui"]["assignee"] == "codex"
    assert by_key["mcp-ticket-list-ui"]["dependency_keys"] == ["mcp-ticket-list-docs"]


def test_tracker_mcp_reject_task_cascades_tickets(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = int(seeded_project["data"]["id"])

    mcp_client.call_tool_structured(
        "tracker.createTask",
        {
            "project_id": project_id,
            "key": "mcp-reject-task",
            "title": "MCP reject task",
            "created_by": "mcp-test",
        },
    )
    mcp_client.call_tool_structured(
        "tracker.createTicket",
        {
            "project_id": project_id,
            "task_key": "mcp-reject-task",
            "tickets_json": [
                {"key": "mcp-reject-open", "title": "Open"},
                {"key": "mcp-reject-done", "title": "Done"},
            ],
            "created_by": "mcp-test",
        },
    )
    mcp_client.call_tool_structured(
        "tracker.updateTicket",
        {
            "project_id": project_id,
            "ticket_key": "mcp-reject-done",
            "patch_json": {"status": "complete", "outcome": "Previously complete."},
            "actor": "mcp-test",
        },
    )

    rejected = mcp_client.call_tool_structured(
        "tracker.rejectTask",
        {
            "project_id": project_id,
            "task_key": "mcp-reject-task",
            "reason": "Operator api_key=sk-secret rejected this task.",
            "actor": "mcp-test",
            "response_mode": "raw",
        },
    )
    snapshot = mcp_client.call_tool_structured(
        "tracker.get",
        {
            "project_id": project_id,
            "task_key": "mcp-reject-task",
            "include_graph": False,
            "response_mode": "raw",
        },
    )

    assert rejected["data"]["task"]["status"] == "aborted"
    assert rejected["data"]["task"]["completion_evidence_json"]["decision"] == "rejected"
    assert "[redacted]" in rejected["data"]["task"]["completion_evidence_json"]["reason"]
    assert "sk-secret" not in str(rejected)
    assert [result["action"] for result in rejected["data"]["results"]] == [
        "rejected",
        "rejected",
    ]
    assert {ticket["status"] for ticket in snapshot["tickets"]} == {"aborted"}


def test_tracker_mcp_reject_completed_workflow_does_not_override_run_plan(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = int(seeded_project["data"]["id"])
    plan = mcp_client.call_tool_structured(
        "runPlan.create",
        {"project_id": project_id, "run_plan_json": _workflow_step_plan_json()},
    )
    run_plan_id = int(plan["data"]["id"])
    started = mcp_client.call_tool_structured(
        "runPlan.start",
        {"project_id": project_id, "run_plan_id": run_plan_id},
    )
    run_token = started["data"]["run_token"]
    mcp_client.call_tool_structured(
        "runPlan.claimStep",
        {"run_plan_id": run_plan_id, "step_id": "deliver", "run_token": run_token},
    )
    mcp_client.call_tool_structured(
        "runPlan.recordStep",
        {
            "run_plan_id": run_plan_id,
            "step_id": "deliver",
            "status": "success",
            "result_json": {"summary": "delivered"},
            "run_token": run_token,
        },
    )

    rejected = mcp_client.call_tool_error(
        "tracker.rejectTask",
        {
            "project_id": project_id,
            "run_plan_id": run_plan_id,
            "reason": "Operator rejected after completion.",
            "actor": "mcp-test",
        },
    )

    assert rejected["message"] == "ConflictError"
    assert rejected["data"]["run_plan_id"] == run_plan_id
    assert rejected["data"]["run_plan_status"] == "completed"
    snapshot = mcp_client.call_tool_structured(
        "tracker.get",
        {
            "project_id": project_id,
            "task_key": f"workflow-{run_plan_id}",
            "include_graph": False,
            "response_mode": "raw",
        },
    )
    assert snapshot["tasks"][0]["status"] == "complete"
    assert {ticket["status"] for ticket in snapshot["tickets"]} == {"complete"}
