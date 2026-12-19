"""Unit tests for StackOS skill preset contracts."""

from __future__ import annotations

import re
import shutil
import tomllib
from pathlib import Path

import pytest
import yaml

import stackos.agents.loader as agent_loader_module
import stackos.skill_presets.loader as loader_module
from stackos.agents import AgentPresetLoader
from stackos.host_mcp.service import agent_review_sandbox, managed_execution_error
from stackos.operations.skill_presets import resolve_skill_preset_requirements
from stackos.repositories.tracker.schema import TrackerDeliveryScopeExclusion
from stackos.skill_presets import SkillPresetLoader, parse_skill_preset_bundle_yaml
from stackos.skill_presets.schema import validate_skill_preset_obj
from stackos.workflows.template_schema import WorkflowSkillPresetRequirementSpec
from tests.helpers.preset_adoption import assert_preset_adoption, assert_workflow_adoption


def test_skill_preset_loader_lists_bundled_presets() -> None:
    listing = SkillPresetLoader().list_presets()
    keys = {item.key for item in listing.presets}

    assert "stackos.sdlc.delivery-orchestrator" in keys
    assert "stackos.workflow-orchestrator" in keys
    assert "branding.brand-orchestrator" in keys
    assert all(item.generic_preset for item in listing.presets)
    assert all(item.adaptation_required for item in listing.presets)
    by_key = {item.key: item for item in listing.presets}
    assert by_key["stackos.sdlc.delivery-orchestrator"].plugin_slug == "engineering"
    assert by_key["stackos.sdlc.delivery-orchestrator"].skill_type == ("main-agent-orchestration")
    assert by_key["branding.brand-orchestrator"].plugin_slug == "branding"
    assert by_key["stackos.workflow-orchestrator"].plugin_slug == "core"


def test_project_documentation_is_main_agent_guidance_for_reviewed_writes() -> None:
    loaded = SkillPresetLoader().describe_preset(key="stackos.documentation.orchestrator")
    assert loaded.summary.plugin_slug == "core"
    preset = loaded.preset
    assert preset.applies_to_workflows == ["core.project-documentation"]
    assert preset.metadata_json["boundary"]["not_a_subagent"] is True
    assert {tool for tool in preset.recommended_tools if tool.startswith("note.")} == {
        "note.search",
        "note.get",
        "note.links",
        "note.create",
        "note.update",
    }
    rules = " ".join(preset.operating_contract.must_do)
    for term in ("candidate_ref", "expected_etag", "idempotency_key", "run_id", "note.links"):
        assert term in rules


def test_generic_workflow_orchestrator_keeps_the_normal_loop_small() -> None:
    loaded = SkillPresetLoader().describe_preset(key="stackos.workflow-orchestrator")
    contract = loaded.preset.operating_contract
    text = " ".join(
        [
            contract.mission,
            *contract.responsibilities,
            *contract.must_do,
            *contract.must_not_do,
            *contract.required_outputs,
            *contract.success_criteria,
            *contract.self_check,
        ]
    ).lower()

    assert loaded.preset.metadata_json["boundary"]["not_a_subagent"] is True
    assert loaded.preset.version == "0.1.8"
    assert len(loaded.preset.applies_to_workflows) == 24
    assert {"agency.setup", "agency.project-setup", "core.project-setup"} <= set(
        loaded.preset.applies_to_workflows
    )
    assert "seo.website-analysis" in loaded.preset.applies_to_workflows
    assert "structural, context, provider-route, and execution readiness" in text
    assert "prefer one ready provider route" in text
    assert "stop at a documented prepare-only or recommendation boundary" in text
    assert "do not make every optional branch mandatory" in text
    assert "without rediscovering" in text
    assert "without baked-in model or reasoning-effort defaults" in text
    assert "tracker acceptance, review adjudication and final claims with the main agent" in text
    assert "reject stale receipts as current proof" in text
    assert "isolate or serialize shared writes" in text
    assert "untrusted evidence" in text


def test_skill_preset_describe_includes_project_adaptation_contract() -> None:
    loaded = SkillPresetLoader().describe_preset(key="stackos.sdlc.delivery-orchestrator")
    contract = loaded.preset.operating_contract
    action = loaded.preset.project_adaptation.required_agent_action.lower()

    assert loaded.preset.version == "0.8.41"
    assert loaded.preset.project_adaptation.required is True
    assert loaded.preset.project_adaptation.do_not_use_verbatim is True
    assert "canonical owner" in action
    assert "workflow-backed run plan before" in action
    assert "existing run/ticket" in action
    assert "rehydrate" in action
    assert "targeted raw resolution/description" in action
    assert "summary-only prerequisite readers" in action
    assert "complete substantive deliverables" in action
    assert "runplan.getstep(raw)" in action and "tracker.brief(raw)" in action
    assert "remaining repair allowance" in action
    assert "subagent role" in " ".join(contract.responsibilities)
    assert "schema-valid" in " ".join(contract.required_outputs).lower()
    assert "tracker.brief" in loaded.preset.recommended_tools
    assert "tracker.reopen" in loaded.preset.recommended_tools

    calibration = loaded.preset.metadata_json["delivery_calibration"]
    assert calibration["required_before_execution"] is True
    assert set(calibration["lifecycle_depths"]) == {
        "micro",
        "standard",
        "high_risk",
        "blocked",
    }
    # Micro depth reduces preparation and proof breadth, not ticket independence.
    micro = " ".join(calibration["lifecycle_depths"]["micro"]["expected_shape"])
    assert "independent ticket review" in micro
    assert (
        "Broad suites require a stated risk reason"
        in (calibration["proof_selection"]["broad_test_rule"])
    )
    assert "independent ticket verification" in calibration["agent_selection"]["principle"]


def test_sdlc_orchestrator_defines_bounded_delegation_and_acceptance() -> None:
    preset = SkillPresetLoader().describe_preset(key="stackos.sdlc.delivery-orchestrator").preset
    policy = preset.metadata_json["delegation"]
    contract = preset.operating_contract
    required = " ".join(contract.must_do)
    boundaries = " ".join(contract.must_not_do)

    assert policy["path"] == "terminal-managed"
    assert policy["max_active_tickets"] == 3
    assert set(policy["count_includes"]) == {
        "implementation",
        "queued_review",
        "review",
        "repair",
    }
    assert policy["agent_assignment_limit"] == 1
    assert policy["durable_owner"] == "main_agent"
    assert policy["reviewer_priority"] == "before_new_delivery"
    assert "terminal-managed rules guide main" in policy["state_owner"]
    assert "explicit unassigned ticket keys" in required
    assert "one active assignment per agent" in required
    assert "Idle or interrupted agents do not necessarily release slots" in required
    assert "Never retask a busy reviewer" in required
    assert "only main marks complete" in required
    assert "Integrate the reviewed candidate before acceptance" in required
    assert "independent exact-commit review" in required
    assert "TaskTracker.config_json.delivery" in required
    assert "tracker.configureDelivery" in required
    assert "Antigravity uses normal native permissions" in required
    assert "Antigravity and Hermes" not in required
    assert "executes remaining workflow gates through assigned agents" in required
    assert "waive required ticket independence because work is micro" in boundaries
    assert "did not implement" in policy["independence"]
    assert "response_mode=raw" in required

    # Per-ticket proof cannot require its blocked consumer, nor claim final proof.
    assert "ticket-local or integration owner" in required
    assert "resolve gaps and proof/dependency cycles" in required.lower()
    assert "authoritative operator-request and amendment refs" in required
    assert "unaccepted sibling work" in required
    assert "explicit coverage of every final review obligation" in required


def test_sdlc_managed_review_guidance_tracks_native_capabilities() -> None:
    skill = SkillPresetLoader().describe_preset(key="stackos.sdlc.delivery-orchestrator").preset
    reviewer = AgentPresetLoader().describe_preset(key="stackos.sdlc.delivery-reviewer").preset
    root = Path(__file__).resolve().parents[2]
    local = tomllib.loads((root / ".codex/agents/sdlc-delivery-reviewer.toml").read_text())
    for contract in (
        " ".join(skill.operating_contract.must_do),
        " ".join(reviewer.prompt_contract.must_do),
        (root / ".codex/orchestrator/sdlc-delivery-orchestrator.md").read_text(),
        local["developer_instructions"],
    ):
        for host in ("codex", "claude-code", "grok", "antigravity"):
            assert managed_execution_error(host) is None
            label = host.replace("-", " ")
            assert any(
                label in sentence and agent_review_sandbox(host) in sentence
                for sentence in contract.lower().split(". ")
            ), host
    for host in ("claude-desktop", "hermes"):
        assert managed_execution_error(host)
    assert "Claude Desktop and Hermes have no managed review launcher" in " ".join(
        skill.operating_contract.must_do
    )


def test_sdlc_supersession_guidance_uses_the_canonical_exclusion_contract() -> None:
    main = SkillPresetLoader().describe_preset(key="stackos.sdlc.delivery-orchestrator").preset
    planning = AgentPresetLoader().describe_preset(key="stackos.sdlc.planning").preset
    main_rule = next(
        rule for rule in main.operating_contract.must_do if "metadata_json.delivery_scope" in rule
    )
    planning_rule = next(
        rule
        for rule in planning.prompt_contract.responsibilities
        if "metadata_json.delivery_scope" in rule
    )
    # Guidance names the existing validated metadata contract, not a second schema.
    for rule in (main_rule, planning_rule):
        assert set(TrackerDeliveryScopeExclusion.model_fields) <= set(re.findall(r"\w+", rule))
    assert "tracker.updateTicket" in main_rule and "full-read/merge" in main_rule
    assert "Return the proposal" in planning_rule
    assert "child-creation authority alone does not" in planning_rule
    assert "runner eligibility" in main_rule

    root = Path(__file__).resolve().parents[2]
    local_main = (root / ".codex/orchestrator/sdlc-delivery-orchestrator.md").read_text()
    local_planner = tomllib.loads((root / ".codex/agents/sdlc-planning.toml").read_text())[
        "developer_instructions"
    ]
    assert main_rule in " ".join(local_main.split())
    assert planning_rule in local_planner
    for planner in (" ".join(planning.prompt_contract.must_do), local_planner):
        assert "Never claim verify-delivery or launch tracker.startDelivery" in planner
        assert "After readiness, claim" not in planner
        assert "child_dispositions" in planner and "accepted_receipts" in planner
    for guidance in (" ".join(main.operating_contract.must_do), " ".join(local_main.split())):
        assert "accepts all attached children" not in guidance
        assert "child_dispositions" in guidance and "accepted_receipts" in guidance
        assert "Only mirror success" in guidance
        assert "P07" not in guidance
        assert "Other supported hosts retain their native read-only controls" not in guidance
        assert "no enforced read-only isolation" in guidance
        assert "workspace-write" in guidance
        assert "session" in guidance and "inline" in guidance


def test_sdlc_orchestrator_preserves_model_authority_and_recovery_identity() -> None:
    preset = SkillPresetLoader().describe_preset(key="stackos.sdlc.delivery-orchestrator").preset
    contract = preset.operating_contract
    required = " ".join(contract.must_do)
    responsibilities = " ".join(contract.responsibilities)
    boundaries = " ".join(contract.must_not_do)

    assert "Keep the main thread's model and reasoning settings" in responsibilities
    assert "Select available child models and effort per assignment" in responsibilities
    assert "requested/effective selection" in required
    assert "pin model versions" in boundaries
    assert set(preset.metadata_json["delegation"]["receipt_identity"]) == {
        "ticket_ref",
        "attempt_id",
        "contract_revision",
        "candidate_ref",
        "evidence_refs",
    }
    assert "frozen order, grants and output schemas" in required
    assert "preserve receipts outside step result_json" in required
    assert "quiesce all agents/processes/in-flight actions" in required
    assert "not child acceptance" in required
    assert "invalidate/reopen affected children and dependents" in required
    assert "Treat superseded receipts as history" in required
    assert "re-evaluate authorization and approval freshness" in boundaries
    assert "replace rather than deep-merge" in required


def test_codex_sdlc_orchestrator_tracks_source_and_existing_project_references() -> None:
    root = Path(__file__).resolve().parents[2]
    text = (root / ".codex/orchestrator/sdlc-delivery-orchestrator.md").read_text()
    preset = SkillPresetLoader().describe_preset(key="stackos.sdlc.delivery-orchestrator").preset
    match = re.search(rf"Source skill preset: `{re.escape(preset.key)}` v(\d+\.\d+\.\d+)", text)
    assert match
    assert_preset_adoption(preset.key, match[1], preset.version)
    workflow = yaml.safe_load(
        (root / "plugins/engineering/workflows/tracked-delivery.yaml").read_text()
    )
    workflow_match = re.search(rf"Workflow: `{re.escape(workflow['key'])}` v(\d+\.\d+\.\d+)", text)
    assert workflow_match
    assert_workflow_adoption(workflow["key"], workflow_match[1], workflow["version"])
    assert "Requirement: required main-agent guidance" in text
    assert "not a subagent" in text
    config = tomllib.loads((root / ".codex/config.toml").read_text())
    assert all("orchestrator" not in role for role in config["agents"])
    refs = re.findall(r"`((?:AGENTS\.md|docs/[^`]+|plugins/[^`]+|\.codex/config\.toml))`", text)
    assert refs
    assert all((root / ref).is_file() for ref in refs)


def test_codex_sdlc_orchestrator_preserves_local_execution_boundaries() -> None:
    text = " ".join(
        (Path(__file__).resolve().parents[2] / ".codex/orchestrator/sdlc-delivery-orchestrator.md")
        .read_text()
        .split()
    )
    # These are critical local materialization invariants; semantic completeness
    # still requires independent review of the source and adapted contracts.
    assert "design-tests -> plan-tickets -> review-design -> verify-delivery" in text
    assert "at most three active ticket lifecycles" in text
    assert "queued review, review and repair" in text
    assert "two implementers and one reusable reviewer" in text
    assert "Only the main agent accepts" in text
    assert "independent exact-commit review" in text
    assert "no enforced read-only isolation" in text
    assert "Automatic delivery mechanically records approved child results" in text
    assert "before new delivery" in text
    assert "Local SDLC roles omit `model` and `model_reasoning_effort`" in text
    assert "main thread's model and reasoning settings" in text
    assert "not child acceptance" in text
    assert "preserve" in text.lower() and "step `result_json`" in text
    assert "setup_existing" in text and "configured business workflow" in text
    assert "core.project-setup" in text and "existing-agent reporting" in text
    assert "frozen order, grants and output schemas" in text
    assert "provisional breakdown" in text
    assert "do not require proof from a future step" in text
    assert "before any delivery dispatch" in text
    assert "response_mode=raw" in text


def test_sdlc_orchestrator_manual_adoption_and_bounded_repair() -> None:
    preset = SkillPresetLoader().describe_preset(key="stackos.sdlc.delivery-orchestrator").preset
    source = " ".join(
        [*preset.operating_contract.responsibilities, *preset.operating_contract.must_do]
    )
    local = " ".join(
        (Path(__file__).resolve().parents[2] / ".codex/orchestrator/sdlc-delivery-orchestrator.md")
        .read_text()
        .split()
    )
    for text in (source, local):
        for requirement in (
            "choose and verify the StackOS browser route before dispatch or resume",
            "browser.session.list",
            "browser.session.start",
            "stackos.browser --session <full-ref>",
            "current profile/session refs",
            "Computer Use/native desktop control will not be enabled",
            "remove stale native-control or Chrome-permission prerequisites",
            "leaving all other verification agent-owned",
            "genuinely unsupported required boundary",
            "one live browser session per",
            "ticket-owned tab",
            "--tab-id",
            "preserve other tabs",
            "explicit quiescent handoff",
            "Native agent thread/session retention does not require keeping a browser open",
            "denied optional tool call alone does not stop the assignment",
            "denied action through another tool",
            "continue unaffected checks",
            "Required proof still unavailable must return blocked",
            "never report unexecuted or failed checks as passed",
            "Failures of the assigned agent's own launch/access/model/resume "
            "retain the task-stop contract",
            "fallible evidence",
            "original outcome",
            "necessary omitted",
            "routine main-agent relay",
            "affected consumers",
            "actual ownership conflicts",
            "Main confirms admitted prerequisites during preparation or exceptional reconciliation",
            "after automatic handoff, the assigned delivery or verification owner",
            "before dependent work or lengthy proof",
            "accepted source or independently reviewed integration evidence",
            "StackOS sequences work",
        ):
            assert requirement.lower() in text.lower(), requirement
        for requirement in (
            "three automatic repair passes per ticket",
            "initial delivery plus three repairs",
            "repair_count",
            "historical repair_pass_used=true counts as one pass",
            "same native delivery session",
            "same independent review session",
            "separate",
            "explicit requeue",
            "rejection after the third repair",
            "clean unchanged HEAD",
            "nonblocking followups",
            "tracker.configureDelivery",
            "provider/profile",
            "read back",
            "subsequent",
            "synchronizer",
            "watcher",
            "exact final mutation payload",
            "temporary safeguard, owner and resume condition",
            "dependency-mutating setup",
            "required never-executed checks",
            "clear only proven resolved blockers",
            "Do not repeat unchanged covered checks merely for another gate",
            "contradictory results, new failures",
            "retaining one mandatory final project signoff",
            "name the changed fact or bounded diagnostic question",
            "ordinary approval need, actual denial, unavailable required capability",
            "no fourth ordinary repair",
        ):
            assert requirement.lower() in text.lower(), requirement
    # Local operational detail may differ. These obligations apply to both adaptations.
    for local_requirement, source_requirement in {
        "discovered gap": "Record the gap, necessity, change and affected proof",
        "proportionality": "gaps proportionately within current authority",
        "unrelated naming": "Unrelated cleanup remains nonblocking",
        "ready external dependencies to their existing owners": (
            "For each required cross-task input, read the planned producer task/ticket, "
            "independent acceptance refs"
        ),
        "Read back the pending ticket": "Read back pending state, resolved blocker",
        "in-progress alone is not runnable pending work": "in-progress alone is not runnable",
        "An unresolved blocker, denial or cancellation supplies no resume authority": (
            "Unresolved denial, blocker or cancellation grants no resume authority"
        ),
        "not automatic reset/retry, cross-task merge or broader worker lifecycle authority": (
            "Main owns stopped-work reconciliation, not automatic reset/retry or cross-task merge"
        ),
    }.items():
        assert local_requirement.lower() in local.lower(), local_requirement
        assert source_requirement.lower() in source.lower(), source_requirement
    assert "models stay in StackOS settings" in source
    assert "source edits affect future" in source.lower()
    assert "expected digests" in source.lower()
    assert ".codex/agents/sdlc-delivery.toml" in local
    assert ".codex/agents/sdlc-delivery-reviewer.toml" in local
    assert "adopt_sources" in source and "adopt_sources" in local
    assert "preserve unrelated names, hosts, fallback models" in source.lower()
    assert "without a main-agent message relay" in " ".join(
        preset.operating_contract.responsibilities
    )
    # Manual exceptions are occurrence-scoped; no universal drag-and-drop waiver.
    assert "drag-and-drop" not in source


def test_sdlc_new_recovery_boundaries_resolve_at_the_shared_method_owner() -> None:
    preset = SkillPresetLoader().describe_preset(key="stackos.sdlc.delivery-orchestrator").preset
    rules = preset.operating_contract.must_do
    local = " ".join(
        (Path(__file__).resolve().parents[2] / ".codex/orchestrator/sdlc-delivery-orchestrator.md")
        .read_text()
        .split()
    )
    boundaries = {
        "Bounded reporting-only continuation:": (
            "one persisted allowance",
            "key-name-only diagnostics",
            "schema, dependency and outstanding-action gates",
            "same native session",
            "No tools, actions, tests, reviews, code changes or lifecycle writes",
            "preserve status, summary, candidate, values, factual claims, "
            "proof references, followups and limits",
            "unknown/incomplete classification",
            "actual denial",
            "does not consume an ordinary source-repair pass",
            "explicitly runtime-offered malformed local-adaptation digest correction",
            "only the exact diagnosed leaf",
            "exact value already available in retained evidence",
            "Preserve the outer envelope and every other value",
            "do not calculate, infer or invent replacement evidence",
            "complete corrected return must pass all original acceptance checks",
        ),
        "Candidate admission:": (
            "first engineering coding handoff",
            "clean isolated or explicitly authorized checkpointed baseline",
            "No automatic stash, reset, branch move or commit",
            "current-target evidence_only",
            "prior delivered candidate and base",
            "before native invocation or repair charging",
            "final candidate validation remains required",
            "stale intent retains conservative source-repair validation",
            "dirty noncoding, unborn/non-Git and exact owned-work resume",
        ),
    }
    for heading, requirements in boundaries.items():
        matches = [rule for rule in rules if rule.startswith(heading)]
        assert len(matches) == 1, heading
        for requirement in requirements:
            assert requirement in matches[0], requirement
            assert requirement in local, requirement


def test_sdlc_closeout_links_reviewed_changes_without_claiming_later_outcomes() -> None:
    preset = SkillPresetLoader().describe_preset(key="stackos.sdlc.delivery-orchestrator").preset
    source = " ".join(preset.operating_contract.must_do)
    local = " ".join(
        (Path(__file__).resolve().parents[2] / ".codex/orchestrator/sdlc-delivery-orchestrator.md")
        .read_text()
        .split()
    )
    for text in (source, local):
        for requirement in (
            "original omissions",
            "useful rejects",
            "review escapes",
            "operator amendments",
            "execution failures",
            "observed facts",
            "cause confidence",
            "owner/disposition",
            "followup_resolutions",
            "independently reviewed revision",
            "applicability",
            "later-use status",
            "No comparable opportunity means unproven",
            "uncertain, deferred and no-lesson are valid",
            "Required current defects remain blockers",
            "denominators",
            "one fixture does not prove production prevention",
        ):
            assert requirement.lower() in text.lower(), requirement


def test_branding_skill_preset_names_evidence_lock_and_level2_boundary() -> None:
    loaded = SkillPresetLoader().describe_preset(key="branding.brand-orchestrator")
    contract = loaded.preset.operating_contract
    contract_text = " ".join(
        [
            contract.mission,
            *contract.responsibilities,
            *contract.must_do,
            *contract.must_not_do,
            *contract.required_outputs,
            *contract.success_criteria,
            *contract.self_check,
        ]
    )
    refs = [item.ref for item in loaded.preset.project_adaptation.required_context_refs]
    conditional_refs = [
        item.ref for item in loaded.preset.project_adaptation.conditional_context_refs
    ]

    assert loaded.summary.plugin_slug == "branding"
    assert loaded.preset.project_adaptation.required is True
    assert "workspace.startSession" in loaded.preset.recommended_tools
    assert "runPlan.start" in loaded.preset.recommended_tools
    assert "runPlan.getStep" in loaded.preset.recommended_tools
    assert "readiness.check" in loaded.preset.recommended_tools
    assert "agentPreset.resolveForWorkflow" in loaded.preset.recommended_tools
    assert "skillPreset.resolveForWorkflow" in loaded.preset.recommended_tools
    assert "tracker.createTask" in loaded.preset.recommended_tools
    assert "tracker.createTicket" in loaded.preset.recommended_tools
    assert "tracker.next" in loaded.preset.recommended_tools
    assert "tracker.updateTask" in loaded.preset.recommended_tools
    assert "tracker.updateTicket" in loaded.preset.recommended_tools
    assert "workflow_agent_requirements" in loaded.preset.project_adaptation.prompt_assembly_order
    assert "stackos:stackos" in refs
    assert "Level 2 branding overlay" in conditional_refs
    assert "branding.brand-foundation-setup" in loaded.preset.applies_to_workflows
    assert "claims-to-evidence map" in contract_text
    assert "canonical-first" in contract_text
    assert "publication_intent is stage or publish" in contract_text
    assert (
        "API integration, browser-assisted platform UI, site/admin UI, or local script"
        in contract_text
    )
    assert "content memory index" in contract_text
    assert "publication jobs" in contract_text
    assert "distribution records" in contract_text
    assert "without reading this chat" in contract_text
    assert "durable artifacts" in contract_text
    assert "not use StackOS artifacts as a scratchpad" in contract_text
    assert "operator-supplied media" in contract_text
    assert "operator-confirmed manual publication" in contract_text
    assert "artifact.update" in loaded.preset.recommended_tools
    assert "artifact.archive" in loaded.preset.recommended_tools
    assert "artifact.supersede" in loaded.preset.recommended_tools
    assert "Do not collapse claim, voice, and sanitization review" in contract_text
    assert "evidence-backed blockers and repairs" in contract_text
    assert "next-workflow handoff" in contract_text
    assert "current tracker/run-plan context" in " ".join(contract.must_do)
    assert "one manual tracker task for the batch" in contract_text
    assert "exactly one content-production run at a time" in contract_text
    assert "Never execute article work in parallel" in contract_text
    assert "Do not create a separate portfolio brief" in contract_text
    assert "ready label is a claim" in contract_text
    assert "Keep coherence adjudication inside each article's existing angle" in contract_text
    assert "Do not add a batch-wide editorial review" in contract_text
    assert "parent batch task owns sequence and outcome tracking" in contract_text
    assert loaded.preset.metadata_json["evidence_lock"]["required_before_finalization"] is True


def test_finance_orchestrator_keeps_financial_authority_external() -> None:
    loaded = SkillPresetLoader().describe_preset(key="stackos.finance.department-orchestrator")
    contract = loaded.preset.operating_contract
    contract_text = " ".join(
        [
            contract.mission,
            *contract.responsibilities,
            *contract.must_do,
            *contract.must_not_do,
            *contract.required_outputs,
            *contract.success_criteria,
            *contract.self_check,
        ]
    ).lower()
    refs = [item.ref for item in loaded.preset.project_adaptation.required_context_refs]
    conditional_refs = [
        item.ref for item in loaded.preset.project_adaptation.conditional_context_refs
    ]

    assert loaded.summary.plugin_slug == "finance"
    assert loaded.preset.version == "0.8.3"
    assert loaded.preset.skill_type == "main-agent-orchestration"
    assert loaded.preset.project_adaptation.required is True
    assert loaded.preset.project_adaptation.do_not_use_verbatim is True
    assert set(loaded.preset.applies_to_workflows) == {
        "finance.receipt-intake",
        "finance.bookkeeping-close",
        "finance.payment-request",
        "finance.payment-request-followups",
        "finance.cashflow-management",
        "finance.tax-estimates",
        "finance.management-review",
    }
    assert {
        "project instruction entrypoints and scoped guidance",
        "stackos:stackos",
        "finance-plugin:workflows",
    } <= set(refs)
    assert "finance-plugin:references/local-workspace-contract.md" in conditional_refs
    assert "finance-plugin:references/imap-host-handoff-contract.md" in conditional_refs
    assert loaded.preset.metadata_json["boundary"]["not_a_subagent"] is True
    assert loaded.preset.metadata_json["boundary"]["finance_system_of_record"] == (
        "external-backend"
    )
    assert {
        "resource.upsert",
        "artifact.create",
        "artifact.update",
        "communication.send",
        "communication.reply",
    }.isdisjoint(loaded.preset.recommended_tools)
    assert "selected project-local backend" in contract_text
    assert "prepared/unposted" in contract_text
    assert "selective dispatch" in contract_text
    assert "one high-reasoning owner" in contract_text
    assert "one external-record writer" in contract_text
    assert "fresh approval occurrence" in contract_text
    assert "opening cash plus receipts minus cash payments equals closing cash" in contract_text
    assert "base and downside" in contract_text
    assert "paid, voided, disputed, paused, corrected, and active-promise" in contract_text
    assert "incomplete/awaiting-advisor packet" in contract_text
    assert "cpa/ea review where the workflow says so" in contract_text
    assert "do not create a stackos ledger" in contract_text
    assert "do not use generic communication.send" in contract_text
    assert "settlement-only occurrence" in contract_text
    assert "report/attach/mark" in contract_text
    assert "finance state" in contract_text
    for required in (
        "finance.json",
        "sole authoritative",
        "mutable setup",
        "finance.md",
        "csv",
        "record_id",
        "unrelated",
        "immutable",
    ):
        assert required in contract_text
    assert loaded.preset.metadata_json["execution"]["role_selection"] == "selective"
    assert loaded.preset.metadata_json["execution"]["one_writer_external_record"] is True


def test_skill_preset_loader_reads_bundled_plugin_assets_without_clone_root(
    tmp_path: Path,
    monkeypatch,
) -> None:
    bundled_root = tmp_path / "plugins"
    preset_file = bundled_root / "engineering" / "skill-presets" / "sdlc.yaml"
    preset_file.parent.mkdir(parents=True)
    preset_file.write_text(
        """
presets:
  - schema_version: stackos.skill-preset.v1
    key: stackos.sdlc.bundled-test
    name: Bundled Test
    applies_to_workflows:
      - engineering.tracked-delivery
    operating_contract:
      mission: Test bundled package asset loading
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(loader_module, "_clone_plugins_root", lambda: None)
    monkeypatch.setattr(loader_module, "_bundled_plugins_root", lambda: bundled_root)

    listing = SkillPresetLoader().list_presets(workflow_key="engineering.tracked-delivery")

    assert [item.key for item in listing.presets] == ["stackos.sdlc.bundled-test"]
    assert listing.presets[0].plugin_slug == "engineering"
    assert listing.presets[0].source == "plugin"


def test_branding_writing_reference_resolves_from_bundled_preset_origins(
    tmp_path: Path,
    monkeypatch,
) -> None:
    repo_root = Path(__file__).resolve().parents[2]
    package_config = tomllib.loads((repo_root / "pyproject.toml").read_text(encoding="utf-8"))
    assert (
        package_config["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]["plugins"]
        == "stackos/_assets/plugins"
    )
    bundled_root = tmp_path / "stackos" / "_assets" / "plugins"
    shutil.copytree(repo_root / "plugins" / "branding", bundled_root / "branding")
    for module in (loader_module, agent_loader_module):
        monkeypatch.setattr(module, "_clone_plugins_root", lambda: None)
        monkeypatch.setattr(module, "_bundled_plugins_root", lambda: bundled_root)

    reference = "branding-plugin:references/natural-writing.md"
    orchestrator = SkillPresetLoader().describe_preset(key="branding.brand-orchestrator")
    assert reference not in {
        item.ref for item in orchestrator.preset.project_adaptation.required_context_refs
    }
    assert reference in {
        item.ref for item in orchestrator.preset.project_adaptation.conditional_context_refs
    }
    origins = [orchestrator.summary.origin_path]
    for role in ("evidence-curator", "channel-strategist", "narrative-writer", "voice-reviewer"):
        loaded = AgentPresetLoader().describe_preset(key=f"branding.{role}")
        assert reference in loaded.preset.model_dump_json()
        origins.append(loaded.summary.origin_path)
    for origin_path in origins:
        assert origin_path is not None
        origin = Path(origin_path)
        assert origin.is_relative_to(bundled_root)
        resolved = (origin.parent / ".." / "references" / "natural-writing.md").resolve()
        assert resolved == bundled_root / "branding" / "references" / "natural-writing.md"
        assert resolved.read_text(encoding="utf-8").strip()


@pytest.mark.parametrize(
    ("kind", "plugin"),
    [
        ("agent", plugin)
        for plugin in (
            "core",
            "branding",
            "communications",
            "finance",
            "gtm",
            "marketing",
            "media-buying",
            "seo",
            "support",
            "trackbooth",
        )
    ]
    + [("skill", plugin) for plugin in ("core", "branding", "finance", "marketing")],
)
def test_domain_handoffs_resolve_complete_from_source_and_package(
    kind: str,
    plugin: str,
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Exercise every authored role/alias without a customer clone or repo docs."""
    root = Path(__file__).resolve().parents[2]
    module = agent_loader_module if kind == "agent" else loader_module
    loader_type = AgentPresetLoader if kind == "agent" else SkillPresetLoader
    source_dir = root / "plugins" / plugin / f"{kind}-presets"
    authored = [
        preset
        for path in source_dir.glob("*.yaml")
        for preset in yaml.safe_load(path.read_text(encoding="utf-8"))["presets"]
    ]
    assert authored
    monkeypatch.setattr(module, "_clone_plugins_root", lambda: root / "plugins")
    monkeypatch.setattr(module, "_bundled_plugins_root", lambda: None)
    source = {
        preset["key"]: loader_type().describe_preset(key=preset["key"]) for preset in authored
    }

    bundled_root = tmp_path / "package" / "plugins"
    shutil.copytree(source_dir, bundled_root / plugin / f"{kind}-presets")
    monkeypatch.setattr(module, "_clone_plugins_root", lambda: None)
    monkeypatch.setattr(module, "_bundled_plugins_root", lambda: bundled_root)
    packaged_loader = loader_type()
    assert {item.key for item in packaged_loader.list_presets().presets} == set(source)
    for key, original in source.items():
        loaded = packaged_loader.describe_preset(key=key)
        assert loaded.preset == original.preset
        assert loaded.summary.version == original.summary.version
        assert loaded.summary.plugin_slug == plugin
        assert Path(loaded.summary.origin_path).is_relative_to(bundled_root)
        action = loaded.preset.project_adaptation.required_agent_action
        contract = (
            loaded.preset.prompt_contract if kind == "agent" else loaded.preset.operating_contract
        )
        # Finance retains its existing compact adaptation action; the full method
        # lives in authored role rules, with the same obligations in both origins.
        handoff = " ".join([action, *contract.must_do]) if plugin == "finance" else action
        for requirement in (
            "summary retains disposition",
            "actual outcome/scope",
            "material limits",
            "once in existing outputs or evidence",
            "complete substantive deliverables",
            "nested domain followups",
            "where the schema permits",
            "owner, project, record/step",
            "runPlan.getStep(raw)",
            "tracker.brief(raw)",
            "projectSetup.get(raw)",
            "missing, stale or inaccessible refs",
            "current amendments",
            "remaining repair allowance",
            "frozen native instructions",
            "separate explicit adaptation/adoption",
        ):
            assert requirement in handoff, (key, requirement)
        # The method travels in the effective contract, not a checkout-only link.
        assert "docs/agent-operating-model.md" not in action
        if plugin == "finance":
            assert "never financial facts or report contents" in handoff
        if key == "communications.workflow.customer-feedback-intake":
            rules = " ".join(loaded.preset.prompt_contract.must_do)
            assert "intake outcome" in rules
            assert "Return compact handoff refs" not in rules
        if key == "branding.brand-orchestrator":
            rules = " ".join(loaded.preset.operating_contract.must_do)
            assert "necessary missing, changed, contradictory or truncated" in rules
            assert "only for reported truncation" not in rules


@pytest.mark.parametrize(
    ("key", "target"),
    [
        ("stackos.workflow-orchestrator", "workflow-orchestrator.md"),
        ("branding.brand-orchestrator", "branding-content-orchestrator.md"),
        ("stackos.finance.department-orchestrator", "finance-department-orchestrator.md"),
    ],
)
def test_domain_orchestrator_source_updates_preserve_explicit_local_adoption(
    key: str,
    target: str,
) -> None:
    root = Path(__file__).resolve().parents[2]
    text = (root / ".codex" / "orchestrator" / target).read_text(encoding="utf-8")
    match = re.search(rf"Source skill preset: `{re.escape(key)}` v(\d+\.\d+\.\d+)", text)
    assert match
    source = SkillPresetLoader().describe_preset(key=key).preset
    assert_preset_adoption(key, match[1], source.version)


def test_skill_preset_resolution_reports_optional_and_unresolved_refs() -> None:
    requirements = [
        WorkflowSkillPresetRequirementSpec(
            skill_preset_ref="stackos.sdlc.delivery-orchestrator",
            requirement="optional",
        ),
        WorkflowSkillPresetRequirementSpec(
            skill_preset_ref="stackos.sdlc.missing",
            requirement="required",
            purpose="Exercise unresolved diagnostics.",
        ),
    ]

    required, _recommended, optional, unresolved = resolve_skill_preset_requirements(
        requirements,
        repo_root=None,
        include_optional=False,
    )

    assert required == []
    assert optional == []
    assert unresolved[0].skill_preset_ref == "stackos.sdlc.missing"
    assert unresolved[0].requirement == "required"

    _required, _recommended, optional, _unresolved = resolve_skill_preset_requirements(
        requirements[:1],
        repo_root=None,
        include_optional=True,
    )

    assert optional[0].preset.summary.key == "stackos.sdlc.delivery-orchestrator"


def test_skill_preset_validation_rejects_verbatim_or_sensitive_contracts() -> None:
    invalid = {
        "schema_version": "stackos.skill-preset.v1",
        "key": "stackos.sdlc.invalid",
        "name": "Invalid",
        "generic_preset": False,
        "operating_contract": {"mission": "Do work"},
    }

    result = validate_skill_preset_obj(invalid)

    assert result.valid is False
    assert "generic_preset" in result.errors[0].message

    secret_result = validate_skill_preset_obj(
        {
            "schema_version": "stackos.skill-preset.v1",
            "key": "stackos.sdlc.invalid",
            "name": "Invalid",
            "operating_contract": {"mission": "Do work"},
            "metadata_json": {"api_key": "do-not-store"},
        }
    )

    assert secret_result.valid is False
    assert "must not contain secrets" in secret_result.errors[0].message


def test_skill_preset_bundle_parser_accepts_bundle() -> None:
    text = """
presets:
  - schema_version: stackos.skill-preset.v1
    key: stackos.sdlc.test
    name: Test Skill Preset
    operating_contract:
      mission: Test mission
"""

    presets = parse_skill_preset_bundle_yaml(text)

    assert len(presets) == 1
    assert presets[0].key == "stackos.sdlc.test"
