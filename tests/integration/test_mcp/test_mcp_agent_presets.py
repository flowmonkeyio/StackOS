"""MCP tests for StackOS agent preset tools."""

from __future__ import annotations

import pytest

from .conftest import MCPClient


@pytest.mark.parametrize(
    "operation,key,kind",
    [
        ("skillPreset.list", "stackos.sdlc.delivery-orchestrator", "skill_type"),
        ("agentPreset.list", "stackos.sdlc.delivery", "role_class"),
    ],
)
def test_default_preset_listing_keeps_workflow_candidates(
    mcp_client: MCPClient, operation: str, key: str, kind: str
) -> None:
    request = {"workflow_key": "engineering.tracked-delivery"}
    compact = mcp_client.call_tool_structured(operation, request)["data"]
    raw = mcp_client.call_tool_structured(operation, {**request, "response_mode": "raw"})
    assert compact["presets_count"] == len(raw["presets"]) > 0
    assert compact["presets_truncated"] is False
    assert compact["include_shadowed"] is False
    candidate = next(item for item in compact["presets"] if item["key"] == key)
    source = next(item for item in raw["presets"] if item["key"] == key)
    for field in (kind, "version", "source", "plugin_slug", "applies_to_workflows"):
        assert candidate[field] == source[field]
    assert candidate["adaptation_required"] is True


def test_default_preset_inventory_reports_limits_and_precedence(mcp_client: MCPClient) -> None:
    listing = mcp_client.call_tool_structured("agentPreset.list", {"include_shadowed": True})
    compact = listing["data"]
    assert compact["include_shadowed"] is True
    assert all("precedence" in item for item in compact["presets"])
    assert compact["presets_count"] > len(compact["presets"])
    assert compact["presets_truncated"] is True
    assert "agentPreset.list" in compact["presets_recovery"]
    assert "response_mode=raw" in compact["presets_recovery"]


def test_default_workflow_resolution_marks_incomplete_preset_instructions(
    mcp_client: MCPClient,
) -> None:
    resolved = mcp_client.call_tool_structured(
        "agentPreset.resolveForWorkflow", {"workflow_key": "engineering.tracked-delivery"}
    )["data"]
    agents = resolved["required_agents"] + resolved["recommended_agents"]
    planning = next(item for item in agents if item["preset"]["key"] == "stackos.sdlc.planning")
    skill = resolved["required_skill_presets"][0]
    for packet, tool in ((planning, "agentPreset.describe"), (skill, "skillPreset.describe")):
        key = packet["preset"]["key"]
        description = mcp_client.call_tool_structured(tool, {"key": key})["data"]
        for bounded in (packet, description):
            assert bounded["preset_truncated"] is True
            assert tool in bounded["preset_recovery"]
            assert key in bounded["preset_recovery"]
            assert "response_mode=raw" in bounded["preset_recovery"]
        full = mcp_client.call_tool_structured(tool, {"key": key, "response_mode": "raw"})
        assert "preset_truncated" not in full
        if packet is planning:
            assert packet["project_adaptation"] != full["project_adaptation"]
        else:
            contract = full["preset"]["preset"]["operating_contract"]
            assert len(packet["preset"]["must_do"]) < len(contract["must_do"])


@pytest.mark.parametrize(
    "operation,arguments,groups",
    [
        ("agentPreset.describe", {"key": "stackos.sdlc.delivery"}, []),
        ("skillPreset.describe", {"key": "stackos.sdlc.delivery-orchestrator"}, []),
        (
            "agentPreset.resolveForWorkflow",
            {"workflow_key": "engineering.tracked-delivery", "plugin_slug": "engineering"},
            ["required_agents", "recommended_agents", "required_skill_presets"],
        ),
        (
            "skillPreset.resolveForWorkflow",
            {"workflow_key": "engineering.tracked-delivery", "plugin_slug": "engineering"},
            ["required_skill_presets"],
        ),
    ],
)
def test_compact_preset_operations_preserve_actionable_adaptation(
    mcp_client: MCPClient, operation: str, arguments: dict, groups: list[str]
) -> None:
    raw = mcp_client.call_tool_structured(operation, {**arguments, "response_mode": "raw"})
    compact = mcp_client.call_tool_structured(operation, {**arguments, "response_mode": "compact"})
    assert compact["ok"] is True
    assert compact["operation"] == operation
    compact = compact["data"]
    pairs = [(raw, compact)]
    if groups:
        pairs = []
        for group in groups:
            assert len(raw[group]) == len(compact[group]) > 0
            pairs.extend(zip(raw[group], compact[group], strict=True))
    for full, bounded in pairs:
        expected = full["project_adaptation"]
        actual = bounded["project_adaptation"]
        assert actual["adaptation_status"] == expected["adaptation_status"] == "required"
        assert actual["adaptation_required"] is expected["adaptation_required"] is True
        assert actual["do_not_use_verbatim"] is True
        assert actual["instruction"] == expected["instruction"]
        assert expected["required_agent_action"].startswith(
            actual["required_agent_action"].removesuffix("...")
        )
        assert actual["prompt_assembly_order"] == expected["prompt_assembly_order"]
        for field in ("required_context_refs", "conditional_context_refs"):
            assert actual[field] == expected[field]
            assert actual[field]
            assert all(
                item["ref"] and item["purpose"] and item["required"] for item in actual[field]
            )
        assert all(item["when"] for item in actual["conditional_context_refs"])
        summary = full["preset"]["summary"]
        identity = bounded["preset"] if groups else bounded["preset"]["summary"]
        for field in ("key", "version", "source", "plugin_slug"):
            assert identity[field] == summary[field]
    # A compact read must leave the canonical response available without loss.
    assert mcp_client.call_tool_structured(operation, {**arguments, "response_mode": "raw"}) == raw


def test_engineering_compact_recovery_summary_keeps_automatic_caller_active(
    mcp_client: MCPClient,
) -> None:
    request = {"key": "engineering.tracked-delivery", "plugin_slug": "engineering"}
    raw = mcp_client.call_tool_structured(
        "workflowTemplate.describe", {**request, "response_mode": "raw"}
    )
    compact = mcp_client.call_tool_structured("workflowTemplate.describe", request)
    compact = compact.get("data", compact)
    recovery = compact["spec"]["experience"]["recovery"]
    # This summary reaches agents verbatim, independently of detailed policies.
    assert recovery == raw["spec"]["experience"]["recovery"]
    assert any(
        "terminal-managed" in item and "stop active assignments and their processes" in item
        for item in recovery
    )
    assert any(
        all(
            obligation in item
            for obligation in (
                "supported automatic correction",
                "finish checks",
                "other affected work",
                "caller active",
                "final tracker.reopen",
                "return repair",
                "do not wait for the caller to terminate",
            )
        )
        for item in recovery
    )


def test_agent_preset_tools_are_callable(mcp_client: MCPClient) -> None:
    listing = mcp_client.call_tool_structured(
        "agentPreset.list",
        {"workflow_key": "core.project-memory-review", "response_mode": "raw"},
    )
    described = mcp_client.call_tool_structured(
        "agentPreset.describe",
        {"key": "stackos.sdlc.planning", "response_mode": "raw"},
    )
    resolved = mcp_client.call_tool_structured(
        "agentPreset.resolveForWorkflow",
        {"workflow_key": "core.project-memory-review", "response_mode": "raw"},
    )
    engineering_resolved = mcp_client.call_tool_structured(
        "agentPreset.resolveForWorkflow",
        {
            "workflow_key": "engineering.tracked-delivery",
            "plugin_slug": "engineering",
            "response_mode": "raw",
        },
    )
    intake_resolved = mcp_client.call_tool_structured(
        "agentPreset.resolveForWorkflow",
        {
            "workflow_key": "communications.customer-feedback-intake",
            "plugin_slug": "communications",
            "response_mode": "raw",
        },
    )
    support_resolved = mcp_client.call_tool_structured(
        "agentPreset.resolveForWorkflow",
        {
            "workflow_key": "support.issue-investigation",
            "plugin_slug": "support",
            "response_mode": "raw",
        },
    )
    handoff_resolved = mcp_client.call_tool_structured(
        "agentPreset.resolveForWorkflow",
        {
            "workflow_key": "support.delivery-task-handoff",
            "plugin_slug": "support",
            "response_mode": "raw",
        },
    )
    skill_listing = mcp_client.call_tool_structured(
        "skillPreset.list",
        {"workflow_key": "engineering.tracked-delivery", "response_mode": "raw"},
    )
    skill_described = mcp_client.call_tool_structured(
        "skillPreset.describe",
        {"key": "stackos.sdlc.delivery-orchestrator", "response_mode": "raw"},
    )
    skill_resolved = mcp_client.call_tool_structured(
        "skillPreset.resolveForWorkflow",
        {
            "workflow_key": "engineering.tracked-delivery",
            "plugin_slug": "engineering",
            "response_mode": "raw",
        },
    )

    assert "stackos.workflow.project-memory-review" in {item["key"] for item in listing["presets"]}
    assert "stackos.sdlc.delivery-orchestrator" in {
        item["key"] for item in skill_listing["presets"]
    }
    assert skill_described["preset"]["summary"]["key"] == "stackos.sdlc.delivery-orchestrator"
    assert skill_described["preset"]["summary"]["plugin_slug"] == "engineering"
    assert skill_described["project_adaptation"]["adaptation_required"] is True
    assert skill_resolved["required_skill_presets"][0]["preset"]["summary"]["key"] == (
        "stackos.sdlc.delivery-orchestrator"
    )
    assert described["preset"]["summary"]["key"] == "stackos.sdlc.planning"
    assert described["preset"]["summary"]["plugin_slug"] == "engineering"
    planning_contract = described["preset"]["preset"]["prompt_contract"]
    assert "actual attachments and runner eligibility" in " ".join(
        planning_contract["responsibilities"]
    )
    planning_text = " ".join(planning_contract["must_do"])
    assert "attachment/provenance only" in planning_text
    assert "tracker.updateTicket" in planning_text
    planning_text = " ".join(
        [
            *planning_contract["responsibilities"],
            *planning_contract["must_do"],
            *planning_contract["handoff_outputs"],
            *planning_contract["success_criteria"],
            *planning_contract["self_check"],
        ]
    ).lower()
    assert "workflow-backed run plan before tracker.createtask" in planning_text
    assert "direct tracker tasks only" in planning_text
    assert "canonical workflow-backed task/run plan" in planning_text
    reviewer = mcp_client.call_tool_structured(
        "agentPreset.describe",
        {"key": "stackos.sdlc.delivery-reviewer", "response_mode": "raw"},
    )
    reviewer_contract = reviewer["preset"]["preset"]["prompt_contract"]
    assert "blocking findings" in " ".join(reviewer_contract["responsibilities"])
    assert "detached workflow spine" in " ".join(reviewer_contract["self_check"])
    assert described["project_adaptation"]["adaptation_required"] is True
    assert described["project_adaptation"]["do_not_use_verbatim"] is True
    assert "tracker" in described["project_adaptation"]["required_agent_action"].lower()
    assert resolved["workflow"]["key"] == "core.project-memory-review"
    assert resolved["required_agents"][0]["preset"]["summary"]["key"] == (
        "stackos.workflow.project-memory-review"
    )
    assert resolved["required_agents"][0]["preset"]["summary"]["plugin_slug"] == "core"
    assert resolved["recommended_agents"][0]["preset"]["summary"]["key"] == (
        "stackos.sdlc.planning"
    )
    assert resolved["skill_requirements"][0]["skill_ref"] == "stackos:stackos"
    assert "Workflow templates are inert" in " ".join(resolved["setup_guidance"])
    assert engineering_resolved["workflow"]["key"] == "engineering.tracked-delivery"
    assert engineering_resolved["optional_agents"] == []
    required_agent_keys = {
        agent["preset"]["summary"]["key"] for agent in engineering_resolved["required_agents"]
    }
    assert required_agent_keys == {
        "stackos.sdlc.requirements-flow-definer",
        "stackos.sdlc.planning",
        "stackos.sdlc.delivery",
        "stackos.sdlc.delivery-reviewer",
    }
    recommended_agent_keys = {
        agent["preset"]["summary"]["key"] for agent in engineering_resolved["recommended_agents"]
    }
    assert recommended_agent_keys == {
        "stackos.sdlc.codebase-explorer",
        "stackos.sdlc.architecture",
        "stackos.sdlc.test-designer",
    }
    engineering_skill_refs = {
        item["skill_ref"] for item in engineering_resolved["skill_requirements"]
    }
    assert engineering_skill_refs == {"stackos:stackos"}
    engineering_skill_preset_refs = {
        item["skill_preset_ref"] for item in engineering_resolved["skill_preset_requirements"]
    }
    assert engineering_skill_preset_refs == {"stackos.sdlc.delivery-orchestrator"}
    assert {
        item["preset"]["summary"]["key"] for item in engineering_resolved["required_skill_presets"]
    } == {"stackos.sdlc.delivery-orchestrator"}
    assert intake_resolved["workflow"]["key"] == "communications.customer-feedback-intake"
    intake_required_agent_keys = {
        agent["preset"]["summary"]["key"] for agent in intake_resolved["required_agents"]
    }
    assert intake_required_agent_keys == {
        "communications.workflow.customer-feedback-intake",
    }
    assert intake_resolved["skill_requirements"][0]["skill_ref"] == "stackos:stackos"

    assert support_resolved["workflow"]["key"] == "support.issue-investigation"
    support_required_agent_keys = {
        agent["preset"]["summary"]["key"] for agent in support_resolved["required_agents"]
    }
    assert support_required_agent_keys == {
        "support.workflow.issue-investigator",
    }
    support_recommended_agent_keys = {
        agent["preset"]["summary"]["key"] for agent in support_resolved["recommended_agents"]
    }
    assert support_recommended_agent_keys == {
        "stackos.sdlc.codebase-explorer",
    }
    assert support_resolved["skill_requirements"][0]["skill_ref"] == "stackos:stackos"

    assert handoff_resolved["workflow"]["key"] == "support.delivery-task-handoff"
    handoff_required_agent_keys = {
        agent["preset"]["summary"]["key"] for agent in handoff_resolved["required_agents"]
    }
    assert handoff_required_agent_keys == {
        "support.workflow.delivery-handoff",
    }
    handoff_recommended_agent_keys = {
        agent["preset"]["summary"]["key"] for agent in handoff_resolved["recommended_agents"]
    }
    assert handoff_recommended_agent_keys == {
        "stackos.sdlc.planning",
    }
    handoff_tool_text = " ".join(
        handoff_required_agent_keys
        | {
            tool
            for agent in handoff_resolved["required_agents"]
            for tool in agent["preset"]["preset"]["recommended_tools"]
        }
    )
    assert "action.execute" in handoff_tool_text


def test_engineering_compact_resolution_routes_to_current_delegation_contracts(
    mcp_client: MCPClient,
) -> None:
    request = {"workflow_key": "engineering.tracked-delivery", "plugin_slug": "engineering"}
    raw = mcp_client.call_tool_structured(
        "agentPreset.resolveForWorkflow", {**request, "response_mode": "raw"}
    )
    compact = mcp_client.call_tool_structured("agentPreset.resolveForWorkflow", request)
    compact = compact.get("data", compact)

    expected = {item["preset"]["summary"]["key"]: item for item in raw["required_agents"]}
    actual = {item["preset"]["key"]: item for item in compact["required_agents"]}
    raw_recommended = {item["preset"]["summary"]["key"]: item for item in raw["recommended_agents"]}
    compact_recommended = {item["preset"]["key"]: item for item in compact["recommended_agents"]}
    # Discovery can abbreviate long procedures, but the assigned role and its
    # first decision should be available before the targeted full-contract read.
    assert set(compact_recommended) == set(raw_recommended)
    for key, item in (actual | compact_recommended).items():
        contract = (expected | raw_recommended)[key]["preset"]["preset"]["prompt_contract"]
        assert item["preset"]["mission"] == contract["mission"], key
        assert item["preset"]["must_do"][0] == contract["must_do"][0], key
    assert (
        raw_recommended["stackos.sdlc.test-designer"]["preset"]["summary"]["version"]
        == compact_recommended["stackos.sdlc.test-designer"]["preset"]["version"]
        == "0.6.19"
    )
    expected_versions = {
        "stackos.sdlc.requirements-flow-definer": "0.6.13",
        "stackos.sdlc.planning": "0.7.35",
        "stackos.sdlc.delivery": "0.7.34",
        "stackos.sdlc.delivery-reviewer": "0.6.36",
    }
    assert set(actual) == set(expected) == set(expected_versions)
    for key, item in actual.items():
        assert (
            item["preset"]["version"]
            == expected[key]["preset"]["summary"]["version"]
            == expected_versions[key]
        )
        if key != "stackos.sdlc.requirements-flow-definer":
            described = mcp_client.call_tool_structured(
                "agentPreset.describe",
                {"key": key, "plugin_slug": "engineering", "response_mode": "raw"},
            )
            # Full resolution and targeted retrieval must carry the same current contract.
            assert described["preset"] == expected[key]["preset"]
        adaptation = item["project_adaptation"]
        full_adaptation = expected[key]["project_adaptation"]
        assert adaptation["adaptation_required"] is True
        assert "retrieve the raw/complete applicable preset contract" in adaptation["instruction"]
        assert adaptation["conditional_context_refs"] == full_adaptation["conditional_context_refs"]
        # Compact is navigation; long adaptation prose may require a raw read.
        assert full_adaptation["required_agent_action"].startswith(
            adaptation["required_agent_action"].removesuffix("...")
        )
        assert "assignment attempt" in full_adaptation["required_agent_action"]
        assert "stale, or contradictory inputs" in full_adaptation["required_agent_action"]
        assert "tracker.reopen" in full_adaptation["required_agent_action"]
        assert (
            "this receiving agent has actually read it" in full_adaptation["required_agent_action"]
        )
        assert (
            "Read changed or unknown applicable contracts fully"
            in full_adaptation["required_agent_action"]
        )
        assert "full-read/merge" not in full_adaptation["required_agent_action"]
        full_rules = expected[key]["preset"]["preset"]["prompt_contract"]["must_do"]
        has_correction = any("full-read/merge" in rule for rule in full_rules)
        assert has_correction == (
            key in {"stackos.sdlc.delivery", "stackos.sdlc.delivery-reviewer"}
        )
        if key in {"stackos.sdlc.delivery", "stackos.sdlc.delivery-reviewer"}:
            # These are recommendations for the bounded method, never controller grants.
            recommended = set(expected[key]["preset"]["preset"]["recommended_tools"])
            assert {"tracker.updateTicket", "tracker.reopen"} <= recommended
            assert {"tracker.pick", "runPlan.claimStep", "runPlan.recordStep"}.isdisjoint(
                recommended
            )
        assert (
            "terminal-managed engineering.tracked-delivery"
            in full_adaptation["required_agent_action"]
        )
        assert "tracker.startDelivery" in full_adaptation["required_agent_action"]
        assert (
            "Ordinary tickets require independent approval"
            in full_adaptation["required_agent_action"]
        )
        assert "workflow phase gates" in full_adaptation["required_agent_action"]
        assert item["preset"]["handoff_outputs"]
        assert (
            "sole writer of durable run/tracker state" in full_adaptation["required_agent_action"]
        )
        assert (
            "fallible evidence of the original operator outcome"
            in full_adaptation["required_agent_action"]
        )
        assert "without routine main-agent relay" in full_adaptation["required_agent_action"]

    delivery = actual["stackos.sdlc.delivery"]["preset"]
    assert "candidate-ready" in " ".join(delivery["must_do"])
    assert "ticket/attempt/contract IDs" in " ".join(delivery["handoff_outputs"])
    reviewer = actual["stackos.sdlc.delivery-reviewer"]["preset"]
    assert "every executable child" in " ".join(reviewer["must_do"])
    assert "pass/repair/blocked recommendation" in " ".join(reviewer["handoff_outputs"])
    full_reviewer = expected["stackos.sdlc.delivery-reviewer"]["preset"]["preset"][
        "prompt_contract"
    ]
    # Navigation bounds rule lists as well as prose; raw retains every rule.
    assert len(reviewer["must_do"]) == min(25, len(full_reviewer["must_do"]))
    for brief_rule, full_rule in zip(
        reviewer["must_do"], full_reviewer["must_do"][:25], strict=True
    ):
        assert full_rule.startswith(brief_rule.removesuffix("..."))
    for requirement in (
        "Run authorized relevant specs, integration checks",
        "business regression",
        "architecture gaps",
        "inaccurate wiring",
        "canonical ownership",
        "nonblocking followups",
        "when Git evidence is supplied",
        "Failed required specs reject; genuinely unavailable proof blocks",
        "three automatic repair passes per ticket",
        "repair_count",
        "rejection after the third repair",
        "completeness, ticket sizing and proportionality",
        "omitted checks",
    ):
        assert requirement in " ".join(full_reviewer["must_do"]), requirement
    full_delivery = expected["stackos.sdlc.delivery"]["preset"]["preset"]["prompt_contract"]
    assert "recording the gap" in " ".join(full_delivery["must_do"])
    assert "necessary and proportionate" in " ".join(full_delivery["must_do"])
    assert len(delivery["must_do"]) == min(25, len(full_delivery["must_do"]))
    for brief_rule, full_rule in zip(
        delivery["must_do"], full_delivery["must_do"][:25], strict=True
    ):
        assert full_rule.startswith(brief_rule.removesuffix("..."))
    assert "new descendant commit" in " ".join(full_delivery["must_do"])
    compact_skill_binding = compact["required_skill_presets"][0]
    compact_skill = compact_skill_binding["preset"]
    full_skill = raw["required_skill_presets"][0]["preset"]
    assert (
        compact_skill["key"] == full_skill["summary"]["key"] == "stackos.sdlc.delivery-orchestrator"
    )
    assert compact_skill["version"] == full_skill["summary"]["version"] == "0.8.46"
    full_instructions = full_skill["preset"]["operating_contract"]["must_do"]
    # Skill lists are bounded navigation; raw retains the full contract.
    assert len(compact_skill["must_do"]) == 25
    assert "require_child_review" in " ".join(compact_skill["must_do"])
    for brief_rule, full_rule in zip(compact_skill["must_do"], full_instructions[:25], strict=True):
        assert full_rule.startswith(brief_rule.removesuffix("..."))
    assert (
        "targeted raw resolution/description"
        in compact_skill_binding["project_adaptation"]["required_agent_action"]
    )
    described_skill = mcp_client.call_tool_structured(
        "skillPreset.describe",
        {
            "key": compact_skill["key"],
            "plugin_slug": request["plugin_slug"],
            "response_mode": "raw",
        },
    )
    assert described_skill["preset"] == full_skill
    observation = next(
        rule for rule in full_instructions if rule.startswith("Start routine observation")
    )
    assert "tracker.changed" in observation
    assert "no-change observations in the occurrence summary" in observation
    assert "Refresh relevant state before final claims" in observation
    # Adoption rules may fall beyond the compact list; targeted raw retrieval keeps them complete.
    for requirement in (
        "name the changed fact or bounded diagnostic question before another expensive gate",
        "Read back pending state, resolved blocker",
        "Registration alone grants no managed execution",
        "Only mirror success requires the complete frozen acceptance outputs",
        "Stop repeated mirror-only resets on unchanged candidate",
        "in-progress alone is not runnable",
        "retaining one mandatory final project signoff",
        "choose and verify the StackOS browser route before dispatch or resume",
        "leaving all other verification agent-owned",
        "Fresh Codex admission selects exact project source_ref bindings",
        "Adopt Codex source references explicitly",
        "tracker.configureDelivery adopt_sources preview/write with expected digests",
        "instruction-only saved-default adoption",
        "Preserve model and reasoning inheritance without guessing a host default",
        "separate saved delivery.main_agent preferences",
        "Source edits affect future Codex admissions, never active/historical snapshots "
        "or resumed sessions",
    ):
        assert requirement in " ".join(full_instructions), requirement
    # Later rules are deliberately outside the compact 25-rule navigation slice.
    # The raw read above must preserve the complete execution/repair contract.
    assert "three automatic repair passes per ticket" in " ".join(full_instructions)
    assert "repair_count" in " ".join(full_instructions)
    assert "rejection after the third repair" in " ".join(full_instructions)
    for instruction in (
        "exact final mutation payload",
        "temporary safeguard, owner and resume condition",
        "repair_count=3",
        "no fourth ordinary repair",
    ):
        assert instruction in " ".join(full_instructions)
    assert "Give concise ticket start/end" in " ".join(full_instructions)
    assert "followup_resolutions" in " ".join(full_instructions)
    assert "No comparable opportunity means unproven" in " ".join(full_instructions)


def test_branding_content_production_presets_resolve_end_to_end(
    mcp_client: MCPClient,
) -> None:
    resolved = mcp_client.call_tool_structured(
        "agentPreset.resolveForWorkflow",
        {
            "workflow_key": "branding.content-production",
            "plugin_slug": "branding",
            "response_mode": "raw",
        },
    )
    skill_resolved = mcp_client.call_tool_structured(
        "skillPreset.resolveForWorkflow",
        {
            "workflow_key": "branding.content-production",
            "plugin_slug": "branding",
            "response_mode": "raw",
        },
    )

    assert resolved["workflow"]["key"] == "branding.content-production"
    assert resolved["unresolved_requirements"] == []
    assert resolved["unresolved_skill_preset_requirements"] == []
    assert skill_resolved["unresolved_skill_preset_requirements"] == []
    required_agent_keys = {
        agent["preset"]["summary"]["key"] for agent in resolved["required_agents"]
    }
    assert required_agent_keys == {
        "branding.channel-strategist",
        "branding.narrative-writer",
        "branding.claim-auditor",
        "branding.voice-reviewer",
        "branding.sanitization-reviewer",
    }
    assert {agent["preset"]["summary"]["key"] for agent in resolved["recommended_agents"]} == {
        "branding.evidence-curator"
    }
    skill_preset = skill_resolved["required_skill_presets"][0]
    assert skill_preset["preset"]["summary"]["key"] == "branding.brand-orchestrator"
    assert skill_preset["applies_to_steps"] == [
        "interview-capture",
        "research-fact-collection",
        "angle-and-structure",
        "draft-canonical",
        "editorial-review",
        "sanitization-review",
        "produce-optional-images",
        "render-channel-packets",
        "finalize-and-record",
        "execute-publication",
    ]
    recommended_tools = set(skill_preset["preset"]["preset"]["recommended_tools"])
    assert {
        "workspace.startSession",
        "runPlan.start",
        "readiness.check",
        "agentPreset.resolveForWorkflow",
        "skillPreset.resolveForWorkflow",
    } <= recommended_tools


def test_agent_preset_compact_resolution_includes_usable_role_contracts(
    mcp_client: MCPClient,
) -> None:
    resolved = mcp_client.call_tool_structured(
        "agentPreset.resolveForWorkflow",
        {
            "workflow_key": "branding.brand-foundation-setup",
            "plugin_slug": "branding",
        },
    )
    resolved = resolved.get("data", resolved)

    required = resolved["required_agents"]
    assert {item["preset"]["key"] for item in required} == {
        "branding.profile-architect",
        "branding.voice-reviewer",
    }
    architect = next(
        item for item in required if item["preset"]["key"] == "branding.profile-architect"
    )
    assert architect["preset"]["mission"]
    assert architect["preset"]["handoff_outputs"]
    assert architect["preset"]["recommended_tools"]
    assert architect["project_adaptation"]["adaptation_required"] is True
    assert architect["project_adaptation"]["required_agent_action"]
    assert resolved["required_skill_presets"][0]["preset"]["key"] == ("branding.brand-orchestrator")
    assert "agent_requirements" not in resolved


def test_marketing_campaign_production_presets_resolve_end_to_end(
    mcp_client: MCPClient,
) -> None:
    resolved = mcp_client.call_tool_structured(
        "agentPreset.resolveForWorkflow",
        {
            "workflow_key": "marketing.campaign-production",
            "plugin_slug": "marketing",
            "response_mode": "raw",
        },
    )
    skill_resolved = mcp_client.call_tool_structured(
        "skillPreset.resolveForWorkflow",
        {
            "workflow_key": "marketing.campaign-production",
            "plugin_slug": "marketing",
            "response_mode": "raw",
        },
    )

    assert resolved["workflow"]["key"] == "marketing.campaign-production"
    required_agent_keys = {
        agent["preset"]["summary"]["key"] for agent in resolved["required_agents"]
    }
    assert required_agent_keys == {
        "marketing.campaign.brief-analyst",
        "marketing.campaign.creative-director",
        "marketing.campaign.media-producer",
        "marketing.campaign.landing-page-builder",
        "marketing.campaign.visual-signoff-reviewer",
    }
    assert resolved["unresolved_requirements"] == []
    assert resolved["unresolved_skill_preset_requirements"] == []
    assert all(
        agent["preset"]["summary"]["plugin_slug"] == "marketing"
        for agent in resolved["required_agents"]
    )

    assert skill_resolved["required_skill_presets"][0]["preset"]["summary"]["key"] == (
        "marketing.campaign-production-orchestrator"
    )
    assert skill_resolved["unresolved_skill_preset_requirements"] == []

    producer = mcp_client.call_tool_structured(
        "agentPreset.describe",
        {"key": "marketing.campaign.media-producer", "response_mode": "raw"},
    )
    producer_contract = producer["preset"]["preset"]["prompt_contract"]
    producer_text = " ".join(
        [
            *producer_contract["responsibilities"],
            *producer_contract["must_do"],
            *producer_contract["must_not_do"],
        ]
    ).lower()
    assert "preserve" in producer_text
    assert producer["project_adaptation"]["adaptation_required"] is True


def test_website_seo_analysis_presets_resolve_end_to_end(
    mcp_client: MCPClient,
) -> None:
    resolved = mcp_client.call_tool_structured(
        "agentPreset.resolveForWorkflow",
        {
            "workflow_key": "seo.website-analysis",
            "plugin_slug": "seo",
            "response_mode": "raw",
        },
    )

    assert resolved["workflow"]["key"] == "seo.website-analysis"
    assert {agent["preset"]["summary"]["key"] for agent in resolved["required_agents"]} == {
        "seo.workflow.website-analysis",
        "stackos.sdlc.delivery-reviewer",
    }
    website_agent = next(
        agent
        for agent in resolved["required_agents"]
        if agent["preset"]["summary"]["key"] == "seo.workflow.website-analysis"
    )
    assert website_agent["preset"]["summary"]["version"] == "0.5.3"
    assert resolved["required_skill_presets"][0]["preset"]["summary"]["key"] == (
        "stackos.workflow-orchestrator"
    )
    assert resolved["required_skill_presets"][0]["preset"]["summary"]["version"] == "0.1.8"
    assert resolved["unresolved_requirements"] == []
    assert resolved["unresolved_skill_preset_requirements"] == []


def test_agency_setup_presets_resolve_without_specialists(
    mcp_client: MCPClient,
) -> None:
    for workflow_key in ("agency.setup", "agency.project-setup"):
        raw = mcp_client.call_tool_structured(
            "agentPreset.resolveForWorkflow",
            {
                "workflow_key": workflow_key,
                "plugin_slug": "agency",
                "response_mode": "raw",
            },
        )
        compact = mcp_client.call_tool_structured(
            "agentPreset.resolveForWorkflow",
            {"workflow_key": workflow_key, "plugin_slug": "agency"},
        )
        compact = compact.get("data", compact)

        assert raw["workflow"]["key"] == workflow_key
        assert raw["required_agents"] == []
        assert raw["recommended_agents"] == []
        assert raw["optional_agents"] == []
        assert raw["unresolved_requirements"] == []
        assert raw["unresolved_skill_preset_requirements"] == []
        raw_summary = raw["required_skill_presets"][0]["preset"]["summary"]
        assert raw_summary["key"] == "stackos.workflow-orchestrator"
        assert raw_summary["version"] == "0.1.8"
        assert raw_summary["generic_preset"] is True
        assert raw_summary["adaptation_required"] is True
        assert compact["required_agents"] == []
        assert compact["recommended_agents"] == []
        assert compact["required_skill_presets"][0]["preset"]["key"] == (
            "stackos.workflow-orchestrator"
        )
        assert compact["required_skill_presets"][0]["preset"]["version"] == "0.1.8"


def test_finance_workflow_presets_resolve_end_to_end(mcp_client: MCPClient) -> None:
    expected_roles = {
        "finance.management-review": (
            {"stackos.finance.bookkeeping-preparer", "stackos.finance.control-reviewer"},
            {"stackos.finance.cashflow-preparer"},
        ),
        "finance.receipt-intake": (
            {"stackos.finance.receipt-operator"},
            {"stackos.finance.control-reviewer"},
        ),
        "finance.bookkeeping-close": (
            {"stackos.finance.bookkeeping-preparer"},
            {"stackos.finance.control-reviewer"},
        ),
        "finance.payment-request": (
            {
                "stackos.finance.billing-collections-operator",
                "stackos.finance.control-reviewer",
            },
            set(),
        ),
        "finance.payment-request-followups": (
            {
                "stackos.finance.billing-collections-operator",
                "stackos.finance.control-reviewer",
            },
            set(),
        ),
        "finance.cashflow-management": (
            {"stackos.finance.cashflow-preparer"},
            {"stackos.finance.control-reviewer"},
        ),
        "finance.tax-estimates": (
            {
                "stackos.finance.tax-preparer",
                "stackos.finance.control-reviewer",
            },
            set(),
        ),
    }

    for workflow_key, (required, recommended) in expected_roles.items():
        resolved = mcp_client.call_tool_structured(
            "agentPreset.resolveForWorkflow",
            {
                "workflow_key": workflow_key,
                "plugin_slug": "finance",
                "response_mode": "raw",
            },
        )

        assert resolved["workflow"]["key"] == workflow_key
        assert resolved["unresolved_requirements"] == []
        assert {
            agent["preset"]["summary"]["key"] for agent in resolved["required_agents"]
        } == required
        assert {
            agent["preset"]["summary"]["key"] for agent in resolved["recommended_agents"]
        } == recommended
        assert {item["skill_ref"] for item in resolved["skill_requirements"]} == {"stackos:stackos"}
        assert {
            item["preset"]["summary"]["key"] for item in resolved["required_skill_presets"]
        } == {"stackos.finance.department-orchestrator"}
        assert resolved["unresolved_skill_preset_requirements"] == []


def test_finance_operational_guidance_survives_compact_workflow_resolution(
    mcp_client: MCPClient,
) -> None:
    """Exercise the shipped MCP resolution, not a parallel guidance dispatcher."""
    for workflow in (
        "receipt-intake",
        "bookkeeping-close",
        "payment-request",
        "payment-request-followups",
        "cashflow-management",
        "tax-estimates",
        "management-review",
    ):
        request = {"workflow_key": f"finance.{workflow}", "plugin_slug": "finance"}
        raw = mcp_client.call_tool_structured(
            "agentPreset.resolveForWorkflow", {**request, "response_mode": "raw"}
        )
        compact = mcp_client.call_tool_structured("agentPreset.resolveForWorkflow", request)
        compact = compact.get("data", compact)
        raw_skill = raw["required_skill_presets"][0]
        compact_skill = compact["required_skill_presets"][0]
        assert compact_skill["preset"]["version"] == "0.8.3"
        assert compact_skill["project_adaptation"] == raw_skill["project_adaptation"]
        raw_rules = raw_skill["preset"]["preset"]["operating_contract"]["must_do"]
        compact_rules = compact_skill["preset"]["must_do"]
        assert compact_rules[:3] == raw_rules[:3]
        assert "summary retains disposition" in compact_rules[0]
        assert "never financial facts or report contents" in compact_rules[0]
        assert "runPlan.getStep(raw)" in compact_rules[1]
        assert "remaining repair allowance" in compact_rules[2]
        assert any("capability preflight" in item for item in compact_skill["preset"]["must_do"])
        conditional = {
            item["ref"]: item
            for item in compact_skill["project_adaptation"]["conditional_context_refs"]
        }
        assert "external business/tax profile" in conditional
        for group in ("required_agents", "recommended_agents"):
            expected = {item["preset"]["summary"]["key"]: item for item in raw[group]}
            assert {item["preset"]["key"] for item in compact[group]} == set(expected)
            for item in compact[group]:
                source = expected[item["preset"]["key"]]
                assert item["project_adaptation"] == source["project_adaptation"]
                raw_rules = source["preset"]["preset"]["prompt_contract"]["must_do"]
                assert item["preset"]["must_do"][:3] == raw_rules[:3]
                assert raw_rules[:3] == compact_rules[:3]
                assert item["preset"]["handoff_outputs"]
                assert "capability preflight" in item["project_adaptation"]["required_agent_action"]
                if item["preset"]["role_class"] == "review":
                    assert "action.execute" not in item["preset"]["recommended_tools"]
