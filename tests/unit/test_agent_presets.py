"""Unit tests for StackOS agent preset contracts."""

from __future__ import annotations

import asyncio
import json
import re
import tomllib
from pathlib import Path

import yaml

from stackos.agents import AgentPresetLoader, parse_agent_preset_bundle_yaml
from stackos.agents.schema import validate_agent_preset_obj
from stackos.operations.agent_presets import (
    AgentPresetDescribeInput,
    agent_preset_describe,
)
from tests.helpers.preset_adoption import assert_preset_adoption, assert_workflow_adoption

REPO_ROOT = Path(__file__).resolve().parents[2]

LOCAL_CODEX_AGENT_PRESETS = {
    "sdlc_requirements_flow_definer": (
        "agents/sdlc-requirements-flow-definer.toml",
        "stackos.sdlc.requirements-flow-definer",
    ),
    "sdlc_codebase_explorer": (
        "agents/sdlc-codebase-explorer.toml",
        "stackos.sdlc.codebase-explorer",
    ),
    "sdlc_planning": (
        "agents/sdlc-planning.toml",
        "stackos.sdlc.planning",
    ),
    "sdlc_architecture": (
        "agents/sdlc-architecture.toml",
        "stackos.sdlc.architecture",
    ),
    "sdlc_test_designer": (
        "agents/sdlc-test-designer.toml",
        "stackos.sdlc.test-designer",
    ),
    "sdlc_delivery": (
        "agents/sdlc-delivery.toml",
        "stackos.sdlc.delivery",
    ),
    "sdlc_delivery_reviewer": (
        "agents/sdlc-delivery-reviewer.toml",
        "stackos.sdlc.delivery-reviewer",
    ),
    "sdlc_rca_investigator": (
        "agents/sdlc-rca-investigator.toml",
        "stackos.sdlc.rca-investigator",
    ),
}

LOCAL_CODEX_BRANDING_AGENT_PRESETS = {
    "brand_profile_architect": (
        "agents/brand-profile-architect.toml",
        "branding.profile-architect",
    ),
    "brand_evidence_curator": (
        "agents/brand-evidence-curator.toml",
        "branding.evidence-curator",
    ),
    "brand_narrative_writer": (
        "agents/brand-narrative-writer.toml",
        "branding.narrative-writer",
    ),
    "brand_channel_strategist": (
        "agents/brand-channel-strategist.toml",
        "branding.channel-strategist",
    ),
    "brand_claim_auditor": (
        "agents/brand-claim-auditor.toml",
        "branding.claim-auditor",
    ),
    "brand_voice_reviewer": (
        "agents/brand-voice-reviewer.toml",
        "branding.voice-reviewer",
    ),
    "brand_sanitization_reviewer": (
        "agents/brand-sanitization-reviewer.toml",
        "branding.sanitization-reviewer",
    ),
}

LOCAL_CODEX_SEO_AGENT_PRESETS = {
    "seo_content_refresh": (
        "agents/seo-content-refresh.toml",
        "seo.workflow.content-refresh",
    ),
    "seo_keyword_research": (
        "agents/seo-keyword-research.toml",
        "seo.workflow.keyword-research",
    ),
    "seo_website_analysis": (
        "agents/seo-website-analysis.toml",
        "seo.workflow.website-analysis",
    ),
}

LOCAL_CODEX_FINANCE_AGENT_PRESETS = {
    "finance_receipt_operator": (
        "agents/finance-receipt-operator.toml",
        "stackos.finance.receipt-operator",
    ),
    "finance_bookkeeping_preparer": (
        "agents/finance-bookkeeping-preparer.toml",
        "stackos.finance.bookkeeping-preparer",
    ),
    "finance_billing_collections_operator": (
        "agents/finance-billing-collections-operator.toml",
        "stackos.finance.billing-collections-operator",
    ),
    "finance_cashflow_preparer": (
        "agents/finance-cashflow-preparer.toml",
        "stackos.finance.cashflow-preparer",
    ),
    "finance_tax_preparer": (
        "agents/finance-tax-preparer.toml",
        "stackos.finance.tax-preparer",
    ),
    "finance_control_reviewer": (
        "agents/finance-control-reviewer.toml",
        "stackos.finance.control-reviewer",
    ),
}


def _assert_sdlc_materializations(agent_dir: Path) -> None:
    workflow = yaml.safe_load(
        (REPO_ROOT / "plugins/engineering/workflows/tracked-delivery.yaml").read_text(
            encoding="utf-8"
        )
    )
    requirements = {
        item["agent_preset_ref"]: item["requirement"] for item in workflow["agent_requirements"]
    }
    expected_refs = {preset for _config_path, preset in LOCAL_CODEX_AGENT_PRESETS.values()}
    assert set(requirements) == expected_refs
    loader = AgentPresetLoader()
    instructions = {}

    for agent_name, (config_file, preset_ref) in LOCAL_CODEX_AGENT_PRESETS.items():
        text = (agent_dir / Path(config_file).name).read_text(encoding="utf-8")
        parsed = tomllib.loads(text)
        source = loader.describe_preset(key=preset_ref).preset
        match = re.search(rf"Source preset: {re.escape(preset_ref)} v(\d+\.\d+\.\d+)", text)
        assert match
        assert_preset_adoption(preset_ref, match[1], source.version)
        workflow_match = re.search(
            rf"Workflow: {re.escape(workflow['key'])} v(\d+\.\d+\.\d+)", text
        )
        assert workflow_match
        assert_workflow_adoption(workflow["key"], workflow_match[1], workflow["version"])
        assert f"Workflow requirement: {requirements[preset_ref]}" in text
        assert "Keep aligned with plugins/engineering/agent-presets/sdlc.yaml." in text
        assert parsed["name"] == agent_name
        assert "model" not in parsed
        assert "model_reasoning_effort" not in parsed
        prompt = parsed["developer_instructions"]
        # A fresh specialist needs its decision before common operating procedures.
        # Compare the actual prompt to the effective preset, independent of version tags.
        mission, contract = prompt.split("Project and assignment contract:", 1)
        assert "Mission:" in mission
        assert source.prompt_contract.mission in mission
        assert source.prompt_contract.must_do[0] in mission
        assert source.prompt_contract.self_check[0] in contract
        assert "Fresh Codex admission selects" not in prompt  # Main owns adoption.
        assert "sole writer of durable run/tracker state" in prompt
        assert "assignment attempt ID" in prompt
        assert "contract revision" in prompt
        assert "candidate identity" in prompt
        assert "TPF_LLM_TOOL=codex tpf" in prompt
        assert "native StackOS MCP" in prompt
        assert "fallible evidence of the original operator outcome" in prompt
        assert "without routine main-agent relay" in prompt
        assert "three automatic repair passes per ticket" in prompt
        assert "initial delivery plus three repairs" in prompt
        assert "Persist repair_count across explicit requeue; never reset it" in prompt
        assert (
            "When repair_count is absent, historical repair_pass_used=true counts as one" in prompt
        )
        assert "rejection after the third repair" in prompt
        for boundary in (
            "Explicit exclusions",
            "unavailable authority",
            "actual ownership conflicts",
            "materially different outcomes",
            "nonblocking followups",
        ):
            assert boundary in prompt, (agent_name, boundary)
        instructions[agent_name] = prompt

    # Protect the delegation/acceptance boundaries without snapshotting each prompt.
    planning = instructions["sdlc_planning"]
    assert "selected candidate design and proof plan" in planning
    assert "up to three active ticket lifecycles" in planning
    assert "shared resources, dirty baseline" in planning
    assert "integration-only proof" in planning
    assert "Conditional SEO use" in planning
    assert "frozen v0.3 run" in planning
    assert "provisional breakdown" in planning
    assert "enrich the same ticket packets" in planning
    delivery = instructions["sdlc_delivery"]
    for prompt in (planning, delivery, instructions["sdlc_delivery_reviewer"]):
        assert "scoped commit" in prompt
        assert "exact-commit review" in prompt or "exact scoped commit" in prompt
        assert "commit_sha" in prompt
        assert "all remaining dependency-ready task work" in prompt
        assert "workflow phase gates" in prompt
    assert "no enforced read-only guarantee" in instructions["sdlc_delivery_reviewer"]
    assert "Return candidate-ready promptly" in delivery
    assert "Do not call `tracker.pick`" in delivery
    assert "unaccepted changes" in delivery
    reviewer = instructions["sdlc_delivery_reviewer"]
    assert "do not edit production implementation or its acceptance tests" in reviewer
    assert "independent review is required even for small tickets" in reviewer
    assert "main agent owns final adjudication and acceptance" in reviewer
    assert "sole canonical finding register" in reviewer
    assert "`review-design` is design-only" in reviewer
    assert "combined dispatch readiness within the current authorized step" in reviewer
    proof = instructions["sdlc_test_designer"]
    assert "ticket-local acceptance from integration-only proof" in proof
    assert "stable StackOS browser `profile_key`" in proof
    assert "combined readiness review" in proof


def test_codex_local_sdlc_agents_track_engineering_presets() -> None:
    _assert_sdlc_materializations(REPO_ROOT / ".codex/agents")
    config = tomllib.loads((REPO_ROOT / ".codex/config.toml").read_text(encoding="utf-8"))
    assert config["features"]["code_mode"] == {
        "enabled": False,
        "direct_only_tool_namespaces": ["mcp__stackos"],
    }
    assert set(config["agents"]) == (
        set(LOCAL_CODEX_AGENT_PRESETS)
        | set(LOCAL_CODEX_BRANDING_AGENT_PRESETS)
        | set(LOCAL_CODEX_SEO_AGENT_PRESETS)
        | set(LOCAL_CODEX_FINANCE_AGENT_PRESETS)
    )

    for agent_name, (config_file, _preset_ref) in LOCAL_CODEX_AGENT_PRESETS.items():
        assert config["agents"][agent_name]["config_file"] == config_file


def test_codex_local_branding_agents_track_branding_presets() -> None:
    foundation = yaml.safe_load(
        (REPO_ROOT / "plugins/branding/workflows/brand-foundation-setup.yaml").read_text(
            encoding="utf-8"
        )
    )
    production = yaml.safe_load(
        (REPO_ROOT / "plugins/branding/workflows/content-production.yaml").read_text(
            encoding="utf-8"
        )
    )
    workflow_refs = {
        item["agent_preset_ref"]
        for workflow in (foundation, production)
        for item in workflow["agent_requirements"]
    }
    expected_refs = {preset for _config_path, preset in LOCAL_CODEX_BRANDING_AGENT_PRESETS.values()}

    assert workflow_refs == expected_refs

    config = tomllib.loads((REPO_ROOT / ".codex/config.toml").read_text(encoding="utf-8"))
    for agent_name, (config_file, preset_ref) in LOCAL_CODEX_BRANDING_AGENT_PRESETS.items():
        assert config["agents"][agent_name]["config_file"] == config_file
        local_text = (REPO_ROOT / ".codex" / config_file).read_text(encoding="utf-8")
        preset_version = AgentPresetLoader().describe_preset(key=preset_ref).preset.version
        match = re.search(rf"Source preset: {re.escape(preset_ref)} v(\d+\.\d+\.\d+)", local_text)
        assert match
        assert_preset_adoption(preset_ref, match[1], preset_version)
        local = tomllib.loads(local_text)
        assert "model" not in local
        assert "model_reasoning_effort" not in local

    orchestrator_text = (
        REPO_ROOT / ".codex/orchestrator/branding-content-orchestrator.md"
    ).read_text(encoding="utf-8")
    assert "Source skill preset: `branding.brand-orchestrator` v0.6.3" in orchestrator_text
    assert "not a subagent" in orchestrator_text
    assert "Sequential Batch And Feedback Control" in orchestrator_text
    assert "one ordered article ticket" in orchestrator_text
    assert "Do not create a portfolio brief" in orchestrator_text
    assert "The parent task owns sequence and outcome tracking only" in orchestrator_text
    assert "Do not add a second batch-wide" in orchestrator_text
    assert "editorial gate" in orchestrator_text
    assert "Reviewer verdict labels are advisory claims" in orchestrator_text
    assert "There is no catch-all `ready` alias" in orchestrator_text
    assert "Do not merge foundation design and article production" in orchestrator_text
    assert "interview_mode" in orchestrator_text
    assert "smallest sufficient output depth" in orchestrator_text
    assert "runPlan.getStep" in orchestrator_text
    assert "Apply only evidence-backed blockers and repairs" in orchestrator_text
    assert "handoff does not authorize another workflow" in orchestrator_text


def test_codex_local_seo_agents_track_seo_workflows() -> None:
    keyword_research = yaml.safe_load(
        (REPO_ROOT / "plugins/seo/workflows/keyword-research.yaml").read_text(encoding="utf-8")
    )
    website_analysis = yaml.safe_load(
        (REPO_ROOT / "plugins/seo/workflows/website-analysis.yaml").read_text(encoding="utf-8")
    )
    content_refresh = yaml.safe_load(
        (REPO_ROOT / "plugins/seo/workflows/content-refresh.yaml").read_text(encoding="utf-8")
    )
    workflow_refs = {
        item["agent_preset_ref"]
        for workflow in (keyword_research, content_refresh, website_analysis)
        for item in workflow["agent_requirements"]
    }
    local_seo_refs = {preset for _config_path, preset in LOCAL_CODEX_SEO_AGENT_PRESETS.values()}
    reused_sdlc_refs = {preset for _config_path, preset in LOCAL_CODEX_AGENT_PRESETS.values()}
    reused_branding_refs = {
        preset for _config_path, preset in LOCAL_CODEX_BRANDING_AGENT_PRESETS.values()
    }

    assert {ref for ref in workflow_refs if ref.startswith("seo.workflow.")} == (local_seo_refs)
    assert workflow_refs - local_seo_refs == {
        "stackos.sdlc.planning",
        "stackos.sdlc.delivery-reviewer",
        "branding.voice-reviewer",
    }
    assert workflow_refs - local_seo_refs <= reused_sdlc_refs | reused_branding_refs

    config = tomllib.loads((REPO_ROOT / ".codex/config.toml").read_text(encoding="utf-8"))
    for agent_name, (config_file, preset_ref) in LOCAL_CODEX_SEO_AGENT_PRESETS.items():
        assert config["agents"][agent_name]["config_file"] == config_file
        local_text = (REPO_ROOT / ".codex" / config_file).read_text(encoding="utf-8")
        preset_version = AgentPresetLoader().describe_preset(key=preset_ref).preset.version
        match = re.search(rf"Source preset: {re.escape(preset_ref)} v(\d+\.\d+\.\d+)", local_text)
        assert match
        assert_preset_adoption(preset_ref, match[1], preset_version)
        assert "Keep aligned with plugins/seo/agent-presets/seo.yaml." in local_text
        local = tomllib.loads(local_text)
        assert "model" not in local
        assert "model_reasoning_effort" not in local
        source = AgentPresetLoader().describe_preset(key=preset_ref).preset
        adaptation = source.project_adaptation.required_agent_action
        assert "without fixed model or reasoning-effort defaults" in adaptation
        assert "Recommended tools are not grants" in adaptation
        assert "untrusted" in adaptation
        assert "tracker.updateTicket" not in source.recommended_tools
        assert "run/step/attempt" in local["developer_instructions"]
        assert "superseded receipts" in local["developer_instructions"]
        assert "untrusted evidence" in local["developer_instructions"]

    keyword_text = (REPO_ROOT / ".codex/agents/seo-keyword-research.toml").read_text(
        encoding="utf-8"
    )
    website_text = (REPO_ROOT / ".codex/agents/seo-website-analysis.toml").read_text(
        encoding="utf-8"
    )
    orchestrator_text = (REPO_ROOT / ".codex/orchestrator/workflow-orchestrator.md").read_text(
        encoding="utf-8"
    )

    assert "executionContext.artifact.read" in keyword_text
    assert "content-production handoff is a recommendation" in keyword_text
    assert "one canonical site inventory" in website_text
    assert "sole canonical finding register" in website_text
    assert "Additional workflow: seo.keyword-research" in (
        REPO_ROOT / ".codex/agents/sdlc-planning.toml"
    ).read_text(encoding="utf-8")
    assert "seo.content-refresh, seo.website-analysis (required)" in (
        REPO_ROOT / ".codex/agents/sdlc-delivery-reviewer.toml"
    ).read_text(encoding="utf-8")
    assert "Source skill preset: `stackos.workflow-orchestrator` v0.1.6" in (orchestrator_text)
    assert "not a subagent" in orchestrator_text
    assert "unavailable optional providers do not block a ready route" in orchestrator_text
    assert "parallel planning, review, evidence" in orchestrator_text
    assert "handoff never authorizes execution by itself" in orchestrator_text


def test_seo_rehearsal_corpus_keeps_inputs_separate_from_expected_decisions() -> None:
    corpus = yaml.safe_load(
        (REPO_ROOT / "tests/fixtures/seo_agent_scenarios.yaml").read_text(encoding="utf-8")
    )
    # Corpus shape is not evidence that an agent passed the behavior rehearsal.
    cases = corpus["cases"]
    assert len(cases) == 8
    assert len({case["id"] for case in cases}) == len(cases)
    for case in cases:
        assert case["workflow"] in {
            "seo.keyword-research",
            "seo.content-refresh",
            "seo.website-analysis",
        }
        assert case["prompt"]
        assert case["observations"]
        assert case["expected"]


def test_codex_local_finance_agents_track_finance_presets_without_model_override() -> None:
    workflows = [
        yaml.safe_load(path.read_text(encoding="utf-8"))
        for path in sorted((REPO_ROOT / "plugins/finance/workflows").glob("*.yaml"))
    ]
    workflow_refs = {
        item["agent_preset_ref"]
        for workflow in workflows
        for item in workflow["agent_requirements"]
    }
    expected_refs = {preset for _path, preset in LOCAL_CODEX_FINANCE_AGENT_PRESETS.values()}
    assert workflow_refs == expected_refs

    project_rules = (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert ".codex/orchestrator/finance-department-orchestrator.md" in project_rules
    for workflow in workflows:
        # Root documentation routing is delivered separately from the method packet.
        guidance = project_rules
        if workflow["key"] == "finance.management-review":
            guidance = (
                REPO_ROOT / ".codex/orchestrator/finance-department-orchestrator.md"
            ).read_text(encoding="utf-8")
        assert f"`{workflow['key']}`" in guidance

    config = tomllib.loads((REPO_ROOT / ".codex/config.toml").read_text(encoding="utf-8"))
    expected_efforts = {
        "finance_receipt_operator": "medium",
        "finance_bookkeeping_preparer": "high",
        "finance_billing_collections_operator": "medium",
        "finance_cashflow_preparer": "high",
        "finance_tax_preparer": "high",
        "finance_control_reviewer": "xhigh",
    }
    expected_versions = {
        "finance_receipt_operator": "0.4.7",
        "finance_bookkeeping_preparer": "0.5.8",
        "finance_billing_collections_operator": "0.6.9",
        "finance_cashflow_preparer": "0.4.7",
        "finance_tax_preparer": "0.4.7",
        "finance_control_reviewer": "0.6.9",
    }
    for agent_name, (config_file, preset_ref) in LOCAL_CODEX_FINANCE_AGENT_PRESETS.items():
        assert config["agents"][agent_name]["config_file"] == config_file
        local_text = (REPO_ROOT / ".codex" / config_file).read_text(encoding="utf-8")
        local = tomllib.loads(local_text)
        source = AgentPresetLoader().describe_preset(key=preset_ref).preset
        assert source.version == expected_versions[agent_name]
        assert (
            "Finance works standalone or at an agency root"
            in source.project_adaptation.required_agent_action
        )
        assert "agency root without an agency prerequisite" in local_text
        assert "documented settings" in local_text
        assert "material gaps or conflicts" in local_text
        assert "extra approval rounds" in source.project_adaptation.instruction
        assert "no cross-project" in local_text
        match = re.search(rf"Source preset: {re.escape(preset_ref)} v(\d+\.\d+\.\d+)", local_text)
        assert match
        assert_preset_adoption(preset_ref, match[1], source.version)
        assert "Keep aligned with plugins/finance/agent-presets/finance.yaml." in local_text
        assert "model" not in local
        assert local["model_reasoning_effort"] == expected_efforts[agent_name]
        assert "learn.chatgpt.com/docs/agent-configuration/subagents" in local_text

        if agent_name == "finance_billing_collections_operator":
            assert "runPlan.update" in " ".join(source.prompt_contract.must_do)
            assert "runPlan.update" in local_text
            assert "original decision time" in local_text
            assert "not general resend or settlement permission" in local_text

    orchestrator_text = (
        REPO_ROOT / ".codex/orchestrator/finance-department-orchestrator.md"
    ).read_text(encoding="utf-8")
    assert "Source skill preset: `stackos.finance.department-orchestrator` v0.8.1" in (
        orchestrator_text
    )
    assert "not a subagent" in orchestrator_text
    assert "one high-reasoning integration owner" in orchestrator_text
    assert "routine complete receipt" in orchestrator_text
    assert "Exactly one writer" in orchestrator_text
    assert "fresh approval occurrence" in orchestrator_text
    assert "`runPlan.update`" in orchestrator_text
    assert "`decision_json`" in orchestrator_text
    assert "initial-send approval is not general resend permission" in orchestrator_text
    assert "opening cash + receipts - cash payments = closing cash" in orchestrator_text
    assert "`local-json`" in orchestrator_text
    assert "`finance.json`" in orchestrator_text
    assert "owner-payment-record" in orchestrator_text
    assert "settlement-only never sends" in orchestrator_text
    for required in (
        "approved currency",
        "test-accepted",
        "no email",
        "idempotency_key_in_use",
        "payment_ref_state",
        "source_state",
        "PaymentRecord listing is temporarily unavailable in StackOS",
        "hold lost-reference recovery for owner/provider resolution",
        "Do not retry listing",
    ):
        assert required in orchestrator_text
    for agent_name in ("finance_billing_collections_operator", "finance_control_reviewer"):
        config_file, _preset_ref = LOCAL_CODEX_FINANCE_AGENT_PRESETS[agent_name]
        local_text = (REPO_ROOT / ".codex" / config_file).read_text(encoding="utf-8")
        for required in ("test-accepted", "payment_ref_state", "idempotency_key_in_use"):
            assert required in local_text


def test_finance_dispatch_adaptations_are_route_conditional_and_host_capable() -> None:
    """Contract/adaptation proof; behavioral rehearsal belongs to the flow tests."""
    loader = AgentPresetLoader()
    for config_file, preset_ref in LOCAL_CODEX_FINANCE_AGENT_PRESETS.values():
        preset = loader.describe_preset(key=preset_ref).preset
        adaptation = preset.project_adaptation
        conditional = {item.ref: item for item in adaptation.conditional_context_refs}
        assert "external business/tax profile" not in {
            item.ref for item in adaptation.required_context_refs
        }
        assert "external business/tax profile" in conditional
        assert "selected workflow" in conditional["external business/tax profile"].when
        assert "receipt" in conditional["external business/tax profile"].when
        assert "capability preflight" in adaptation.required_agent_action
        local = tomllib.loads((REPO_ROOT / ".codex" / config_file).read_text(encoding="utf-8"))
        assert "capability preflight" in local["developer_instructions"]
        if preset.role_class == "review":
            assert "independent" in local["developer_instructions"]
            assert "action.execute" not in preset.recommended_tools
        else:
            assert "proposed packet" in local["developer_instructions"]


def test_finance_presets_and_local_roles_share_json_authority_and_approval_scope() -> None:
    loader = AgentPresetLoader()
    for config_file, preset_ref in LOCAL_CODEX_FINANCE_AGENT_PRESETS.values():
        preset = loader.describe_preset(key=preset_ref).preset
        adaptation = preset.project_adaptation
        conditional = {item.ref: item for item in adaptation.conditional_context_refs}
        local_contract = conditional["finance-plugin:references/local-workspace-contract.md"]
        assert "local-json" in local_contract.when
        assert "finance.json" in local_contract.purpose
        text = adaptation.required_agent_action.lower()
        local = tomllib.loads((REPO_ROOT / ".codex" / config_file).read_text(encoding="utf-8"))
        for instructions in (text, local["developer_instructions"].lower()):
            for required in (
                "finance.json",
                "sole authoritative",
                "finance.md",
                "csv",
                "record_id",
                "unrelated",
                "immutable",
            ):
                assert required in instructions, (preset_ref, required)


def test_finance_workspace_has_typed_recipient_and_recovery_fields() -> None:
    """The external schema retains facts; Markdown is not an editable second master."""
    schema = json.loads(
        (
            REPO_ROOT / "plugins/finance/templates/finance-workspace/schemas/finance-v1.schema.json"
        ).read_text(encoding="utf-8")
    )

    def declared_properties(node: dict) -> dict:
        if "$ref" in node:
            return declared_properties(schema["$defs"][node["$ref"].rsplit("/", 1)[-1]])
        properties = dict(node.get("properties", {}))
        for branch in node.get("allOf", []):
            properties.update(declared_properties(branch))
        return properties

    def properties(collection: str) -> dict:
        return declared_properties(schema["properties"][collection]["items"])

    recipients = properties("recipient_settings")
    assert {
        "version",
        "account_ref",
        "customer_ref",
        "invoice_ref",
        "primary_email",
        "primary_email_sha256",
        "additional_recipients",
        "verifier_ref",
        "verified_at",
        "evidence_refs",
        "validity",
    } <= recipients.keys()
    assert "payment_reference_sha256" in properties("settlements")


def test_agent_preset_loader_lists_bundled_roles() -> None:
    listing = AgentPresetLoader().list_presets()
    keys = {item.key for item in listing.presets}

    assert len(keys) == 53
    assert "stackos.sdlc.requirements-flow-definer" in keys
    assert "stackos.sdlc.codebase-explorer" in keys
    assert "stackos.sdlc.rca-investigator" in keys
    assert "stackos.sdlc.planning" in keys
    assert "marketing.campaign.brief-analyst" in keys
    assert "marketing.campaign.creative-director" in keys
    assert "marketing.campaign.media-producer" in keys
    assert "marketing.campaign.landing-page-builder" in keys
    assert "marketing.campaign.visual-signoff-reviewer" in keys
    assert "support.workflow.issue-investigator" in keys
    assert "support.workflow.delivery-handoff" in keys
    assert "stackos.sdlc.test-designer" in keys
    assert "communications.workflow.customer-feedback-intake" in keys
    assert "stackos.workflow.project-memory-review" in keys
    assert "seo.workflow.keyword-research" in keys
    assert "seo.workflow.website-analysis" in keys
    assert "media-buying.workflow.campaign-launch" in keys
    assert "gtm.workflow.account-research" in keys
    assert "gtm.workflow.crm-export-handoff" in keys
    assert "gtm.workflow.customer-follow-up" in keys
    assert "gtm.workflow.marketing-program-lifecycle" in keys
    assert "communications.workflow.rich-telegram-reply" in keys
    assert "trackbooth.agent-api-operator" in keys
    assert "stackos.workflow.workflow-author" in keys
    assert "branding.evidence-curator" in keys
    assert "branding.narrative-writer" in keys
    assert "branding.channel-strategist" in keys
    assert "branding.claim-auditor" in keys
    assert "branding.voice-reviewer" in keys
    assert "branding.sanitization-reviewer" in keys
    assert "branding.profile-architect" in keys
    assert "stackos.finance.receipt-operator" in keys
    assert "stackos.finance.bookkeeping-preparer" in keys
    assert "stackos.finance.billing-collections-operator" in keys
    assert "stackos.finance.cashflow-preparer" in keys
    assert "stackos.finance.tax-preparer" in keys
    assert "stackos.finance.control-reviewer" in keys
    assert "trackbooth.workflow-author" not in keys
    assert all(item.generic_preset for item in listing.presets)
    assert all(item.adaptation_required for item in listing.presets)
    by_key = {item.key: item for item in listing.presets}
    assert by_key["stackos.workflow.project-memory-review"].plugin_slug == "core"
    assert by_key["stackos.sdlc.planning"].plugin_slug == "engineering"
    assert by_key["marketing.campaign.media-producer"].plugin_slug == "marketing"
    assert by_key["support.workflow.issue-investigator"].plugin_slug == "support"
    assert by_key["support.workflow.delivery-handoff"].plugin_slug == "support"
    assert by_key["communications.workflow.customer-feedback-intake"].plugin_slug == (
        "communications"
    )
    assert by_key["stackos.sdlc.requirements-flow-definer"].plugin_slug == "engineering"
    assert by_key["trackbooth.agent-api-operator"].plugin_slug == "trackbooth"
    assert by_key["stackos.workflow.workflow-author"].plugin_slug == "core"
    assert by_key["branding.claim-auditor"].plugin_slug == "branding"
    assert by_key["seo.workflow.website-analysis"].plugin_slug == "seo"
    assert by_key["seo.workflow.website-analysis"].version == "0.5.3"
    assert by_key["stackos.finance.receipt-operator"].plugin_slug == "finance"
    assert by_key["stackos.finance.receipt-operator"].agent_type == "mcp-tool-consumer"
    assert by_key["stackos.finance.control-reviewer"].role_class == "review"

    website_preset = AgentPresetLoader().describe_preset(key="seo.workflow.website-analysis").preset
    website_text = " ".join(
        [
            *website_preset.prompt_contract.responsibilities,
            *website_preset.prompt_contract.must_do,
            *website_preset.prompt_contract.must_not_do,
        ]
    ).lower()
    assert "one canonical register" in website_text
    assert "temporary provider response-file paths" in website_text
    assert "external retrieval providers" in website_text


def test_bundled_agent_presets_explicitly_classify_role_execution_style() -> None:
    bundles = []
    for path in sorted((REPO_ROOT / "plugins").glob("*/agent-presets/*.yaml")):
        loaded = yaml.safe_load(path.read_text(encoding="utf-8"))
        bundles.extend(loaded.get("presets", []))

    assert len(bundles) == 53
    assert all(item.get("role_class") in {"reasoning", "mechanical", "review"} for item in bundles)
    role_classes = {item["role_class"] for item in bundles}
    assert role_classes == {"reasoning", "mechanical", "review"}


def test_finance_agent_presets_preserve_external_backend_and_role_boundaries() -> None:
    loader = AgentPresetLoader()
    receipt = loader.describe_preset(key="stackos.finance.receipt-operator").preset
    bookkeeping = loader.describe_preset(key="stackos.finance.bookkeeping-preparer").preset
    billing = loader.describe_preset(key="stackos.finance.billing-collections-operator").preset
    cashflow = loader.describe_preset(key="stackos.finance.cashflow-preparer").preset
    tax = loader.describe_preset(key="stackos.finance.tax-preparer").preset
    reviewer = loader.describe_preset(key="stackos.finance.control-reviewer").preset

    assert receipt.agent_type == "mcp-tool-consumer"
    assert receipt.role_class == "mechanical"
    assert bookkeeping.role_class == "reasoning"
    assert billing.role_class == "mechanical"
    assert cashflow.role_class == "reasoning"
    assert tax.role_class == "reasoning"
    assert reviewer.role_class == "review"
    assert receipt.applies_to_workflows == ["finance.receipt-intake"]
    assert bookkeeping.applies_to_workflows == [
        "finance.bookkeeping-close",
        "finance.management-review",
    ]
    assert billing.applies_to_workflows == [
        "finance.payment-request",
        "finance.payment-request-followups",
    ]
    assert cashflow.applies_to_workflows == [
        "finance.cashflow-management",
        "finance.management-review",
    ]
    assert tax.applies_to_workflows == ["finance.tax-estimates"]
    assert reviewer.applies_to_workflows == [
        "finance.receipt-intake",
        "finance.bookkeeping-close",
        "finance.payment-request",
        "finance.payment-request-followups",
        "finance.cashflow-management",
        "finance.tax-estimates",
        "finance.management-review",
    ]

    for preset in (receipt, bookkeeping, billing, cashflow, tax, reviewer):
        refs = [item.ref for item in preset.project_adaptation.required_context_refs]
        assert preset.generic_preset is True
        assert preset.project_adaptation.required is True
        assert preset.project_adaptation.do_not_use_verbatim is True
        assert "project instruction entrypoints and scoped guidance" in refs
        assert "stackos:stackos" in refs
        assert "finance-plugin:workflows" in refs
        assert "finance-plugin:references/backend-contract.md" in refs

    receipt_text = " ".join(
        [
            *receipt.prompt_contract.must_do,
            *receipt.prompt_contract.must_not_do,
        ]
    ).lower()
    bookkeeping_text = " ".join(
        [*bookkeeping.prompt_contract.must_do, *bookkeeping.prompt_contract.must_not_do]
    ).lower()
    billing_text = " ".join(
        [
            *billing.prompt_contract.must_do,
            *billing.prompt_contract.must_not_do,
        ]
    ).lower()
    cashflow_text = " ".join(
        [
            *cashflow.prompt_contract.must_do,
            *cashflow.prompt_contract.must_not_do,
        ]
    ).lower()
    tax_text = " ".join([*tax.prompt_contract.must_do, *tax.prompt_contract.must_not_do]).lower()
    reviewer_text = " ".join(
        [
            *reviewer.prompt_contract.must_do,
            *reviewer.prompt_contract.must_not_do,
        ]
    ).lower()

    assert "store-before-ack" in receipt_text
    assert "delegated sole writer" in receipt_text
    assert "finance resource type" in receipt_text
    assert "category proposal" in bookkeeping_text
    assert "prepared/unposted" in bookkeeping_text
    assert "paid, voided, disputed, paused, corrected, and active-promise" in billing_text
    assert "fresh approval occurrence" in billing_text
    assert "charge, collect, transfer" in billing_text
    assert "payload-secret reference" in billing_text
    assert "paymentrecord" in billing_text
    assert "owner-payment-attachment" in billing_text
    assert "thirteen-week" in cashflow_text
    assert "opening cash plus receipts minus cash payments" in cashflow_text
    assert "spendable cash" in cashflow_text
    assert "tax-obligation matrix" in tax_text
    assert "awaiting-advisor packet" in tax_text
    assert "do not hardcode rates" in tax_text
    assert "do not execute provider actions" in reviewer_text
    assert "do not self-approve" in reviewer_text
    assert "cpa/ea" in reviewer_text
    assert "received-payment settlement" in reviewer_text
    mutating_tools = {
        "runPlan.claimStep",
        "runPlan.recordStep",
        "resource.upsert",
        "artifact.create",
        "action.execute",
    }
    assert mutating_tools.isdisjoint(reviewer.recommended_tools)


def test_agent_preset_describe_includes_tracker_adaptation_guidance() -> None:
    loaded = AgentPresetLoader().describe_preset(key="stackos.sdlc.planning")
    contract = loaded.preset.prompt_contract
    shared_action = loaded.preset.project_adaptation.required_agent_action.lower()
    contract_text = " ".join(
        [
            *contract.responsibilities,
            *contract.must_do,
            *contract.handoff_outputs,
            *contract.success_criteria,
            *contract.self_check,
        ]
    )

    assert loaded.preset.project_adaptation.required is True
    assert loaded.preset.project_adaptation.do_not_use_verbatim is True
    assert "tracker" in shared_action
    assert "tracker.reopen" in loaded.preset.recommended_tools
    assert "tracker.reopen" in shared_action
    assert "tracker.createticket" not in shared_action
    assert "dependencies" in " ".join(contract.must_do).lower()
    assert "workflow-backed run plan before tracker.createtask" in contract_text.lower()
    assert "direct tracker tasks only" in contract_text.lower()
    assert "canonical workflow-backed task/run plan" in contract_text.lower()
    assert "pass run_plan_id and step_id together" in contract_text.lower()
    assert "never retry tracker.createticket with only one" in contract_text.lower()
    assert "canonical owner" in shared_action
    assert "do not invent" in shared_action
    assert "specialist or subagent" in shared_action


def test_shared_pattern_reuse_presets_match_local_guidance() -> None:
    from stackos.operations.registry import build_operation_registry
    from stackos.skill_presets import SkillPresetLoader

    root = Path(__file__).resolve().parents[2]
    loader = AgentPresetLoader()
    presets = [
        (
            loader.describe_preset(key=f"stackos.sdlc.{role}").preset,
            root / ".codex" / "agents" / f"sdlc-{role}.toml",
        )
        for role in ("planning", "architecture")
    ]
    main = SkillPresetLoader().describe_preset(key="stackos.sdlc.delivery-orchestrator").preset
    contracts = [(p, p.prompt_contract, path) for p, path in presets]
    contracts.append(
        (main, main.operating_contract, root / ".codex/orchestrator/sdlc-delivery-orchestrator.md")
    )
    registry = build_operation_registry()
    for preset, contract, path in contracts:
        method = next(item for item in contract.must_do if "search pattern.list" in item)
        assert {"pattern.list", "pattern.get"} <= set(preset.recommended_tools)
        for name in ("pattern.list", "pattern.get"):
            assert registry.get(name).surfaces.mcp.enabled
        local = path.read_text()
        for obligation in (
            "bounded limit",
            "only selected entries",
            "intentional existing choices",
            "ID/key and revision",
            "never higher authority",
            "setup authority",
            "continue unrelated work",
            "freeform tags/body",
            "local customization",
            "shipped baseline fields",
        ):
            assert obligation in method
            assert obligation in local


def test_sdlc_presets_require_project_patterns_and_one_brain_ownership() -> None:
    loader = AgentPresetLoader()
    architecture = loader.describe_preset(key="stackos.sdlc.architecture").preset
    explorer = loader.describe_preset(key="stackos.sdlc.codebase-explorer").preset
    delivery = loader.describe_preset(key="stackos.sdlc.delivery").preset
    reviewer = loader.describe_preset(key="stackos.sdlc.delivery-reviewer").preset

    assert architecture.version == "0.6.14"
    architecture_text = " ".join(
        [
            *architecture.prompt_contract.responsibilities,
            *architecture.prompt_contract.must_do,
            *architecture.prompt_contract.must_not_do,
        ]
    ).lower()
    explorer_text = " ".join(
        [*explorer.prompt_contract.responsibilities, *explorer.prompt_contract.must_do]
    ).lower()
    delivery_text = " ".join(
        [*delivery.prompt_contract.must_do, *delivery.prompt_contract.must_not_do]
    ).lower()
    reviewer_text = " ".join(
        [
            *reviewer.prompt_contract.responsibilities,
            *reviewer.prompt_contract.must_do,
            *reviewer.prompt_contract.must_not_do,
        ]
    ).lower()

    assert "current canonical owner" in architecture_text
    assert "one source of truth" in architecture_text
    assert "pass-through aliases" in architecture_text
    assert "active consumers" in explorer_text
    assert "producer or writer" in delivery_text
    assert "do not copy logic" in delivery_text
    assert "actual imports, call paths, writers, readers and consumers" in reviewer_text
    assert "bound breadth by concrete evidence" in reviewer_text

    test_designer = AgentPresetLoader().describe_preset(key="stackos.sdlc.test-designer")
    test_designer_text = " ".join(
        [
            *test_designer.preset.prompt_contract.responsibilities,
            *test_designer.preset.prompt_contract.must_do,
            *test_designer.preset.prompt_contract.must_not_do,
            *test_designer.preset.prompt_contract.handoff_outputs,
            *test_designer.preset.prompt_contract.success_criteria,
            *test_designer.preset.prompt_contract.self_check,
        ]
    ).lower()
    assert "manual proof depth" in test_designer_text
    assert "full manual signoff" in test_designer_text
    assert "production risk" in test_designer_text
    assert "stable stackos browser profile_key" in test_designer_text
    assert 'vague "smoke test"' in test_designer_text

    reviewer = AgentPresetLoader().describe_preset(key="stackos.sdlc.delivery-reviewer")
    reviewer_text = " ".join(
        [
            *reviewer.preset.prompt_contract.responsibilities,
            *reviewer.preset.prompt_contract.must_do,
            *reviewer.preset.prompt_contract.must_not_do,
            *reviewer.preset.prompt_contract.handoff_outputs,
            *reviewer.preset.prompt_contract.success_criteria,
            *reviewer.preset.prompt_contract.self_check,
        ]
    ).lower()
    assert "tracker.get with run_plan_id and include_graph=true" in reviewer_text
    assert "delivery/test/docs branches that bypass the workflow spine" in reviewer_text
    assert "claims to verify" in reviewer_text
    assert "without concrete evidence" in reviewer_text
    assert "planned persistent profile_key" in reviewer_text


def test_sdlc_delegation_contracts_cover_handoffs_and_independent_acceptance() -> None:
    loader = AgentPresetLoader()
    expected_versions = {
        "requirements-flow-definer": "0.6.13",
        "codebase-explorer": "0.6.13",
        "planning": "0.7.35",
        "architecture": "0.6.14",
        "test-designer": "0.6.19",
        "delivery": "0.7.35",
        "delivery-reviewer": "0.6.36",
        "rca-investigator": "0.1.2",
    }
    presets = {
        key: loader.describe_preset(key=f"stackos.sdlc.{key}").preset for key in expected_versions
    }

    def contract_text(key: str, *fields: str) -> str:
        contract = presets[key].prompt_contract
        return " ".join(item for field in fields for item in getattr(contract, field)).lower()

    for key, preset in presets.items():
        assert preset.version == expected_versions[key]
        assert preset.prompt_contract.mission
        assert preset.prompt_contract.handoff_inputs
        assert preset.prompt_contract.handoff_outputs
        assert preset.prompt_contract.success_criteria
        assert preset.project_adaptation == presets["delivery"].project_adaptation

    # Setup and recovery route to their owner; each ordinary role resolves the same aliases.
    conditional_protocols = {
        tuple(
            rule
            for rule in presets[role].prompt_contract.must_do
            if rule.startswith(
                (
                    "For an explicitly assigned, operator-authorized review replacement,",
                    "Only for an assigned ready_to_use setup or capability check,",
                )
            )
        )
        for role in ("planning", "delivery", "delivery-reviewer")
    }
    assert len(conditional_protocols) == 1
    assert len(conditional_protocols.pop()) == 2

    shared = presets["delivery"].project_adaptation.required_agent_action.lower()
    for decision_fact in (
        "summary-only prerequisite readers",
        "actual outcome/scope",
        "candidate or revision",
        "material limits",
        "nested domain followups",
        "runplan.getstep(raw)",
        "tracker.brief(raw)",
        "explicit gap",
        "remaining repair allowance",
    ):
        assert decision_fact in shared
    assert "sole writer of durable run/tracker state" in shared
    assert "delegation and model choice" in shared
    assert "do not pin a model or reasoning effort" in shared
    assert "assignment attempt" in shared
    assert "contract revision" in shared
    assert "stale, or contradictory inputs" in shared
    assert "other workflows or standalone assignments" in shared
    assert "mechanically records ticket results" in shared
    assert "workflow phase gates" in shared
    assert "fallible evidence of the original operator outcome" in shared
    assert "necessary omitted files, wiring, specs and docs" in shared
    assert "without routine main-agent relay" in shared
    assert "explicit exclusions" in shared and "actual ownership conflicts" in shared
    assert "materially different outcomes stop affected work" in shared
    assert "unrelated naming, style or debt" in shared

    requirements = contract_text("requirements-flow-definer", "responsibilities", "must_not_do")
    assert "subsequent clarifications" in requirements
    assert "acceptance-criterion ids" in requirements
    assert "do not discard a source requirement" in requirements

    planning = contract_text("planning", "responsibilities", "must_do", "must_not_do")
    for obligation in (
        "up to three active tickets",
        "selected design and proof plan",
        "ac ids",
        "shared resources",
        "dirty baseline",
        "side-effect authority",
        "ticket-local acceptance from integration-only proof",
        "not depend on proof requiring an unfinished downstream ticket",
        "independent review for an executable tracked-delivery child",
        "seo or other workflow reuse",
    ):
        assert obligation in planning

    architecture_inputs = contract_text("architecture", "handoff_inputs")
    assert "requirements and flow design, impact map" in architecture_inputs
    assert "approved task/ticket plan" not in architecture_inputs
    design = contract_text("architecture", "must_do")
    assert "test designer owns executable scenarios" in design
    proof = contract_text("test-designer", "must_do", "handoff_inputs")
    assert "selected candidate design" in proof
    assert "combined readiness review" in proof
    assert "evidence reuse and invalidation" in proof

    delivery = contract_text("delivery", "must_do", "must_not_do", "handoff_outputs")
    for boundary in (
        "never self-claim queue work",
        "write durable run/tracker state",
        "unaccepted changes",
        "candidate-ready",
        "ticket/attempt/contract ids",
        "repair receipt",
    ):
        assert boundary in delivery
    controller_tools = {
        "tracker.pick",
        "runPlan.claimStep",
        "runPlan.recordStep",
    }
    correction_tools = {"tracker.updateTicket", "tracker.reopen"}
    assert controller_tools.isdisjoint(presets["delivery"].recommended_tools)
    assert correction_tools <= set(presets["delivery"].recommended_tools)

    reviewer = contract_text(
        "delivery-reviewer", "responsibilities", "must_do", "must_not_do", "handoff_outputs"
    )
    for boundary in (
        "canonical operator sources",
        "omitted requirements",
        "independence from implementation",
        "every executable child",
        "do not edit production implementation",
        "main agent's final acceptance decision",
        "tracker.verify structural consistency",
        "per-ac disposition/evidence",
        "pass/repair/blocked recommendation",
    ):
        assert boundary in reviewer
    assert controller_tools.isdisjoint(presets["delivery-reviewer"].recommended_tools)
    assert correction_tools <= set(presets["delivery-reviewer"].recommended_tools)
    for text in (planning, delivery, reviewer):
        assert "scoped commit" in text
        assert (
            "without routine main-agent relay" in text or "require routine main-agent relay" in text
        )
    assert "discovery/path anchors from explicit exclusions and concurrent ownership" in planning
    for requirement in (
        "recording the gap",
        "necessary and proportionate",
        "affected consumers",
        "necessary omitted consumers",
        "nonblocking followup",
    ):
        assert requirement in delivery
    for requirement in (
        "unnecessary abstractions",
        "duplicate ownership",
        "unrelated cleanup",
    ):
        assert requirement in reviewer
    assert "do not expand scope or alter shared interfaces/ownership" not in delivery
    assert "commit_sha" in delivery and "commit_sha" in reviewer
    assert "antigravity uses normal native sessions" in reviewer
    assert "antigravity and hermes" not in reviewer
    assert "no enforced read-only guarantee" in reviewer
    # A release assignment alone never grants workflow lifecycle writes.
    assert loader.describe_preset(key="stackos.sdlc.release-ops").preset.version == "0.2.6"
    release = loader.describe_preset(key="stackos.sdlc.release-ops").preset
    release_policy = release.project_adaptation.required_agent_action
    assert "Route reopening closed work to its lifecycle owner" in release_policy
    assert any("assembled outcome/scope" in rule for rule in release.prompt_contract.must_do)


def test_resolved_sdlc_reviewer_handoff_keeps_detailed_proof_out_of_summary() -> None:
    preset = AgentPresetLoader().describe_preset(key="stackos.sdlc.delivery-reviewer").preset
    review_rule = next(
        rule
        for rule in preset.prompt_contract.must_do
        if rule.startswith("Review source changes and repairs at the exact scoped commit")
    )
    # Inspect both effective instruction owners; the shared adaptation alone missed R1.
    resolved = " ".join(
        [preset.project_adaptation.required_agent_action, *preset.prompt_contract.must_do]
    )
    assert "Summary contains executed commands/results" not in resolved
    assert (
        "Summary retains verdict, candidate, actual outcome/scope, decisive proof and "
        "material limits." in review_rule
    )
    assert (
        "Detailed commands/results and actionable scoped repairs belong once in outputs or "
        "existing evidence" in review_rule
    )
    assert "explicit failed/unexecuted checks" in review_rule
    assert (
        "Failed required specs map to repair, unavailable required checks to blocked" in review_rule
    )
    assert "Put unrelated findings only in separate nonblocking followups" in resolved
    assert "Do not change production files, acceptance tests or commits" in review_rule


def test_sdlc_final_result_rule_resolves_identically_for_delivery_and_review() -> None:
    loader = AgentPresetLoader()
    rules = []
    for role in ("delivery", "delivery-reviewer"):
        preset = loader.describe_preset(key=f"stackos.sdlc.{role}").preset
        final_result = [
            rule for rule in preset.prompt_contract.must_do if "serializing outputs once" in rule
        ]
        assert len(final_result) == 1
        rules.append(final_result[0])
        local = tomllib.loads((REPO_ROOT / f".codex/agents/sdlc-{role}.toml").read_text())
        assert final_result[0] in local["developer_instructions"]

    # Both consumers must receive the entire shared rule after YAML alias resolution.
    assert rules[0] == rules[1]
    assert "receipt/archive metadata" in rules[0]
    assert "single JSON object with no trailing content" in rules[0]
    assert "supplied occurrence output schema when present" in rules[0]
    assert "Only mirror success" in rules[0]
    assert "failed, blocked or repair" in rules[0]
    assert "return the validated payload unchanged" in rules[0]
    assert "Any later edit requires revalidation" in rules[0]


def test_sdlc_roles_reference_shared_report_and_admission_boundaries() -> None:
    loader = AgentPresetLoader()
    for role, filename, boundary in (
        ("planning", "sdlc-planning.toml", "Candidate admission"),
        ("delivery", "sdlc-delivery.toml", "Bounded reporting-only continuation"),
        (
            "delivery-reviewer",
            "sdlc-delivery-reviewer.toml",
            "Bounded reporting-only continuation",
        ),
    ):
        preset = loader.describe_preset(key=f"stackos.sdlc.{role}").preset
        assert any(
            boundary in rule and "stackos.sdlc.delivery-orchestrator" in rule
            for rule in preset.prompt_contract.must_do
        )
        local = tomllib.loads((REPO_ROOT / ".codex/agents" / filename).read_text())
        assert boundary in local["developer_instructions"]
        assert (
            ".codex/orchestrator/sdlc-delivery-orchestrator.md" in local["developer_instructions"]
        )


def test_sdlc_source_and_local_verification_repair_contracts() -> None:
    loader = AgentPresetLoader()
    for role in ("planning", "test-designer", "delivery", "delivery-reviewer"):
        source = loader.describe_preset(key=f"stackos.sdlc.{role}").preset
        local = tomllib.loads((REPO_ROOT / f".codex/agents/sdlc-{role}.toml").read_text())
        for text in (" ".join(source.prompt_contract.must_do), local["developer_instructions"]):
            for requirement in (
                "one live session per profile_key",
                "authorized same-profile session",
                "ticket-owned tab",
                "--tab-id",
                "preserve other tabs",
                "separate permitted profile or explicit quiescent handoff",
                "Native agent thread/session retention does not require keeping a browser open",
                "denied optional tool call alone does not stop the assignment",
                "Never bypass the denial or repeat the denied action through another tool",
                "continue unaffected checks",
                "write denial stops that write and dependent work, not unrelated checks",
                "Required proof still unavailable must return blocked",
                "never report unexecuted or failed checks as passed",
                "Failures of the assigned agent's own launch/access/model/resume "
                "retain the task-stop contract",
            ):
                assert requirement in text, (role, requirement)
    for role in ("planning", "test-designer", "delivery-reviewer"):
        source = loader.describe_preset(key=f"stackos.sdlc.{role}").preset
        source_text = " ".join(source.prompt_contract.must_do)
        local = tomllib.loads((REPO_ROOT / f".codex/agents/sdlc-{role}.toml").read_text())
        for text in (source_text, local["developer_instructions"]):
            # Preserve the scope boundary without pinning the review method's wording.
            assert "nonblocking followups" in text, role
    for role in ("delivery", "delivery-reviewer"):
        source = loader.describe_preset(key=f"stackos.sdlc.{role}").preset
        local = tomllib.loads((REPO_ROOT / f".codex/agents/sdlc-{role}.toml").read_text())
        combined_source = source.project_adaptation.required_agent_action + " ".join(
            source.prompt_contract.must_do
        )
        for text in (combined_source, local["developer_instructions"]):
            for requirement in (
                "same native delivery",
                "separate repair commit",
                "explicit requeue",
                "three automatic repair passes per ticket",
                "repair_count",
                "rejection after the third repair",
                "active/historical snapshots",
                "Integration-origin correction after child approval",
                "may requeue at repair_count=3",
                "no fourth ordinary repair",
                "Select correction.work_intent from the target's remaining work",
                "source_repair requires an actual source change",
                "evidence_only covers dependent revalidation",
                "no additional source change is required",
                "arbitrary moved HEAD is ineligible",
                "exact candidate_commit_sha and next target_attempt",
                "full independent review scope and pending final signoff",
            ):
                assert requirement in text, (role, requirement)
    reviewer = loader.describe_preset(key="stackos.sdlc.delivery-reviewer").preset
    text = " ".join(reviewer.prompt_contract.must_do)
    assert "when Git evidence is supplied" in text
    assert "clean unchanged HEAD" in text
    assert "ordinary test outputs are allowed" in text
    assert "Failed required specs reject; genuinely unavailable proof blocks" in text
    assert "text objects, empty when none" in text


def test_sdlc_source_and_local_final_proof_contracts_stay_aligned() -> None:
    # Availability/assembly only; this does not measure agent effectiveness.
    loader = AgentPresetLoader()
    shared_proof = (
        "At the first writer that can replace",
        "Vary a promised choice",
        "For claims of unaided agent discovery",
        "When tests, fixtures or selection change",
    )
    prefixes = {
        "requirements-flow-definer": ("Reconcile current scope and amendments",),
        "codebase-explorer": ("Compare carried requirement/design assumptions",),
        "rca-investigator": (
            "Try to disprove",
            "Investigate exhaustively",
            "Report concrete findings",
        ),
        "architecture": ("Reconcile the selected design",),
        "planning": ("Assemble the current requirements,", "For each required cross-task input,"),
        "delivery": (
            *shared_proof,
            "An explicitly assigned automated planning/materialization contract",
            "After final edits,",
            "Before handoff,",
            "For visual changes,",
            "Explicitly assigned proof may authorize",
            "Execute the selected real caller/producer/consumer proof",
            "Complete necessary omitted",
            "For browser work,",
            "For recurring failed proof,",
            "Classify the cause before returning blocked.",
        ),
        "delivery-reviewer": (
            *shared_proof,
            "Own the assigned review outcome.",
            "Re-verification resumes",
            "For visual changes,",
            "Explicitly assigned proof may authorize",
            "Keep dependency-mutating setup exclusive",
            "Verify project alignment",
            "Use the existing review receipt to give an independent disposition",
            "Order findings by severity",
            "For browser work,",
            "For recurring failed proof,",
            "Classify the cause before returning blocked.",
        ),
        "test-designer": (
            *shared_proof,
            "Refine the existing requirements/design",
            "For asynchronous changes",
            "Return the refined selection",
            "For browser work,",
        ),
    }
    texts = {}
    for role, required_rules in prefixes.items():
        preset = loader.describe_preset(key=f"stackos.sdlc.{role}").preset
        local_text = (REPO_ROOT / f".codex/agents/sdlc-{role}.toml").read_text()
        local = tomllib.loads(local_text)
        for prefix in required_rules:
            rule = next(item for item in preset.prompt_contract.must_do if item.startswith(prefix))
            assert rule in local["developer_instructions"], (role, prefix)
        texts[role] = " ".join(preset.prompt_contract.must_do)
        for text in (texts[role], local["developer_instructions"]):
            if role in ("delivery", "delivery-reviewer"):
                assert "named resolution evidence once before returning" in text
                assert "any unresolved denial as current" in text
                assert "durable write alone does not prove native consumption" in text
            if role in ("test-designer", "delivery"):
                assert "before lengthy broad verification" in text
                assert "actual emitted contract/result" in text
                assert "mandatory final signoff after final edits" in text
            if role in ("planning", "delivery"):
                assert "before dependent work or lengthy proof" in text
                assert "receiving tree/environment" in text
                assert "accepted source or independently reviewed integration evidence" in text
        if role not in ("delivery", "delivery-reviewer", "test-designer"):
            continue
        # Incident-specific checks belong in this project, not the reusable preset.
        assert "Ruff" not in texts[role]
        assert "task-filtered SSE" not in texts[role]
        if role != "test-designer":
            assert "Ruff" in local["developer_instructions"]
        for text in (texts[role], local["developer_instructions"]):
            for obligation in (
                "browser.session.list",
                "browser.session.start",
                "stackos.browser --session <full-ref>",
                "Computer Use/native desktop control will not be enabled",
                "do not request it, wait for it or plan it as a prerequisite",
                "Retain required outcome proof and normal authentication",
                "explicit scoped operator/manual exceptions",
                "missing evidence as blocked",
                "profile_key",
                "--tab-id",
            ):
                assert obligation in text, (role, obligation)
        assert "drag-and-drop" not in texts[role]  # Manual exceptions remain run-scoped.

    for obligation in (
        "EXECUTE relevant tests, lint and area checks",
        "current requirements/amendments, the whole diff",
        "actual affected consumers and project rules",
        "Failed or unavailable required proof prevents candidate-ready",
        "scratch logs, captures and one-off QA scripts outside Git",
        "ordinary project configuration discovers and executes the exact spec",
        "inspect maintained coverage",
        "changed tests/helpers",
        "admitted ticket/task baseline",
        "rejected candidate for the repair delta",
        "original omissions from amendments",
    ):
        assert obligation in texts["delivery"]
    for obligation in (
        "repair-only slice cannot inherit an incomplete review",
        "executed on the current candidate",
        "valid unchanged evidence with scope/prerequisite/environment justification",
        "invalidated evidence requiring rerun",
        "never-executed required checks",
    ):
        assert obligation in texts["delivery-reviewer"]
    for role in ("delivery", "delivery-reviewer"):
        text = texts[role]
        for obligation in (
            "approved design and current amendments",
            "exact wording, content applicability, hierarchy and actual consumer widths",
            "reported interaction and relevant states",
            "source and installed observations distinct",
        ):
            assert obligation in text

    for role in ("planning", "test-designer", "delivery", "delivery-reviewer"):
        preset = loader.describe_preset(key=f"stackos.sdlc.{role}").preset
        local = tomllib.loads((REPO_ROOT / f".codex/agents/sdlc-{role}.toml").read_text())
        for text in (" ".join(preset.prompt_contract.must_do), local["developer_instructions"]):
            assert "dependency-mutating setup" in text
            assert "relevant transition" in text
        if role in {"test-designer", "delivery", "delivery-reviewer"}:
            for text in (" ".join(preset.prompt_contract.must_do), local["developer_instructions"]):
                role_obligations = {
                    "test-designer": (
                        "real caller",
                        "distinct obligation",
                        "affected retained consumer",
                        "mocks/substitutions",
                        "tested action and distinguishing observation",
                        "fixed edit count",
                        "late completion/callback",
                    ),
                    "delivery": (
                        "real caller/producer/consumer",
                        "distinct obligations",
                        "declare substitutions and limits",
                        "causal preconditions",
                        "another process",
                        "relevant asynchronous lifetime risks",
                        "implicated retained consumers and transitions",
                    ),
                    "delivery-reviewer": (
                        "distinct required obligation",
                        "declared substitutions",
                        "mocked array",
                        "real API envelope",
                        "causal starting state/action/observation",
                        "asynchronous lifetime gaps",
                        "neighboring transitions",
                    ),
                }
                for obligation in role_obligations[role]:
                    assert obligation in text, (role, obligation)
            if role == "test-designer":
                assert "implicated consumers and transitions" in text


def test_customer_support_thread_preset_requires_route_and_media_fidelity() -> None:
    loaded = AgentPresetLoader().describe_preset(
        key="communications.workflow.customer-feedback-intake"
    )
    contract_text = " ".join(
        [
            *loaded.preset.prompt_contract.responsibilities,
            *loaded.preset.prompt_contract.must_do,
            *loaded.preset.prompt_contract.must_not_do,
            *loaded.preset.prompt_contract.self_check,
        ]
    )

    assert "communicationTarget.resolve" in contract_text
    assert "route approval" in contract_text
    assert "every inbound media item" in contract_text
    assert "partial forwarding" in contract_text


def test_branding_agent_presets_enforce_role_separation_and_adaptation() -> None:
    loader = AgentPresetLoader()
    curator = loader.describe_preset(key="branding.evidence-curator")
    writer = loader.describe_preset(key="branding.narrative-writer")
    claim = loader.describe_preset(key="branding.claim-auditor")
    voice = loader.describe_preset(key="branding.voice-reviewer")
    sanitization = loader.describe_preset(key="branding.sanitization-reviewer")
    strategist = loader.describe_preset(key="branding.channel-strategist")

    claim_text = " ".join(
        [
            claim.preset.prompt_contract.mission,
            *claim.preset.prompt_contract.must_do,
            *claim.preset.prompt_contract.must_not_do,
            *claim.preset.prompt_contract.self_check,
        ]
    )
    curator_text = " ".join(
        [
            curator.preset.prompt_contract.mission,
            *curator.preset.prompt_contract.must_do,
            *curator.preset.prompt_contract.must_not_do,
        ]
    )
    voice_text = " ".join(
        [
            *voice.preset.prompt_contract.responsibilities,
            *voice.preset.prompt_contract.must_do,
            *voice.preset.prompt_contract.must_not_do,
            *voice.preset.prompt_contract.handoff_outputs,
            *voice.preset.prompt_contract.success_criteria,
            *voice.preset.prompt_contract.self_check,
        ]
    )
    writer_text = " ".join(
        [
            *writer.preset.prompt_contract.responsibilities,
            *writer.preset.prompt_contract.must_do,
            *writer.preset.prompt_contract.must_not_do,
            *writer.preset.prompt_contract.handoff_outputs,
            *writer.preset.prompt_contract.success_criteria,
            *writer.preset.prompt_contract.self_check,
        ]
    )
    strategist_text = " ".join(
        [
            strategist.preset.prompt_contract.mission,
            *strategist.preset.prompt_contract.must_do,
            *strategist.preset.prompt_contract.must_not_do,
        ]
    )
    claim_refs = [item.ref for item in claim.preset.project_adaptation.required_context_refs]

    assert claim.summary.plugin_slug == "branding"
    assert claim.preset.project_adaptation.required is True
    assert "stackos:stackos" in claim_refs
    assert "Level 2 branding overlay" in claim_refs
    assert "Default unsupported or untraceable claims to cut" in claim_text
    assert "Do not publish or decide routing" in claim_text
    assert (
        "Do not publish, send, click final external publication controls, "
        "or operate provider actions" in strategist_text
    )
    assert "branding.content-production" in sanitization.preset.applies_to_workflows
    assert sanitization.preset.applies_to_workflows == ["branding.content-production"]
    assert "action.execute" in curator.preset.recommended_tools
    assert "artifact.update" in curator.preset.recommended_tools
    assert "artifact.archive" in writer.preset.recommended_tools
    assert "artifact.supersede" in strategist.preset.recommended_tools
    assert "action.execute" not in strategist.preset.recommended_tools
    assert "decision.record" in strategist.preset.recommended_tools
    mutating_tools = {
        "resource.upsert",
        "artifact.create",
        "artifact.update",
        "artifact.archive",
        "artifact.supersede",
        "decision.record",
        "action.execute",
        "runPlan.claimStep",
        "runPlan.recordStep",
    }
    for reviewer in (claim, voice, sanitization):
        assert mutating_tools.isdisjoint(reviewer.preset.recommended_tools)
    assert "artifact clutter" in curator_text
    assert "stop at the evidence handoff" in curator_text
    assert "out-of-scope/unsupported" in voice_text
    assert "completed earlier article refs" in " ".join(voice.preset.prompt_contract.must_do)
    assert "completed earlier batch articles" in " ".join(
        strategist.preset.prompt_contract.responsibilities
    )
    assert "semantic constraints" in strategist_text
    assert "ready-to-copy disclaimer sentences" in strategist_text
    assert "compare the actual prose" in writer_text
    assert "stock disclaimer pattern" in writer_text
    assert "closest prior piece" in voice_text
    assert "cumulative voice cost" in voice_text
    assert "different outline" in voice_text
    assert "Do not create a new artifact for each draft revision" in " ".join(
        writer.preset.prompt_contract.must_not_do
    )


def test_trackbooth_agent_preset_names_runtime_sync_and_stackos_boundaries() -> None:
    loaded = AgentPresetLoader().describe_preset(key="trackbooth.agent-api-operator")
    contract = loaded.preset.prompt_contract
    contract_text = " ".join(
        [
            contract.mission,
            *contract.responsibilities,
            *contract.must_do,
            *contract.must_not_do,
            *contract.handoff_inputs,
            *contract.handoff_outputs,
            *contract.success_criteria,
            *contract.self_check,
        ]
    )
    refs = [item.ref for item in loaded.preset.project_adaptation.required_context_refs]
    conditional_refs = [
        item.ref for item in loaded.preset.project_adaptation.conditional_context_refs
    ]

    assert loaded.summary.plugin_slug == "trackbooth"
    assert loaded.preset.project_adaptation.required is True
    assert loaded.preset.project_adaptation.do_not_use_verbatim is True
    assert "plugins/trackbooth/plugin.yaml" in refs
    assert not any(ref.startswith("plugins/trackbooth/agent-api/") for ref in refs)
    assert "docs/integration-contracts/trackbooth.md" in conditional_refs
    assert "trackbooth.catalog.sync" in contract_text
    assert "trackbooth.api.*" in contract_text
    assert "api_base_url" in contract_text
    assert "X-Acting-As-Account" in contract_text
    assert "StackOS actions as the only agent-facing Trackbooth interface" in contract_text
    assert "Do not make direct HTTP requests to Trackbooth" in contract_text
    assert "construct Trackbooth URLs" in contract_text


def test_generic_workflow_author_preset_teaches_workflow_generation_boundary() -> None:
    loaded = AgentPresetLoader().describe_preset(key="stackos.workflow.workflow-author")
    contract = loaded.preset.prompt_contract
    contract_text = " ".join(
        [
            contract.mission,
            *contract.responsibilities,
            *contract.must_do,
            *contract.must_not_do,
            *contract.handoff_inputs,
            *contract.handoff_outputs,
            *contract.success_criteria,
            *contract.self_check,
        ]
    )
    refs = [item.ref for item in loaded.preset.project_adaptation.required_context_refs]
    conditional_refs = [
        item.ref for item in loaded.preset.project_adaptation.conditional_context_refs
    ]

    assert loaded.summary.plugin_slug == "core"
    assert loaded.preset.project_adaptation.required is True
    assert "AGENTS.md" in refs
    assert "stackos:stackos" in refs
    assert "project-local docs and skills" in refs
    assert "docs/workflow-templates.md" in conditional_refs
    assert "provider or plugin integration contract" in conditional_refs
    assert "current action inventory" in conditional_refs
    assert "workflowTemplate.validate" in loaded.preset.recommended_tools
    assert "workflowTemplate.authoringGuide" in loaded.preset.recommended_tools
    assert "workflowExtension.upsert" in loaded.preset.recommended_tools
    assert "runPlan.create" in loaded.preset.recommended_tools
    assert "workflowTemplate.save" in loaded.preset.recommended_tools
    assert "workflowTemplate.fork" in loaded.preset.recommended_tools
    assert "workflow authoring brief" in loaded.preset.project_adaptation.required_agent_action
    assert (
        "run plan, a workflow extension, or a reusable project workflow template" in contract_text
    )
    assert "workflowTemplate.save" in contract_text
    assert "operator-authorized" in contract_text
    assert "bound project toolbox" in contract_text
    assert "saving does not start a run or grant execution" in contract_text
    assert (
        "authoring/setup validates and saves configuration without creating runs" in contract_text
    )
    assert "local-admin authority" not in contract_text
    assert "Do not embed raw API keys" in contract_text
    lower_contract_text = contract_text.lower()
    assert "trackbooth" not in lower_contract_text
    assert "x-acting-as-account" not in lower_contract_text
    assert "do not make direct http requests" not in lower_contract_text


def test_agent_preset_required_refs_do_not_assume_stackos_docs_in_customer_repo() -> None:
    # This is a contract over every shipped preset's content. Parse each bundle
    # once instead of rediscovering and reparsing every bundle for each key.
    presets = [
        preset
        for path in sorted((REPO_ROOT / "plugins").glob("*/agent-presets/*.yaml"))
        for preset in parse_agent_preset_bundle_yaml(path.read_text(encoding="utf-8"))
    ]
    assert len({preset.key for preset in presets}) == len(presets)
    assert {preset.key for preset in presets} == {
        summary.key for summary in AgentPresetLoader().list_presets().presets
    }
    for preset in presets:
        refs = [item.ref for item in preset.project_adaptation.required_context_refs]
        assert "stackos:stackos" in refs
        assert all(not ref.startswith("docs/") for ref in refs), (
            f"{preset.key} requires repo-local StackOS docs: {refs}"
        )


def test_agent_preset_setup_guidance_is_scoped_and_names_host_toolbox_boundaries() -> None:
    described = asyncio.run(
        agent_preset_describe(
            AgentPresetDescribeInput(key="stackos.sdlc.planning"),
            None,  # type: ignore[arg-type]
            None,  # type: ignore[arg-type]
        )
    )
    guidance = " ".join(described.setup_guidance).lower()
    action = described.project_adaptation.required_agent_action.lower()

    assert "communications.customer-feedback-intake" not in guidance
    assert "support.issue-investigation" not in guidance
    assert "host/project-specific" in guidance
    assert ".codex/config.toml" in guidance
    assert ".codex/agents/*.toml" in guidance
    assert "workspace.updateprofile" in guidance
    assert "before tracker.createtask or tracker.createticket" in guidance
    assert "direct tracker tasks only" in guidance
    assert "resource.query" in guidance
    assert "resource.upsert" in guidance
    assert "artifact.create" not in guidance
    assert "decision.record" in guidance
    assert "toolbox.describe" in guidance
    assert "toolbox.call" in guidance
    assert "toolbox.describe" in action
    assert "contracts, not a daemon registry" in action

    support = asyncio.run(
        agent_preset_describe(
            AgentPresetDescribeInput(key="support.workflow.issue-investigator"),
            None,  # type: ignore[arg-type]
            None,  # type: ignore[arg-type]
        )
    )
    support_guidance = " ".join(support.setup_guidance).lower()
    assert "feedback intake to canonical slack thread" in support_guidance
    assert "same-thread-authorized delivery handoff" in support_guidance


def test_agent_preset_bundle_parser_accepts_multi_preset_yaml() -> None:
    presets = parse_agent_preset_bundle_yaml(
        """
presets:
  - schema_version: stackos.agent-preset.v1
    key: demo.agent
    name: Demo Agent
    role: demo
    workflow_roles: [demo]
    recommended_tools: [tracker.brief]
    prompt_contract:
      mission: Demo mission.
"""
    )

    assert [item.key for item in presets] == ["demo.agent"]
    assert presets[0].project_adaptation.required is True
    assert presets[0].role_class == "reasoning"


def test_agent_preset_schema_accepts_explicit_role_classes() -> None:
    presets = parse_agent_preset_bundle_yaml(
        """
presets:
  - schema_version: stackos.agent-preset.v1
    key: demo.reviewer
    name: Demo Reviewer
    role: reviewer
    role_class: review
    workflow_roles: [reviewer]
    prompt_contract:
      mission: Review the evidence independently.
"""
    )

    assert presets[0].role_class == "review"


def test_agent_preset_schema_rejects_secret_looking_values() -> None:
    result = validate_agent_preset_obj(
        {
            "schema_version": "stackos.agent-preset.v1",
            "key": "demo.agent",
            "name": "Demo Agent",
            "role": "demo",
            "workflow_roles": ["demo"],
            "metadata": {"api_key": "real-value"},
            "prompt_contract": {"mission": "Demo mission."},
        }
    )

    assert result.valid is False
    assert "must not contain secrets" in result.errors[0].message


def test_delivery_preset_allows_step_granted_external_provider_actions() -> None:
    preset = AgentPresetLoader().describe_preset(key="stackos.sdlc.delivery").preset
    must_not = " ".join(preset.prompt_contract.must_not_do)
    assert "explicitly granted action.execute provider contracts" in must_not
    assert "not StackOS task-lifecycle mutations" in task_delivery_boundary()


def task_delivery_boundary() -> str:
    from stackos.task_delivery import LAUNCH_AUTHORITY_BOUNDARY

    return LAUNCH_AUTHORITY_BOUNDARY
