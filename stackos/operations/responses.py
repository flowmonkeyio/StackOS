"""Agent-facing operation response shaping."""

from __future__ import annotations

import copy
from typing import Any, cast

from stackos.agent_responses import (
    compact_catalog,
    compact_tracker_brief,
    compact_tracker_changed,
    compact_tracker_history_page,
    compact_tracker_next,
    compact_tracker_search,
    compact_tracker_snapshot,
    compact_tracker_status,
    compact_tracker_task,
    compact_tracker_ticket,
    compact_tracker_verify,
)
from stackos.operations.action_lifecycle_responses import compact_durable_item
from stackos.operations.discovery_responses import (
    _compact_action_description,
    _compact_action_list,
    _compact_execution_context_resolution,
    _compact_operation_description,
    _compact_operation_list,
    _compact_resource_definition,
)
from stackos.operations.handoff_responses import compact_ingress, compact_request_handoff
from stackos.operations.project_setup_reads import add_setup_evidence_index
from stackos.operations.read_projections import compact_budget_list, compact_cost, compact_sitemap
from stackos.operations.response_fields import (
    _MAX_COMPACT_LIST_ITEMS,
    _REF_FIELD_SUFFIXES,
    _SCALAR_KEEP_FIELDS,
    _URL_FIELD_SUFFIXES,
    _compact_mapping,
    _compact_text,
    _compact_value,
    _compact_with_fields,
)
from stackos.operations.run_plan_responses import _compact_run_plan
from stackos.operations.spec import OperationSpec, ResponseMode
from stackos.operations.workflow_responses import (
    _compact_adaptation,
    _compact_agent_preset_resolution,
    _compact_preset_list,
    _compact_skill_preset_resolution,
    _compact_workflow_authoring_guide,
    _compact_workflow_extension,
    _compact_workflow_extension_list,
    _compact_workflow_template_describe,
    _compact_workflow_template_list,
    _mark_preset_truncation,
)
from stackos.repositories.base import ValidationError
from stackos.repositories.run_plan_views import bounded_handoff_result
from stackos.workflows.run_plan_grants import DELIVERY_CONTROL_TOOLS

_MODE_ALIASES: dict[str, ResponseMode] = {
    "compact": "compact",
    "raw": "raw",
    "standard": "raw",
    "verbose": "raw",
    "ack": "ack",
}

_TERMINAL_TRACKER_STATUSES = {"complete", "deferred", "aborted", "failed", "skipped"}
_CONTEXT_PAGE_OPERATIONS = {
    "context.query",
    "context.timeline",
    "learning.query",
    "experiment.query",
    "decision.query",
}


def resolve_response_mode(
    spec: OperationSpec,
    arguments: dict[str, Any] | None,
    *,
    surface: str,
) -> ResponseMode:
    """Resolve and validate the requested operation response mode."""
    policy = spec.effective_response_policy
    explicit = isinstance(arguments, dict) and "response_mode" in arguments
    raw_value = arguments.get("response_mode") if explicit and isinstance(arguments, dict) else None
    mode: ResponseMode
    if raw_value is None:
        mode = _default_response_mode_for_surface(
            spec.name,
            policy.default_mode,
            policy.allowed_modes,
            surface,
        )
    elif isinstance(raw_value, str):
        alias = _MODE_ALIASES.get(raw_value)
        if alias is None:
            raise ValidationError(
                "response_mode is not supported",
                data={
                    "operation": spec.name,
                    "response_mode": raw_value,
                    "allowed_modes": sorted(_MODE_ALIASES),
                },
            )
        mode = alias
    else:
        raise ValidationError(
            "response_mode must be a string",
            data={"operation": spec.name, "response_mode": raw_value},
        )
    if mode not in policy.allowed_modes:
        raise ValidationError(
            "response_mode is not allowed for this operation",
            data={
                "operation": spec.name,
                "response_mode": mode,
                "allowed_modes": list(policy.allowed_modes),
                "raw_only_reason": policy.raw_only_reason,
                "side_effect": "not_started",
            },
        )
    return mode


def _default_response_mode_for_surface(
    operation_name: str,
    policy_default: ResponseMode,
    allowed_modes: tuple[ResponseMode, ...],
    surface: str,
) -> ResponseMode:
    if (
        surface == "cli"
        and operation_name in {"action.run", "action.execute"}
        and "raw" in allowed_modes
    ):
        return "raw"
    return policy_default


def shape_operation_response(
    spec: OperationSpec,
    payload: dict[str, Any],
    *,
    response_mode: ResponseMode,
    idempotency_replay: bool = False,
) -> dict[str, Any]:
    """Return the caller-facing response shape without mutating canonical payload."""
    # Validation results are repair instructions, even when ACK was requested.
    # Retain their full structured context just as for raised operation errors.
    if response_mode == "raw" or _data(payload).get("valid") is False:
        return _with_replay(copy.deepcopy(payload), idempotency_replay)
    if response_mode == "ack":
        return _with_replay(_ack_payload(spec, payload), idempotency_replay)
    return _with_replay(_compact_payload(spec, payload), idempotency_replay)


def _with_replay(payload: dict[str, Any], replayed: bool) -> dict[str, Any]:
    if replayed:
        payload["idempotency_replay"] = True
    return payload


def _base_payload(spec: OperationSpec, payload: dict[str, Any]) -> dict[str, Any]:
    data = _data(payload)
    return {
        "ok": True,
        "operation": spec.name,
        "status": _status(payload, data),
        "project_id": payload.get("project_id") or data.get("project_id"),
        "run_id": payload.get("run_id") or data.get("run_id"),
    }


def _compact_payload(spec: OperationSpec, payload: dict[str, Any]) -> dict[str, Any]:
    data = _data(payload)
    if spec.name.startswith(("note.", "inbox.")) or spec.name in {
        "pattern.list",
        "pattern.get",
        "pattern.upsert",
        "pattern.delete",
    }:
        # Catalog pages/receipts already bound their summary payload. Preserve
        # paging and etags exactly; only the explicit detail body is removed.
        out = copy.deepcopy(payload)
        (out.get("data") or out).pop("body", None)
        return out
    if spec.name in {
        "projectSetup.start",
        "projectSetup.report",
        "projectSetup.cancel",
        "projectSetup.answer",
        "projectSetup.continue",
    }:
        out = _base_payload(spec, payload)
        body = copy.deepcopy(data)
        out["data"] = body
        attempt = body.get("attempt", body)
        attempt.pop("reports", None)
        return out
    if spec.name in {"projectSetup.get", "projectSetup.setReminders"}:
        if data.get("kind") == "project_setup_detail":
            return payload
        out = _base_payload(spec, payload)
        out["data"] = {
            key: copy.deepcopy(value) for key, value in data.items() if key != "workflows"
        }
        if isinstance(out["data"].get("current_attempt"), dict):
            out["data"]["current_attempt"].pop("reports", None)
        workflows = data.get("workflows", [])
        out["data"]["workflow_count"] = len(workflows)
        out["data"]["workflows"] = [
            {
                key: item.get(key)
                for key in (
                    "workflow_key",
                    "receipt_id",
                    "revision",
                    "status",
                    "diagnostic",
                    "latest_status",
                    "partial_changes",
                    "attempt_ref",
                    "result_ref",
                    "requested_scope",
                    "activation_status",
                    "missing_activation_claims",
                )
            }
            for item in workflows[:25]
        ]
        out["data"]["workflows_truncated"] = len(workflows) > 25
        scoped_key = data.get("detail_ref", {}).get("arguments", {}).get("workflow_key")
        if scoped_key and not data.get("summary_only") and len(workflows) == 1:
            add_setup_evidence_index(out["data"], workflows[0])
        return out
    if spec.name in {
        "tracker.taskActivity",
        "tracker.taskResults",
        "tracker.activeTasks",
        "tracker.activeTasksAll",
        "tracker.deliveryCapacity",
        "tracker.setDeliveryCapacity",
        "maintenance.upgradeStatus",
        "maintenance.prepareUpgrade",
        "maintenance.finishUpgrade",
    }:
        # These pages already bound payload size and own their coverage contract.
        # Generic page/mutation shaping would discard task scope and warnings.
        return copy.deepcopy(payload)
    if spec.name in {"projectAgent.list", "projectAgent.get"}:
        out = _base_payload(spec, payload)
        out["data"] = _compact_data(spec.name, data)
        return out
    if "data" not in payload and "items" in payload:
        if spec.name == "tracker.history":
            out = _compact_page(spec, payload)
            out["items"] = compact_tracker_history_page(payload).get("items", [])
            return out
        return _compact_page(spec, payload)
    if "data" not in payload and spec.name == "tracker.get":
        compact_data = _compact_data(spec.name, payload)
        out = _base_payload(spec, payload)
        out["data"] = compact_data
        project_id = compact_data.get("project_id")
        if out.get("project_id") is None and isinstance(project_id, int):
            out["project_id"] = project_id
        rev = compact_data.get("rev")
        if isinstance(rev, int):
            out["rev"] = rev
        return out
    if "data" not in payload:
        compact_data = _compact_data(spec.name, payload)
        out = _base_payload(spec, payload)
        out["data"] = compact_data
        project_id = compact_data.get("project_id")
        if out.get("project_id") is None and isinstance(project_id, int):
            out["project_id"] = project_id
        warnings = _warnings(payload)
        if warnings:
            out["warnings"] = warnings
        rev = compact_data.get("rev")
        if isinstance(rev, int):
            out["rev"] = rev
        return out
    compact_data = _compact_data(spec.name, data)
    out = _base_payload(spec, payload)
    out["data"] = compact_data
    warnings = _warnings(data)
    if warnings:
        out["warnings"] = warnings
    rev = data.get("rev")
    if isinstance(rev, int):
        out["rev"] = rev
    return out


def _ack_payload(spec: OperationSpec, payload: dict[str, Any]) -> dict[str, Any]:
    data = _data(payload)
    out = _base_payload(spec, payload)
    ids_refs = _ids_and_refs(_compact_data(spec.name, data))
    if ids_refs:
        out["refs"] = ids_refs
    warnings = _warnings(data)
    if warnings:
        out["warnings"] = warnings
    return out


def _compact_page(spec: OperationSpec, payload: dict[str, Any]) -> dict[str, Any]:
    if spec.name == "operation.list":
        return _compact_operation_list(payload)
    if spec.name == "action.list":
        return _compact_action_list(payload)
    if spec.name == "budget.list":
        return compact_budget_list(payload)
    items = payload.get("items")
    compact_items = (
        [_compact_data(spec.name, item) for item in items] if isinstance(items, list) else []
    )
    out: dict[str, Any] = {
        "ok": True,
        "operation": spec.name,
        "status": "success",
        "count": len(compact_items),
        "items": compact_items,
    }
    for key in ("next_cursor", "total_estimate", "project_id", "run_id"):
        if key in payload:
            out[key] = payload[key]
    for key in (
        "context_refs",
        "filters_json",
        "hidden_count",
        "connected_count",
        "ready_count",
        "exposed_action_count",
        "executable_action_count",
        "hidden_action_count",
        "filters",
        "next_calls",
    ):
        if key in payload:
            out[key] = (
                copy.deepcopy(payload[key]) if key == "next_calls" else _compact_value(payload[key])
            )
    if spec.name == "browser.session.list" and items == [] and payload.get("total_estimate") == 0:
        out["next_action"] = (
            "Use browser.profile.list to find a saved profile if needed. If authorized, call "
            "browser.session.start with a saved profile_ref or a new profile_key, plus a stable "
            "session_key. For fresh work choose both keys. Start creates a missing profile."
        )
    if spec.name == "communicationContext.query":
        # The history owner already bounds pages and selects only requested public fields.
        for key in ("history_source", "notes", "filters"):
            if key in payload:
                out[key] = copy.deepcopy(payload[key])
    if spec.name == "actionCall.items":
        out["action_call_id"] = payload["action_call_id"]
        out["job"] = copy.deepcopy(payload["job"])
        page_args = {
            key: payload[key] for key in ("limit", "after_id") if payload.get(key) is not None
        }
        out.update(page_args)
        if any(item.get("receipt_details_omitted") for item in compact_items):
            out["receipt_recovery"] = {
                "operation": "actionCall.items",
                "arguments": {
                    "project_id": payload["job"]["project_id"],
                    "action_call_id": payload["action_call_id"],
                    **page_args,
                    "response_mode": "raw",
                },
            }
    return out


def _compact_context_item(item: dict[str, Any]) -> dict[str, Any]:
    out = _compact_mapping(item)
    if "occurred_at" in item:
        out["occurred_at"] = _compact_text(item["occurred_at"])
    fields = item.get("fields")
    if isinstance(fields, dict):
        out["fields"] = {str(key): _compact_context_field(value) for key, value in fields.items()}
    return out


def _compact_context_field(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _compact_context_field(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_compact_context_field(item) for item in value[:_MAX_COMPACT_LIST_ITEMS]]
    return _compact_text(value)


def _compact_resource_record(record: dict[str, Any]) -> dict[str, Any]:
    out = _compact_mapping(record)
    data_json = record.get("data_json")
    if isinstance(data_json, (dict, list)):
        out["data_json"] = _compact_context_field(data_json)
        if out["data_json"] != data_json:
            out["data_json_truncated"] = True
            out["data_json_recovery"] = {
                "tool_name": "resource.get",
                "arguments": {
                    "project_id": record["project_id"],
                    "record_id": record["id"],
                    "response_mode": "raw",
                },
            }
    for key in ("created_at", "updated_at"):
        if key in record:
            out[key] = _compact_text(record[key])
    return out


def _compact_resource_get(data: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    resource = data.get("resource")
    record = data.get("record")
    if isinstance(resource, dict):
        out["resource"] = _compact_resource_definition(resource)
    if isinstance(record, dict):
        out["record"] = _compact_resource_record(record)
    return out


def _compact_resource_query(data: dict[str, Any]) -> dict[str, Any]:
    raw_resources = data.get("resources")
    resources = raw_resources if isinstance(raw_resources, list) else []
    raw_records = data.get("records")
    records = raw_records if isinstance(raw_records, list) else []
    compact_resources = [
        _compact_resource_definition(item)
        for item in resources[:_MAX_COMPACT_LIST_ITEMS]
        if isinstance(item, dict)
    ]
    compact_records = [
        _compact_resource_record(item)
        for item in records[:_MAX_COMPACT_LIST_ITEMS]
        if isinstance(item, dict)
    ]
    out: dict[str, Any] = {
        "resources": compact_resources,
        "resources_count": len(resources),
        "records": compact_records,
        "records_count": len(compact_records),
        "total_estimate": data.get("total_estimate", len(records)),
        "next_cursor": data.get("next_cursor"),
    }
    if len(resources) > _MAX_COMPACT_LIST_ITEMS:
        out["resources_truncated"] = True
        out["resources_recovery"] = (
            "Repeat resource.query with response_mode=raw for all matching resource schemas."
        )
    if len(records) > _MAX_COMPACT_LIST_ITEMS:
        # after_id is exclusive. The repository cursor can skip unseen rows
        # or be null on a final page larger than the compact response.
        out["next_cursor"] = compact_records[-1]["id"]
        out["records_truncated"] = True
    return out


def _compact_data(operation_name: str, data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {"value": data}
    if operation_name in {
        "ingressEndpoint.status",
        "ingressEndpoint.routes",
        "ingressEndpoint.refresh",
        "ingressEndpoint.sync",
    }:
        return compact_ingress(data, max_items=_MAX_COMPACT_LIST_ITEMS)
    if operation_name in {"agentRequest.claim", "agentRequest.prepareRunPlan"}:
        return compact_request_handoff(data, compact_text=_compact_text)
    if operation_name in {"cost.queryProject", "cost.queryAll", "run.cost"}:
        return compact_cost(data)
    if operation_name == "budget.queryProject":
        return copy.deepcopy(data)
    if operation_name == "sitemap.fetch":
        return compact_sitemap(data)
    if operation_name in {"catalog.list", "catalog.describe"}:
        return compact_catalog(data, inventory=operation_name == "catalog.list")
    if operation_name == "meta.enums":
        # The static lookup is already bounded. Every state and transition matters.
        return copy.deepcopy(data)
    if operation_name == "operation.describe":
        return _compact_operation_description(data)
    if operation_name == "plugin.list":
        return _compact_with_fields(data, "enabled_for_project")
    if operation_name in {"project.get", "project.list"}:
        return _compact_with_fields(
            data, "is_active", "project_folder_status", "project_folder_issue"
        )
    if operation_name in {"run.get", "run.list", "run.children", "run.heartbeat"}:
        return _compact_with_fields(data, "heartbeat_at", "last_step", "last_step_at", "ended_at")
    if operation_name in {"run.listSteps", "run.listStepCalls"}:
        return _compact_with_fields(
            data, "step_index", "skill_name", "mcp_tool", "duration_ms", "cost_cents"
        )
    if operation_name in {
        "executionContext.discover",
        "executionContext.get",
        "executionContext.list",
    }:
        out = _compact_with_fields(
            data,
            "credential_locked",
            "provider_context_locked_fields_json",
            "artifact_count",
            "artifact_namespace",
        )
        if operation_name == "executionContext.get":
            for key in (
                "provider_context_json",
                "output_policy_json",
                "request_budget_json",
                "links",
            ):
                if data.get(key):
                    out[key] = copy.deepcopy(data[key])
        return out
    if operation_name in {"communicationContext.query", "communicationProfile.accountUsage"}:
        return copy.deepcopy(data)
    if operation_name == "communicationTarget.resolve":
        # Keep the actual permit/deny decision and resolved defaults once.
        out = copy.deepcopy(data)
        target = out.get("target")
        if isinstance(target, dict):
            target.pop("metadata_json", None)
            target.pop("action_input_defaults", None)
        return out
    if operation_name in {
        "communicationSurface.list",
        "communicationRoute.list",
        "communicationMembership.list",
        "communicationRoute.upsert",
        "communicationMembership.upsert",
        "communicationTarget.list",
        "communicationContact.list",
        "communicationProfile.get",
    }:
        # Preserve complete scope, approval, and binding evidence, excluding free-form metadata.
        return {k: copy.deepcopy(v) for k, v in data.items() if k != "metadata_json"}
    if operation_name in {
        "communicationProfile.list",
        "communicationProfile.upsert",
        "communicationSurface.upsert",
    }:
        out = _compact_mapping(data)
        for key in (
            "binding_status",
            "binding_state",
            "binding_issues",
            "ingest_enabled",
            "send_enabled",
        ):
            if key in data:
                out[key] = copy.deepcopy(data[key])
        return out
    if operation_name in DELIVERY_CONTROL_TOOLS:
        return copy.deepcopy(data)
    if operation_name == "tracker.startDelivery":
        out = _compact_mapping(data)
        if data.get("review_replacement"):
            # The owner emits only bounded target/candidate/snapshot refs here.
            out["review_replacement"] = copy.deepcopy(data["review_replacement"])
        if data.get("candidate_reconciliation"):
            out["candidate_reconciliation"] = copy.deepcopy(data["candidate_reconciliation"])
        return out
    if operation_name == "workspace.startSession":
        out = _compact_mapping(data)
        out["agent_session_id"] = data.get("id")
        if data.get("inbox_unread_count") is not None:
            out["inbox_unread_count"] = data["inbox_unread_count"]
        out["project_setup"] = copy.deepcopy(data.get("project_setup"))
        return out
    if operation_name in {"project.delete", "project.reconcileFileOwnership"}:
        # These typed bounded receipts are already the complete repair contract.
        return copy.deepcopy(data)
    if operation_name in {"projectAgent.list", "projectAgent.get"}:
        out = copy.deepcopy(data)
        rows = out.get("items", [out])
        for row in rows:
            fields = row.get("fields")
            if isinstance(fields, dict):
                instructions = fields.pop("developer_instructions", None)
                row["instructions_available"] = instructions is not None
        return out
    if operation_name == "schedule.remove":
        return {key: data[key] for key in ("project_id", "job_id", "removed") if key in data}
    if operation_name in {"schedule.list", "schedule.set", "schedule.toggle", "schedule.runs"}:
        # Preserve state/repair fields and canonical metrics. Concrete setup remains in raw.
        return {
            key: copy.deepcopy(value)
            for key, value in data.items()
            if key not in {"goal", "inputs_json", "execution_json"}
        }
    if operation_name == "localAgentChat.createMessage":
        out = {
            k: copy.deepcopy(data[k])
            for k in (
                "project_id",
                "thread_record_id",
                "message_record_id",
                "thread_ref",
                "message_ref",
            )
            if k in data
        }
        request = data.get("agent_request")
        out["agent_request"] = (
            {
                k: copy.deepcopy(request[k])
                for k in (
                    "id",
                    "project_id",
                    "status",
                    "attention_status",
                    "claimed_by",
                    "claim_expires_at",
                    "run_plan_id",
                    "source_message_ref",
                )
                if k in request
            }
            if isinstance(request, dict)
            else None
        )
        return out
    if operation_name in {
        "finance.status",
        "finance.query",
        "finance.record.get",
        "finance.record.preview",
        "finance.record.commit",
    }:
        # Ref-bounded console contracts: truncating source, exclusions, or money
        # fields here would misrepresent current financial support/completeness.
        return copy.deepcopy(data)
    if operation_name in {
        "account.application.status",
        "tracker.ticketCounts",
        "tracker.ticketCountsAll",
        "tracker.agentStats",
        "tracker.agentStatsAll",
        "tracker.activeTasks",
        "tracker.activeTasksAll",
        "project.portfolio",
        "browser.runtime.status",
    }:
        # Already bounded read models; every field supports the next call.
        return copy.deepcopy(data)
    if operation_name in {"browser.session.start", "browser.session.status"}:
        return _compact_with_fields(data, "healthy", "repair")
    if operation_name == "browser.session.list":
        return {
            key: copy.deepcopy(value)
            for key, value in data.items()
            if key not in {"native_cli", "metadata_json"}
        }
    if operation_name == "action.describe":
        return _compact_action_description(data)
    if operation_name == "executionContext.resolve":
        return _compact_execution_context_resolution(data)
    if operation_name == "actionCall.items":
        return compact_durable_item(data)
    if operation_name in {
        "actionCall.pause",
        "actionCall.resume",
        "actionCall.retry",
        "actionCall.cancel",
    }:
        # DurableActionJobOut is the bounded state, pacing and eligibility receipt.
        return copy.deepcopy(data)
    if operation_name == "actionCall.query":
        fields = {
            "id",
            "project_id",
            "project_name",
            "project_slug",
            "run_id",
            "run_plan_id",
            "run_plan_step_id",
            "action_key",
            "plugin_slug",
            "provider_key",
            "operation",
            "status",
            "dry_run",
            "created_at",
            "completed_at",
        }
        return {key: value for key, value in data.items() if key in fields}
    if operation_name in {"action.run", "action.execute"}:
        return _compact_action_execution(data)
    if operation_name.startswith("run.owner"):
        # This bounded fence/continuity receipt must remain complete in compact:
        # truncating epochs, revisions or policy refs would change its meaning.
        return copy.deepcopy(data)
    if operation_name == "actionCall.get":
        return _compact_action_call_get(data)
    if operation_name == "resource.get":
        return _compact_resource_get(data)
    if operation_name == "resource.query":
        return _compact_resource_query(data)
    if operation_name in {"account.list", "connection.list"}:
        return _compact_account_inventory(data)
    if operation_name in {
        "account.session.status",
        "account.session.connect",
        "account.session.disconnect",
    }:
        # The small Account control result is itself the repair and shared-impact
        # packet. Keep desired/live state and every affected project id intact.
        return copy.deepcopy(data)
    if operation_name == "account.test":
        # This normalized AuthTestOut is the repair packet, not provider output.
        return copy.deepcopy(data)
    if operation_name == "readiness.check":
        # Readiness owns its compact repair projection. Keep contract identities,
        # optional/route requirements, and exact next tools for unresolved actions.
        return copy.deepcopy(data)
    if operation_name == "tracker.get":
        return compact_tracker_snapshot(data)
    if operation_name == "tracker.status":
        return compact_tracker_status(data)
    if operation_name in {"tracker.next", "tracker.blockers"}:
        return compact_tracker_next(data)
    if operation_name in {"tracker.brief", "tracker.why", "tracker.execute"}:
        return compact_tracker_brief(data)
    if operation_name == "tracker.verify":
        return compact_tracker_verify(data)
    if operation_name == "tracker.history":
        return compact_tracker_history_page(data)
    if operation_name == "tracker.changed":
        return compact_tracker_changed(data)
    if operation_name == "tracker.search":
        return compact_tracker_search(data)
    if operation_name.startswith("tracker."):
        return _compact_tracker_mutation(data)
    if operation_name == "runPlan.getStep":
        out = _compact_run_plan(data)
        out["result_json"], out["result_truncated"] = bounded_handoff_result(
            data.get("result_json"),
            run_plan_id=data["run_plan_id"],
            step_id=data["step_id"],
        )
        return out
    if operation_name.startswith("runPlan."):
        return _compact_run_plan(data, validation=operation_name == "runPlan.validate")
    if operation_name == "workflowTemplate.list":
        return _compact_workflow_template_list(data)
    if operation_name == "workflowTemplate.describe":
        return _compact_workflow_template_describe(data)
    if operation_name == "workflowTemplate.authoringGuide":
        return _compact_workflow_authoring_guide(data)
    if operation_name in {"agentPreset.describe", "skillPreset.describe"}:
        out = _compact_mapping(data)
        # Description packets use the same actionable adaptation projection as
        # workflow resolution, rather than the generic nested-field allowlist.
        if "project_adaptation" in data:
            out["project_adaptation"] = _compact_adaptation(data["project_adaptation"])
        _mark_preset_truncation(data, out, operation_name)
        return out
    if operation_name == "agentPreset.resolveForWorkflow":
        if "project_adaptations" in data:
            return data
        return _compact_agent_preset_resolution(data)
    if operation_name == "skillPreset.resolveForWorkflow":
        return _compact_skill_preset_resolution(data)
    if operation_name in {"agentPreset.list", "skillPreset.list"}:
        return _compact_preset_list(operation_name, data)
    if operation_name == "workflowExtension.list":
        return _compact_workflow_extension_list(data)
    if operation_name.startswith("workflowExtension."):
        return _compact_workflow_extension(data)
    if operation_name in _CONTEXT_PAGE_OPERATIONS:
        return _compact_context_item(data)
    return _compact_mapping(data)


def _compact_account_inventory(data: dict[str, Any]) -> dict[str, Any]:
    if data.get("summary_only") is True:
        return copy.deepcopy(data)
    out = _compact_mapping(data)
    accounts = data.get("accounts")
    if isinstance(accounts, list):
        compact_accounts = []
        for account in accounts[:_MAX_COMPACT_LIST_ITEMS]:
            if not isinstance(account, dict):
                continue
            compact = _compact_mapping(account)
            # AuthTestOut is already normalized/redacted by the auth owner.
            # Do not discard its stage, failure reason, or corrective action.
            for key in ("last_tested_at", "last_test"):
                if key in account:
                    compact[key] = copy.deepcopy(account[key])
            compact_accounts.append(compact)
        out["accounts"] = compact_accounts
    return out


def _compact_action_execution(data: dict[str, Any]) -> dict[str, Any]:
    call_value = data.get("action_call")
    call = cast(dict[str, Any], call_value) if isinstance(call_value, dict) else {}
    compact_value = data.get("compact")
    compact_hint = cast(dict[str, Any], compact_value) if isinstance(compact_value, dict) else {}
    output_value = data.get("output_json")
    output_json = cast(dict[str, Any], output_value) if isinstance(output_value, dict) else {}
    file_value = output_json.get("file")
    file_pointer = cast(dict[str, Any], file_value) if isinstance(file_value, dict) else {}
    summary_value = output_json.get("summary")
    summary = cast(dict[str, Any], summary_value) if isinstance(summary_value, dict) else {}

    action_ref = data.get("action_ref")
    if action_ref is None and call:
        plugin_slug = call.get("plugin_slug")
        action_key = call.get("action_key")
        if isinstance(plugin_slug, str) and isinstance(action_key, str):
            action_ref = f"{plugin_slug}.{action_key}"

    out: dict[str, Any] = {
        "status": data.get("status") or call.get("status"),
        "action_ref": action_ref,
        "action_call_id": data.get("action_call_id") or call.get("id"),
        "provider_key": data.get("provider_key") or call.get("provider_key"),
        "operation": data.get("operation") or call.get("operation"),
        "credential_ref": data.get("credential_ref") or call.get("credential_ref"),
        "cost_cents": data.get("cost_cents"),
        "dry_run": data.get("dry_run"),
        "replayed": data.get("replayed"),
        "poll_operation": data.get("poll_operation"),
        "poll_arguments": data.get("poll_arguments"),
        "next_poll_after_ms": data.get("next_poll_after_ms"),
    }
    if file_pointer:
        out["output"] = {
            key: file_pointer.get(key)
            for key in (
                "output_mode",
                "path",
                "content_type",
                "schema_version",
                "schema_ref",
                "schema_operation",
                "semantic_name",
                "bytes",
                "sha256",
            )
            if file_pointer.get(key) is not None
        }
        out["output"]["output_mode"] = "file"
    elif compact_hint:
        out["output"] = copy.deepcopy(compact_hint)
    else:
        out["output"] = _compact_mapping(output_json) if output_json else {}
    if summary:
        out["summary"] = _compact_mapping(summary)
    return {key: value for key, value in out.items() if value is not None}


def _compact_action_call_get(data: dict[str, Any]) -> dict[str, Any]:
    out = {
        key: copy.deepcopy(data.get(key))
        for key in (
            "action_call_id",
            "status",
            "action_ref",
            "provider_key",
            "operation",
            "progress",
            "created_at",
            "completed_at",
            "output_json",
            "error",
            "outcome_unknown",
            "retry_safe",
            "poll_operation",
            "poll_arguments",
            "next_poll_after_ms",
        )
        if data.get(key) is not None
    }
    return out


def _compact_tracker_result(data: dict[str, Any]) -> dict[str, Any]:
    out = _compact_mapping(data)
    preview = data.get("dependency_preview")
    if isinstance(preview, dict):
        # A valid dry run needs the complete typed key diff, including removals
        # and warnings beyond the generic list preview.
        out["dependency_preview"] = copy.deepcopy(preview)
    return out


def _compact_tracker_mutation(data: dict[str, Any]) -> dict[str, Any]:
    out = _compact_tracker_result(data)
    task = data.get("task")
    if isinstance(task, dict):
        out["task"] = compact_tracker_task(task)
        if task.get("key") is not None:
            out["task_key"] = task.get("key")
    ticket = data.get("ticket")
    if isinstance(ticket, dict):
        out["ticket"] = compact_tracker_ticket(ticket)
        if ticket.get("key") is not None:
            out["ticket_key"] = ticket.get("key")
    task_rollup = _compact_tracker_task_rollup(task, ticket)
    if task_rollup:
        out["task_rollup"] = task_rollup
    tickets = data.get("tickets")
    if isinstance(tickets, list):
        out["ticket_count"] = len([item for item in tickets if isinstance(item, dict)])
        out["ticket_keys"] = [
            item["key"]
            for item in tickets
            if isinstance(item, dict) and isinstance(item.get("key"), str)
        ]
    dependencies = data.get("dependencies")
    if isinstance(dependencies, list):
        out["dependency_count"] = len(dependencies)
    results = data.get("results")
    if isinstance(results, list):
        out["result_count"] = len(results)
        out["results"] = [
            _compact_tracker_result(item) for item in results if isinstance(item, dict)
        ]
    tracker = data.get("tracker")
    if isinstance(tracker, dict):
        out["tracker"] = _compact_mapping(tracker)
    return out


def _compact_tracker_task_rollup(task: Any, ticket: Any) -> dict[str, Any]:
    if not isinstance(task, dict):
        return {}
    status = _compact_value(task.get("status"))
    evidence_present = bool(task.get("completion_evidence_json"))
    out: dict[str, Any] = {
        "task_key": _compact_value(task.get("key")),
        "status": status,
        "lane_key": _compact_value(task.get("lane_key")),
        "board_column": _compact_value(task.get("board_column")),
        "completion_evidence_present": evidence_present,
    }
    if isinstance(ticket, dict):
        out["updated_by_ticket_key"] = _compact_value(ticket.get("key"))
    if isinstance(status, str) and status in _TERMINAL_TRACKER_STATUSES and not evidence_present:
        out["completion_evidence_needs_explicit_update"] = True
        out["note"] = (
            "Ticket terminal updates can roll up the parent task status; ticket evidence is "
            "not copied to the task."
        )
    return {
        key: value
        for key, value in out.items()
        if value is not None and value != "" and value != [] and value != {}
    }


def _ids_and_refs(value: dict[str, Any]) -> dict[str, Any]:
    refs: dict[str, Any] = {}
    for key, item in value.items():
        if key in {"warnings", "errors"}:
            continue
        if (
            key in _SCALAR_KEEP_FIELDS
            or key.endswith(_REF_FIELD_SUFFIXES)
            or key.endswith(_URL_FIELD_SUFFIXES)
        ):
            refs[key] = item
    return refs


def _data(payload: dict[str, Any]) -> dict[str, Any]:
    data = payload.get("data")
    return data if isinstance(data, dict) else payload


def _status(payload: dict[str, Any], data: dict[str, Any]) -> str:
    for candidate in (
        data.get("status"),
        payload.get("status"),
        data.get("state"),
        data.get("phase"),
    ):
        if candidate is not None:
            return str(candidate)
    if data.get("valid") is False:
        return "invalid"
    if data.get("dry_run") is True:
        return "validated"
    return "success"


def _warnings(data: dict[str, Any]) -> list[Any]:
    warnings = data.get("warnings")
    return list(warnings) if isinstance(warnings, list) else []


__all__ = [
    "resolve_response_mode",
    "shape_operation_response",
]
