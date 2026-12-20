from __future__ import annotations

import pytest

from stackos.mcp.permissions import RUN_PLAN_CONTROLLER_SKILL, SYSTEM_SKILL, check_grant
from stackos.operations.registry import build_operation_registry
from stackos.operations.responses import shape_operation_response
from stackos.repositories.tracker.schema import TaskDeliveryStateOut


@pytest.mark.parametrize("verb", ["pauseDelivery", "takeOverDelivery", "resumeDelivery"])
def test_controls_share_one_guarded_operation_on_all_surfaces(verb):
    name = f"tracker.{verb}"
    spec = build_operation_registry().get(name)
    assert spec.grant_policy == "direct-tracker-write"
    for skill in SYSTEM_SKILL, RUN_PLAN_CONTROLLER_SKILL:
        check_grant(name, skill)
    assert spec.mutating and spec.surfaces.mcp.enabled
    assert (
        spec.surfaces.rest.browser_safe
        and spec.surfaces.rest.path == f"/api/v1/operations/{name}/call"
    )
    assert spec.surfaces.cli.command == f"ops call {name}"
    assert spec.effective_response_policy.allowed_modes == ("compact", "raw")
    valid = spec.examples[0].arguments
    spec.input_model.model_validate(valid)
    for invalid in (
        {"task_key": " "},
        {"expected_status": "complete"},
        {"expected_handoff_id": ""},
        {"idempotency_key": " "},
        {"reason": ""},
        {"actor": "main"},
        {"project_dir": "/tmp"},
    ):
        with pytest.raises(ValueError):
            spec.input_model.model_validate({**valid, **invalid})
    result = {"task_key": "one", "status": "manual", "handoff_id": "a" * 32}
    payload = shape_operation_response(
        spec, {"data": result, "project_id": 1}, response_mode="compact"
    )
    assert payload["data"] == result


def test_delivery_controls_require_current_admission_and_preserve_history():
    delivery = {
        "status": "manual",
        "job_ref": "job",
        "agents": {"role": {"name": "name", "instructions": "private"}},
    }
    state = TaskDeliveryStateOut.from_metadata({"delivery": delivery})
    assert state and not state.allowed_actions
    for status, actions in [
        ("pausing", ["pause", "take_over"]),
        ("paused", ["take_over", "resume"]),
        ("manual", ["pause", "resume"]),
        ("queued", ["pause", "take_over"]),
        ("running", ["pause", "take_over"]),
        ("complete", []),
        ("stopped", []),
    ]:
        state = TaskDeliveryStateOut.from_metadata(
            {"delivery": {**delivery, "handoff_id": "a" * 32, "status": status}}
        )
        assert state.status == status and state.allowed_actions == actions
        assert "private" not in state.model_dump_json()
