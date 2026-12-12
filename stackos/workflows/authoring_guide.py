"""Canonical workflow authoring guidance for StackOS agents."""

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


def project_setup_method() -> ProjectSetupMethod:
    return ProjectSetupMethod(
        shared_prompt=(
            "Complete this project's selected workflow setup using workflow_setup_protocol, "
            "agent_materialization_policy and setup_completion_contract below. Both existing-agent "
            "and managed entrypoints use this same method with the selected mode instruction. "
            "First inspect the repository's purpose, instruction entrypoints, current host files, "
            "extensions and checked setup receipts. Narrow workflowTemplate.list summaries "
            "using the user's goals. Compare workflowTemplate.describe candidates by "
            "spec.experience.outcome, spec.when_to_use and spec.when_not_to_use. "
            "The user need not know workflow names. Reuse configured methods that still fit. "
            "A goal answer describes intended project work, not an exact catalog operation name. "
            "For development goals such as building and running a local app, prepare applicable "
            "engineering guidance when its boundaries fit the repository; selecting that setup "
            "does not require executing a full delivery or build. A one-off local command does "
            "not need a new workflow solely because the catalog lacks that operation. Keep setup "
            "readiness separate from command execution and its actual authority. "
            "Resolve apparent project instruction conflicts by precedence and scope, inspecting "
            "current configuration and scripts. Follow clear applicable authority and identify "
            "stale documentation. Ask only for missing intent or a material unresolved choice: "
            "report needs_input with a bounded actionable question in concrete project terms, "
            "retain completed evidence and continue independent setup. Describe an unattempted "
            "build/run as not attempted, never as a build failure. Unknown legacy provenance "
            "is not missing setup: inspect and adopt valid "
            "existing adaptations without inventing prior versions or forcing rewrites.\n\n"
            "Resolve each selected effective workflow, extension, main-agent skill preset and "
            "specialist presets from their actual origins. Read complete applicable sources, "
            "including referenced rules, before adapting them. Map required/recommended/selected "
            "optional roles to exact files or session packets; keep main-agent orchestration "
            "distinct from specialists and installed skills. Preserve the full applicable "
            "operating contract and intentional compatible local choices. Map source obligations "
            "to adapted targets and evidence, including review independence, recovery/resume, "
            "verification, scope/permissions, browser routes and nonblocking followups wherever "
            "the selected sources declare them. Retain their conditions and ownership; never "
            "impose engineering policy on unrelated workflows. Explain compatible adaptations "
            "and only omit obligations where the source permits it, citing the policy and reason. "
            "Material unresolved loss prevents that workflow's completion.\n\n"
            "Apply that coverage to host files, saved inline contracts and session-only packets "
            "alike. An inline host needs the complete applicable adapted role contract, not a "
            "short task summary. Keep source identity and project references in the existing "
            "provenance; native host/model choices and occurrence facts retain their owners. "
            "Preserve conditional duties: implementation and commits apply to assigned source "
            "work, not evidence-only verification. Compare the submitted contract with what the "
            "native session actually consumed before claiming activation.\n\n"
            "Keep internal setup handoffs concise and sufficient: disposition, actual scope "
            "and outcome, project/attempt/revision and actual run/task refs, source-to-target "
            "role identities, decisive "
            "proof, preserved or unresolved obligations, activation limits and next action. "
            "Put detailed checks and obligation mappings once in the existing setup receipt; "
            "a reference-only outcome is insufficient. Preserve every required report field "
            "and the complete adapted operating guidance and requested deliverables. Do not "
            "compact substantive content, nested domain followups or safety conditions into "
            "a summary. Human updates explain outcomes and decisions without replaying proof. "
            "References identify owner, project, record and applicable candidate/revision. "
            "Recover workflow outputs through runPlan.getStep(raw), ordinary ticket receipts "
            "through tracker.brief(raw), setup receipts through projectSetup.get(workflow_key) "
            "then detail_field=successful or latest_result, and "
            "artifacts/resources through their declared owners. Read necessary missing or "
            "changed detail, not unchanged history. Missing, stale or inaccessible references "
            "require safe authorized inline facts where permitted or an explicit gap. On "
            "continuation pass current amendments, remaining obligations and evidence changes "
            "with retained attempt/session identities; preserve partial and reused proof and "
            "frozen native instructions. These are reporting rules, not new authority, phases "
            "or length limits.\n\n"
            "Use agent judgment, not a keyword router or semantic policy engine. Ordinary goals "
            "later activate the matching configured method; a newly relevant goal can select and "
            "set up a catalog workflow within current setup authority. A harmless question "
            "does not require setup or a business run. Setup authority never authorizes business "
            "execution, provider mutation or unrelated workflows. Offer a bounded safe alternative "
            "when a requested expansion lacks authority. Preserve credentials, host/model "
            "settings, "
            "unrelated files and frozen queued/running execution snapshots. Re-read current "
            "occurrence amendments on resume: later authorized scope can supersede an older "
            "preparation hold, without rewriting reusable sources or historical snapshots.\n\n"
            "Ordinary Setup and Update request ready_to_use: adaptation, canonical configuration "
            "and verified activation. Only explicit infrastructure_only stops after preparation; "
            "never silently downgrade requested activation. Resolve the smallest sufficient safe "
            "activation method from the selected effective workflow and presets, not a core "
            "domain rule. Inspect actual saved defaults, role bindings and local lifecycle rules "
            "at their existing owners. Reconcile incompatible manual/automatic instructions and "
            "use canonical reviewed adoption/readback within current permissions, preserving "
            "compatible customization and supported host/model/provider preferences. Task "
            "overrides cannot prove missing project defaults. Missing local-admin capability "
            "stays an actionable required gap for the authorized owner; a worker cannot grant it. "
            "Managed console Setup/Update runs the existing core.project-setup control workflow "
            "through normal task delivery: infrastructure_only has one prepare mirror; "
            "ready_to_use has prepare and activate-verify mirrors. Work is visible through "
            "their actual run/task/ticket refs. This control run grants no business execution "
            "authority. Infrastructure-only scope returns remaining activation obligations "
            "without adopting execution defaults. Existing-agent setup retains its session-owned "
            "start/report protocol "
            "and does not silently launch managed work.\n\n"
            "Keep verification inside the existing owning setup/task. First reuse actual completed "
            "delivery, independent review and closeout evidence only for claims covered at the "
            "current project, source, saved-default, native-session and environment basis. Record "
            "covered and missing claims explicitly; perform only missing or invalidated small "
            "harmless native/configuration/behavior checks through the authorized existing owner. "
            "For managed work, use the admitted run's never-started verification assignment "
            "for fresh loading "
            "after accepted adoption; keep already-started and resumed snapshots frozen. "
            "Consume required_role_claims from the effective setup_activation_method. When the "
            "project requires reviewer test/scratch writes, declare execution_requirements."
            "filesystem_write=true through canonical defaults adoption (or the bounded setup "
            "role proposal); preserve explicit false for inspection-only review. When the "
            "method requires reviewer tool, scratch-write or isolated-fixture capability, the "
            "selected reviewer itself performs a project-selected bounded representative check. "
            "A generic successful native conversation or coordinator verification_status cannot "
            "cover that role. Bind the check to the current project/binding, actual role, host, "
            "source ref/digest when source-backed, resolved settings, native invocation and "
            "environment. Record setup_activation_checks in native outputs with claims, status, "
            "environment_ref and evidence_ref pointing to command, exit and observed results. "
            "Reference canonical completed task_phase evidence (task_id, ticket_id, attempt, "
            "phase, invocation_id and outcome_digest), including retained historical attempts. "
            "In managed prepare, return setup_report with the selected workflows, preparation "
            "evidence, any adoption_proposal and missing workflow_checks. When native behavior "
            "is still pending, report partial with the affected result unfinished, "
            "verification.checks.behavior.status=unknown and pending activation coverage. "
            "Keep syntax, registration and references passed or justifiably not_applicable; "
            "do not label unexecuted behavior passed or not_applicable. For ready_to_use select "
            "workflow_checks for all remaining claims, including saved_defaults, "
            "native_consumption and applicable role claims. Exclude completed current coverage. "
            "Each check names its "
            "actual role, exact claims, bounded project-selected instructions, environment_ref "
            "and evidence_ref. One missing role uses the verification mirror; multiple distinct "
            "roles use ordinary children with normal delivery and independent review before "
            "Main combines their completed references. Reuse both phases when they cover the "
            "selected claims. Return setup_activation_checks for your assigned check; never "
            "invent a reference to your own unfinished invocation. The existing owner derives "
            "that reference from the unchanged completed native receipt and fills only the "
            "matching predeclared slots. Adoption, readiness evidence and canonical step "
            "acceptance commit together. Recovery uses the same run/tickets and retained "
            "native sessions; no setup-only queue, successor dispatcher or receipt store exists. "
            "Reuse unchanged covered claims; changed relevant source/settings/capability or "
            "environment requires only the missing bounded checks. Normal approvals apply; a "
            "denial stops that write and dependent proof, while authorized alternatives and "
            "unaffected work continue. Missing required proof stays unfinished. Explicit stopped "
            "review replacement belongs to the authorized recovery owner, preserving candidate, "
            "delivery and failed reviewer history; never auto-replace or broaden global trust. "
            "Do not create a competing setup run, separate full verification workflow or "
            "business run merely to establish readiness, or add nested "
            "queue/wait/drain machinery solely for proof. Preserve independent review where "
            "applicable; routine standalone setup follows its effective method and genuine current "
            "evidence. Aborted, incomplete, simulated or another project's evidence cannot become "
            "completed activation. Keep prepared files, canonical saved readback, actual native "
            "consumption, reused evidence and newly executed checks distinct in the existing "
            "receipt. Missing required proof leaves ready_to_use unfinished, never success with "
            "activation_pending or a required followup. For non-engineering workflows choose their "
            "own safe readiness method conditionally; never execute unrelated finance "
            "transactions, publication, communications or trading to prove setup. An unavailable "
            "safe method or "
            "capability remains explicit; defer genuine per-run business inputs separately.\n\n"
            "Check syntax, registration, required-role and reference coverage, and bounded actual "
            "host behavior. Prove loading/reload before claiming active; hashes or phrase checks "
            "alone do not prove it. Exercise ordinary matching/new goals, a harmless question, "
            "an unauthorized expansion with a safe alternative and representative applicable "
            "recovery/authority behavior. Use isolated fixtures, not a mandatory whole business "
            "run. Report each workflow independently through the existing projectSetup report "
            "contract with actual changes, proof, readiness and remaining gaps. Preserve earlier "
            "success and partial edits when another workflow needs input or fails. In reports, "
            "send each inspected source's exact kind/key/origin/ref/version/digest and omit its "
            "content body. The receipt owner resolves matching current sources and retains full "
            "snapshots; source reading, obligation coverage and actual proof are still required."
        ),
        mode_prompts={
            "setup": (
                "Inspect before writing. Derive the smallest relevant workflow set from known "
                "project intent; ask about the missing goal only if the repository and request "
                "do not establish it. Adopt verified existing setup where compatible. Materialize "
                "only missing or demonstrated incomplete guidance within the authorized host "
                "surface, then validate and report against requested_scope. Stop at infrastructure "
                "readiness only for explicit infrastructure_only; otherwise complete required "
                "activation through the authorized existing owners."
            ),
            "update": (
                "Inspect before writing. Compare three inputs per workflow: previous successfully "
                "applied source snapshots, current local adaptations/overrides, and new effective "
                "template/orchestrator/specialist sources. Identify source changes and local "
                "intent separately. Preserve compatible overrides and all applicable current "
                "obligations. Unknown previous provenance stays unknown; inspect/adopt against "
                "current sources. Ask a concrete question for a true incompatibility and finish "
                "independent workflows. Revalidate affected guidance and only missing or "
                "invalidated activation proof under requested_scope; report checked changes; "
                "do not advance an unsuccessful workflow's applied sources."
            ),
        },
        inputs={
            "mode": "Exactly setup or update; select the matching mode_prompt, not another method.",
            "requested_scope": (
                "ready_to_use for ordinary Setup/Update, or explicit infrastructure_only. "
                "Scope does not expand surface permissions or authorize business execution."
            ),
            "project_scope": (
                "Observed project ID, selected folder and binding/session refs; "
                "no invented anchors."
            ),
            "intent": (
                "The user's goal and optional change note, plus relevant repository intent; "
                "omit unknown values."
            ),
            "setup_state": (
                "projectSetup.get detail_ref and checked per-workflow receipt revisions; "
                "fetch evidence as needed."
            ),
            "attempt": (
                "Existing attempt/request/session/revision and actual run/task/ticket refs, "
                "when admitted; "
                "never expose claim tokens in prose."
            ),
            "workflow_selection": (
                "Known relevant keys and reasons, if any; infer missing selections from goals, "
                "never require a user tutorial."
            ),
        },
        session_start_notices=PROJECT_SETUP_NOTICES,
        question_examples={
            "missing_goal": "What result should this project help you achieve first?",
            "conflicting_override": (
                "Your local setup permits publishing without review, but the updated method "
                "requires independent review. Keep publication disabled while I retain your "
                "other choices and prepare the required review path?"
            ),
        },
        result_messages={
            "success": (
                "Workflow setup is checked. Here is what changed, what is ready and what "
                "remains before execution."
            ),
            "adopted": (
                "Existing setup was checked and adopted. Prior source versions remain unknown "
                "where no evidence exists."
            ),
            "partial": (
                "Some workflows are checked; others still need attention. Successful results "
                "and partial edits are preserved."
            ),
            "needs_input": (
                "A setup choice needs your answer. Independent workflow updates can still finish."
            ),
            "activation_pending": (
                "Guidance is prepared, but loading is not verified. Reload the supported host "
                "and recheck before calling it active."
            ),
        },
        report_guidance=[
            "Read the report schema once via toolbox.describe with "
            'tool_names=["projectSetup.report"]. Follow described_tools[0].inputSchema.'
            "properties.report to $defs.SetupReport, retaining the parent schema's $defs for "
            "nested references. Check status, progress, workflow_results and any question, "
            "adoption_proposal or workflow_checks. Managed workers use this read-only schema "
            "for setup_report and must never invoke projectSetup.report.",
            "For adoption_proposal.roles entries set expected_digest as follows. "
            + SETUP_ROLE_DIGEST_RULE,
            "Existing-agent entry admits/attaches through projectSetup.start after inspection. "
            "Only its owning session uses projectSetup.report with the admitted request/claim, "
            "expected revision and observed workflow receipt revisions. Attached callers gain "
            "no writer authority; questions/answers remain in that session.",
            "Managed step mirrors are already admitted to core.project-setup. Return the normal "
            "native envelope with setup_report in JSON-encoded outputs; do not call the legacy "
            "report writer, create another run or change task/step lifecycle. A concrete "
            "needs_input report returns native blocked. Console answer/continue/abort use the "
            "existing run/task owners, preserving accepted preparation and exact sessions. "
            "Ordinary proof children return their assigned check outputs through normal "
            "delivery/review.",
            "For pending managed preparation, use setup_report.status=partial and the affected "
            "workflow result.status=unfinished. A valid verification.checks.behavior value is "
            '{"status":"unknown","evidence_ref":"setup/selected-native-check",'
            '"reason":"The selected native verification has not executed yet."}. '
            "Retain the actual source, role, adaptation and static-check evidence, pending "
            "activation_proof with missing claims, and matching workflow_checks; this fragment "
            "does not replace the complete report. Success still requires completed checks "
            "and the requested scope's current activation proof.",
            "Assemble all final output fields before serializing outputs once. Parse that exact "
            "final string as one JSON object, validate its setup_report against SetupReport "
            "and the completion contract, and validate the native envelope. Emit the checked "
            "payload unchanged; any later edit requires revalidation. A previously validated "
            "saved file does not validate a reconstructed final response.",
            "For each success supply SetupResult.verification: actual source snapshots/digests, "
            "role_mapping, source obligations and targets/reasons, local_adaptations, "
            "syntax/registration/references/behavior checks, activation evidence and the separate "
            "readiness tuple plus structural/strict validation refs and exact deferred inputs.",
            SETUP_ROLE_MAPPING_RULE,
            "Agent and independent review judge semantic coverage; structural receipt validation "
            "cannot prove it. Unresolved obligations, material loss or missing required proof "
            "must not be reported as success. Report failed/unfinished/needs_input/interrupted/"
            "cancelled results with actual partial changes and recovery conditions, retaining "
            "the previous successful sources.",
            "An attempt may finish partial while an independent workflow succeeds. Preserve result "
            "refs and checked revisions; re-read fresh state on recovery, do not repeat completed "
            "work blindly, and never reset history or edit frozen executions.",
        ],
    )


MINIMAL_WORKFLOW_TEMPLATE_YAML = """schema_version: stackos.workflow-template.v1
key: custom.example-review
name: Example Review
version: 0.1.0
description: Review bounded project context and produce a next-step plan.
domain: custom
owner:
  team: Project
experience:
  problem: Project history is easy to lose or reconstruct incorrectly.
  outcome: A source-linked memory review and explicit next-step recommendation.
  operator_path:
    - State the question and review the recommendation.
  agent_path:
    - Read bounded context, expose gaps, and stop before implicit follow-up work.
  safe_stopping_points:
    - Stop after the recommendation unless follow-up is explicitly authorized.
when_to_use:
  - A reusable agent workflow should review context before planning.
when_not_to_use:
  - The user asked for one direct provider action with no durable workflow state.
skill_requirements:
  - skill_ref: stackos:stackos
    requirement: recommended
    purpose: Teach the main agent StackOS workflow, run-plan, tracker, and evidence mechanics.
inputs:
  - key: goal
    name: Goal
    type: string
    required: true
context_requirements:
  - id: recent_runs
    source: runs
    fields: [kind, status, last_step, metadata_json]
    max_items: 10
    return_mode: compact
policies:
  - key: agent-decides
    kind: boundary
    description: StackOS stores state and executes explicit calls; the agent decides strategy.
steps:
  - id: clarify-goal
    title: Clarify Goal
    purpose: Restate the goal, assumptions, constraints, and missing inputs.
    input_refs: [goal]
    output_refs: [context_summary]
  - id: review-context
    title: Review Context
    purpose: Read bounded prior evidence before recommending next work.
    context_refs: [recent_runs]
    depends_on: [clarify-goal]
    output_refs: [recommended_plan]
outputs:
  - key: context_summary
    name: Context Summary
    type: object
    required: true
  - key: recommended_plan
    name: Recommended Plan
    type: object
    required: true
failure_handling:
  - If context is insufficient, return missing context requirements instead of inventing facts.
"""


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


def workflow_authoring_guide() -> WorkflowAuthoringGuideOut:
    """Return the single StackOS workflow authoring contract."""

    return WorkflowAuthoringGuideOut(
        title="StackOS Workflow Authoring Guide",
        summary=(
            "Use this operation as the canonical agent contract for selecting one workflow "
            "intent mode, authoring or customizing the reusable method when needed, setting up "
            "project-adapted agents deterministically, and executing only after strict readiness. "
            "Repository docs and installed skills should point here and keep only repo-local "
            "summaries that are tested against this contract."
        ),
        audience=[
            "Agents working outside the StackOS source checkout",
            "Operators reviewing reusable workflow templates",
            "Plugin authors shipping built-in workflow templates",
        ],
        response_guidance=[
            "Compact identifies intent and phase boundaries. For setup, updates, customization "
            "or authoring request response_mode=raw once for the full procedure, policies and "
            "examples. Go directly to raw when intent is known.",
            "Examples assume a bound bridge that injects project_id. For global sessions and "
            "project-scoped CLI calls supply the chosen existing project ID explicitly.",
            "Do not request both agentPreset.resolveForWorkflow and "
            "skillPreset.resolveForWorkflow for the same setup unless a standalone skill packet is "
            "needed; the agent resolution response already includes skill presets.",
        ],
        intent_modes=[
            WorkflowAuthoringMode(
                key="setup_existing",
                use_when=(
                    "The operator selected an existing workflow and wants recurring, "
                    "project-local agent capability prepared without running the workflow."
                ),
                mutation_boundary=(
                    "May create or confirm the workspace binding, materialize reviewed "
                    "host-local execution contracts when the host supports them, update "
                    "useful workspace profile hints, and save a non-empty validated workflow "
                    "extension only when durable project setup is actually needed."
                ),
                completion_condition=(
                    "The effective workflow and preset topology are resolved, required roles "
                    "are materialized or have an explicit session-only fallback, structural "
                    "validation passes, strict validation reports either success or exact "
                    "deferred prerequisite keys. Managed entry records this work in its admitted "
                    "core.project-setup run; no configured business run or output was created."
                ),
                next_mode="prepare_prerequisites or execute",
            ),
            WorkflowAuthoringMode(
                key="customize_existing",
                use_when=(
                    "An existing workflow still represents the same operator-facing job but "
                    "needs project defaults, selected context, guardrails, roles, approvals, "
                    "or step guidance."
                ),
                mutation_boundary=(
                    "Use workflowExtension.validate/upsert against the existing workflow key. "
                    "Do not save or fork a template unless the reusable workflow identity "
                    "actually changes."
                ),
                completion_condition=(
                    "The reviewed non-empty extension is saved, the effective workflow is "
                    "re-described and re-resolved, and setup_existing verification passes."
                ),
                next_mode="setup_existing",
            ),
            WorkflowAuthoringMode(
                key="author_project",
                use_when=(
                    "The project needs a genuinely new reusable method that is local to one "
                    "project or user and does not require a distributed plugin package."
                ),
                mutation_boundary=(
                    "Draft and validate without writes; call workflowTemplate.save only after "
                    "explicit operator authorization of the complete template. Saving uses "
                    "the normal project-scoped setup toolbox, not a run-step grant. Reuse "
                    "existing resources, actions, agent presets, and skill presets whenever "
                    "possible."
                ),
                completion_condition=(
                    "The complete project/user template validates, is explicitly approved and "
                    "saved, then passes setup_existing verification."
                ),
                next_mode="setup_existing",
            ),
            WorkflowAuthoringMode(
                key="publish_plugin",
                use_when=(
                    "The reusable workflow is intended for distribution or requires new plugin "
                    "capabilities, providers, resources, actions, presets, or navigation."
                ),
                mutation_boundary=(
                    "Repository/package changes require explicit implementation authority and "
                    "must evolve manifests, schemas, connectors, templates, presets, tests, "
                    "docs, grants, and readiness together."
                ),
                completion_condition=(
                    "The complete package passes mechanical gates, domain/provider review, "
                    "black-box agent review, and representative run-plan verification."
                ),
                next_mode="setup_existing",
            ),
            WorkflowAuthoringMode(
                key="one_off_run",
                use_when=("The work is multi-step or audited but not a reusable operating method."),
                mutation_boundary=(
                    "Create only one concrete run plan after its bounded inputs, grants, and "
                    "approval requirements validate; do not create a reusable template, "
                    "extension, or host-local agent installation."
                ),
                completion_condition=(
                    "The one-off plan reaches its explicit closeout with evidence and no "
                    "unintended reusable setup state."
                ),
            ),
            WorkflowAuthoringMode(
                key="execute",
                use_when=(
                    "The operator wants one occurrence of an already selected and prepared "
                    "workflow to run."
                ),
                mutation_boundary=(
                    "Strictly validate concrete inputs and execution readiness before "
                    "runPlan.create; after start, mutate only through active-step grants."
                ),
                completion_condition=(
                    "Run-plan, tracker, approval, output, and evidence state agree at the "
                    "workflow's declared terminal condition."
                ),
            ),
        ],
        principles=[
            "Projects store durable state, workflow templates define reusable methods, "
            "and run plans are concrete execution instances.",
            "Templates are inert contracts. Agents decide strategy; StackOS validates "
            "state, resolves safe refs, executes explicit calls, and records audit.",
            "Start with the problem AI should help solve, the useful outcome, and the "
            "operator and agent experience before choosing steps, roles, or tools.",
            "A workflow identity should represent one end-to-end job the operator can "
            "ask for, not a composable stage that must be chained with other workflows "
            "to finish one deliverable.",
            "Create a new template only when the reusable method is genuinely new.",
            "Use a workflow extension when an existing workflow only needs project "
            "defaults, selected context, guardrails, agent/skill requirements, or step guidance.",
            "Use a one-off run plan when the work is not reusable.",
            "Optional branches such as media generation, provider execution, or extra "
            "review depth belong inside the workflow with explicit approvals and "
            "optional action contracts when they are part of the same job.",
            "Keep domain behavior in plugins through manifests, resources, actions, "
            "templates, and extensions.",
            "Agents decide business strategy and project adaptation. Workflow setup mechanics, "
            "allowed writes, readiness gates, and completion evidence must be deterministic.",
        ],
        project_workflow_authoring_path=[
            "Select author_project only when no existing workflow plus project extension "
            "represents the same operator-facing job. Use customize_existing otherwise.",
            "Bind the intended project, then write the compact experience contract first: "
            "problem, outcome, operator_path, agent_path, recovery, and safe stopping points. "
            "Public prerequisites and proof belong under public only for a reviewed public "
            "catalog workflow.",
            "Draft one complete reusable job with stable identity, bounded inputs/context, "
            "existing agent and skill preset refs, policies, approvals, ordered steps, outputs, "
            "and failure handling. Do not add plugin package files for a project/user template.",
            "Call workflowTemplate.validate on the complete draft in the intended project. "
            "Validation is read-only and must precede save. Check enabled extension conflicts "
            "and preserve referenced step IDs. If a rename is necessary, inspect the full "
            "workflowExtension.get and plan the complete remap. Only with authority, disable "
            "the extension via workflowExtension.upsert(enabled=false), revalidate and save. "
            "Validate and upsert the remapped fields with enabled=true before any new run.",
            "Use the operator's explicit request or approval to save the validated draft with "
            "workflowTemplate.save through the bound project toolbox. Do not ask again when "
            "that authority is already clear. Pass the draft as template_json or template_yaml "
            "and use source=project or source=user; both remain owned by the bound project. "
            "Do not claim metadata.builtin=true. Saving neither creates a run nor grants "
            "execution permission.",
            "After save, enter setup_existing: describe the saved template, resolve its roles, "
            "check readiness, materialize host-local execution contracts, and run structural "
            "plus strict read-only plan validation. Do not create a run during authoring/setup.",
        ],
        complete_package_scope=[
            "Plugin manifest entries for capabilities, providers, resources, actions, "
            "and navigation when the workflow belongs to a domain. Workflow templates, "
            "agent presets, and skill presets ship from the standard plugin directories.",
            "Resource schemas with ui_schema, record_kind, and agent_guidance for durable "
            "state the workflow reads or writes.",
            "Action contracts and connector registrations for executable provider or "
            "internal operations, or explicit deferred execution_mode/deferred_reason "
            "when a connector is intentionally not executable.",
            "Workflow templates that encode reusable inputs, context, contracts, "
            "approval gates, grants, ordered steps, outputs, policies, failure handling, "
            "and a compact human-and-agent experience contract.",
            "Agent presets for specialist roles and skill presets for the main-agent "
            "orchestrator loop, all marked for project adaptation when generic.",
            "Provider setup context in manifest provider config when external actions "
            "need registration, connection, API-key, billing, or docs URLs.",
            "Tests and docs proving the package loads, resolves, validates, reports "
            "readiness, creates run plans, grants tools, and keeps business invariants visible.",
        ],
        package_authoring_path=[
            "Use this package path only for publish_plugin. Project/user custom workflows "
            "follow project_workflow_authoring_path and do not require plugin source changes.",
            "Define the package boundary first: domain, reusable method, generic vs "
            "project-specific facts, and the level of operator adaptation expected.",
            "Write experience.problem, experience.outcome, operator_path, agent_path, "
            "safe stopping, and recovery before designing the run. For reviewed built-in "
            "public workflows, write public.prerequisites and public.proof separately.",
            "Name the operator-facing job and expected closeout first. If one user "
            "request would need several new workflow templates to complete, collapse "
            "those stages into one workflow with ordered steps.",
            "Inventory existing plugins, resources, actions, workflows, agent presets, "
            "skill presets, and provider setup before creating new names.",
            "Model durable state and invariants before steps: decide which records are "
            "the source of truth, which fields drive readiness, and which claims must "
            "be auditable later.",
            "Treat resources as future memory and artifacts as bulky evidence or output "
            "blobs. The workflow closeout should write a queryable resource index that "
            "points at artifacts, decisions, approvals, and follow-up hooks.",
            "Do not use artifact.create as a default scratchpad. Intermediate drafts, "
            "research notes, angle exploration, and review scratch belong to the local "
            "project's agent conventions until the workflow intentionally preserves an "
            "approved output, final packet, durable evidence, operator-approved draft, "
            "or other retained blob. For iterative workflows, set "
            "metadata.artifact_grant_policy=explicit and grant artifact.create, "
            "artifact.update, artifact.archive, and artifact.supersede only on durable "
            "artifact steps.",
            "Separate reasoning roles from mechanical execution roles: decision makers, "
            "adversarial reviewers, operators, and the main orchestrator must have "
            "clear non-overlapping authority.",
            "Reuse or adapt existing generic presets before inventing new agents. Add "
            "a specialist preset only when it owns a materially distinct boundary.",
            "Define the terminal condition explicitly. A cross-workflow handoff returns "
            "the next safe path; it does not authorize starting or mutating that workflow.",
            "Draft the package together: manifest resources/actions, workflow templates, "
            "agent presets, skill presets, docs, and tests should evolve as one contract.",
            "Wire runtime execution explicitly: action refs, resource refs, auth/provider "
            "requirements, approval gates, run-plan grants, tracker evidence, and "
            "readiness diagnostics.",
            "For workflow-backed tracker work, keep the run-plan step mirror tickets "
            "as the one execution spine. Create child tickets with run_plan_id and "
            "step_id at creation time, attach them to the relevant step ticket, and "
            "add dependency edges so the workflow graph has exactly one root: the "
            "first workflow step mirror.",
            "Validate mechanically with manifest/template loaders, workflowTemplate.validate, "
            "agentPreset.resolveForWorkflow, readiness.check, and read-only runPlan.validate. "
            "Use runPlan.create only in a deliberate execution smoke with complete inputs and "
            "cleanup/audit expectations, never as workflow infrastructure setup proof.",
            "Verify behavior against the real source of truth for the domain, not only "
            "against local docs or the implementation that was just written.",
            "Run a black-box agent audit with a vague realistic request and no expected "
            "workflow key. Record discovery burden, guessing, missing context, tool and "
            "output clarity, approval and recovery understanding, and selected-path confidence.",
            "For engineering delivery, include an explicit test-design gate before "
            "implementation. That gate should own TDD/red-first proof, automated "
            "checks, risk-appropriate manual proof depth, expected outcomes, and "
            "evidence artifacts. The orchestrator chooses that depth from quality, "
            "production risk, and user/business impact, not speed; full manual "
            "signoff or production-like rehearsal is required when the risk calls "
            "for it.",
            "Close with independent signoff, documentation updates, changelog/release "
            "notes when user-facing, and a clean diff that excludes temporary files.",
        ],
        workflow_setup_protocol=[
            WorkflowSetupPhase(
                key="infrastructure",
                purpose=(
                    "Prepare the selected workflow and its project-adapted agent execution "
                    "layer without collecting domain prerequisites or creating workflow work."
                ),
                ordered_actions=[
                    "Select intent mode setup_existing or customize_existing before any write. "
                    "If the request is ambiguous, ask one bounded question that distinguishes "
                    "existing setup, project customization, new project workflow, and execution.",
                    "When project ownership is uncertain and no setup write is yet authorized, "
                    "use workspace.resolve for read-only diagnosis. Once setup is authorized, "
                    "call workspace.startSession; use workspace.connect/bootstrap only when "
                    "StackOS requires explicit project identity.",
                    "Inspect repository intent and current setup. For ordinary goals narrow "
                    "workflowTemplate.list summaries by name and description. Use "
                    "workflowTemplate.describe in the same project for each candidate. Compare "
                    "spec.experience.outcome, spec.when_to_use and spec.when_not_to_use. Ask "
                    "only for missing intent. Report the selected key and reason before writes.",
                    "Read the selected workflowTemplate.describe with response_mode=raw and "
                    "inspect its existing extension before deciding whether a write is needed.",
                    "If a non-empty durable project overlay is required, call "
                    "workflowExtension.validate and then workflowExtension.upsert. Do not create "
                    "an "
                    "empty extension. Re-describe the effective workflow after the write.",
                    "Use compact agentPreset.resolveForWorkflow with include_contracts=true for "
                    "the final effective workflow. It includes main-agent skills. Read missing "
                    "or truncated applicable contracts individually via agentPreset.describe or "
                    "skillPreset.describe with response_mode=raw. Apply project_adaptation_ref "
                    "from project_adaptations. Reuse complete, already read current contracts.",
                    "Discover the project's instruction entrypoint(s) and follow their routed "
                    "scoped guidance; do not require a particular filename or directory tree. "
                    "Inspect existing host-local agent, skill, command, and orchestrator files. "
                    "Produce an exact required/recommended/optional role materialization plan "
                    "before editing them.",
                    "Resolve workflow and preset package references from their effective response "
                    "origin, not an assumed source checkout. On a fresh or resumed session, "
                    "re-resolve the current directory binding, effective workflow, extension, "
                    "presets, readiness, provider route, phase grants, and relevant external "
                    "state before relying on them.",
                    "Materialize or update host-local execution contracts according to "
                    "agent_materialization_policy, preserving unrelated operator-authored "
                    "content and recording applicable workflow keys, source preset versions, "
                    "and file mappings.",
                    "Use projectSetup.get(workflow_key) source identities, then detail_field "
                    "available_sources, successful or latest_result and source_ref for a single "
                    "source. Follow pinned continuations. For updates compare previous applied "
                    "source evidence, current local "
                    "adaptations and new effective sources. Preserve compatible local choices; "
                    "adopt verified legacy setup without invented prior versions or forced "
                    "rewrites. "
                    "Isolate real conflicts to their workflows while independent setup completes.",
                    "Call readiness.check for the final effective workflow. Treat "
                    "structurally_ready as the infrastructure gate; never interpret "
                    "missing_count=0 "
                    "as execution readiness when context_status=not_evaluated.",
                    "Call runPlan.validate with enforce_required_inputs=false for structural "
                    "proof, "
                    "then with enforce_required_inputs=true and only known defaults/inputs to "
                    "expose "
                    "the exact deferred prerequisite gate. Both calls are read-only.",
                    "Return the complete setup_completion_contract without starting the configured "
                    "business workflow. Managed work returns through its admitted "
                    "core.project-setup run.",
                ],
                allowed_writes=[
                    "The workspace binding created or reused by workspace.startSession after setup "
                    "authority and project identity are established.",
                    "Reviewed host-local execution-contract files when the operator requested "
                    "workflow/local-agent setup and project guidance permits those files.",
                    "A validated, non-empty workflow extension needed for durable project "
                    "defaults, "
                    "selected context, guardrails, or workflow-field overrides.",
                    "Useful non-secret workspace profile hints after inspecting the project.",
                    "The console-admitted core.project-setup control run and its normal tracked "
                    "work; its existing owner controls lifecycle and acceptance.",
                ],
                completion_conditions=[
                    "The project binding and deterministic future binding path are explicit.",
                    "The exact workflow key, source, version, and effective extension state are "
                    "known.",
                    "Every required agent and skill preset resolves; required roles are "
                    "materialized "
                    "or have an explicit session-only fallback, and recommended omissions have "
                    "reasons.",
                    "structurally_ready is true and structural run-plan validation passes.",
                    "Strict validation either passes or reports only explicitly deferred "
                    "prerequisite "
                    "keys; context/provider readiness limitations remain visible.",
                    "Historical setup records, saved host or browser references, and host-local "
                    "artifacts were used only for navigation; current binding, effective "
                    "configuration, readiness, and authority evidence were re-resolved.",
                    "No configured business run or ad hoc proof run, business output, artifact, "
                    "resource, "
                    "decision, "
                    "learning, experiment, communication, or provider side effect was created.",
                ],
                prohibited_actions=[
                    "Do not create/start the configured business workflow or competing proof "
                    "tasks. Managed setup uses only its admitted core.project-setup run and "
                    "selected bounded checks through the existing owner.",
                    "Do not collect durable domain prerequisites or produce recurring/business "
                    "output.",
                    "Do not create an empty workflow extension or store a literal placeholder such "
                    "as "
                    "deferred, TBD, or unknown as if it were a real input.",
                    "Do not overwrite unrelated host-local files, create global domain agents, or "
                    "put "
                    "secrets, project ids, run state, or prerequisite values in agent files.",
                ],
            ),
            WorkflowSetupPhase(
                key="prerequisites",
                purpose=(
                    "Collect only durable workflow preparation data and save each value to its "
                    "declared owner without producing the workflow's recurring output."
                ),
                ordered_actions=[
                    "Bind the existing project and re-describe the effective workflow, extension, "
                    "and resolved preset topology.",
                    "Classify every missing value as infrastructure, durable_prerequisite, or "
                    "run_input "
                    "before asking the operator for it. If ownership is ambiguous, ask rather than "
                    "persisting a guess.",
                    "When the effective workflow or resolved orchestrator explicitly assigns a "
                    "durable "
                    "prerequisite to another workflow, return that workflow key as a safe "
                    "setup/operation "
                    "handoff instead of silently executing it. If the operator authorizes setup of "
                    "the "
                    "workflow family, resolve every selected workflow and materialize the "
                    "deduplicated "
                    "union of their required and recommended roles.",
                    "Ask only for missing durable_prerequisite values. Never ask for raw secrets "
                    "in "
                    "chat; use provider connection/setup flows and persist only safe refs.",
                    "Save safe stable defaults or refs in the validated workflow extension, "
                    "project "
                    "context in selected_context_json, and run-gated resources/decisions only "
                    "through "
                    "a dedicated onboarding run whose active step grants those writes.",
                    "Re-describe and re-check readiness. Preserve per-run inputs as unresolved "
                    "until a "
                    "concrete execution request supplies them.",
                    "Report durable values stored, remaining run inputs, provider/operator "
                    "blockers, "
                    "context evaluation status, and the next safe action; stop before business "
                    "output.",
                ],
                allowed_writes=[
                    "Validated safe workflow-extension defaults, selected context, guardrails, and "
                    "refs.",
                    "Approved project setup state through its owning operation.",
                    "Run-gated resources, artifacts, decisions, or learnings only inside an "
                    "explicit "
                    "onboarding run with active-step grants.",
                ],
                completion_conditions=[
                    "Every durable prerequisite is stored in one explicit source of truth or "
                    "reported "
                    "as a named blocker owned by the operator/provider.",
                    "Every remaining required value is classified as a concrete per-run input.",
                    "No recurring/business workflow output was produced.",
                ],
                prohibited_actions=[
                    "Do not persist per-run goals, final variants, provider object ids, or one-off "
                    "business decisions as project defaults.",
                    "Do not treat context_status=not_evaluated as ready and do not hide provider "
                    "blockers.",
                    "Do not start the recurring workflow merely to prove prerequisite setup.",
                ],
            ),
            WorkflowSetupPhase(
                key="operation",
                purpose="Execute one concrete occurrence of a prepared workflow.",
                ordered_actions=[
                    "Bind the existing project, describe the effective workflow, and resolve "
                    "current "
                    "agent/main-agent preset requirements without rewriting setup unless drift "
                    "exists.",
                    "Collect the concrete per-run inputs and selected route/variant decisions for "
                    "this "
                    "occurrence.",
                    "Call readiness.check and require execution_ready=true for the selected route, "
                    "or "
                    "stop with an explicit operator/provider blocker.",
                    "Call runPlan.validate with enforce_required_inputs=true and the concrete "
                    "inputs. "
                    "Repair every validation error before creating state.",
                    "Call runPlan.create only after strict validation succeeds, then start, claim "
                    "and "
                    "record steps, use only granted operations/actions, and preserve approvals.",
                    "Close only when run-plan, tracker, evidence, output, and approval state "
                    "agree.",
                ],
                allowed_writes=[
                    "The concrete run plan and its automatically mirrored workflow tracker state.",
                    "Only the resources, artifacts, actions, decisions, learnings, experiments, "
                    "and "
                    "communications granted to the active run-plan step.",
                ],
                completion_conditions=[
                    "Strict validation passed before run creation.",
                    "The selected execution route was ready or every remaining blocker is "
                    "explicit.",
                    "The workflow reached its declared terminal condition with truthful evidence "
                    "and "
                    "residual risk.",
                ],
                prohibited_actions=[
                    "Do not create a replacement plan to escape a recoverable blocked/stale run; "
                    "use "
                    "consistency and recovery operations.",
                    "Do not use direct setup writes or tracker lifecycle patches to bypass "
                    "run-plan "
                    "step grants and mirrored lifecycle ownership.",
                ],
            ),
        ],
        agent_materialization_policy=[
            "Required agent and skill presets must resolve. Materialize every required specialist "
            "role when the host supports project-local agents; otherwise adapt it into an explicit "
            "session-only role packet and report that recurring cross-session setup is limited.",
            "Materialize recommended specialist roles by default when the host supports them. An "
            "omission is valid only with a recorded project/host/risk reason.",
            "Materialize optional roles only when selected by the operator, project extension, or "
            "current workflow branch.",
            "For an explicitly requested workflow family or an operator-approved prerequisite "
            "workflow, "
            "resolve each selected workflow and materialize the deduplicated union by preset key. "
            "Do not "
            "infer or install unrelated workflow roles from domain proximity alone.",
            "Agent presets become specialist role contracts. Skill presets become main-agent "
            "orchestrator guidance and must never be registered as subagents. Installed host "
            "skills "
            "in skill_requirements remain host skills and are not copied into either role type.",
            "Inspect the host convention and existing files before writing. Preserve unrelated "
            "operator-authored content, adapt or replace overlapping roles deliberately, and never "
            "create a second competing agent registry.",
            "Every materialized file or session packet must record the applicable workflow "
            "key(s), preset key/version, target role, project references used for adaptation, "
            "and whether it is required, recommended, or optional. Report the exact "
            "preset-to-target mapping.",
            "Adaptation must incorporate project rules, stack, docs, tools, tracker/run-plan "
            "model, "
            "verification, release/signoff expectations, and current extension context. Do not use "
            "the generic preset verbatim.",
            "Preserve the full applicable workflow, main-agent and specialist operating contract, "
            "including declared resilience/review/evidence/authority/browser/followup rules. Map "
            "source obligations to exact adapted targets and proof. Compatible adaptations need "
            "reasons; omissions need the source's permission and rationale. Unresolved material "
            "loss fails completion. Do not impose domain-specific rules on other workflows.",
            "Repository-local .stackos/agent-presets or .stackos/skill-presets are StackOS preset "
            "overrides, not normal host-agent materialization. Create them only when the operator "
            "explicitly requests a checked-in project override; a workflow setup request alone "
            "does "
            "not authorize them.",
            "Validate host syntax/registration after writing and report any host restart/reload "
            "needed. "
            "Keep secrets, credentials, project ids, run tokens, run state, and domain "
            "prerequisites out "
            "of host-local execution contracts.",
            "Verify required-role/reference coverage and actual host loading/reload separately "
            "from source syntax. Use bounded behavior exercises of ordinary goals and applicable "
            "recovery/authority rules; phrase-only tests do not establish preservation. Keep "
            "selected sources, saved adaptations, loaded sessions and installed activation "
            "distinct.",
            "Saved inline contracts and session-only packets preserve the same applicable source "
            "obligations and provenance as host files. A task summary supplements, never replaces, "
            "the adapted role contract. Preserve conditional duties and compare the exact "
            "submitted contract with native consumption; saved readback alone proves no loading.",
        ],
        prerequisite_persistence_policy=[
            "Classify each setup value as infrastructure, durable_prerequisite, or run_input "
            "before "
            "choosing a storage operation.",
            "Use extension input defaults only for stable safe project values that should merge "
            "into "
            "future runs; use selected context for project guidance and safe refs.",
            "Use approved project resources or a dedicated onboarding run when durable state "
            "belongs "
            "to a resource, artifact, decision, or learning and therefore requires step grants.",
            "Keep one-off goals, chosen variants, final business decisions, and provider object "
            "ids "
            "in "
            "the concrete run. Do not promote them to project defaults.",
            "Omit unresolved values and report them as deferred keys. Never persist literal "
            "placeholder "
            "strings or fabricate defaults to make validation pass.",
            "Never store raw secrets in workflow templates, extensions, host-local agent files, or "
            "chat.",
        ],
        setup_completion_contract=[
            "Keep the meaningful disposition/outcome, identities, decisive proof, limits and "
            "next action inline; retain all completion content below once in the existing "
            "setup report/receipt with exact owner refs for necessary detail. Complete adapted "
            "guidance and substantive deliverables remain required.",
            "Selected intent mode and why it applies.",
            "Operator-requested completion boundary: ordinary ready_to_use or explicit "
            "infrastructure_only, selected workflow method, intended execution mode and authorized "
            "existing owner. Record covered/missing claims, evidence reused with current "
            "project/source/default/native/environment basis, newly executed bounded checks and "
            "unresolved required activation obligations. Managed work names its admitted "
            "core.project-setup run/task; no separate full verification workflow is needed. "
            "An infrastructure "
            "receipt alone cannot complete a requested operational outcome.",
            "Workspace/project binding and deterministic future binding path.",
            "Workflow key, source, version, and effective extension state; say absent/not_required "
            "instead of creating an empty extension.",
            "Required, recommended, and optional agent/skill preset decisions with exact versions "
            "and "
            "preset-to-file/session mapping.",
            SETUP_ROLE_MAPPING_RULE,
            "Host-local files changed with absolute paths, validation status, and any "
            "restart/reload need.",
            "Per-workflow previous/local/new comparison, exact source-obligation-to-target "
            "coverage and justified adaptations/permitted omissions. Record unknown legacy "
            "provenance honestly. Material unresolved loss prevents that workflow's success.",
            "Actual host behavior/loading evidence, inspected source and candidate identities, "
            "and separate source/installed/loaded status; successful independent workflows and "
            "partial changes remain visible when another workflow needs input.",
            "Readiness tuple: structurally_ready, context_status, required_providers_ready, and "
            "execution_ready without collapsing them into one ready flag.",
            "Structural runPlan.validate outcome and strict validation outcome with exact deferred "
            "keys.",
            "Allowed setup writes actually performed and any partial-setup/recovery requirement.",
            "Next safe action: prerequisite setup, operator/provider repair, or a future concrete "
            "run.",
            "Explicit confirmation that setup created no configured business run, business output "
            "or external side effect. Identify managed control work separately; existing-agent "
            "reporting does not launch managed work.",
        ],
        project_setup_method=project_setup_method(),
        reasoning_gates=[
            "Is the workflow one complete operator-facing job with a clear closeout, "
            "rather than one stage in a private workflow chain?",
            "Does this package preserve one source of truth for durable state, setup "
            "guidance, and workflow method?",
            "Are generic/plugin-level facts cleanly separated from project/operator overlays?",
            "Will future agents find created work through resources and artifact refs "
            "without reading chat history, temporary files, or private notes?",
            "Are business invariants encoded in schemas, workflow policies, review steps, "
            "approval gates, and tests instead of living only in prose?",
            "Are decisions made by agents/humans and execution performed by tools/connectors, "
            "with no hidden strategy inside connectors?",
            "Are adversarial review roles separated when the workflow depends on independent "
            "judgment, such as claim, safety, voice, quality, or release review?",
            "Does test design cover the accepted requirements with automated proof "
            "or risk-appropriate manual proof, and has the orchestrator verified "
            "that proof depth before implementation?",
            "Are reviewer findings treated as claims for orchestrator adjudication "
            "instead of automatically becoming tickets or blockers?",
            "Can an agent execute each claimed step from its bounded packet without "
            "loading the full plan, broadening context fields, or guessing outputs?",
            "Can a future agent answer how to register, connect, prepare, run, and recover "
            "the package without reading private implementation notes?",
            "Can a new agent map a vague operator request to this workflow, distinguish "
            "structural, context, provider-route, and execution readiness, and find a "
            "safe stopping point without hidden repository knowledge?",
        ],
        mechanical_gates=[
            "Plugin manifest validates and indexes every declared resource, provider, action, "
            "workflow template, agent preset, and skill preset.",
            "All workflow templates pass workflowTemplate.validate and their referenced "
            "agent/skill presets resolve.",
            "Every built-in public workflow has reviewed experience and public contracts; "
            "every bundled agent explicitly declares reasoning, mechanical, or review role_class.",
            "Every executable action has a connector, registry entry, grant path, "
            "auth/no-secret boundary, input/output schemas, docs, and tests; every "
            "non-executable action is explicitly deferred.",
            "readiness.check reports precise missing credentials, connectors, budgets, "
            "provider routes, context evaluation state, and provider setup URLs for "
            "affected workflows or actions.",
            "Structural and strict runPlan.validate cover setup without writes; representative "
            "runPlan.create execution tests use complete inputs and prove grants match the "
            "workflow's "
            "action, resource, artifact, decision, context, and communication needs.",
            "Workflow-backed tracker graphs have exactly one root workflow step ticket; attached "
            "child tickets are dependency-bridged from their step and terminal child "
            "tickets block the next step until resolved.",
            "Tracker/run-plan evidence, approval gates, and audit outputs are part of "
            "the definition of done, not after-the-fact notes.",
            "Docs route users to the canonical StackOS operation and only summarize "
            "repo-local details that cannot live in the operation response.",
        ],
        independent_signoff=[
            "Workflow/package reviewer: validate flow, roles, approval gates, failure "
            "handling, tracker dependencies, and run-plan grant shape.",
            "Business/domain reviewer: compare schemas, policies, and workflow outputs "
            "against the actual domain source or operator brief, not the implementation.",
            "Action/provider reviewer: compare executable actions against official "
            "provider docs or connector contracts, including setup URLs and no-secret auth.",
            "Test/readiness reviewer: prove validation, readiness, and representative "
            "run-plan execution paths with focused automated tests or recorded manual evidence.",
            "Documentation/self-service reviewer: confirm future agents can discover "
            "what exists, when to use it, where to connect/register, and how to execute it.",
            "Black-box agent reviewer: use fresh context and a vague request, then compare "
            "the selected path, prerequisites, approvals, stopping, and recovery with the "
            "expected workflow contract.",
        ],
        decision_path=[
            "Select exactly one intent_modes key before mutation. A request to set up an "
            "existing workflow maps to setup_existing; it does not imply author_project, "
            "publish_plugin, one_off_run, or execute.",
            "Use customize_existing when the operator-facing job and workflow key remain "
            "the same. Use author_project only for a genuinely new project-local reusable "
            "method, and publish_plugin only for distributed package behavior.",
            "If the user described one non-reusable occurrence, choose one_off_run. If the "
            "user wants an occurrence of an existing prepared workflow, choose execute.",
            "When intent or project ownership is ambiguous, perform read-only discovery and "
            "ask one bounded question before any project/template/extension/run write.",
            "Follow only the selected mode's mutation boundary and completion condition. "
            "Changing modes requires an explicit new operator intent or a reported safe handoff.",
            "For setup_existing/customize_existing, follow workflow_setup_protocol in order. "
            "For author_project, follow project_workflow_authoring_path, obtain explicit save "
            "authority, then enter setup_existing. For publish_plugin, follow "
            "package_authoring_path.",
        ],
        template_contract_fields=[
            "schema_version",
            "key",
            "name",
            "version",
            "description",
            "domain",
            "owner",
            "experience",
            "public for built-in public catalog workflows",
            "when_to_use",
            "when_not_to_use",
            "inputs",
            "context_requirements",
            "agent_requirements",
            "skill_requirements",
            "skill_preset_requirements",
            "capability_requirements",
            "auth_requirements",
            "action_contracts",
            "resource_contracts",
            "policies",
            "approval_gates",
            "steps",
            "outputs",
            "learning_hooks",
            "failure_handling",
            "metadata",
        ],
        template_must_not_include=[
            "Raw secrets or credentials",
            "Run tokens",
            "Concrete credential refs",
            "Exact provider payloads for one execution",
            "One-off task state",
            "Selected variants or final business decisions",
            "Provider object ids that belong to a concrete run",
            "Repository-local documentation copies of this authoring guide",
        ],
        extension_uses=[
            "Stable project refs such as communication routes or named targets",
            "Project guidance, channel purpose, audience, data-scope boundaries, and "
            "safe external refs",
            "Required input keys that must be present after defaults and run inputs merge",
            "Project guardrails the agent must preserve in run-plan metadata",
            "Additive step guidance such as instructions_prepend, extra_instructions, "
            "success_criteria, or metadata",
            "Atomic top-level workflow field overrides such as agent_requirements, "
            "skill_requirements, skill_preset_requirements, policies, approval_gates, or steps",
            "Setup-time context that should be merged into future run plans. Run-plan resources, "
            "artifacts, decisions, learnings, and actions are written later only inside "
            "a started run with explicit step grants.",
        ],
        execution_path=[
            "Phase 1 infrastructure: inspect/bind, select and describe the effective workflow, "
            "conditionally validate/upsert a non-empty project extension, resolve the final agent "
            "and main-agent preset topology, materialize host execution contracts, check "
            "structural "
            "readiness, run structural and strict read-only validation, report proof, and stop.",
            "Phase 1 must not create/start the configured business workflow or extra proof work; "
            "managed entry uses its admitted core.project-setup control run. Strict validation may "
            "intentionally report deferred prerequisite keys; that is a setup gate, not permission "
            "to fabricate inputs or create a draft run.",
            "Phase 2 prerequisites: classify missing values, collect only durable prerequisites, "
            "persist each through its declared owner, re-check context/provider readiness, report "
            "remaining per-run inputs, and stop before recurring/business output.",
            "Phase 3 operation: obtain concrete per-run inputs, require selected-route execution "
            "readiness, call strict runPlan.validate, then runPlan.create/start/claimStep, use "
            "only "
            "step-granted operations/actions, and close through runPlan.recordStep plus evidence.",
            "A cross-workflow handoff reports the next safe mode and refs; it never silently "
            "changes "
            "mode or authorizes setup, extension mutation, or execution of the next workflow.",
        ],
        canonical_operations=[
            WorkflowAuthoringOperationRef(
                name="workflowTemplate.authoringGuide",
                purpose="Return this canonical workflow authoring contract.",
            ),
            WorkflowAuthoringOperationRef(
                name="workspace.resolve",
                purpose=(
                    "Inspect workspace ownership without creating setup state when binding or "
                    "operator authority is uncertain."
                ),
            ),
            WorkflowAuthoringOperationRef(
                name="workspace.startSession",
                purpose=(
                    "Create or reuse the authorized workspace binding before project-scoped setup."
                ),
            ),
            WorkflowAuthoringOperationRef(
                name="workflowTemplate.list",
                purpose=(
                    "Discover workflow candidates when the operator supplied an outcome instead of "
                    "an exact key."
                ),
            ),
            WorkflowAuthoringOperationRef(
                name="workflowTemplate.validate",
                purpose="Validate a draft template or installed template key without saving state.",
            ),
            WorkflowAuthoringOperationRef(
                name="workflowTemplate.describe",
                purpose=(
                    "Inspect the effective workflow, including enabled project extension layering."
                ),
            ),
            WorkflowAuthoringOperationRef(
                name="workflowExtension.get",
                purpose=(
                    "Distinguish an absent/not-required project overlay from an existing extension."
                ),
            ),
            WorkflowAuthoringOperationRef(
                name="workflowExtension.validate",
                purpose=(
                    "Validate project defaults, selected context, guardrails, step "
                    "overrides, and atomic workflow-field overrides."
                ),
            ),
            WorkflowAuthoringOperationRef(
                name="workflowExtension.upsert",
                purpose=(
                    "Persist reviewed project-specific workflow setup without "
                    "duplicating the base template."
                ),
            ),
            WorkflowAuthoringOperationRef(
                name="agentPreset.resolveForWorkflow",
                purpose=(
                    "Resolve required/recommended/optional specialist agents, installed host "
                    "skills, "
                    "and main-agent skill presets for one effective workflow."
                ),
            ),
            WorkflowAuthoringOperationRef(
                name="skillPreset.resolveForWorkflow",
                purpose=(
                    "Return a standalone main-agent skill-preset packet only when the combined "
                    "agent "
                    "resolution response is not the desired setup packet."
                ),
            ),
            WorkflowAuthoringOperationRef(
                name="readiness.check",
                purpose=(
                    "Report structural, context, required-provider, route, and execution readiness "
                    "without collapsing those dimensions."
                ),
            ),
            WorkflowAuthoringOperationRef(
                name="workflowTemplate.save",
                purpose=(
                    "Persist an operator-authorized project/user template through the "
                    "project-scoped setup toolbox without creating execution state."
                ),
            ),
            WorkflowAuthoringOperationRef(
                name="workflowTemplate.fork",
                purpose=(
                    "Create an authorized new identity with based_on and enabled "
                    "template_overrides_json applied. Defaults, selected context, guardrails, "
                    "required input keys and step overrides stay with the source. Set up and "
                    "strictly validate the new key."
                ),
            ),
            WorkflowAuthoringOperationRef(
                name="runPlan.validate",
                purpose=(
                    "Provide read-only structural validation and strict required-input validation. "
                    "Use this, never run creation, as infrastructure setup proof."
                ),
            ),
            WorkflowAuthoringOperationRef(
                name="runPlan.create",
                purpose=(
                    "Materialize a strictly validated workflow into concrete execution state only "
                    "in operation or an explicit execution smoke, never in infrastructure setup."
                ),
            ),
        ],
        minimal_template_yaml=MINIMAL_WORKFLOW_TEMPLATE_YAML,
        examples=[
            WorkflowAuthoringExample(
                title="Read the canonical authoring guide",
                operation="workflowTemplate.authoringGuide",
                arguments={},
            ),
            WorkflowAuthoringExample(
                title="Validate an existing workflow by key",
                operation="workflowTemplate.validate",
                arguments={"key": "engineering.tracked-delivery"},
            ),
            WorkflowAuthoringExample(
                title="Validate a draft template",
                operation="workflowTemplate.validate",
                arguments={"template_yaml": MINIMAL_WORKFLOW_TEMPLATE_YAML},
            ),
            WorkflowAuthoringExample(
                title="Inspect effective workflow setup before execution",
                operation="workflowTemplate.describe",
                arguments={"key": "engineering.tracked-delivery"},
            ),
            WorkflowAuthoringExample(
                title="Resolve the complete agent and main-agent preset topology once",
                operation="agentPreset.resolveForWorkflow",
                arguments={"workflow_key": "engineering.tracked-delivery"},
            ),
            WorkflowAuthoringExample(
                title="Check workflow readiness dimensions",
                operation="readiness.check",
                arguments={"workflow_key": "engineering.tracked-delivery"},
            ),
            WorkflowAuthoringExample(
                title="Validate infrastructure structure without requiring run inputs",
                operation="runPlan.validate",
                arguments={
                    "workflow_key": "engineering.tracked-delivery",
                    "enforce_required_inputs": False,
                },
            ),
            WorkflowAuthoringExample(
                title="Strictly validate concrete inputs before operation",
                operation="runPlan.validate",
                arguments={
                    "workflow_key": "engineering.tracked-delivery",
                    "inputs_json": {"goal": "Deliver the approved bounded change."},
                    "enforce_required_inputs": True,
                },
            ),
        ],
    )


__all__ = [
    "WORKFLOW_AUTHORING_GUIDE_OPERATION",
    "WORKFLOW_AUTHORING_GUIDE_VERSION",
    "WorkflowAuthoringExample",
    "WorkflowAuthoringGuideOut",
    "WorkflowAuthoringMode",
    "WorkflowAuthoringOperationRef",
    "WorkflowSetupPhase",
    "workflow_authoring_guide",
]
