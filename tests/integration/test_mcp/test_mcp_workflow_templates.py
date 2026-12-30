"""MCP tests for StackOS workflow template tools."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator
from sqlmodel import Session

from stackos.repositories.project_setup import ProjectSetupRepository, SetupReport
from stackos.workflows.authoring_guide import SETUP_REPORT_SCHEMA_REF, SETUP_ROLE_MAPPING_RULE
from tests.integration.test_repositories.test_project_setup import verified_result

from .conftest import MCPClient
from .test_mcp_bridge_agent_path import (
    _create_project,
    _initialize,
    _scoped_bridge,
    _structured,
    _tool_call,
    _toolbox_call,
)


def _template_json(key: str = "company.review") -> dict:
    return {
        "schema_version": "stackos.workflow-template.v1",
        "key": key,
        "name": "Company Review",
        "version": "0.1.0",
        "steps": [{"id": "review", "title": "Review"}],
        "outputs": [{"key": "summary", "type": "object"}],
    }


def _operation_data(payload: dict) -> dict:
    return payload.get("data", payload)


@pytest.fixture
def guide_bridge(mcp_client, tmp_path):
    _create_project(mcp_client, "unrelated-first-project")
    proxy, client = _scoped_bridge(mcp_client, cwd=str(tmp_path))
    _initialize(proxy, client)
    startup = _structured(_tool_call(proxy, client, "workspace.startSession"))
    assert startup["project_id"] != 1

    def call(operation, arguments=None):
        response = _toolbox_call(proxy, client, operation, arguments)
        assert "error" not in response and not response["result"].get("isError"), response
        return _operation_data(_structured(response))

    return proxy, client, call


def test_bound_guide_keeps_actionable_intent_and_phase_boundaries(guide_bridge):
    _, _, call = guide_bridge
    compact = call("workflowTemplate.authoringGuide")
    ref = compact["project_setup_method"]["guidance_ref"]
    raw = call(ref["tool_name"], ref["arguments"])
    assert compact["intent_modes"] == raw["intent_modes"]
    for brief, full in zip(
        compact["workflow_setup_protocol"], raw["workflow_setup_protocol"], strict=True
    ):
        assert "ordered_actions" not in brief
        for field in (
            "key",
            "purpose",
            "allowed_writes",
            "prohibited_actions",
            "completion_conditions",
        ):
            assert brief[field] == full[field]
    assert len(json.dumps(compact)) < len(json.dumps(raw)) / 3
    guidance = " ".join(compact["response_guidance"])
    assert "response_mode=raw" in guidance and "setup" in guidance and "authoring" in guidance
    assert "global" in guidance and "CLI" in guidance and "project_id" in guidance


def test_bound_guide_examples_and_readiness_validate_without_creating(guide_bridge):
    _, _, call = guide_bridge
    raw = call("workflowTemplate.authoringGuide", {"response_mode": "raw"})
    before = call("runPlan.list")
    for example in raw["examples"]:
        call(example["operation"], example["arguments"])
    call("workflowTemplate.save", {"template_yaml": raw["minimal_template_yaml"]})
    key = "custom.example-review"
    ready = call("readiness.check", {"workflow_key": key})
    assert ready["context_status"] == "not_evaluated" and not ready["execution_ready"]
    first = ready["next_steps"][0]
    assert first["tool"] == "runPlan.validate" and "context" in first["reason"]
    assert not any(step["tool"] == "runPlan.create" for step in ready["next_steps"])
    assert first["arguments"]["enforce_required_inputs"] is True
    missing = call(first["tool"], first["arguments"])
    assert not missing["valid"] and "goal" in json.dumps(missing["errors"])
    provided = {**first["arguments"], "inputs_json": {"goal": "Inspect scoped history"}}
    assert call(first["tool"], provided)["valid"]
    assert call("runPlan.list") == before


def test_choose_similar_workflows_from_described_use_boundaries(guide_bridge):
    _, _, call = guide_bridge
    raw = call("workflowTemplate.authoringGuide", {"response_mode": "raw"})
    instructions = " ".join(raw["workflow_setup_protocol"][0]["ordered_actions"])
    assert (
        instructions.index("workflowTemplate.list")
        < instructions.index("workflowTemplate.describe")
        < instructions.index("experience.outcome")
    )
    draft = yaml.safe_load(raw["minimal_template_yaml"])
    for intent, excluded in [("history", "billing"), ("billing", "history")]:
        draft["key"] = f"custom.{intent}-review"
        draft["experience"]["outcome"] = f"Review {intent}."
        draft["when_to_use"] = [intent]
        draft["when_not_to_use"] = [excluded]
        call("workflowTemplate.save", {"template_json": draft})
    candidates = [
        item["key"]
        for item in call("workflowTemplate.list")["templates"]
        if item["name"] == draft["name"]
    ]
    assert len(candidates) == 2
    specs = [call("workflowTemplate.describe", {"key": key})["spec"] for key in candidates]
    assert [
        spec["experience"]["outcome"]
        for spec in specs
        if "history" in spec["when_to_use"] and "history" not in spec["when_not_to_use"]
    ] == ["Review history."]


def test_setup_guide_resolves_nested_report_without_calling_writer(guide_bridge, mcp_app):
    proxy, client, call = guide_bridge
    guide = call("workflowTemplate.authoringGuide", {"response_mode": "raw"})
    advice = " ".join(guide["project_setup_method"]["report_guidance"])
    assert all(
        word in advice
        for word in (
            "toolbox.describe",
            "projectSetup.report",
            "workflow_results",
            "expected_digest",
        )
    )
    ref = _structured(
        _tool_call(
            proxy,
            client,
            SETUP_REPORT_SCHEMA_REF["tool_name"],
            SETUP_REPORT_SCHEMA_REF["arguments"],
        )
    )
    schema = ref["described_tools"][0]["inputSchema"]
    report = schema["properties"]["report"]
    assert report["$ref"] == "#/$defs/SetupReport"
    validator = Draft202012Validator({**report, "$defs": schema["$defs"]})
    assert not validator.is_valid({})
    with Session(mcp_app.state.engine) as session:
        proof = verified_result(ProjectSetupRepository(session), proxy.scoped_project_id)
    key = "engineering.tracked-delivery"
    result = {"workflow_key": key, "expected_revision": 0, "result": proof.model_dump(mode="json")}
    for source in result["result"]["verification"]["sources"]:
        source.pop("content")
    for status in ("partial", "needs_input", "success"):
        payload = {
            "status": status,
            "progress": {"message": "Checked", "evidence_ref": "fixture/check"},
        }
        if status == "needs_input":
            payload["question"] = {
                "question_id": "choice",
                "revision": 1,
                "prompt": "Which project folder?",
                "workflow_keys": [key],
                "response_channel": "managed_ui",
            }
        else:
            payload["workflow_results"] = [result]
            if status == "partial":
                payload["workflow_results"].append(
                    {
                        "workflow_key": "agency.project-setup",
                        "expected_revision": 0,
                        "result": {
                            "attempt_ref": proof.attempt_ref,
                            "result_ref": "fixture/unfinished",
                            "status": "unfinished",
                        },
                    }
                )
        checked = json.loads(json.dumps({"setup_report": payload}))["setup_report"]
        validator.validate(checked)
        assert SetupReport.model_validate(checked).status == status
        assert not validator.is_valid({**payload, "workflow_results": [{}]})
    rule = schema["$defs"]["SetupRoleProposal"]["properties"]["expected_digest"]["description"]
    assert "ensure_ascii=True" in rule


def test_compact_workflow_describe_preserves_experience_and_public_contract(
    mcp_client: MCPClient,
) -> None:
    described = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.describe",
            {"key": "media-buying.performance-diagnosis"},
        )
    )

    assert "response_mode=raw" in described["detail"]
    assert described["spec"]["steps"]
    assert all("instructions" not in step for step in described["spec"]["steps"])
    assert described["spec"]["experience"]["problem"]
    assert described["spec"]["experience"]["operator_path"]
    assert described["spec"]["experience"]["safe_stopping_points"]
    assert described["spec"]["experience"]["handoffs"]
    assert described["spec"]["public"]["setup"] == "mixed"
    assert described["spec"]["public"]["prerequisites"]
    assert described["spec"]["public"]["proof"]


def test_workflow_template_read_tools_are_callable(
    mcp_client: MCPClient,
    tmp_path: Path,
) -> None:
    override = tmp_path / ".stackos" / "workflows" / "project-memory-review.yaml"
    override.parent.mkdir(parents=True)
    override.write_text(
        """
schema_version: stackos.workflow-template.v1
key: core.project-memory-review
name: Repo Project Memory Review
version: 0.1.0
steps:
  - id: review
    title: Review from repo
outputs:
  - key: summary
    type: object
""",
        encoding="utf-8",
    )

    listing = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.list",
            {
                "repo_root": str(tmp_path),
                "include_shadowed": True,
                "response_mode": "raw",
            },
        )
    )
    described = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.describe",
            {"key": "core.project-memory-review", "repo_root": str(tmp_path)},
        )
    )
    validation = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.validate",
            {"template_json": _template_json()},
        )
    )
    validation_by_key = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.validate",
            {"key": "core.project-memory-review", "repo_root": str(tmp_path)},
        )
    )
    authoring_guide = _operation_data(
        mcp_client.call_tool_structured("workflowTemplate.authoringGuide", {"response_mode": "raw"})
    )
    compact_authoring_guide = _operation_data(
        mcp_client.call_tool_structured("workflowTemplate.authoringGuide", {})
    )

    listing_data = listing
    compact_listing = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.list",
            {"repo_root": str(tmp_path), "include_shadowed": True},
        )
    )
    assert compact_listing["templates_count"] == len(listing_data["templates"])
    assert not compact_listing["templates_truncated"]
    for brief, full in zip(compact_listing["templates"], listing_data["templates"], strict=True):
        for field in ("key", "precedence", "shadowed_by"):
            assert brief.get(field) == full.get(field)
    sources = {
        item["source"]
        for item in listing_data["templates"]
        if item["key"] == "core.project-memory-review"
    }
    assert sources == {"plugin", "repo"}
    assert "gtm.account-research" in {item["key"] for item in listing_data["templates"]}
    assert "communications.customer-feedback-intake" in {
        item["key"] for item in listing_data["templates"]
    }
    assert "support.issue-investigation" in {item["key"] for item in listing_data["templates"]}
    assert "support.delivery-task-handoff" in {item["key"] for item in listing_data["templates"]}
    assert "engineering.tracked-delivery" in {item["key"] for item in listing_data["templates"]}
    assert "media-buying.campaign-launch" in {item["key"] for item in listing_data["templates"]}
    assert described["summary"]["source"] == "repo"
    assert described["summary"]["name"] == "Repo Project Memory Review"
    assert validation["valid"] is True
    assert validation["template"]["key"] == "company.review"
    assert validation_by_key["valid"] is True
    assert validation_by_key["template"]["key"] == "core.project-memory-review"
    assert validation_by_key["template"]["name"] == "Repo Project Memory Review"
    assert authoring_guide["schema_version"] == "stackos.workflow-authoring-guide.v2"
    assert authoring_guide["source_of_truth_operation"] == "workflowTemplate.authoringGuide"
    assert "workflow_setup_protocol" in compact_authoring_guide
    assert "agent_materialization_policy" in compact_authoring_guide
    from stackos.workflows.authoring_guide import project_setup_method

    assert authoring_guide["project_setup_method"] == project_setup_method().model_dump()
    method = authoring_guide["project_setup_method"]
    assert method["version"] == "4"
    for obligation in (
        "not an exact catalog operation name",
        "does not require executing a full delivery or build",
        "not need a new workflow solely because the catalog lacks that operation",
        "precedence and scope",
        "current configuration and scripts",
        "report needs_input with a bounded actionable question",
        "continue independent setup",
        "not attempted, never as a build failure",
        "Setup authority never authorizes business execution",
        "source-to-target role identities",
        "complete adapted operating guidance",
        "nested domain followups",
        "runPlan.getStep(raw)",
        "tracker.brief(raw)",
        "projectSetup.get",
        "detail_field",
        "explicit gap",
        "frozen native instructions",
        "required_role_claims",
        "setup_activation_checks",
        "Missing required proof leaves ready_to_use unfinished",
        "core.project-setup control workflow",
        "infrastructure_only has one prepare mirror",
        "ready_to_use has prepare and activate-verify mirrors",
        "Existing-agent setup retains its session-owned start/report protocol",
    ):
        assert obligation in method["shared_prompt"]
    assert "role_verification_request" not in method["shared_prompt"]
    assert "completed_role_verifications" not in method["shared_prompt"]
    method_ref = compact_authoring_guide["project_setup_method"]
    assert set(method_ref["modes"]) == {"setup", "update"}
    assert method_ref["guidance_ref"]["arguments"] == {"response_mode": "raw"}
    assert "shared_prompt" not in method_ref  # No silently truncated executable prompt.
    assert "package_authoring_path" not in compact_authoring_guide
    assert any("response_mode=raw" in item for item in compact_authoring_guide["response_guidance"])
    assert {item["key"] for item in authoring_guide["intent_modes"]} == {
        "setup_existing",
        "customize_existing",
        "author_project",
        "publish_plugin",
        "one_off_run",
        "execute",
    }
    assert any(
        "Do not add plugin package files" in item
        for item in authoring_guide["project_workflow_authoring_path"]
    )
    assert "Plugin manifest entries" in authoring_guide["complete_package_scope"][0]
    assert "standard plugin directories" in authoring_guide["complete_package_scope"][0]
    assert "workflow templates, presets" not in authoring_guide["complete_package_scope"][0]
    assert any(
        "agent presets, skill presets" in item for item in authoring_guide["package_authoring_path"]
    )
    assert any("one end-to-end job" in item for item in authoring_guide["principles"])
    assert any(
        "several new workflow templates" in item
        for item in authoring_guide["package_authoring_path"]
    )
    assert any("future memory" in item for item in authoring_guide["package_authoring_path"])
    assert any(
        "run_plan_id and step_id at creation time" in item
        for item in authoring_guide["package_authoring_path"]
    )
    assert any(
        "cross-workflow handoff" in item for item in authoring_guide["package_authoring_path"]
    )
    assert any("private workflow chain" in item for item in authoring_guide["reasoning_gates"])
    assert any("bounded packet" in item for item in authoring_guide["reasoning_gates"])
    assert any("readiness.check" in item for item in authoring_guide["mechanical_gates"])
    assert any("exactly one root" in item for item in authoring_guide["mechanical_gates"])
    assert any("official provider docs" in item for item in authoring_guide["independent_signoff"])
    setup_phases = {item["key"]: item for item in authoring_guide["workflow_setup_protocol"]}
    assert set(setup_phases) == {"infrastructure", "prerequisites", "operation"}
    assert any(
        "Do not create/start the configured business workflow" in item
        for item in setup_phases["infrastructure"]["prohibited_actions"]
    )
    assert any(
        "instruction entrypoint" in item
        for item in setup_phases["infrastructure"]["ordered_actions"]
    )
    assert any(
        "effective response origin" in item
        for item in setup_phases["infrastructure"]["ordered_actions"]
    )
    assert any(
        "Historical setup records" in item
        for item in setup_phases["infrastructure"]["completion_conditions"]
    )
    assert any(
        "recommended specialist roles by default" in item
        for item in authoring_guide["agent_materialization_policy"]
    )
    assert any(
        "deduplicated union by preset key" in item
        for item in authoring_guide["agent_materialization_policy"]
    )
    assert any(
        "no configured business run" in item
        for item in authoring_guide["setup_completion_contract"]
    )
    assert SETUP_ROLE_MAPPING_RULE in authoring_guide["setup_completion_contract"]
    assert SETUP_ROLE_MAPPING_RULE in authoring_guide["project_setup_method"]["report_guidance"]
    canonical_operation_names = {item["name"] for item in authoring_guide["canonical_operations"]}
    assert {
        "workflowTemplate.validate",
        "agentPreset.resolveForWorkflow",
        "readiness.check",
        "runPlan.validate",
        "runPlan.create",
    } <= canonical_operation_names
    assert "builtin: true" not in authoring_guide["minimal_template_yaml"]
    assert "key: custom.example-review" in authoring_guide["minimal_template_yaml"]

    gtm_listing = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.list",
            {"plugin_slug": "gtm"},
        )
    )
    gtm_listing_data = gtm_listing
    assert {item["key"] for item in gtm_listing_data["templates"]} >= {
        "gtm.account-research",
        "gtm.pipeline-risk-review",
    }
    gtm_described = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.describe",
            {"key": "gtm.account-research", "plugin_slug": "gtm"},
        )
    )
    assert gtm_described["spec"]["agent_requirements"][0]["agent_preset_ref"] == (
        "gtm.workflow.account-research"
    )
    assert gtm_described["spec"]["skill_requirements"][0]["skill_ref"] == "stackos:stackos"

    engineering_listing = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.list",
            {"plugin_slug": "engineering"},
        )
    )
    engineering_listing_data = engineering_listing
    assert [item["key"] for item in engineering_listing_data["templates"]] == [
        "engineering.bounded-slice",
        "engineering.bounded-verification",
        "engineering.tracked-delivery",
    ]
    intake_described = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.describe",
            {
                "key": "communications.customer-feedback-intake",
                "plugin_slug": "communications",
            },
        )
    )
    assert intake_described["spec"]["agent_requirements"][0]["agent_preset_ref"] == (
        "communications.workflow.customer-feedback-intake"
    )
    assert [item["id"] for item in intake_described["spec"]["steps"]] == [
        "capture-feedback",
        "establish-canonical-thread",
        "add-intake-reaction",
        "prepare-investigation-handoff",
    ]
    assert intake_described["spec"]["metadata_json"]["next_workflow"] == (
        "support.issue-investigation"
    )

    support_listing = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.list",
            {"plugin_slug": "support"},
        )
    )
    support_listing_data = support_listing
    assert [item["key"] for item in support_listing_data["templates"]] == [
        "support.delivery-task-handoff",
        "support.internal-diagnostics",
        "support.issue-investigation",
    ]
    support_described = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.describe",
            {"key": "support.issue-investigation", "plugin_slug": "support"},
        )
    )
    support_agent_refs = {
        item["agent_preset_ref"] for item in support_described["spec"]["agent_requirements"]
    }
    assert support_agent_refs == {
        "support.workflow.issue-investigator",
        "stackos.sdlc.codebase-explorer",
    }
    assert support_described["spec"]["metadata_json"]["previous_workflow"] == (
        "communications.customer-feedback-intake"
    )
    assert support_described["spec"]["metadata_json"]["next_workflow"] == (
        "support.delivery-task-handoff"
    )
    assert "full_thread_source_of_truth" in {
        item["key"] for item in support_described["spec"]["policies"]
    }
    assert "no_task_creation_in_investigation" in {
        item["key"] for item in support_described["spec"]["policies"]
    }
    assert [item["id"] for item in support_described["spec"]["steps"]] == [
        "read-canonical-thread",
        "clarify-missing-context",
        "investigate-issue",
        "post-support-conclusion",
    ]
    handoff_described = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.describe",
            {"key": "support.delivery-task-handoff", "plugin_slug": "support"},
        )
    )
    assert handoff_described["spec"]["metadata_json"]["next_workflow"] == (
        "engineering.tracked-delivery"
    )
    assert [item["id"] for item in handoff_described["spec"]["steps"]] == [
        "confirm-thread-instruction",
        "create-delivery-task",
        "post-task-handoff",
        "add-task-created-reaction",
    ]
    engineering_described = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.describe",
            {"key": "engineering.tracked-delivery", "plugin_slug": "engineering"},
        )
    )
    assert engineering_described["spec"]["agent_requirements"][0]["agent_preset_ref"] == (
        "stackos.sdlc.requirements-flow-definer"
    )
    engineering_agent_refs = {
        item["agent_preset_ref"] for item in engineering_described["spec"]["agent_requirements"]
    }
    assert engineering_agent_refs == {
        "stackos.sdlc.requirements-flow-definer",
        "stackos.sdlc.codebase-explorer",
        "stackos.sdlc.planning",
        "stackos.sdlc.architecture",
        "stackos.sdlc.test-designer",
        "stackos.sdlc.delivery",
        "stackos.sdlc.delivery-reviewer",
        "stackos.sdlc.rca-investigator",
    }
    engineering_skill_refs = {
        item["skill_ref"] for item in engineering_described["spec"]["skill_requirements"]
    }
    assert engineering_skill_refs == {"stackos:stackos"}
    engineering_skill_preset_refs = {
        item["skill_preset_ref"]
        for item in engineering_described["spec"]["skill_preset_requirements"]
    }
    assert engineering_skill_preset_refs == {"stackos.sdlc.delivery-orchestrator"}
    engineering_text = str(engineering_described["spec"])
    assert engineering_described["spec"]["metadata_json"]["workflow_selection_invariant"] == (
        "lifecycle_intent_requires_run_plan_before_tracker_tickets"
    )
    assert "workflow_selection_precedence" in engineering_text
    assert "workflow-backed run plan before creating tracker tickets" in engineering_text
    assert "direct tracker task and a later workflow task" in engineering_text

    media_listing = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.list",
            {"plugin_slug": "media-buying"},
        )
    )
    media_listing_data = media_listing
    assert {item["key"] for item in media_listing_data["templates"]} >= {
        "media-buying.campaign-launch",
        "media-buying.performance-diagnosis",
    }


def test_workflow_template_validate_rejects_secrets(mcp_client: MCPClient) -> None:
    template = _template_json()
    template["metadata"] = {"api_key": "value"}

    validation = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.validate",
            {"template_json": template},
        )
    )

    assert validation["valid"] is False
    assert "must not contain secrets" in validation["errors"][0]["message"]


def test_workflow_template_validate_operator_metadata_keeps_secret_guard(mcp_client: MCPClient):
    template = _template_json()
    for value, valid in [
        ("Proceed with reviewed delivery.", True),
        ({"password": "synthetic-material"}, False),
        ("Bearer synthetic-material", False),
    ]:
        template["metadata"] = {"operator_authorization": value}
        validation = _operation_data(
            mcp_client.call_tool_structured(
                "workflowTemplate.validate", {"template_json": template, "response_mode": "raw"}
            )
        )
        assert validation["valid"] is valid
        if valid:
            assert validation["template"]["metadata_json"] == template["metadata"]
        else:
            assert validation["errors"][0]["code"] == "value_error"
            assert "synthetic-material" not in str(validation)


def test_workflow_template_validate_rejects_ambiguous_key_aliases(
    mcp_client: MCPClient,
) -> None:
    validation = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.validate",
            {"key": "core.project-memory-review", "workflow_key": "seo.keyword-research"},
        )
    )

    assert validation["valid"] is False
    assert validation["errors"][0]["code"] == "ambiguous_template_key"


def test_workflow_extension_tools_configure_project_overlay(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]
    missing = _operation_data(
        mcp_client.call_tool_structured(
            "workflowExtension.get",
            {
                "project_id": project_id,
                "workflow_key": "communications.customer-feedback-intake",
            },
        )
    )
    validation = _operation_data(
        mcp_client.call_tool_structured(
            "workflowExtension.validate",
            {
                "project_id": project_id,
                "workflow_key": "communications.customer-feedback-intake",
                "plugin_slug": "communications",
                "required_input_keys_json": ["feedback_summary", "communication_route_ref"],
                "input_defaults_json": {
                    "communication_route_ref": "communication-route:support-feedback",
                    "canonical_slack_target_ref": "communication-target:support-triage",
                },
                "step_overrides_json": {
                    "establish-canonical-thread": {
                        "extra_instructions": ["Use the configured support route."]
                    }
                },
                "template_overrides_json": {"description": "Project-specific support intake flow."},
                "response_mode": "raw",
            },
        )
    )
    upserted = _operation_data(
        mcp_client.call_tool_structured(
            "workflowExtension.upsert",
            {
                "project_id": project_id,
                "workflow_key": "communications.customer-feedback-intake",
                "plugin_slug": "communications",
                "required_input_keys_json": ["feedback_summary", "communication_route_ref"],
                "input_defaults_json": {
                    "communication_route_ref": "communication-route:support-feedback",
                    "canonical_slack_target_ref": "communication-target:support-triage",
                },
                "selected_context_json": {
                    "communication": {
                        "route_ref": "communication-route:support-feedback",
                        "target_ref": "communication-target:support-triage",
                    }
                },
                "step_overrides_json": {
                    "establish-canonical-thread": {
                        "extra_instructions": ["Use the configured support route."]
                    }
                },
                "template_overrides_json": {"description": "Project-specific support intake flow."},
                "response_mode": "raw",
            },
        )
    )
    listed = _operation_data(
        mcp_client.call_tool_structured(
            "workflowExtension.list",
            {"project_id": project_id},
        )
    )
    described = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.describe",
            {
                "project_id": project_id,
                "key": "communications.customer-feedback-intake",
                "plugin_slug": "communications",
            },
        )
    )

    assert missing["extension"] is None
    assert validation["valid"] is True
    assert upserted["workflow_key"] == "communications.customer-feedback-intake"
    assert upserted["template_overrides_json"]["description"] == (
        "Project-specific support intake flow."
    )
    assert listed["extensions"][0]["id"] == upserted["id"]
    assert described["project_extension"]["id"] == upserted["id"]
    assert described["spec"]["description"] == "Project-specific support intake flow."
    assert described["summary"]["project_extension_enabled"] is True

    disabled = _operation_data(
        mcp_client.call_tool_structured(
            "workflowExtension.upsert",
            {
                "project_id": project_id,
                "workflow_key": "communications.customer-feedback-intake",
                "plugin_slug": "communications",
                "enabled": False,
                "response_mode": "compact",
            },
        )
    )
    disabled_validation = _operation_data(
        mcp_client.call_tool_structured(
            "workflowExtension.validate",
            {
                "project_id": project_id,
                "workflow_key": "communications.customer-feedback-intake",
                "plugin_slug": "communications",
                "metadata_json": {"owner": "still-disabled"},
            },
        )
    )
    disabled_patched = _operation_data(
        mcp_client.call_tool_structured(
            "workflowExtension.upsert",
            {
                "project_id": project_id,
                "workflow_key": "communications.customer-feedback-intake",
                "plugin_slug": "communications",
                "metadata_json": {"owner": "still-disabled"},
                "response_mode": "compact",
            },
        )
    )
    after_disabled_patch = _operation_data(
        mcp_client.call_tool_structured(
            "workflowExtension.get",
            {
                "project_id": project_id,
                "workflow_key": "communications.customer-feedback-intake",
            },
        )
    )
    invalid_clear = _operation_data(
        mcp_client.call_tool_structured(
            "workflowExtension.validate",
            {
                "project_id": project_id,
                "workflow_key": "communications.customer-feedback-intake",
                "plugin_slug": "communications",
                "update_mode": "replace",
                "clear_fields_json": ["guardrails_json"],
            },
        )
    )

    assert disabled["enabled"] is False
    assert disabled_validation["valid"] is True
    assert disabled_patched["enabled"] is False
    assert "metadata_json" in disabled_patched["changed_fields"]
    assert "enabled" in disabled_patched["preserved_fields"]
    assert after_disabled_patch["extension"]["metadata_json"] == {"owner": "still-disabled"}
    assert invalid_clear["valid"] is False
    assert invalid_clear["errors"][0]["code"] == "clear_fields_requires_merge"

    deleted = _operation_data(
        mcp_client.call_tool_structured(
            "workflowExtension.delete",
            {
                "project_id": project_id,
                "workflow_key": "communications.customer-feedback-intake",
            },
        )
    )
    after_delete = _operation_data(
        mcp_client.call_tool_structured(
            "workflowExtension.get",
            {
                "project_id": project_id,
                "workflow_key": "communications.customer-feedback-intake",
            },
        )
    )
    assert deleted["deleted"]["id"] == upserted["id"]
    assert after_delete["extension"] is None


def test_workflow_template_writes_are_project_setup_operations(
    mcp_client: MCPClient,
    seeded_project: dict,
) -> None:
    project_id = seeded_project["data"]["id"]

    for tool_name, arguments in [
        (
            "workflowTemplate.save",
            {"project_id": project_id, "template_json": _template_json()},
        ),
        (
            "workflowTemplate.fork",
            {
                "project_id": project_id,
                "key": "core.project-memory-review",
                "new_key": "company.project-memory-review",
            },
        ),
    ]:
        saved = mcp_client.call_tool_structured(tool_name, arguments)
        assert saved["project_id"] == project_id
        assert saved["data"]["summary"]["source"] == "project"


def test_marketing_campaign_production_template_validates_and_describes(
    mcp_client: MCPClient,
) -> None:
    validation = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.validate",
            {"key": "marketing.campaign-production"},
        )
    )
    described = _operation_data(
        mcp_client.call_tool_structured(
            "workflowTemplate.describe",
            {"key": "marketing.campaign-production", "plugin_slug": "marketing"},
        )
    )

    assert validation["valid"] is True
    assert validation["template"]["key"] == "marketing.campaign-production"

    spec = described["spec"]
    assert [item["id"] for item in spec["steps"]] == [
        "intake-brief",
        "setup-workspace",
        "plan-campaign",
        "produce-media",
        "build-landing-pages",
        "visual-signoff",
        "build-gallery",
        "closeout",
    ]
    assert {item["agent_preset_ref"] for item in spec["agent_requirements"]} == {
        "marketing.campaign.brief-analyst",
        "marketing.campaign.creative-director",
        "marketing.campaign.media-producer",
        "marketing.campaign.landing-page-builder",
        "marketing.campaign.visual-signoff-reviewer",
        "branding.voice-reviewer",
    }
    assert spec["skill_preset_requirements"][0]["skill_preset_ref"] == (
        "marketing.campaign-production-orchestrator"
    )
    media_request = next(item for item in spec["inputs"] if item["key"] == "media_request")
    assert media_request["required"] is True
    gates = {gate["key"]: gate for gate in spec["approval_gates"]}
    assert gates["plan_confirmation"]["required_when"] == "always"
    produce_media = next(step for step in spec["steps"] if step["id"] == "produce-media")
    assert "plan_confirmation" in produce_media["approval_refs"]
    assert produce_media["action_refs"] == [
        "image_generate",
        "image_edit",
        "google_video_generate",
        "byteplus_video_generate",
        "alibaba_video_generate",
        "kling_video_generate",
        "xai_video_generate",
    ]
    actions = {contract["action"] for contract in spec["action_contracts"]}
    assert actions == {
        "image.generate",
        "image.edit",
        "google.video.generate",
        "byteplus.video.generate",
        "alibaba.video.generate",
        "kling.video.generate",
        "xai.video.generate",
    }
    shared_resources = {contract["resource"] for contract in spec["resource_contracts"]}
    assert {"creative", "landing-page", "campaign-brief", "campaign-evidence"} <= shared_resources
