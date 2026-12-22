"""Lightweight schema models and constants for StackOS workflow authoring guidance."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

WORKFLOW_AUTHORING_GUIDE_VERSION = "stackos.workflow-authoring-guide.v2"
WORKFLOW_AUTHORING_GUIDE_OPERATION = "workflowTemplate.authoringGuide"
SETUP_REPORT_SCHEMA_REF = {
    "tool_name": "toolbox.describe",
    "arguments": {"tool_names": ["projectSetup.report"]},
    "schema_path": "described_tools[0].inputSchema.properties.report",
}
SETUP_ROLE_DIGEST_RULE = (
    "For source_ref use the inspected source digest. For inline instructions use "
    "hashlib.sha256(json.dumps(instructions, ensure_ascii=True).encode('utf-8')).hexdigest(), "
    "including JSON quotes and escapes. Preserve whitespace and line endings. For Review: résumé "
    r'followed by LF, hash the bytes of "Review: r\u00e9sum\u00e9\n" to get '
    "9d24261ac9f667db1ee42d25d0f6edb07d37508a647947e9db8025685212f097."
)
SETUP_ROLE_MAPPING_RULE = (
    "For verification.role_mapping[].role, copy the effective template requirement's role "
    "when present; otherwise copy its agent_preset_ref or skill_preset_ref exactly. "
    "Pair it with the inspected source's exact ref in source_ref. Source kinds and execution "
    "slots such as main_agent are not aliases for these role IDs."
)

PROJECT_SETUP_NOTICES = {
    "setup_needed": (
        "Project workflow setup has not been verified. Inspect the existing setup and project "
        "goals before proposing changes; ordinary questions can continue."
    ),
    "updates_available": (
        "Workflow updates are available. Compare the applied sources and local choices before "
        "updating; current work can continue under its retained contract."
    ),
    "folder_unavailable": (
        "The selected project folder is unavailable. Restore access before changing setup; "
        "saved setup evidence is preserved."
    ),
}


class ProjectSetupMethod(BaseModel):
    """Authored instructions shared by existing-session and managed setup entrypoints."""

    model_config = ConfigDict(extra="forbid")

    version: str = "4"
    shared_prompt: str
    mode_prompts: dict[str, str]
    inputs: dict[str, str]
    session_start_notices: dict[str, str]
    question_examples: dict[str, str]
    result_messages: dict[str, str]
    report_guidance: list[str]


class WorkflowAuthoringOperationRef(BaseModel):
    """One operation in the canonical workflow authoring path."""

    model_config = ConfigDict(extra="forbid")

    name: str
    purpose: str


class WorkflowAuthoringExample(BaseModel):
    """Minimal operation example for agents building workflows."""

    model_config = ConfigDict(extra="forbid")

    title: str
    operation: str
    arguments: dict[str, object] = Field(default_factory=dict)


class WorkflowAuthoringMode(BaseModel):
    """One explicit agent intent mode with bounded mutations and completion."""

    model_config = ConfigDict(extra="forbid")

    key: str
    use_when: str
    mutation_boundary: str
    completion_condition: str
    next_mode: str | None = None


class WorkflowSetupPhase(BaseModel):
    """One deterministic workflow setup or operation phase."""

    model_config = ConfigDict(extra="forbid")

    key: str
    purpose: str
    ordered_actions: list[str]
    allowed_writes: list[str]
    completion_conditions: list[str]
    prohibited_actions: list[str]


class WorkflowAuthoringGuideOut(BaseModel):
    """Agent-facing workflow authoring contract."""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = WORKFLOW_AUTHORING_GUIDE_VERSION
    source_of_truth_operation: str = WORKFLOW_AUTHORING_GUIDE_OPERATION
    title: str
    summary: str
    audience: list[str]
    response_guidance: list[str]
    intent_modes: list[WorkflowAuthoringMode]
    principles: list[str]
    project_workflow_authoring_path: list[str]
    complete_package_scope: list[str]
    package_authoring_path: list[str]
    workflow_setup_protocol: list[WorkflowSetupPhase]
    agent_materialization_policy: list[str]
    prerequisite_persistence_policy: list[str]
    setup_completion_contract: list[str]
    project_setup_method: ProjectSetupMethod
    reasoning_gates: list[str]
    mechanical_gates: list[str]
    independent_signoff: list[str]
    decision_path: list[str]
    template_contract_fields: list[str]
    template_must_not_include: list[str]
    extension_uses: list[str]
    execution_path: list[str]
    canonical_operations: list[WorkflowAuthoringOperationRef]
    minimal_template_yaml: str
    examples: list[WorkflowAuthoringExample]


class MainAgentPreferences(BaseModel):
    """Launch choices only; instructions and specialist contracts have other owners."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    host_key: str | None = Field(default=None, min_length=1)
    model: str | None = Field(default=None, min_length=1)
    model_reasoning_effort: str | None = Field(default=None, min_length=1)
    provider: str | None = Field(default=None, min_length=1)
    profile: str | None = Field(default=None, min_length=1)


__all__ = [
    "PROJECT_SETUP_NOTICES",
    "SETUP_REPORT_SCHEMA_REF",
    "SETUP_ROLE_DIGEST_RULE",
    "SETUP_ROLE_MAPPING_RULE",
    "WORKFLOW_AUTHORING_GUIDE_OPERATION",
    "WORKFLOW_AUTHORING_GUIDE_VERSION",
    "MainAgentPreferences",
    "ProjectSetupMethod",
    "WorkflowAuthoringExample",
    "WorkflowAuthoringGuideOut",
    "WorkflowAuthoringMode",
    "WorkflowAuthoringOperationRef",
    "WorkflowSetupPhase",
]
