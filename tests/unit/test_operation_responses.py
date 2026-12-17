from __future__ import annotations

import pytest

from stackos.mcp.contract import MCPInput, WriteEnvelope
from stackos.operations.actions import operation_specs as action_operation_specs
from stackos.operations.responses import resolve_response_mode, shape_operation_response
from stackos.operations.spec import OperationSpec, OperationSurface, OperationSurfaces
from stackos.repositories.base import ValidationError


class _Input(MCPInput):
    project_id: int | None = None


async def _handler(*_args: object, **_kwargs: object) -> dict[str, object]:
    return {}


@pytest.mark.parametrize("mode", ["raw", "compact", "ack"])
def test_invalid_validation_response_retains_complete_repair_context(mode) -> None:
    payload = {
        "project_id": 7,
        "data": {
            "valid": False,
            "rev": 3,
            "errors": [
                {
                    "index": 1,
                    "key": "bad",
                    "field": "references_json[0].ref",
                    "message": "ticket reference ref is required",
                }
            ],
            "results": [{"index": 1, "key": "bad", "action": "error"}],
        },
    }
    shaped = shape_operation_response(_spec("tracker.createTicket"), payload, response_mode=mode)
    assert shaped["data"] == payload["data"]


def _spec(name: str, *, mutating: bool = True) -> OperationSpec:
    return OperationSpec(
        name=name,
        summary=f"{name} summary",
        input_model=_Input,
        output_model=WriteEnvelope[dict],
        handler=_handler,
        surfaces=OperationSurfaces(
            mcp=OperationSurface(enabled=True),
            rest=OperationSurface(enabled=True),
            cli=OperationSurface(enabled=True),
        ),
        purpose=f"{name} purpose",
        mutating=mutating,
    )


def test_setup_index_cannot_be_crowded_out_by_inline_contracts_or_source_identities():
    from stackos.mcp.bridge.protocol import BRIDGE_MAX_RESPONSE_BYTES, _bridge_tool_result

    key = "fixture.setup"
    spec = _spec("projectSetup.get", mutating=False)
    payload = {
        "project_id": 7,
        "detail_ref": {"arguments": {"workflow_key": key, "response_mode": "raw"}},
        "current_attempt": {
            "attempt_ref": "attempt:1",
            "revision": 3,
            "adoption_proposal": {"roles": [{"instructions": "🌍" * 90000}]},
        },
        "workflows": [
            {
                "workflow_key": key,
                "successful": None,
                "latest_result": None,
                "available_sources": [{"ref": f"{i}:" + "🌍" * 140} for i in range(100)],
            }
        ],
    }
    compact = shape_operation_response(spec, payload, response_mode="compact")
    assert len(_bridge_tool_result(1, compact, is_error=False).encode()) < BRIDGE_MAX_RESPONSE_BYTES
    data = compact["data"]
    assert data["current_attempt_truncated"]
    assert data["current_attempt"]["revision"] == 3
    index = data["workflows"][0]
    assert index["available_sources_count"] == 100 and "available_sources" not in index
    assert index["available_sources_recovery"] == {
        "workflow_key": key,
        "detail_field": "available_sources",
    }
    assert "adoption_proposal" in payload["current_attempt"]


@pytest.mark.parametrize("oversized", [False, True])
@pytest.mark.parametrize("shape", ["step", "plan", "wrapped"])
def test_step_approval_context_preserves_decisions_or_explicit_recovery(oversized, shape):
    approval = {
        "id": 10,
        "project_id": 1,
        "run_plan_id": 2,
        "approval_key": "operator-check",
        "status": "approved",
        "decided_by": "operator",
        "decided_at": "2026-12-09T12:00:00",
        "decision_json": {
            "source_ref": "operator:scope",
            "accepted_scope": ["criterion-1"],
            "target": "fixture",
            "permitted_effects": ["read"],
            "attempt_limit": 3,
            "attempts_used": 2,
            "stop_conditions": ["scope changed"],
            "evidence": "x" * (5000 if oversized else 30),
        },
        "metadata_json": {"provenance": "original-request"},
    }
    step = {
        "run_plan_id": 2,
        "step_id": "check",
        "status": "running",
        "approval_requests": [approval],
    }
    payload = step if shape == "step" else {"id": 2, "steps": [step]}
    if shape == "wrapped":
        payload = {"data": {"plan": payload}, "project_id": 1}
    spec = _spec("runPlan.getStep" if shape == "step" else "runPlan.get", mutating=False)
    assert shape_operation_response(spec, payload, response_mode="raw") == payload
    compact = shape_operation_response(spec, payload, response_mode="compact")["data"]
    if shape == "wrapped":
        compact = compact["plan"]
    if shape != "step":
        compact = compact["steps"][0]
    if oversized:
        assert compact["approval_requests_truncated"] is True
        assert compact["approval_request_count"] == 1
        assert "runPlan.getStep" in compact["approval_requests_recovery"]
        assert "step_id='check'" in compact["approval_requests_recovery"]
        assert "response_mode=raw" in compact["approval_requests_recovery"]
        assert "approval_requests" not in compact
    else:
        assert compact["approval_requests"] == [approval]


@pytest.mark.parametrize("name", ["tracker.taskActivity", "tracker.taskResults"])
def test_task_inspection_compact_preserves_bounded_projection(name):
    spec = _spec(name, mutating=False)
    payload = {
        "project_id": 1,
        "task_id": 4,
        "task_key": "work",
        "next_cursor": "opaque",
        "items": [{"source_kind": "artifact", "source_id": 123}],
        "coverage": "Explicit sources",
        "warnings": ["Missing source omitted"],
    }
    assert shape_operation_response(spec, payload, response_mode="compact") == payload
    assert shape_operation_response(spec, payload, response_mode="raw") == payload
    with pytest.raises(ValidationError):
        resolve_response_mode(spec, {"response_mode": "ack"}, surface="mcp")


@pytest.mark.parametrize("operation", ["workspace.resolve", "workspace.startSession"])
@pytest.mark.parametrize("mode", ["compact", "raw"])
def test_workspace_boundary_repair_retains_hints(operation: str, mode: str) -> None:
    hints = {
        "cwd": "/home/operator/.codex/worktrees/task/site",
        "normalized_cwd": "/home/operator/.codex/worktrees/task/site",
        "git_boundary_root": "/home/operator/.codex/worktrees/task/site",
        "git_remote_url": None,
        "repo_fingerprint": "path:worktree",
    }
    next_step = {
        "recommended_tool": "workspace.connect",
        "recommended_arguments": {"project_id": "<operator-confirmed project id>"},
    }
    payload = {
        "data": {
            "project_id": None,
            "needs_connect": True,
            "repo_hints": hints,
            "next_step": next_step,
        }
    }
    shaped = shape_operation_response(_spec(operation), payload, response_mode=mode)
    assert shaped["data"]["repo_hints"] == hints
    assert shaped["data"]["needs_connect"] is True
    assert shaped["data"]["next_step"]["recommended_tool"] == "workspace.connect"
    assert (
        shaped["data"]["next_step"]["recommended_arguments"] == next_step["recommended_arguments"]
    )


def test_provider_side_effect_operations_are_raw_only() -> None:
    spec = _spec("communication.send")

    assert resolve_response_mode(spec, {}, surface="mcp") == "raw"
    assert resolve_response_mode(spec, {"response_mode": "raw"}, surface="mcp") == "raw"

    with pytest.raises(ValidationError) as exc:
        resolve_response_mode(spec, {"response_mode": "ack"}, surface="mcp")

    assert exc.value.data["side_effect"] == "not_started"
    assert exc.value.data["allowed_modes"] == ["raw"]


@pytest.mark.parametrize("status", ["managed_stopped", "state_only"])
def test_run_abort_compact_keeps_truthful_safe_cancellation_summary(status) -> None:
    cancellation = {
        "status": status,
        "invocation_count": int(status == "managed_stopped"),
        "stopped_count": int(status == "managed_stopped"),
        "prevented_count": 0,
        "external_sessions_terminated": False,
    }
    payload = {
        "project_id": 7,
        "run_id": 11,
        "data": {
            "id": 42,
            "project_id": 7,
            "key": "bounded-abort",
            "status": "aborted",
            "cancellation": cancellation,
        },
    }
    shaped = shape_operation_response(_spec("runPlan.abort"), payload, response_mode="compact")
    assert shaped["data"]["cancellation"] == cancellation
    assert shaped["data"]["run_plan_id"] == 42


def test_schedule_compact_keeps_state_snapshots_and_canonical_metrics() -> None:
    row = {
        "project_id": 7,
        "request_id": 11,
        "schedule_id": 3,
        "schedule_name": "Original automation",
        "timezone": "Europe/London",
        "cron_expr": "0 9 * * 1",
        "setup_issue": "Schedule needs setup: execution_json",
        "enabled": False,
        "status": "in-progress",
        "duration_seconds": 25,
        "task_key": "workflow-8",
        "agent_stats": {"reported_usage": {"input": 0, "output": None}},
        "active_execution": {"invocation_id": "owned-call"},
    }
    page = shape_operation_response(
        _spec("schedule.runs", mutating=False),
        {
            "items": [row],
            "next_cursor": 11,
            "total_estimate": 2,
        },
        response_mode="compact",
    )
    assert page["items"] == [row]
    assert page["next_cursor"] == 11 and page["total_estimate"] == 2
    removed = {"data": {"project_id": 7, "job_id": 3, "removed": True}, "project_id": 7}
    assert (
        shape_operation_response(_spec("schedule.remove"), removed, response_mode="compact")["data"]
        == removed["data"]
    )


def test_schedule_goal_configuration_stays_in_raw_response() -> None:
    payload = {
        "data": {
            "id": 3,
            "goal": "Concrete operator instructions",
            "inputs_json": {"context": "value"},
            "execution_json": {"host_key": "codex"},
        },
        "project_id": 7,
    }
    compact = shape_operation_response(_spec("schedule.set"), payload, response_mode="compact")
    assert compact["data"] == {"id": 3}
    assert shape_operation_response(_spec("schedule.set"), payload, response_mode="raw") == payload


@pytest.mark.parametrize("operation", ["runPlan.get", "runPlan.getStep", "runPlan.claimStep"])
def test_run_plan_compact_retains_workflow_contract_drift(operation: str) -> None:
    diagnostic = {
        "status": "mismatch",
        "workflow_key": "example.review",
        "frozen_version": "0.5.2",
        "installed_version": "0.5.2",
        "frozen_digest": "sha256:old",
        "installed_digest": "sha256:new",
        "changed_paths": ["$.steps[0].instructions[0]"],
        "changed_path_count": 1,
        "message": "Same version, different contract.",
        "next_action": "Reconcile existing effects before continuing.",
    }
    shaped = shape_operation_response(
        _spec(operation, mutating=operation == "runPlan.claimStep"),
        {"id": 42, "run_plan_id": 1, "step_id": "review", "workflow_contract": diagnostic},
        response_mode="compact",
    )
    assert shaped["data"]["workflow_contract"] == diagnostic


def test_browser_runtime_compact_keeps_readiness_and_repair() -> None:
    payload = {
        "provider": "playwright",
        "package_installed": False,
        "package_version": "1.84.1.0",
        "browser_downloaded": False,
        "browser_path_present": False,
        "live_session_refs": [],
        "repair": "Run stackos install to repair the native browser runtime.",
    }
    compact = shape_operation_response(
        _spec("browser.runtime.status", mutating=False), payload, response_mode="compact"
    )
    assert compact["data"] == payload


def test_browser_session_discovery_compact_keeps_health_without_native_context() -> None:
    item = {
        "id": 2,
        "project_id": 1,
        "profile_id": 4,
        "profile_ref": "browser-profile:project-1:default",
        "session_ref": "browser-session:project-1:default:main",
        "provider": "playwright",
        "status": "failed",
        "healthy": False,
        "repair": "The owned process is unavailable; stop this session before restarting.",
        "native_cli": None,
        "metadata_json": {"large_project_context": "omitted from bulk discovery"},
    }
    compact = shape_operation_response(
        _spec("browser.session.list", mutating=False),
        {"items": [item], "next_cursor": None, "total_estimate": 1},
        response_mode="compact",
    )
    assert compact["items"] == [
        {key: value for key, value in item.items() if key not in {"native_cli", "metadata_json"}}
    ]
    assert compact["total_estimate"] == 1

    selected = shape_operation_response(
        _spec("browser.session.status", mutating=False), item, response_mode="compact"
    )["data"]
    assert selected["healthy"] is False and selected["repair"] == item["repair"]
    assert "native_cli" not in selected and "metadata_json" not in selected


def test_action_operations_use_surface_response_defaults() -> None:
    specs = {spec.name: spec for spec in action_operation_specs()}

    for name in ("action.run", "action.execute"):
        spec = specs[name]
        assert resolve_response_mode(spec, {}, surface="mcp") == "compact"
        assert resolve_response_mode(spec, {}, surface="rest") == "compact"
        assert resolve_response_mode(spec, {}, surface="cli") == "raw"
        assert resolve_response_mode(spec, {"response_mode": "raw"}, surface="mcp") == "raw"
        with pytest.raises(ValidationError) as exc:
            resolve_response_mode(spec, {"response_mode": "ack"}, surface="mcp")
        assert exc.value.data["side_effect"] == "not_started"
        assert exc.value.data["allowed_modes"] == ["compact", "raw"]


def test_action_compact_response_keeps_file_pointer_and_drops_raw_payload() -> None:
    specs = {spec.name: spec for spec in action_operation_specs()}
    payload = {
        "project_id": 1,
        "data": {
            "action_call": {
                "id": 9,
                "status": "success",
                "plugin_slug": "seo",
                "action_key": "keyword.research",
                "provider_key": "dataforseo",
                "operation": "keyword.research",
                "credential_ref": "cred_dataforseo",
            },
            "output_json": {
                "output_mode": "file",
                "file": {
                    "path": "/tmp/action-output.json",
                    "absolute_path": "/tmp/action-output.json",
                    "uri": "/generated-assets/action-outputs/project-1/action-output.json",
                    "content_type": "application/json",
                    "schema_version": "stackos.action-output.v1",
                    "schema_ref": "stackos.action-output.v1",
                    "schema_operation": "schema.get",
                    "semantic_name": "dataforseo-keyword",
                    "bytes": 1200,
                    "sha256": "abc",
                    "response_summary": {"keys": ["tasks"]},
                },
                "summary": {
                    "provider_key": "dataforseo",
                    "raw_payload": "this should not appear",
                },
            },
            "metadata_json": {"large": "hidden"},
            "cost_cents": 50,
            "dry_run": False,
            "credential_ref": "cred_dataforseo",
        },
    }

    compact = shape_operation_response(
        specs["action.execute"],
        payload,
        response_mode="compact",
    )

    assert compact["data"]["action_call_id"] == 9
    assert compact["data"]["action_ref"] == "seo.keyword.research"
    assert compact["data"]["output"]["path"] == "/tmp/action-output.json"
    assert compact["data"]["output"]["schema_version"] == "stackos.action-output.v1"
    assert compact["data"]["output"]["schema_ref"] == "stackos.action-output.v1"
    assert compact["data"]["output"]["schema_operation"] == "schema.get"
    assert "artifact_id" not in compact["data"]["output"]
    assert "read" not in compact["data"]["output"]
    assert "metadata_json" not in str(compact)
    assert "this should not appear" not in str(compact)


def test_action_compact_response_keeps_background_poll_guidance() -> None:
    specs = {spec.name: spec for spec in action_operation_specs()}
    payload = {
        "project_id": 1,
        "data": {
            "action_call": {
                "id": 14,
                "status": "running",
                "plugin_slug": "utils",
                "action_key": "ftp.file.upload",
                "provider_key": "ftp",
                "operation": "file.upload",
            },
            "output_json": {},
            "poll_operation": "actionCall.get",
            "poll_arguments": {"action_call_id": 14},
            "next_poll_after_ms": 500,
        },
    }

    compact = shape_operation_response(
        specs["action.execute"],
        payload,
        response_mode="compact",
    )

    assert compact["data"]["status"] == "running"
    assert compact["data"]["action_call_id"] == 14
    assert compact["data"]["poll_operation"] == "actionCall.get"
    assert compact["data"]["poll_arguments"] == {"action_call_id": 14}
    assert compact["data"]["next_poll_after_ms"] == 500


def test_action_call_compact_response_keeps_progress_and_terminal_diagnosis() -> None:
    specs = {spec.name: spec for spec in action_operation_specs()}
    payload = {
        "action_call_id": 14,
        "status": "failed",
        "action_ref": "utils.ftp.file.upload",
        "progress": {"phase": "transferring", "bytes_transferred": 12},
        "created_at": "2026-07-19T17:00:00Z",
        "completed_at": "2026-07-19T17:00:02Z",
        "output_json": {"failed_count": 1},
        "error": "daemon-restart-orphan",
        "outcome_unknown": True,
        "retry_safe": False,
    }

    compact = shape_operation_response(
        specs["actionCall.get"],
        payload,
        response_mode="compact",
    )

    data = compact["data"]
    assert data["action_call_id"] == 14
    assert data["status"] == "failed"
    assert data["progress"]["bytes_transferred"] == 12
    assert data["completed_at"] == "2026-07-19T17:00:02Z"
    assert data["output_json"] == {"failed_count": 1}
    assert data["error"] == "daemon-restart-orphan"
    assert data["outcome_unknown"] is True
    assert data["retry_safe"] is False


def test_non_side_effect_default_response_mode_uses_policy_default() -> None:
    spec = _spec("tracker.get", mutating=False)

    assert resolve_response_mode(spec, {}, surface="rest") == "compact"
    assert resolve_response_mode(spec, {}, surface="cli") == "compact"
    assert resolve_response_mode(spec, {"response_mode": "standard"}, surface="rest") == "raw"


def test_context_compact_response_preserves_projected_fields() -> None:
    spec = _spec("context.query", mutating=False)
    payload = {
        "project_id": 1,
        "sources": ["learnings"],
        "fields": ["statement", "confidence"],
        "items": [
            {
                "source": "learnings",
                "id": 3,
                "project_id": 1,
                "title": "Founder creative lowered CPA",
                "occurred_at": "2026-06-30T06:41:08",
                "fields": {
                    "statement": "Founder creative lowered CPA with api_key=[redacted]",
                    "confidence": "medium",
                },
                "provenance": {"table": "learnings", "id": 3},
                "metadata_json": {"large": "not part of projected context"},
            }
        ],
        "next_cursor": None,
        "total_estimate": 1,
    }

    compact = shape_operation_response(spec, payload, response_mode="compact")

    assert compact["items"][0]["fields"] == {
        "statement": "Founder creative lowered CPA with api_key=[redacted]",
        "confidence": "medium",
    }
    assert compact["items"][0]["occurred_at"] == "2026-06-30T06:41:08"
    assert compact["items"][0]["provenance"] == {"table": "learnings", "id": 3}
    assert "metadata_json" not in compact["items"][0]


def test_resource_compact_responses_preserve_bounded_records() -> None:
    record = {
        "id": 247,
        "project_id": 1,
        "resource_id": 12,
        "plugin_slug": "branding",
        "resource_key": "brand-profile",
        "external_id": "current-brand",
        "title": "Operator Brand",
        "data_json": {"voice_rules": ["Be specific"], "status": "active"},
        "created_at": "2026-07-12T04:52:05",
        "updated_at": "2026-07-12T04:58:27",
    }
    resource = {
        "id": 12,
        "plugin_id": 3,
        "plugin_slug": "branding",
        "key": "brand-profile",
        "name": "Brand Profile",
        "description": "Current voice profile.",
        "schema_json": {"type": "object", "required": ["voice_rules"]},
    }

    queried = shape_operation_response(
        _spec("resource.query", mutating=False),
        {
            "resources": [resource],
            "records": [record],
            "next_cursor": None,
            "total_estimate": 1,
        },
        response_mode="compact",
    )
    fetched = shape_operation_response(
        _spec("resource.get", mutating=False),
        {"resource": resource, "record": record},
        response_mode="compact",
    )

    assert queried["data"]["resources_count"] == 1
    assert queried["data"]["records_count"] == 1
    assert queried["data"]["total_estimate"] == 1
    assert queried["data"]["records"][0]["id"] == 247
    assert queried["data"]["records"][0]["data_json"] == record["data_json"]
    assert queried["data"]["records"][0]["updated_at"] == record["updated_at"]
    assert fetched["data"]["resource"]["key"] == "brand-profile"
    assert fetched["data"]["record"]["data_json"] == record["data_json"]


def test_tracker_bulk_compact_keeps_counts_and_refs_without_full_rows() -> None:
    spec = _spec("tracker.createTicket")
    payload = {
        "project_id": 1,
        "run_id": 9,
        "data": {
            "valid": True,
            "rev": 7,
            "task": {"id": 10, "key": "workflow-9", "title": "Workflow"},
            "tickets": [
                {
                    "id": 11,
                    "key": "a",
                    "title": "A",
                    "source_json": {"large": "payload"},
                    "context_json": {"large": "context"},
                },
                {"id": 12, "key": "b", "title": "B"},
            ],
            "dependencies": [{"depends_on_ticket_key": "a", "ticket_key": "b"}],
            "warnings": ["dependency order checked"],
        },
    }

    compact = shape_operation_response(spec, payload, response_mode="compact")

    assert compact["operation"] == "tracker.createTicket"
    assert compact["project_id"] == 1
    assert compact["run_id"] == 9
    assert compact["data"]["task_key"] == "workflow-9"
    assert compact["data"]["ticket_count"] == 2
    assert compact["data"]["ticket_keys"] == ["a", "b"]
    assert compact["data"]["dependency_count"] == 1
    assert compact["warnings"] == ["dependency order checked"]
    assert "source_json" not in str(compact)
    assert "context_json" not in str(compact)


def test_tracker_mutation_compact_exposes_rollup_evidence_gap() -> None:
    spec = _spec("tracker.updateTicket")
    payload = {
        "project_id": 1,
        "data": {
            "valid": True,
            "rev": 8,
            "task": {
                "key": "mock-cleanup",
                "title": "Mock cleanup",
                "status": "skipped",
                "lane_key": "done",
                "completion_evidence_json": None,
            },
            "ticket": {
                "key": "mock-ticket",
                "title": "Mock ticket",
                "status": "skipped",
                "completion_evidence_json": {
                    "reason": "Usability probe intentionally did not execute delivery."
                },
            },
            "tracker": {"id": 1, "project_id": 1, "rev": 8},
        },
    }

    compact = shape_operation_response(spec, payload, response_mode="compact")

    assert compact["data"]["task"]["completion_evidence_present"] is False
    assert compact["data"]["ticket"]["completion_evidence_present"] is True
    assert compact["data"]["task_rollup"] == {
        "task_key": "mock-cleanup",
        "status": "skipped",
        "lane_key": "done",
        "completion_evidence_present": False,
        "updated_by_ticket_key": "mock-ticket",
        "completion_evidence_needs_explicit_update": True,
        "note": (
            "Ticket terminal updates can roll up the parent task status; ticket evidence is "
            "not copied to the task."
        ),
    }


def test_run_plan_compact_keeps_consistency_issues() -> None:
    spec = _spec("runPlan.get", mutating=False)
    payload = {
        "project_id": 1,
        "data": {
            "id": 42,
            "project_id": 1,
            "run_id": 9,
            "key": "demo.run",
            "title": "Demo",
            "status": "started",
            "steps": [
                {
                    "id": 101,
                    "step_id": "scope",
                    "title": "Scope",
                    "status": "running",
                    "position": 0,
                    "purpose": "Give the active agent enough context to execute the step.",
                    "success_criteria_json": ["The expected scoped result is verified."],
                    "action_refs_json": ["core.catalog.describe"],
                    "allowed_tools": ["context.query"],
                }
            ],
            "consistency_issues": [
                {
                    "code": "terminal-run-live-plan",
                    "severity": "error",
                    "message": "Linked audit run is terminal while run plan is still live.",
                    "run_plan_id": 42,
                    "run_id": 9,
                    "data": {"run_status": "aborted"},
                }
            ],
        },
    }

    compact = shape_operation_response(spec, payload, response_mode="compact")

    assert compact["data"]["run_plan_id"] == 42
    assert compact["data"]["steps"] == [
        {
            "id": 101,
            "step_id": "scope",
            "title": "Scope",
            "status": "running",
            "position": 0,
            "action_refs_json": ["core.catalog.describe"],
            "allowed_tools": ["context.query"],
            "purpose": "Give the active agent enough context to execute the step.",
            "success_criteria_json": ["The expected scoped result is verified."],
        }
    ]
    assert compact["data"]["consistency_issues"][0]["code"] == "terminal-run-live-plan"
    assert compact["data"]["consistency_issues"][0]["run_id"] == 9


@pytest.mark.parametrize("result", [None, {}, {"decision": "x" * 1000, "items": list(range(30))}])
def test_run_plan_get_step_compact_preserves_bounded_result(result: dict | None) -> None:
    spec = _spec("runPlan.getStep", mutating=False)
    payload = {
        "id": 101,
        "run_plan_id": 42,
        "step_id": "prepare",
        "status": "success",
        "output_refs_json": ["reviewed_brief"],
        "result_json": result,
    }

    compact = shape_operation_response(spec, payload, response_mode="compact")["data"]

    assert compact["result_json"] == result
    assert compact["result_truncated"] is False
    assert compact["run_plan_id"] == 42
    assert compact["step_id"] == "prepare"
    assert compact["output_refs_json"] == ["reviewed_brief"]
    assert shape_operation_response(spec, payload, response_mode="raw") == payload


def test_run_plan_get_step_compact_bounds_large_result_with_raw_recovery() -> None:
    spec = _spec("runPlan.getStep", mutating=False)
    payload = {
        "run_plan_id": 42,
        "step_id": "prepare",
        "status": "success",
        "result_json": {"summary": "Reviewed", "detail": "x" * 5000},
    }

    compact = shape_operation_response(spec, payload, response_mode="compact")["data"]

    assert compact["result_truncated"] is True
    assert compact["result_json"] == {
        "available_keys": ["detail", "summary"],
        "handoff_truncated": True,
        "recovery": (
            "Call runPlan.getStep with run_plan_id=42, step_id='prepare', and "
            "response_mode=raw for the complete prior result."
        ),
        "summary": "Reviewed",
    }
    assert shape_operation_response(spec, payload, response_mode="raw") == payload


@pytest.mark.parametrize("operation", ["runPlan.get", "runPlan.list"])
def test_run_plan_inventory_does_not_include_saved_step_results(operation: str) -> None:
    spec = _spec(operation, mutating=False)
    step = {"step_id": "prepare", "status": "success", "result_json": {"detail": "private"}}
    payload = {"id": 42, "key": "plan", "steps": [step]}

    compact = shape_operation_response(spec, payload, response_mode="compact")["data"]

    assert "result_json" not in compact["steps"][0]


@pytest.mark.parametrize(
    "operation,role_field",
    [
        ("agentPreset.describe", None),
        ("skillPreset.describe", None),
        ("agentPreset.resolveForWorkflow", "required_agents"),
        ("agentPreset.resolveForWorkflow", "required_skill_presets"),
        ("skillPreset.resolveForWorkflow", "required_skill_presets"),
    ],
)
def test_preset_compact_adaptation_preserves_context_references(
    operation: str, role_field: str | None
) -> None:
    adaptation = {
        "adaptation_required": True,
        "adaptation_status": "required",
        "instruction": "Read the raw preset and adapt it before use.",
        "required_agent_action": "Resolve the referenced project sources.",
        "required_context_refs": [
            {
                "ref": "project:external-record",
                "purpose": "Find the authoritative record",
                "required": True,
            }
        ],
        "conditional_context_refs": [
            {
                "ref": "project:tax-profile",
                "purpose": "Prepare a tax estimate",
                "required": False,
                "when": "Only when the selected workflow needs tax inputs",
            }
        ],
    }
    payload = (
        {role_field: [{"project_adaptation": adaptation}]}
        if role_field
        else {"project_adaptation": adaptation}
    )

    compact = shape_operation_response(
        _spec(operation, mutating=False), payload, response_mode="compact"
    )["data"]

    packet = compact[role_field][0] if role_field else compact
    assert packet["project_adaptation"] == adaptation


@pytest.mark.parametrize("operation", ["agentPreset.describe", "skillPreset.describe"])
def test_preset_description_adaptation_stays_bounded_and_excludes_private_fields(operation):
    reference = {
        "ref": "project:rules",
        "purpose": "p" * 1000,
        "required": True,
        "when": "w" * 1000,
        "private_note": "excluded",
        "private_ref": "excluded-reference",
    }
    payload = {
        "project_adaptation": {
            "instruction": "i" * 1000,
            "required_context_refs": [reference.copy() for _ in range(30)],
            "conditional_context_refs": [reference.copy()],
            "private_ref": "excluded-adaptation",
        },
        "ref": "not-a-global-keep-field",
        "when": "not-a-global-keep-field",
    }
    spec = _spec(operation, mutating=False)
    compact = shape_operation_response(spec, payload, response_mode="compact")["data"]
    adaptation = compact["project_adaptation"]
    assert len(adaptation["instruction"]) == 803
    assert adaptation["instruction"].endswith("...")
    assert len(adaptation["required_context_refs"]) == 25
    for field in ("required_context_refs", "conditional_context_refs"):
        for item in adaptation[field]:
            assert set(item) == {"ref", "purpose", "required", "when"}
            assert item["ref"] == "project:rules"
            assert len(item["purpose"]) == 803
            assert len(item["when"]) == 803
    assert "private_ref" not in adaptation
    assert "ref" not in compact
    assert "when" not in compact
    # Shaping neither mutates canonical raw data nor changes raw replay content.
    assert shape_operation_response(spec, payload, response_mode="raw") == payload
    assert len(payload["project_adaptation"]["required_context_refs"]) == 30
    assert payload["project_adaptation"]["required_context_refs"][0] == reference


def test_tracker_get_compact_summarizes_snapshot_without_full_rows() -> None:
    spec = _spec("tracker.get", mutating=False)
    payload = {
        "tracker": {"id": 3, "project_id": 1, "rev": 17, "name": "Default"},
        "lanes": [{"key": "implementation", "label": "Implementation"}],
        "priorities": [{"key": "p1", "label": "P1"}],
        "tasks": [
            {
                "id": 10,
                "key": "task-a",
                "title": "Task A",
                "goal": "Long task goal hidden from snapshot compact output.",
                "description": "Long task description hidden from snapshot compact output.",
                "status": "in-progress",
                "source_json": {"run_plan_id": 42},
                "context_json": {"large": "hidden"},
            }
        ],
        "tickets": [
            {
                "id": index,
                "key": f"ticket-{index}",
                "title": f"Ticket {index}",
                "task_key": "task-a",
                "status": "not-started",
                "outcome": "Long ticket outcome hidden from snapshot compact output.",
                "context_json": {"large": "hidden"},
            }
            for index in range(45)
        ],
        "dependencies": [{"ticket_key": "ticket-1", "depends_on_ticket_key": "ticket-0"}],
        "links": [{"ref": "slack:thread"}],
        "graph": {
            "nodes": [{"id": "ticket-1"} for _ in range(3)],
            "edges": [{"id": "edge-1"} for _ in range(2)],
            "warnings": [
                "Generic warning 1",
                "Generic warning 2",
                "Generic warning 3",
                "Generic warning 4",
                "Generic warning 5",
                "Generic warning 6",
                "Workflow step workflow-1-deliver has no dependency bridge.",
                "Generic warning 7",
            ],
        },
    }

    compact = shape_operation_response(spec, payload, response_mode="compact")

    assert compact["operation"] == "tracker.get"
    assert compact["project_id"] == 1
    assert compact["rev"] == 17
    assert compact["data"]["task_count"] == 1
    assert compact["data"]["ticket_count"] == 45
    assert len(compact["data"]["tickets"]) == 25
    assert compact["data"]["truncated"] == {"tickets": True}
    assert compact["data"]["graph"] == {
        "node_count": 3,
        "edge_count": 2,
        "warnings": [
            "Workflow step workflow-1-deliver has no dependency bridge.",
            "Generic warning 1",
            "Generic warning 2",
            "Generic warning 3",
            "Generic warning 4",
            "Generic warning 5",
            "Generic warning 6",
            "Generic warning 7",
        ],
    }
    assert "context_json" not in str(compact)
    assert "hidden" not in str(compact)
    assert "Long task goal" not in str(compact)
    assert "Long task description" not in str(compact)
    assert "Long ticket outcome" not in str(compact)


def test_operation_list_compact_keeps_agent_decision_fields() -> None:
    spec = _spec("operation.list", mutating=False)
    payload = {
        "items": [
            {
                "name": "communication.send",
                "category": "communications",
                "summary": "Send a provider-neutral message.",
                "read_only": False,
                "mutating": True,
                "grant_policy": "workflow-grant",
                "idempotency_policy": "dispatcher",
                "secret_policy": "no-secret-output",
                "surfaces": {
                    "mcp": {"enabled": True},
                    "rest": {"enabled": True},
                    "cli": {"enabled": False},
                },
                "response_policy": {
                    "default_mode": "raw",
                    "allowed_modes": ["raw"],
                    "ack_safe": False,
                    "raw_only_reason": "Provider side effect.",
                    "compact_notes": ["do not compact"],
                },
            }
        ],
        "groups": [
            {
                "category": "communications",
                "count": 30,
                "operation_names": [f"communication.tool{i}" for i in range(30)],
            }
        ],
    }

    compact = shape_operation_response(spec, payload, response_mode="compact")

    assert compact["items"] == [
        {
            "name": "communication.send",
            "category": "communications",
            "summary": "Send a provider-neutral message.",
            "read_only": False,
            "mutating": True,
            "grant_policy": "workflow-grant",
            "idempotency_policy": "dispatcher",
            "secret_policy": "no-secret-output",
            "surfaces": ["mcp", "rest"],
            "response_policy": {
                "default_mode": "raw",
                "allowed_modes": ["raw"],
                "ack_safe": False,
                "raw_only_reason": "Provider side effect.",
            },
        }
    ]
    assert compact["groups"] == [
        {
            "category": "communications",
            "count": 30,
            "operation_names": [f"communication.tool{i}" for i in range(30)],
        }
    ]


def test_plain_object_compact_summarizes_schemas_without_full_body() -> None:
    spec = _spec("operation.describe", mutating=False)
    payload = {
        "name": "demo.tool",
        "category": "demo",
        "summary": "Demo tool.",
        "read_only": True,
        "mutating": False,
        "purpose": "Inspect a demo tool.",
        "input_schema": {
            "type": "object",
            "required": ["query"],
            "properties": {
                "query": {
                    "type": "string",
                    "description": "x" * 1000,
                    "enum": ["one", "two"],
                    "minLength": 1,
                },
                "limit": {
                    "anyOf": [
                        {"type": "integer", "minimum": 1, "maximum": 50},
                        {"type": "null"},
                    ]
                },
                "records": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "required": ["ref"],
                        "properties": {"ref": {"type": "string", "minLength": 1}},
                    },
                },
            },
            "$defs": {"Nested": {"type": "object", "description": "y" * 1000}},
        },
        "output_schema": {
            "type": "object",
            "properties": {"content": {"type": "string", "description": "z" * 1000}},
        },
        "examples": [
            {
                "title": "Large example",
                "arguments": {"query": "kittens", "raw_payload": "hidden" * 400},
            }
        ],
    }

    compact = shape_operation_response(spec, payload, response_mode="compact")

    assert compact["operation"] == "operation.describe"
    assert compact["data"]["input_schema"]["required"] == ["query"]
    assert compact["data"]["input_schema"]["property_count"] == 3
    assert compact["data"]["input_schema"]["definition_count"] == 1
    assert compact["data"]["input_schema"]["properties"]["query"]["description"].endswith("...")
    assert compact["data"]["input_schema"]["properties"]["query"]["enum"] == ["one", "two"]
    assert compact["data"]["input_schema"]["properties"]["query"]["minLength"] == 1
    assert compact["data"]["input_schema"]["properties"]["limit"]["anyOf"][0]["maximum"] == 50
    assert (
        compact["data"]["input_schema"]["properties"]["records"]["items"]["properties"]["ref"][
            "minLength"
        ]
        == 1
    )
    assert "raw_payload" not in str(compact)
    assert "hiddenhiddenhidden" not in str(compact)
    assert "x" * 500 not in str(compact)
    assert "z" * 500 not in str(compact)


def test_compact_file_read_omits_content_body() -> None:
    spec = _spec("artifact.read", mutating=False)
    payload = {
        "artifact_id": 7,
        "path": "/tmp/action-output.json",
        "json_path": "$",
        "content_available": True,
        "content_type": "application/json",
        "bytes": 5000,
        "sha256": "abc",
        "artifact": {
            "id": 7,
            "project_id": 1,
            "kind": "action-output",
            "uri": "/generated-assets/action-output.json",
            "metadata_json": {"raw": "hidden"},
        },
        "content": "raw-content" * 500,
    }

    compact = shape_operation_response(spec, payload, response_mode="compact")

    assert compact["data"]["path"] == "/tmp/action-output.json"
    assert compact["data"]["content_available"] is True
    assert compact["data"]["content_omitted"] is True
    assert compact["data"]["artifact"]["uri"] == "/generated-assets/action-output.json"
    assert "raw-content" not in str(compact)
    assert "metadata_json" not in str(compact)


def test_ack_is_minimal_but_preserves_retry_refs() -> None:
    spec = _spec("resource.upsert")
    payload = {
        "project_id": 1,
        "run_id": 4,
        "data": {
            "id": 55,
            "resource_key": "engineering-evidence",
            "title": "Signoff",
            "data_json": {"large": "evidence"},
            "warnings": ["etag updated"],
        },
    }

    ack = shape_operation_response(spec, payload, response_mode="ack", idempotency_replay=True)

    assert ack == {
        "ok": True,
        "operation": "resource.upsert",
        "status": "success",
        "project_id": 1,
        "run_id": 4,
        "refs": {
            "id": 55,
            "resource_key": "engineering-evidence",
            "title": "Signoff",
        },
        "warnings": ["etag updated"],
        "idempotency_replay": True,
    }


def test_raw_replay_returns_canonical_payload_with_replay_marker() -> None:
    spec = _spec("resource.upsert")
    raw = {
        "project_id": 1,
        "data": {"id": 55, "data_json": {"body": "full payload"}},
    }

    shaped = shape_operation_response(spec, raw, response_mode="raw", idempotency_replay=True)

    assert shaped["data"]["data_json"] == {"body": "full payload"}
    assert shaped["idempotency_replay"] is True
    assert "idempotency_replay" not in raw
