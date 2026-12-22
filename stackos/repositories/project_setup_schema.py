"""Pure Pydantic contracts for project-owned setup evidence and state."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from stackos.host_mcp.project_agent_schema import AgentSourceRef
from stackos.operations.tracker.schemas import AgentExecutionRequirements
from stackos.repositories.tracker.schema import DeliveryStatus
from stackos.workflows.authoring_schema import (
    SETUP_ROLE_DIGEST_RULE,
    SETUP_ROLE_MAPPING_RULE,
)


def _digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    ).hexdigest()


class SetupEvidenceModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SetupSource(SetupEvidenceModel):
    kind: Literal["template", "main_agent", "specialist", "override"]
    key: str
    origin: str
    ref: str
    version: str | None = None
    digest: str
    # Reports can reference the exact inspected source without echoing its body.
    # The receipt owner restores omitted content from current sources and stores
    # full snapshots so previous bases survive package/repo source removal.
    content: dict[str, Any] | None = Field(
        default=None,
        description="May be omitted in reports; the owner resolves the exact current source.",
    )


class SetupRoleMapping(SetupEvidenceModel):
    source_ref: str
    role: str = Field(description=SETUP_ROLE_MAPPING_RULE)
    decision: Literal["materialized", "session_only", "omitted"]
    target_paths: list[str] = Field(default_factory=list)
    reason: str | None = None


class SetupObligation(SetupEvidenceModel):
    source_ref: str
    obligation_ref: str = Field(min_length=1)
    required: bool = True
    disposition: Literal["retained", "adapted", "omitted", "unresolved"]
    target_paths: list[str] = Field(default_factory=list)
    reason: str | None = None
    omission_permitted: bool = False
    omission_policy_ref: str | None = None


class SetupCheck(SetupEvidenceModel):
    status: Literal["passed", "failed", "not_applicable", "unknown"]
    evidence_ref: str = Field(min_length=1)
    reason: str | None = None


class SetupReadiness(SetupEvidenceModel):
    structurally_ready: bool
    context_status: str = Field(min_length=1)
    required_providers_ready: bool
    execution_ready: bool
    structural_validation_ref: str = Field(min_length=1)
    strict_validation_ref: str = Field(min_length=1)
    deferred_inputs: list[str] = Field(default_factory=list)


class SetupLocalAdaptation(SetupEvidenceModel):
    path: str = Field(min_length=1)
    digest: str = Field(pattern="^[0-9a-f]{64}$")
    provenance: str = Field(min_length=1)


SetupScope = Literal["ready_to_use", "infrastructure_only"]


class SetupRoleProposal(SetupEvidenceModel):
    """A bounded selection for the existing defaults owner, never write authority."""

    source_ref: AgentSourceRef | None = None
    expected_digest: str = Field(pattern="^[0-9a-f]{64}$", description=SETUP_ROLE_DIGEST_RULE)
    host_key: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=160)
    instructions: str | None = Field(default=None, min_length=1, max_length=100_000)
    provenance_ref: str = Field(min_length=1, max_length=1000)
    execution_requirements: AgentExecutionRequirements | None = None

    @model_validator(mode="after")
    def instruction_owner(self) -> SetupRoleProposal:
        if self.source_ref is not None:
            if self.host_key != self.source_ref.host_key or self.instructions is not None:
                raise ValueError("source refs own instructions and must match the selected host")
        elif self.host_key == "codex" or self.instructions is None:
            raise ValueError(
                "Codex requires a source ref; other hosts require their inline contract"
            )
        elif _digest(self.instructions) != self.expected_digest:
            raise ValueError("inline contract digest changed")
        return self


class SetupAdoptionProposal(SetupEvidenceModel):
    project_id: int = Field(strict=True, ge=1)
    binding_id: int = Field(strict=True, ge=1)
    project_dir: str = Field(min_length=1, max_length=4096)
    expected_delivery_digest: str = Field(pattern="^[0-9a-f]{64}$")
    roles: dict[str, SetupRoleProposal] = Field(min_length=1, max_length=100)


class SetupActivationBasis(SetupEvidenceModel):
    """Separate current source, defaults, local adaptation and environment identities."""

    project_id: int = Field(strict=True, ge=1)
    binding_id: int = Field(strict=True, ge=1)
    sources_digest: str = Field(
        pattern="^[0-9a-f]{64}$",
        description="SHA256 of canonical JSON sorted (ref, kind, key, origin, digest, version) "
        "tuples from verification.sources.",
    )
    delivery_digest: str = Field(
        pattern="^[0-9a-f]{64}$",
        description="SHA256 of canonical JSON saved project delivery defaults, "
        "excluding task overrides.",
    )
    adaptations_digest: str = Field(
        pattern="^[0-9a-f]{64}$",
        description="SHA256 of canonical JSON verification.local_adaptations in reported order.",
    )
    environment_ref: str = Field(min_length=1, max_length=1000)


class SetupProofReference(SetupEvidenceModel):
    """References are checked against their existing owner, not caller-supplied status."""

    kind: Literal["native_request", "workflow_step", "task_phase"]
    request_id: int | None = Field(default=None, strict=True, ge=1)
    invocation_id: str | None = Field(default=None, min_length=1, max_length=200)
    run_plan_id: int | None = Field(default=None, strict=True, ge=1)
    step_id: str | None = Field(default=None, min_length=1, max_length=200)
    task_id: int | None = Field(default=None, strict=True, ge=1)
    ticket_id: int | None = Field(default=None, strict=True, ge=1)
    attempt: int | None = Field(default=None, strict=True, ge=1)
    phase: Literal["delivery", "review"] | None = None
    outcome_digest: str = Field(
        pattern="^[0-9a-f]{64}$",
        description="SHA256 of canonical JSON native_execution.result or RunPlanStep.result_json.",
    )

    @model_validator(mode="after")
    def exact_owner(self) -> SetupProofReference:
        owners = {
            "native_request": {"request_id", "invocation_id"},
            "workflow_step": {"run_plan_id", "step_id"},
            "task_phase": {"task_id", "ticket_id", "attempt", "phase", "invocation_id"},
        }
        fields = set.union(*owners.values())
        if {name for name in fields if getattr(self, name) is not None} != owners[self.kind]:
            raise ValueError("select one exact native invocation, workflow step or task phase")
        return self


class SetupExecutionBinding(SetupEvidenceModel):
    """Identity of the role which actually performed a declared check."""

    role: str = Field(min_length=1, max_length=160)
    agent: str = Field(min_length=1, max_length=160)
    host_key: str = Field(min_length=1, max_length=100)
    binding_id: int = Field(strict=True, ge=1)
    source_ref: AgentSourceRef | None = None
    source_digest: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")
    settings_digest: str = Field(pattern="^[0-9a-f]{64}$")

    @model_validator(mode="after")
    def source_pair(self) -> SetupExecutionBinding:
        if (self.source_ref is None) != (self.source_digest is None):
            raise ValueError("source-backed execution needs both source ref and digest")
        return self


class SetupRoleClaim(SetupEvidenceModel):
    """The workflow declares applicability using existing role requirements."""

    role: str = Field(min_length=1, max_length=160, pattern=r"^\S+$")
    when_execution_requirements: dict[str, bool] = Field(default_factory=dict, max_length=100)


class SetupActivationCheck(SetupEvidenceModel):
    claims: list[str] = Field(min_length=1, max_length=100)
    origin: Literal["reused", "executed", "simulated"]
    status: Literal["passed", "failed"] = "passed"
    basis: SetupActivationBasis
    reference: SetupProofReference
    evidence_ref: str = Field(min_length=1, max_length=1000)
    execution: SetupExecutionBinding | None = None


class SetupRoleCheckRequest(SetupEvidenceModel):
    """Project-selected bounded proof, executed by the existing setup owner."""

    role: str = Field(min_length=1, max_length=160)
    claims: list[str] = Field(min_length=1, max_length=100)
    instructions: str = Field(min_length=1, max_length=10000)
    environment_ref: str = Field(min_length=1, max_length=1000)
    evidence_ref: str = Field(min_length=1, max_length=1000)


class SetupNativeRoleCheck(SetupEvidenceModel):
    workflow_key: str = Field(min_length=1, max_length=200)
    request: SetupRoleCheckRequest
    agent_snapshot: dict[str, Any]
    execution: SetupExecutionBinding


class SetupActivationEvidence(SetupEvidenceModel):
    method_ref: str = Field(min_length=1, max_length=1000)
    status: Literal["pending", "blocked", "verified"] = "pending"
    required_claims: list[str] = Field(min_length=1, max_length=100)
    checks: list[SetupActivationCheck] = Field(default_factory=list, max_length=100)
    missing_claims: list[str] = Field(default_factory=list, max_length=100)
    diagnostic: str | None = Field(default=None, max_length=2000)

    def gaps(self) -> list[str]:
        # Domain method may require more proof, but cannot drop these shared boundaries.
        required = {"saved_defaults", "native_consumption", *self.required_claims}
        covered = {
            claim
            for check in self.checks
            if check.origin != "simulated" and check.status == "passed"
            for claim in check.claims
        }
        return sorted((required - covered) | set(self.missing_claims))

    @model_validator(mode="after")
    def truthful_coverage(self) -> SetupActivationEvidence:
        claims = self.required_claims + self.missing_claims
        if any(not claim.strip() or len(claim) > 200 for claim in claims) or any(
            not claim.strip() or len(claim) > 200 for check in self.checks for claim in check.claims
        ):
            raise ValueError("activation claims must be bounded nonblank names")
        if len(set(self.required_claims)) != len(self.required_claims):
            raise ValueError("required activation claims must be unique")
        if self.status == "verified" and self.gaps():
            raise ValueError("verified activation requires all required claims")
        if self.status == "blocked" and not self.diagnostic:
            raise ValueError("blocked activation needs an actionable diagnostic")
        return self


class VerifiedSetup(SetupEvidenceModel):
    """Preparation evidence; a successful result additionally requires completed checks."""

    sources: list[SetupSource] = Field(min_length=1, max_length=100)
    selected_optional_presets: list[str] = Field(default_factory=list, max_length=100)
    role_mapping: list[SetupRoleMapping]
    obligations: list[SetupObligation] = Field(min_length=1, max_length=2000)
    # Each adapted file/entrypoint records digest, provenance and local decisions.
    local_adaptations: list[SetupLocalAdaptation] = Field(min_length=1, max_length=100)
    checks: dict[Literal["syntax", "registration", "references", "behavior"], SetupCheck]
    activation: Literal["verified_loaded", "reload_required", "unknown"]
    activation_evidence_ref: str = Field(min_length=1)
    readiness: SetupReadiness
    activation_proof: SetupActivationEvidence | None = None

    @model_validator(mode="after")
    def evidence_complete(self) -> VerifiedSetup:
        if len(self.model_dump_json().encode()) > 2_000_000:
            raise ValueError("setup evidence exceeds 2 MB")
        if (
            self.activation_proof is not None
            and self.activation_proof.status == "verified"
            and self.activation != "verified_loaded"
        ):
            raise ValueError("verified activation coverage requires observed native loading")
        refs = {source.ref for source in self.sources}
        if len(refs) != len(self.sources):
            raise ValueError("source refs must be unique")
        for source in self.sources:
            if source.content is not None and source.digest != _digest(source.content):
                raise ValueError("source evidence digest does not match content")
        if set(self.checks) != {"syntax", "registration", "references", "behavior"}:
            raise ValueError("all host and behavior checks are required")
        self.require_completed_checks(allow_pending_behavior=True)
        if not self.readiness.structurally_ready:
            raise ValueError("structural readiness is required")
        for item in self.obligations:
            if item.source_ref not in refs:
                raise ValueError("obligation refers to an unknown source")
            if item.disposition == "unresolved" or (
                item.disposition == "omitted"
                and (
                    not item.reason
                    or (
                        item.required and not (item.omission_permitted and item.omission_policy_ref)
                    )
                )
            ):
                raise ValueError("unresolved or unjustified obligation loss prevents success")
            if item.disposition in {"retained", "adapted"} and not item.target_paths:
                raise ValueError("retained obligations need target paths")
            if item.disposition == "adapted" and not item.reason:
                raise ValueError("compatible adaptations need a reason")
        if {item.source_ref for item in self.obligations} != refs:
            raise ValueError("every source needs explicit obligation coverage")
        return self

    def require_completed_checks(self, *, allow_pending_behavior: bool = False) -> None:
        for name, check in self.checks.items():
            if allow_pending_behavior and name == "behavior" and check.status == "unknown":
                continue
            if check.status not in {"passed", "not_applicable"} or (
                check.status == "not_applicable" and not check.reason
            ):
                raise ValueError("setup checks must pass or justify non-applicability")


class SetupResult(SetupEvidenceModel):
    attempt_ref: str = Field(min_length=1, max_length=300)
    result_ref: str = Field(min_length=1, max_length=300)
    status: Literal["success", "failed", "unfinished", "needs_input", "cancelled", "interrupted"]
    changes: list[str] = Field(default_factory=list, max_length=100)
    diagnostics: list[str] = Field(default_factory=list, max_length=100)
    verification: VerifiedSetup | None = None
    # Missing in stored records means historical preparation, never inferred activation.
    requested_scope: SetupScope = "infrastructure_only"

    @model_validator(mode="after")
    def success_needs_proof(self) -> SetupResult:
        if self.status == "success" and self.verification is None:
            raise ValueError("success requires verified setup evidence")
        if self.status == "success" and self.verification is not None:
            self.verification.require_completed_checks()
        if len(self.model_dump_json().encode()) > 2_000_000:
            raise ValueError("setup result exceeds 2 MB")
        return self


class SetupWorkflowOut(BaseModel):
    workflow_key: str
    receipt_id: int | None = None
    revision: int = 0
    status: Literal[
        "unknown", "current", "update_available", "source_unavailable", "activation_pending"
    ]
    successful: dict[str, Any] | None = None
    latest_result: dict[str, Any] | None = None
    available_sources: list[SetupSource] = Field(default_factory=list)
    diagnostic: str | None = None
    latest_status: str | None = None
    partial_changes: bool = False
    attempt_ref: str | None = None
    result_ref: str | None = None
    requested_scope: SetupScope = "infrastructure_only"
    activation_status: Literal["unknown", "pending", "blocked", "verified"] = "unknown"
    missing_activation_claims: list[str] = Field(default_factory=list)


SETUP_NAMESPACE = "project_setup"
SETUP_GUIDANCE_REF = {
    "tool_name": "workflowTemplate.authoringGuide",
    "arguments": {"response_mode": "raw"},
}


class SetupProgress(SetupEvidenceModel):
    message: str = Field(min_length=1, max_length=2000)
    evidence_ref: str = Field(min_length=1, max_length=1000)


class SetupQuestion(SetupEvidenceModel):
    question_id: str = Field(min_length=1, max_length=120)
    revision: int = Field(strict=True, ge=1)
    prompt: str = Field(min_length=1, max_length=2000)
    workflow_keys: list[str] = Field(max_length=100)
    answer_state: Literal["pending", "answered"] = "pending"
    response_channel: Literal["existing_agent", "managed_ui"] = "existing_agent"


class SetupAnswer(SetupEvidenceModel):
    question_id: str = Field(min_length=1, max_length=120)
    question_revision: int = Field(strict=True, ge=1)
    question_request_id: int
    answer: str = Field(min_length=1, max_length=8000)
    answered_at: datetime


class SetupWorkflowReport(SetupEvidenceModel):
    workflow_key: str = Field(min_length=1, max_length=200)
    expected_revision: int = Field(strict=True, ge=0)
    result: SetupResult


class SetupReport(SetupEvidenceModel):
    role_verification_request: SetupRoleCheckRequest | None = None
    workflow_checks: dict[str, list[SetupRoleCheckRequest]] = Field(
        default_factory=dict, max_length=100
    )
    status: Literal[
        "running", "needs_input", "success", "partial", "failed", "interrupted", "cancelled"
    ]
    progress: SetupProgress
    workflow_results: list[SetupWorkflowReport] = Field(default_factory=list, max_length=100)
    workflow_keys: list[str] | None = Field(default=None, max_length=100)
    question: SetupQuestion | None = None
    recovery_condition: str | None = Field(default=None, max_length=2000)
    adoption_proposal: SetupAdoptionProposal | None = None

    @model_validator(mode="after")
    def valid_question(self) -> SetupReport:
        if sum(len(checks) for checks in self.workflow_checks.values()) > 100:
            raise ValueError("setup permits at most 100 bounded workflow checks")
        if (self.status == "needs_input") != (self.question is not None):
            raise ValueError(
                "needs_input requires a concrete question; other states cannot ask one"
            )
        if self.question and self.question.answer_state != "pending":
            raise ValueError("new reports can only ask pending questions")
        keys = [item.workflow_key for item in self.workflow_results]
        if len(keys) != len(set(keys)):
            raise ValueError("report each workflow only once")
        if self.workflow_keys is not None and (
            len(self.workflow_keys) != len(set(self.workflow_keys))
            or any(not key.strip() or len(key) > 200 for key in self.workflow_keys)
        ):
            raise ValueError("select unique nonblank workflow keys")
        if (
            self.question
            and self.question.response_channel == "existing_agent"
            and not self.question.workflow_keys
        ):
            raise ValueError("existing-session questions require selected workflow keys")
        return self


class SetupWorkflowOutcome(SetupEvidenceModel):
    receipt_id: int
    revision: int
    status: Literal["success", "failed", "unfinished", "needs_input", "cancelled", "interrupted"]
    result_ref: str
    activation_status: Literal["unknown", "pending", "blocked", "verified"] = "unknown"
    missing_activation_claims: list[str] = Field(default_factory=list)


class SetupReportReceipt(SetupEvidenceModel):
    revision: int
    status: str
    progress: SetupProgress
    question: SetupQuestion | None
    result_refs: list[str]
    checked_at: datetime
    adoption_proposal: SetupAdoptionProposal | None = None
    report_digest: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")


class SetupManagedExecution(SetupEvidenceModel):
    settings: dict[str, Any]
    binding_id: int
    admission_id: str
    job_ref: str
    slot_reserved: bool = False
    callback_started: bool = False
    cancel_requested: bool = False
    diagnostic: str | None = None
    resume_thread_id: str | None = None
    # Set only by authenticated managed admission, never by a worker report.
    adoption_authorized: bool = False
    phase: Literal["preparation", "verification", "role_verification", "completion"] = "preparation"
    adopted_delivery_digest: str | None = Field(default=None, pattern="^[0-9a-f]{64}$")
    verification_request_id: int | None = None
    coordinator_thread_id: str | None = None
    role_check: SetupNativeRoleCheck | None = None
    role_verification_request_ids: list[int] = Field(default_factory=list, max_length=100)
    preflight_failed: bool = False


class SetupWorkflowAdmission(SetupEvidenceModel):
    """Protected console admission; execution remains owned by its run and task."""

    run_plan_id: int = Field(gt=0)
    task_id: int = Field(gt=0)
    binding_id: int = Field(gt=0)
    project_dir: str = Field(min_length=1)
    preferences: dict[str, Any]
    bootstrap: Literal["core.project-setup"] = "core.project-setup"


class SetupAttempt(SetupEvidenceModel):
    """Versioned AgentRequest metadata; native execution evidence stays alongside it."""

    schema_version: Literal[1] = 1
    project_id: int
    attempt_ref: str
    root_request_id: int
    request_id: int
    predecessor_request_id: int | None = None
    successor_request_id: int | None = None
    revision: int = 1
    mode: Literal["setup", "update"]
    requested_scope: SetupScope = "infrastructure_only"
    entry_kind: Literal["existing_agent", "managed_ui"]
    session_id: int | None
    runtime: str
    thread_id: str | None = None
    workflow_keys: list[str]
    observed_receipt_revisions: dict[str, int]
    outcomes: dict[str, SetupWorkflowOutcome] = Field(default_factory=dict)
    status: Literal[
        "queued",
        "running",
        "needs_input",
        "success",
        "partial",
        "failed",
        "interrupted",
        "cancelled",
    ] = "running"
    managed: SetupManagedExecution | None = None
    progress: SetupProgress | None = None
    question: SetupQuestion | None = None
    recovery_condition: str | None = None
    reports: list[SetupReportReceipt] = Field(default_factory=list)
    answers: list[SetupAnswer] = Field(default_factory=list)
    remaining_workflow_keys: list[str] = Field(default_factory=list)
    revalidate_workflow_keys: list[str] = Field(default_factory=list)
    partial_changes_possible: bool = False
    adoption_proposal: SetupAdoptionProposal | None = None
    workflow_admission: SetupWorkflowAdmission | None = None
    workflow_checks: dict[str, list[SetupRoleCheckRequest]] = Field(
        default_factory=dict, max_length=100
    )
    adopted_delivery_digest: str | None = None
    applied_workflow_results: dict[str, str] = Field(default_factory=dict)


class SetupStartOut(BaseModel):
    attempt: SetupAttempt
    attached: bool
    claim_token: str | None = None
    run_plan_id: int | None = None
    run_id: int | None = None
    task_key: str | None = None
    guidance_ref: dict[str, Any] = Field(default_factory=lambda: dict(SETUP_GUIDANCE_REF))
    next_action: str


class SetupAdmissionState(BaseModel):
    """Scalar ownership evidence, independent of full setup/report compatibility."""

    model_config = ConfigDict(strict=True)
    project_id: int
    request_id: int
    entry_kind: Literal["managed_ui"]
    status: Literal[
        "queued",
        "running",
        "needs_input",
        "success",
        "partial",
        "failed",
        "interrupted",
        "cancelled",
    ]
    reservation: Literal["true", "false"]
    admission_id: str = Field(min_length=1)
    project_dir: str = Field(min_length=1)

    @property
    def slot_reserved(self) -> bool:
        return self.reservation == "true"


class SetupWorkOut(BaseModel):
    run_plan_id: int
    run_id: int | None
    task_key: str
    run_status: Literal["draft", "started", "completed", "failed", "aborted"]
    delivery_status: DeliveryStatus | None
    busy: bool
    reason: str | None
    can_continue: bool
    can_cancel: bool
    can_answer: bool


class ProjectSetupOut(BaseModel):
    project_id: int
    summary_only: bool = False
    eligible: bool
    folder_status: Literal["directoryless", "available", "unavailable"]
    status: Literal[
        "ineligible", "folder_unavailable", "setup_needed", "updates_available", "current"
    ]
    binding_id: int | None = None
    project_folder_issue: str | None = None
    setup_reminder_dismissed_at: datetime | None = None
    update_reminder_dismissed_at: datetime | None = None
    configured_count: int = 0
    update_count: int = 0
    unknown_count: int = 0
    workflows: list[SetupWorkflowOut] = Field(default_factory=list)
    current_attempt: SetupAttempt | None = None
    work: SetupWorkOut | None = None
    launch_preferences: dict[str, Any] = Field(default_factory=dict)
    delivery_defaults_digest: str
    attempt_diagnostic: str | None = None
    guidance_ref: dict[str, Any] = Field(default_factory=lambda: dict(SETUP_GUIDANCE_REF))
    notice: str | None = None
    detail_ref: dict[str, Any]
    next_action: str
