"""Compact durable ActionCall responses retain backend decisions and receipt evidence."""

from copy import deepcopy

import pytest
from pydantic import ValidationError

from stackos.operations.actions import operation_specs
from stackos.operations.responses import shape_operation_response


def _job(state):
    return {
        "id": 21,
        "project_id": 1,
        "action_call_id": 42,
        "credential_ref": "account:delivery",
        "action_ref": "example.notification.send",
        "input_digest": "digest",
        "state": state,
        "due_at": "2026-01-01T00:00:00",
        "expires_at": "2026-01-02T00:00:00",
        "pacing_json": {"account_interval_seconds": 5.0},
        "pacing_units_input_field": "attachments",
        "destination_interval_multipliers": [
            {"destination_ref_prefix": "group:", "multiplier": 2.0}
        ],
        "item_count": 2,
        "pending_count": 2 if state == "running" else 0,
        "leased_count": 0,
        "completed_count": 0,
        "failed_count": 1 if state == "paused" else 0,
        "cancelled_count": 2 if state == "cancelled" else 0,
        "unknown_count": 1 if state == "paused" else 0,
        "next_eligible_at": "2026-01-01T00:02:00" if state == "running" else None,
        "can_cancel": state == "running",
        "paused_at": "2026-01-01T00:01:00" if state == "paused" else None,
        "pause_reason": "account_restricted" if state == "paused" else None,
        "pause_item_id": 91 if state == "paused" else None,
    }


@pytest.mark.parametrize(
    "name,state",
    [
        ("actionCall.pause", "paused"),
        ("actionCall.resume", "running"),
        ("actionCall.retry", "running"),
        ("actionCall.cancel", "cancelled"),
    ],
)
def test_durable_controls_retain_typed_job_state_on_replay(name, state):
    spec = next(item for item in operation_specs() if item.name == name)
    for key in ("limit", "after_id"):
        with pytest.raises(ValidationError) as invalid:
            spec.input_model.model_validate({**spec.examples[0].arguments, key: 1})
        assert invalid.value.errors()[0]["type"] == "extra_forbidden"
    payload = spec.output_model.model_validate(
        {"data": _job(state), "project_id": 1, "run_id": 12}
    ).model_dump(mode="json")
    compact = shape_operation_response(
        spec, payload, response_mode="compact", idempotency_replay=True
    )
    assert compact["project_id"] == 1
    assert compact["run_id"] == 12
    assert compact["idempotency_replay"] is True
    assert compact["data"] == payload["data"]
    assert shape_operation_response(spec, payload, response_mode="raw") == payload


@pytest.mark.parametrize("args", [{"limit": 0}, {"limit": 201}, {"after_id": 0}])
def test_action_call_items_rejects_invalid_page_arguments(args):
    spec = next(item for item in operation_specs() if item.name == "actionCall.items")
    with pytest.raises(ValidationError):
        spec.input_model.model_validate({"project_id": 1, "action_call_id": 42, **args})


def test_item_diagnostics_do_not_turn_provider_retry_hint_into_permission():
    spec = next(item for item in operation_specs() if item.name == "actionCall.items")
    failed = {
        "provider_executed": False,
        "retry_safe": True,
        "provider_error": "FLOOD_WAIT",
        "retry_after_seconds": 30,
        "retry_scope": "destination",
    }
    progress = {
        "phase": "provider_accepted",
        "temporary_message_ids": [-12],
        "provider_receipts": {"-12": {"status": "sent", "message_ref": "msg:42"}},
    }
    base = {
        "project_id": 1,
        "job_id": 21,
        "attempt_count": 1,
        "input_json": {"text": "sealed payload"},
        "next_eligible_at": "2026-01-01T00:02:00",
        "can_retry": False,
    }
    payload = spec.output_model.model_validate(
        {
            "action_call_id": 42,
            "count": 2,
            "total_estimate": 2,
            "job": _job("paused"),
            "items": [
                {
                    **base,
                    "id": 91,
                    "ordinal": 0,
                    "destination_ref": "group:1",
                    "correlation_ref": "correlation:1",
                    "state": "failed",
                    "result_json": failed,
                    "error": "destination unavailable",
                },
                {
                    **base,
                    "id": 92,
                    "ordinal": 1,
                    "destination_ref": "group:2",
                    "correlation_ref": "correlation:2",
                    "state": "unknown-hold",
                    "progress_json": progress,
                    "provider_sending_id": "send:42",
                    "temporary_message_ref": "temp:12",
                    "result_json": {
                        "outcome_unknown": True,
                        "retry_safe": False,
                        "message_refs": ["msg:42"],
                        "failures": [{"error_code": 409, "reason": "conflict"}],
                        "messages": [{"text": "private provider content"}],
                    },
                },
            ],
        }
    ).model_dump(mode="json")
    original = deepcopy(payload)
    compact = shape_operation_response(spec, payload, response_mode="compact")
    assert compact["job"] == original["job"]
    assert compact["action_call_id"] == 42
    assert compact["count"] == 2
    first, held = compact["items"]
    assert first["result_json"] == failed
    assert first["can_retry"] is False
    assert held["progress_json"] == progress
    assert held["provider_sending_id"] == "send:42"
    assert held["result_json"]["outcome_unknown"] is True
    assert held["result_json"]["message_refs"] == ["msg:42"]
    assert held["result_json"]["failures"] == [{"error_code": 409, "reason": "conflict"}]
    assert held["receipt_details_omitted"] is True
    assert compact["receipt_recovery"] == {
        "operation": "actionCall.items",
        "arguments": {"project_id": 1, "action_call_id": 42, "response_mode": "raw"},
    }
    assert "sealed payload" not in str(compact)
    assert "private provider content" not in str(compact)
    assert shape_operation_response(spec, payload, response_mode="raw") == original


def test_compact_item_list_retains_order_and_every_eligible_destination() -> None:
    spec = next(item for item in operation_specs() if item.name == "actionCall.items")
    job = {**_job("cancelled"), "item_count": 26, "cancelled_count": 26}
    rows = [
        {
            "id": i + 100,
            "project_id": 1,
            "job_id": job["id"],
            "ordinal": i,
            "attempt_count": 0,
            "destination_ref": f"group:{i}",
            "correlation_ref": f"batch:{i}",
            "state": "cancelled",
            "input_json": {"text": "sealed payload"},
            "next_eligible_at": job["due_at"],
            "can_retry": True,
        }
        for i in range(26)
    ]
    payload = spec.output_model.model_validate(
        {"action_call_id": 42, "job": job, "items": rows, "count": 26, "total_estimate": 26}
    ).model_dump(mode="json")
    compact = shape_operation_response(spec, payload, response_mode="compact")
    assert compact["count"] == 26
    assert compact["items"] == [
        {key: value for key, value in row.items() if key != "input_json"} for row in rows
    ]
    assert "receipt_recovery" not in compact
