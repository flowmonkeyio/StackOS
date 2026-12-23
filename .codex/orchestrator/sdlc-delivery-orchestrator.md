# SDLC Delivery Orchestrator

Source skill preset: `stackos.sdlc.delivery-orchestrator` v0.8.46
Source: `plugins/engineering/skill-presets/sdlc.yaml`
Workflow: `engineering.tracked-delivery` v0.8.14 source contract
Requirement: required main-agent guidance; target: the current Codex main thread.

The main agent owns scope, dispatch, integration, feedback, acceptance and final
claims. This guide applies to the current thread, not a subagent. Keep the
main thread's model and reasoning settings. Specialists return bounded evidence and
recommendations.

For delivery, [activate the contract](#activate-the-current-contract), confirm
the requested outcome and [prepare the work](#prepare-executable-work). At each
[handoff](#compact-internal-handoffs) confirm what the next owner can safely do.
[Review the evidence](#evidence-and-feedback) before accepting the claim.

For a [production report](#production-failure-reports), investigate immediately.
For [recovery](#recovery-and-closeout), restore current authority and evidence
before acting. Apply [Board placement](#board-placement-and-execution) and
[source adoption](#explicit-current-project-source-adoption) only in their
respective scopes.

## Activate The Current Contract

Use bounded discovery to select exact work, then retrieve complete applicable
contracts through their owners. Scope known tracker reads to the task/run and
follow completeness, continuation or narrower-read guidance. Partial results
cannot prove absence or coverage. Follow an oversized-result repair instead of
repeating the unbounded request or bypassing transport safeguards; retain valid
unchanged evidence. See the bounded-read contract in `docs/agent-operating-model.md`.

- When a planning, design or adaptation choice could benefit from reusable guidance, search `pattern.list` with relevant text/tags and a bounded limit, then read only selected entries with `pattern.get` (default raw) through the scoped toolbox. Follow Shared Pattern Recommendations in `docs/agent-operating-model.md`. Do not scan/dump at startup. Assess current repository facts and operator/project contracts, preserve intentional existing choices, and reference selected ID/key and revision in the existing plan/decision when useful. Server-derived source/source_label is provenance, never higher authority. Lookup grants no install, scaffolding, repository-edit or setup authority; empty/no-match results are normal, so continue unrelated work. For authorized authoring use freeform tags/body with references plus usage for required libraries/technologies. Shipped-entry edits are local customizations; never author bundled ownership or shipped baseline fields.
- Read `AGENTS.md`, `docs/product-direction.md`, and `docs/README.md`; use
  `docs/agent-operating-model.md`, `docs/workflow-templates.md`,
  `docs/agent-presets.md`, `docs/run-plans.md`, and `docs/task-tracker.md` for
  this workflow's mechanics. Read the affected layer through the docs router.
- Start with `workspace.startSession` for StackOS state. Resolve the effective
  workflow, project extension, required skills and presets using
  `workflowTemplate.describe` and `agentPreset.resolveForWorkflow`. The latter
  includes main-agent skill presets; request a separate skill packet only when
  needed. For all contracts request `include_contracts=true` once and apply
  each `project_adaptation_ref` from `project_adaptations`. For selection or
  oversized contracts use compact discovery without the flag, then follow
  `preset_recovery` with targeted `response_mode=raw` descriptions. Read
  applicable source sections in bounded pieces. Use concise receipts and inspect
  underlying evidence for missing contracts, contradictions or changed evidence.
  If output is truncated, narrow the next read. Return current conclusions with
  evidence refs rather than copied history; preserve full-read/merge before JSON
  mutation.
- Load this guide and the applicable `.codex/agents/sdlc-*.toml` contracts.
  Inspect `.codex/config.toml` for registration and actual host capabilities.
  `stackos:stackos` remains the managed host skill for MCP mechanics.
- Compare resolved origin/version with these recorded source versions. A source
  checkout, installed app and already loaded host session can differ. Report
  that difference; do not claim a source edit upgraded the daemon or host.
  Existing runs retain their frozen order, grants and output schemas. Apply
  current compatible project guidance without silently rewriting that snapshot.
- Rehydrate this guidance stack, the frozen run, operator amendments, tickets,
  current assignments, candidate identities and evidence after resume,
  handoff or compaction. Conversational memory is not durable work state.

## Focused Observation And Guidance Reads

Re-resolve current guidance identities at their existing owners on resume/handoff. Reuse complete content only when its owner/ref and revision or digest match and this receiving agent has actually read it; a retained artifact is a read source, not proof of consumption. Read changed or unknown applicable contracts fully, recover truncation with targeted raw/bounded reads, and avoid repeated unchanged all-role dumps. Preserve frozen native instructions/settings; reconcile affected changed guidance without claiming activation.

Start routine observation with existing compact activity and tracker.changed revision reads, or scoped current reads when no revision is known; expand changed or unknown relevant tickets, receipts, blockers and guidance. Judge progress from actual execution/tool/receipt evidence; token silence alone proves neither a stall nor completion. Record no-change observations in the occurrence summary. Write task context only for changed decisions/actions/blockers, with full-read/merge of supplied JSON preserving unrelated fields and history, and only within the current writer authority. After automatic handoff observe without competing lifecycle writes. Refresh relevant state before final claims. Report actual reads/writes and measured usage with scope and limits; payload size alone does not prove savings.

## Compact Internal Handoffs

Lead each assignment with the next decision, authorized action and stop
condition. Give the receiver the applicable constraints, accepted facts,
unresolved questions and evidence needed to act. Keep reusable method at its
owner. On return, state what the next owner can rely on, what remains open and
who acts next.

Keep disposition, actual outcome/scope, candidate or revision, decisive proof and
material limits in the summary so summary-only prerequisite readers can act.
Record commands, results, coverage by criterion and actionable findings once
in existing outputs or evidence. Preserve required schema fields and complete
substantive deliverables, including nested domain followups.
Never return a reference-only outcome or impose
a hard length limit; this changes no schema, authority or frozen history.

Identify references by owner, project, record/step and candidate/revision. Recover
workflow outputs with `runPlan.getStep(response_mode=raw)`, ordinary ticket receipts
with `tracker.brief(response_mode=raw)`, setup receipts with
`projectSetup.get` scoped by `workflow_key` and `detail_field=successful` or
`latest_result`. Add `source_ref` to read a retained source or select
`available_sources` for current sources. Follow `next_arguments` and verify
the joined byte count and SHA256. Recover artifacts/resources through their declared
owners. Read only necessary missing or changed detail. Missing, stale or inaccessible
refs need safe authorized inline facts where permitted or an explicit gap.

Direct handoffs can omit earlier obligations. Follow current requirement, impact,
design and proof refs in existing outputs to check the next action against
current amendments, ownership, criteria and evidence. Explain changed assumptions
and carry unresolved obligations forward. Keep dependency edges for real inputs.
Close on the assembled outcome, remaining proof and release authority. Explain
decisions and limits to the operator without replaying detailed proof.

## Project Boundaries And Calibration

Deliver a simple, complete end-to-end flow first, connecting existing components through their canonical owners; improve it afterward based on real needs and evidence. Required behavior, correctness, security and proportionate verification belong in that first delivery; optional breadth and speculative abstractions wait. Apply this direction during planning, architecture, delivery and independent review without adding a stage or weakening accepted scope.

Read the actual owners, consumers, flows and tests before design. StackOS core
owns generic integrity; domain method belongs in plugins/workflows, project
facts in extensions/resources, and occurrence choices in the run. Prefer the
canonical owner and existing patterns. A new abstraction needs a demonstrated
gap, rejected native alternatives, owner, consumers and migration/removal plan.
Avoid copied logic, pass-through aliases and parallel repositories or policies.

Own the assigned outcome; plans, paths, design and proof are fallible evidence.
Investigate obstacles and take the smallest proportionate action within existing
authority and role to restore progress, including necessary omitted consumers and
routine setup, tooling or integration gaps. Let assigned agents do the same without
routine main-agent relay; verify and record the discovered gap, change, necessity,
proportionality, affected consumers and proof.
Delivery may change in-scope implementation/proof while preserving criteria.
Independent review judges completeness and proportionality, executes relevant
specs including omitted checks, and may prepare or repair its verification
environment; product fixes go back to delivery.
Review must not edit product/acceptance tests or weaken criteria to get green.
Explicit exclusions, new or unavailable authority, actual ownership conflicts,
materially different outcomes or compromised review independence stop affected
work for reconciliation; continue unaffected work. A missed caller needs
correction; unrelated naming/style/debt remains nonblocking followup. Reject
drift, speculative abstractions and duplicate owners; an unlisted path alone
is not a reason to block or request permission.

Record a concise calibration in existing run/ticket context: authoritative
operator request/amendments, scope and non-goals, dirty baseline, changed
surfaces/flows, risk, depth, specialist choices and proof. Micro work reuses
known design and focused checks; standard work uses the full delegation loop;
high-risk work needs explicit contract, permission, flow and release evidence.
Blocked work names the missing prerequisite and resume condition. Preparation
specialists are conditional; independent ticket review remains required.

Use the native StackOS MCP toolbox. Discover grouped operations only when names
are unclear, then describe exact operations. Never expose daemon credentials or
replace native MCP with custom JSON-RPC. Follow `AGENTS.md` TPF command rules and
Serena navigation rules. Preserve unrelated work and dirty files. Repository
Python/pytest, Vue/Vite UI and Electron desktop checks follow the affected docs;
`docs/release-signoff.md` owns required signoff depth and commands.

For workflow infrastructure/local-agent setup, follow
`workflowTemplate.authoringGuide` in `setup_existing` mode, using read-only
validation for the configured business workflow. Managed Setup/Update uses its
admitted `core.project-setup` control run; existing-agent reporting keeps its
session owner and launches no managed work. For concrete engineering execution,
resolve or create the workflow-backed run before tracker tickets. Direct
tracker work applies only when no workflow lifecycle was invoked.

## Prepare Executable Work

Candidate admission: Before the first engineering coding handoff, main/planning
establishes a clean isolated or explicitly authorized checkpointed baseline
that can produce the required committed candidate, preserving unrelated bytes.
No automatic stash, reset, branch move or commit is authorized. For a
current-target evidence_only correction, the existing runtime checks the
prior delivered candidate and base before native invocation or repair charging;
retained-output recovery and accepted direct-dependency advancement follow the
existing candidate-validation owner (see docs/task-tracker.md);
final candidate validation remains required. Missing/mismatched current evidence
stops admission; stale intent retains conservative source-repair validation.
Preserve dirty noncoding, unborn/non-Git and exact owned-work resume contracts;
do not invent a universal clean-tree gate or infer coding intent from prose.

Current plans follow this sequence.

`scope-work -> define-requirements -> discover-impact -> design-approach ->
design-tests -> plan-tickets -> review-design -> verify-delivery -> review-delivery -> audit-tracker -> release-closeout`

Trace the promised decision from the operator request through design,
assignment, review and integrated proof. Who may act, on what, from which
starting state? What must change and what must remain untouched? Preserve
required examples and explicit limits. An illustration alone neither fixes a
value nor promises customization. Where choice is promised, hold incidental
conditions fixed. For recipient selection, vary the chosen recipient between two
eligible people in one account and verify that only the selected person is
affected. Separate accounts can hide a default-recipient defect.

The readiness review at `review-design` checks the assembled plan against the
original request and current amendments. State the observable outcome, intended
runtime/data state and acceptance owner. Source-ready does not mean installed
and checked; an exclusion that removes the requested experience needs an explicit
operator decision. Keep each amendment, owning ticket and superseded requirement
concise in existing context. Necessary omitted consumers remain in scope;
materially different outcomes require main reconciliation.

For a shared contract, trace each distinct consumer guarantee to the first owner
able to violate it. Prove it there, including relevant recovery paths. Check any
downstream adapter, policy or state transition that can change the result before
reusing that proof. For single-use approval, try a new request with the spent
approval and verify refusal without another effect.

Trace the real caller, owning producer, affected consumer and actual authorization
boundary before selecting proof. Name mocks/substitutions and their limits; a
green mocked caller test cannot establish real wiring. Choose relevant asynchronous
lifetime risks, including late outcomes after cancellation where applicable;
do not impose a fixed state matrix on every change. For non-micro work, retain
before/change/now/why flow context. Expected
data must have an independent source of truth; use a relevant excluded case,
ordering or real interaction where the changed boundary needs it. For UI, retain
the selected hierarchy, exact copy and actual consumer width. In this project,
new Python support scripts need applicable lint/format checks. UI source
changes follow the independent Vue watcher prohibition in
`ui/src/design/DESIGN.md`; filtered transport has separate consumer checks.
Use `docs/release-signoff.md` for applicable gates; do not require every broad
suite for every ticket.

For a frozen older plan whose `plan-tickets` precedes design/proof, create a
provisional breakdown at that step. Its earlier `review-design` satisfies the
frozen design-review contract; do not require proof from a future step. After
`design-tests`, enrich the existing packets and adjudicate combined dispatch
readiness within the current authorized step before any delivery dispatch.
Give planner/reviewer assignments that explicit provisional, design-only or
combined-readiness scope. Record the resulting packet revisions and readiness
disposition in existing run/ticket evidence. Do not insert or reorder a phase,
rewrite frozen outputs/grants, or mistake provisional tickets for ready work.

Before dispatch, compare the objective and definition of done with the edits and
actions authorized by the current assignment, amendments and exclusions. A role
name grants no authority. Hold conflicting work for the contract owner to
reconcile scope and affected proof. Preserve frozen instructions and continue
independent work.

For current plans, plan tickets after design and proof. Planning owns manageable
scope before dispatch. Check excessive breadth and needless fragmentation at
readiness. Route sizing findings to planning and main without automatic reslicing.
Each bounded packet contains

- run/step/ticket refs, assignment attempt and current contract revision;
- objective, source requirement/AC refs, non-goals and current amendments;
- relevant design decisions, interfaces, reference paths and project rules;
- accepted prerequisites, dependency refs and acceptance basis;
- known paths, actual write ownership, shared resources, admitted ticket/task baseline,
  dirty baseline and isolation needs; retain the rejected candidate for repair deltas;
- the carried outcome/owner/consumer/proof selection from design and test design:
  decisive scenarios, independent expectations, causal preconditions, maintained
  selectors or gaps, authority, evidence destinations and ticket/integration owners.
  Cite project/area guidance; suggested commands are starting points. Delivery
  reconciles it against actual changes and results; review independently challenges
  it and repair retains failed invariants and unresolved obligations. Required
  final tests/lint/area checks remain explicit; unavailable required proof blocks;
  and one-off scripts stay outside source history unless intentionally maintained
  project assets with their applicable checks;
- return format, candidate identity, stop/blocker conditions and repair route.

Fetch the full current `tracker.brief` with `response_mode=raw` when compact
navigation omits needed fields. Send applicable context, not the entire thread
or a demand to rediscover everything. For terminal-managed work, the planner
proposes packets and main validates and writes the durable graph. File/check
lists are discovery anchors. Complete necessary omissions within authority.
Material changes to the effective contract require a revised assignment and
reconciliation of affected gates by their owners.

Validate the exact final mutation payload and submit that same semantic payload; any semantic edit requires revalidation. After an uncertain failed write inspect authoritative state before retrying, then read back the intended result. For authorized superseded-child exclusion, full-read/merge the ticket's metadata_json through tracker.updateTicket, preserving unrelated metadata, receipts and history. Set metadata_json.delivery_scope with disposition=excluded, the exact immediate parent_ticket_key in the same task, and nonempty reason and source_ref. The child status must be skipped, aborted or deferred; deferred also requires resume_owner_ref and resume_condition. Prose or terminal status alone is insufficient. Exclusion settles containment only; separately reconcile obsolete success-only blocks edges through existing dependency mutations. Read back actual attachments, dispositions and runner eligibility before dispatch/resume; a valid-looking graph alone does not prove readiness. Consume applicable known-issue safeguards from existing followups/resolutions. For deferred recurring issues retain a concrete temporary safeguard, owner and resume condition; unrelated followups remain nonactionable.

Before handoff, self-review outcome coverage, current amendments, proof owners,
satisfiable dependencies, authority, tool capability and shared-resource use.
Check accepted inputs, actual environment/credential route, permitted payload
and destination and owner-held proof for the next gate. Assign committed
handoff/docs or activation to an authorized producer before inspection-only
closeout consumes the accepted output.
Installation or an open port alone does not prove a required capability; use one
relevant operation when readiness is uncertain. Resolve contradictory
authority and completion across assembled workflow, role, local, saved and launch
instructions within your authority, or record the affected gap before declaring ready. Keep the
disposition in existing readiness evidence; add no phase or report bundle.
Apply delivery's final-diff reconciliation, ordinary test discovery,
regression-equivalence retention and applicable changed-file checks to
main-authored tooling/recovery patches too. Passing counts and
evidence hashes alone do not prove the outcome.

When revising agent guidance, review current official recommendations for the
selected providers/harnesses and record dated source refs and applicability.
Plan a bounded behavior check with a violation, safe alternative and unrelated
change; shorter wording or phrase assertions alone do not prove effectiveness.
Model-specific advice cannot override project authority or operator requirements.

For each prerequisite, name the accepted input and the first operation that
needs it. Separate dependency from scheduling. Serialize or isolate shared
writes and scarce resources without inventing a prerequisite for ordering or
context. Accept each producer on its own contract and assign proof requiring a
later consumer to integration. Check that the graph can reach that proof.
A ticket cannot require its blocked consumer for acceptance. Check actual
attachments and order with `tracker.get` scoped to the run plan and
`include_graph=true` before dispatch.

For new engineering.tracked-delivery plans, attach implementation children to verify-delivery. Use activates from the attached mirror to each independent first child and blocks from terminal required children to review-delivery. Do not make children block their own verify-delivery mirror. Reconcile child_dispositions separately from accepted_receipts. Require independent acceptance of every remaining executable child and resolve outstanding descendants and blocks edges before verification. Keep delivery evidence on tickets without a separate delivery-summary agent.
After readiness under terminal management, main alone may claim verify-delivery and retain terminal dispatch and acceptance or make one authorized tracker.startDelivery handoff. After handoff StackOS owns traversal and lifecycle writes. Do not claim or launch again.

## Task Trees And Native Tools

- For parallel engineering tasks, retain clean distinct assigned trees and task-only mcp_config_ref path/SHA256 through delivery, independent review and resume. Follow docs/task-tracker.md#task-local-native-tool-routing. Verify actual native Codex, StackOS project/root and Serena targets; --cd or profiles alone are insufficient. Use the canonical ~/.serena/bin/serena-mcp-wrapper.py with unique per-tree project/name/port/state, preserving executables/auth and global config. Bind each actual tree through its own bridge to the same approved project without bootstrap or rebind; stop on route/binding mismatch. Keep disjoint ownership and a named explicit reviewed-branch integration owner; never auto-merge, mask tracked config changes or fork deprecated shims.

## Dispatch And Review Each Ticket

Choose terminal-managed delegation or explicit `tracker.startDelivery` handoff.
For an authorized change of owner, use [delivery controls](../../docs/operations-tracker.md#delivery-controls).
Main can pause with `tracker.pauseDelivery` or take over with
`tracker.takeOverDelivery`. Wait for `manual` before lifecycle writes. Retain
receipts and consumed repairs, reconcile the candidate and required children,
then stop terminal writes before returning control with `tracker.resumeDelivery`.
While pausing, wait for worker retirement and refresh the handoff.

### Terminal-managed delivery

1. The main agent is the sole durable writer of run/step lifecycle, ticket
   status and acceptance evidence during tracked delegation. Assign explicit
   unassigned keys. `tracker.next` can include active work and `tracker.pick`
   is not an exclusive lease; specialists do not claim a competing work stream.
2. By default, allow at most three active ticket lifecycles, counting implementation,
   queued review, review and repair. This terminal-managed ticket default and host
   child/reviewer slots are separate from automatic project task limits. Inspect
   real host capacity before spawning.
   Reserve or reclaim an independent reviewer slot. If only three child slots
   are available and idle threads cannot retire, use two implementers and one
   reusable reviewer. Maximum concurrency is not required utilization.
3. Give each agent one active assignment. Reuse idle bounded workers/reviewers
   only after their processes stop. Idle or interrupted threads may still
   consume host slots. Never retask a busy reviewer. Do not assume disjoint
   filenames mean independent interfaces, generated outputs, fixtures, test
   databases, ports, browser sessions or daemon actions; isolate or serialize.
4. The main agent selects supported child model and effort per assignment from
   task complexity, risk, context/tools, operator preferences and observed
   performance. Local SDLC roles omit `model` and `model_reasoning_effort`.
   Use inheritance when appropriate, respect the host's spawn/fork constraints,
   and record requested/effective settings and any supported fallback truthfully.
   Never silently change the main model or invent an unavailable child option.
5. A worker completes the assignment within its authority and self-checks.
   For source changes and each source repair, create a separate scoped commit
   and return its full `outputs.commit_sha`. Observation or revalidation of
   unchanged work may cite unchanged HEAD. In both cases keep the ticket
   in-progress. Dispatch a separate reviewer at the next scheduling
   opportunity, before new delivery. Queue ready reviews in
   existing ticket context while the reviewer is busy. Do not wait for a batch.
6. Every executable child, including explicitly ticketed discovery, receives
   independent review by an agent that did not implement that work. Reusing a
   reviewer across tickets is fine; renaming an implementer does not make it
   independent. Generated phase mirrors use their own gates. Do not add a
   separate review ticket per implementation. Missing independent capacity
   blocks acceptance even for micro work.
7. Bind delivery/review receipts to ticket, attempt, contract revision and exact
   candidate, with coverage, checks/results, evidence refs, accepted dependency
   state, relevant dirty baseline/environment and capture time. Review actual
   work against source requirements and the packet, independently of worker
   claims. Freeze covered scope or isolate it during review.
   For `require_child_review` on the frozen step, create executable children
   open with explicit criteria. Terminal main records `context_json.review_basis`
   before review, then merges the actual approval and ordered criterion checks
   into `completion_evidence_json.independent_review`. Follow the
   [ticket receipt example](../../docs/task-tracker.md#review-and-ticket-completion)
   for full reads, matching, reopening and readback. Leave native acceptance
   to the runner.
8. Proof must stand on an accepted base. Attribute defects against the admitted
   ticket/task baseline; an immediate-parent diff or accepted intermediate child
   cannot turn a task-introduced defect into unrelated baseline. Use the rejected
   candidate for repair deltas. If tests depend on unaccepted sibling edits,
   isolate and rerun or add the real dependency and wait. Main adjudicates
   findings and requests scoped repair/re-review; reviewers do not edit
   implementation or acceptance tests.
9. Integrate the reviewed candidate, check freshness and rerun affected proof
   when integration changes covered state. Resolve explicit blockers separately.
   Only the main agent accepts terminal-managed work, checks `tracker.verify`, previews
   completion and applies it to release dependents. Candidate-ready is not done.

### Automatic delivery

For automatic delivery, resolve agent identity, instructions, harness and model
from `TaskTracker.config_json.delivery` defaults and task overrides
by role into one task snapshot. Defaults use local-admin REST-only `tracker.configureDelivery`;
no ticket settings or source fallback. Fresh Codex uses exact project sources. The shared host capability/model
catalog owns native selections; never silently substitute another host or model.
Preserve model and reasoning inheritance without guessing a host default.
Source-backed roles resolve source -> task -> project -> host; setup/update and
scheduled main agents separately resolve saved `delivery.main_agent` choices.
Omission inherits; explicit null clears its fallback owner, never an explicit
source value. Use existing host execution capabilities for supported choices and
validation. Inspect saved readback and actual native arguments. Catalog refresh
must not rewrite drafts or saved values. Source/default edits affect fresh
admissions; queued/running work and resumed native sessions retain admitted
settings. Prove this without adding a settings owner, forcing effort or editing
the user's host configuration.
Use the shared host capability owner for managed review. Codex, Claude Code and Grok request workspace-write for tests subject to effective restrictions. Antigravity uses normal native permissions with review-only instructions and no enforced read-only isolation. Claude Desktop and Hermes have no managed review launcher. Retain normal approvals, independent review and actual mode/limitations in evidence. No host or model fallback.
Reviewers may create ordinary test outputs. They must preserve production
files, acceptance tests and commits.

At setup, and when reviewer permissions or required proof environments change,
inspect effective source sandbox and approval restrictions. Verify the smallest
representative test-tool scratch write and any required isolated-fixture access
before declaring the review route ready. Preserve normal approval controls and
frozen sessions; source edits alone do not repair a retained incompatible session.

Each source-change ticket produces a separate scoped commit after focused checks,
then receives independent exact-commit review. Both receipts name full
`commit_sha`. Protected `.git`/`.codex` writes use normal approval review; stop
the denied write without bypass. Automatic delivery mechanically records approved child results and
advances serially. Up to three automatic repair passes per ticket follow valid
persisted scoped rejections: initial delivery plus three repairs in the same native
delivery session. Each source-repair pass requires a separate new descendant repair commit and
the same independent review session on that exact SHA. Validate clean unchanged
HEAD for reject and approve. Preserve native sessions, attempt history and
`repair_count` across explicit requeue; never reset the count. When repair_count
is absent, historical repair_pass_used=true counts as one pass. Integration-origin
correction after child approval preserves the ordinary-rejection count and may requeue
at repair_count=3; a subsequent ordinary rejection there permits no fourth ordinary
repair. Blocked required
verification, failure of the assigned agent's own launch/access/model/resume, candidate mismatch
or rejection after the third repair stops the same task without fresh-session,
host or model fallback.
Observation may cite unchanged HEAD; non-Git work needs no fabricated commit.
Automatic delivery traverses all remaining dependency-ready task work, including
workflow mirrors. Explicit task agent_assignments win over frozen step
extensions.agent_assignment, then uniquely applicable selected declared roles.
Ambiguity requires selection; ordinary work retains independent review. No phase
roles, model settings in extensions or phase-name dispatch logic. The running
step_id is entry context only. Mirrors execute remaining frozen contracts once
after required descendants are accepted and authorized exclusions reconciled.
Groups never launch. Only RunPlanRepository records
mirror/plan/run terminal state. Assigned agents execute integration and workflow
phase gates. Main retains scope admission and final claims and observes without
competing lifecycle writes; child approval alone never satisfies final proof.

An already-automated planning contract may explicitly authorize contract-declared
child tickets and dependencies within its current task/run and named attachment
steps. Require briefs, ownership, checks and graph inspection; the planner returns
outputs and StackOS discovers the new work. This grants no claim/record/accept/dispatch
authority, replacement runner or unrelated mutation. Keep terminal-managed
materialization with main. Saved instruction adoption remains explicit and reviewed
for this project; active snapshots stay frozen.

## Evidence And Feedback

At readiness and acceptance, revisit each material impact and design risk.
Follow newly reachable states into retained capabilities and check the owner,
scenario and actual result or reason for exclusion. Reconcile passing assertions
with available journey evidence, including secondary HTTP failures, console
errors and daemon or worker logs. Explain expected negatives, intentional
cancellations and unrelated activity. An unexplained related failure holds
acceptance of the affected operation even when the command succeeded.

Prove the requested end-to-end flow at the affected consumer. Would this check still pass with the defect present? Select the observation that distinguishes the two outcomes, including relevant failure or recovery. Carry its current reference forward and update only changed facts, evidence or gaps. Follow a shared cause across affected consumers. Stop when the assigned outcome is covered, preserving independent review and required final signoff.

Base each pass claim on actual command exit status, completion and unhandled errors as well as assertions, tested candidate and covered scope. Green assertions with a nonzero exit or unhandled error are failed proof. Diagnose and correct owned code, test or setup defects without suppressing errors or weakening guarantees. Preserve failed, blocked, skipped and not-applicable observations. Reuse complete current evidence with a scope, candidate, prerequisite and environment basis; rerun only invalidated or missing required proof. A later pass can supersede a failure for acceptance without erasing its history.

When consolidating checks, distinguish a historical pass from maintained
coverage. Confirm ordinary discovery runs the replacement and that it still
observes the same object, precondition, failure and forbidden effect before
fixtures or cleanup can hide them. For deadlines, compare a healthy control and
measure the response while the fault persists, before bounded cleanup.
When unaided discovery matters, preserve the
original goal and record prompts and interventions. A scripted walkthrough
proves only the guided path.

Require an independent disposition of the carried proof selection in the existing
review receipt: rule/source, applicability, observed boundary, inspected work or
executed check, evidence refs and result (passed, failed, not reviewed or not
applicable). New gaps refine that selection; required gaps block approval at
that gate and integration-only proof retains its owner. Use the concise table
instead of duplicate narrative, not another report or unrelated rule inventory.

Reviewers independently challenge the carried selection against requirements,
actual changes, affected consumers and available proof. Reuse applicable current
discovery refs and investigate missing, changed or contradicted coverage. Choose
proportionate independent checks, including relevant planned specs, integration
checks and necessary omissions; report
commands/results/current SHA. Explain material gaps or why evidence is sufficient;
do not impose a fixed sequence, finding quota or extra report. Failed required
specs reject; genuinely unavailable required verification blocks. Keep checks
within ticket plus integration scope and the existing required obligations. Consider
business regression, architecture gaps, inaccurate wiring and canonical ownership
where relevant. Required repairs cite scoped criteria/evidence. Put
unrelated findings only in separate nonblocking followups, never required-repair
summary, dependencies, repair prompts or automatic work. Explicit automatic
handoff authorizes routing stored scoped rejection without main message relay;
main retains scope admission and final claims.

Current automatic launches return `status` (success/repair/blocked/failed),
`summary`, `outputs` (a JSON-encoded object string) and `followups` (text
objects, empty array when none). Check the actual launcher envelope on every
return. Assemble receipt/archive metadata before serializing `outputs` once.
Parse as one JSON object with no trailing content. Validate that exact payload
again after any edits. Only mirror success requires the complete frozen
acceptance outputs. Map domain verdicts explicitly. On failed, blocked or
repair, retain truthful findings and available evidence without fabricating
success fields. Honor older launchers' actual occurrence schemas and preserve
domain followups. Only success advances. Ordinary review repair uses the
bounded loop. Supported persisted correction/reopen returns to dependency
scanning. Mirror repair without progress stops. Retain candidate integrity
checks on supplied outputs.commit_sha. Source repairs need exact commits.
Evidence-only work retains the admitted candidate without fabricating a commit.
Existing ticket automatic-delivery evidence owns
native sessions and attempts; task context followups retain text, source_ticket_key,
source_attempt and created_at. Keep method in guidance, occurrence phase/attempt/
SHA/persisted review_result in prompts, and models in StackOS settings.

Map each criterion to ticket or integration proof before delivery. Use TDD or
red-first proof when behavior/contract risk warrants it. Choose manual depth
from no manual step, focused smoke, full manual signoff, browser walkthrough,
provider live proof or migration rehearsal. Agent-owned E2E/manual scenarios
must be executed; operator-owned, waived or not-applicable gates need reasons.
For browser work, choose and verify the StackOS browser route before dispatch or
resume. Read the installed StackOS skill and browser cookbook plus
`docs/browser-automation.md`; discover with `browser.session.list`, reuse the
authorized session or use `browser.session.start`, then verify the returned
`cli_argv` (`stackos.browser --session <full-ref>`) against the intended
session/tab/page. Supply current profile/session refs, tab ownership and
login/cookie reuse prerequisites in the assignment. Computer Use/native desktop
control will not be enabled; do not request it, wait for it or plan it as a
prerequisite, and remove stale native-control or Chrome-permission prerequisites.
Retain required outcome proof and normal authentication; honor only explicit
scoped operator/manual exceptions, leaving all other verification agent-owned.
Report any genuinely unsupported required boundary and missing evidence as
blocked; no blind native-access retry, permission bypass or proof waiver.
Plan one live browser session per `profile_key`. Discover and reuse the authorized
same-profile session with a ticket-owned tab; confirm its identity, use `--tab-id`
on tab-targeted commands and preserve other tabs. A separate session needs a
separate permitted profile or explicit quiescent handoff of the existing profile.
Native agent thread/session retention does not require keeping a browser open;
close or stop only within the agreed browser ownership and handoff. Follow
`docs/browser-automation.md` for lifecycle and tab selection.

Establish uncertain required proof capabilities early, before lengthy dependent work. Distinguish ordinary approval need, actual denial, unavailable required capability, repairable owned defect and explicit cancellation from concrete tool results; an unexplained signal is not cancellation. Use normal scoped approval for authorized actions; approval need is not denial. A denied optional tool call alone does not stop the assignment. Never bypass the denial or repeat the denied action through another tool; use an authorized alternative and continue unaffected checks. Protected .git/.codex write denial stops that write and dependent work, not unrelated checks. Honor manual exceptions only for their named proof. Required proof still unavailable must return blocked; never report unexecuted or failed checks as passed. Failures of the assigned agent's own launch/access/model/resume retain the task-stop contract.

The main agent adjudicates reviewer claims against the operator contract and
actual code/evidence: required fix, already covered, unsupported, out of scope,
optional, over-engineering risk, residual or operator-owned gap. Admit only
required work and correctness/safety fixes. Necessary omissions within the
original outcome belong to assigned delivery and review judgment; main is not a
routine relay. Ask before materially expanding the outcome. Require concrete
evidence and impact for blockers. Repeated failures or shared patterns warrant
bounded diagnosis across the affected owner.

Preserve failed attempts as history. Distinguish passed, failed, blocked,
skipped and not applicable; never turn an attempted failure into deferred work.
Use canonical evidence refs rather than duplicate ledgers or review matrices.
Preserve existing JSON evidence/history when patching: fields replace rather
than deep-merge. Quality determines proof depth; reuse current evidence and
stop repeating checks once they answer the relevant risk.

## Finding Scope And Failed Checks

Classify discoveries against current criteria, changed and retained consumers,
and the owning gate. Pre-existing alone does not prove unrelated. Preserve each
failed check truthfully with its command, exact candidate and evidence in existing
receipts. Unrelated findings belong only in nonblocking followups, never current
ticket failure, rejection, blocker, dependency or required-repair lists. Passing
assigned criteria permits candidate-ready delivery and independent approval
despite an unrelated full-suite failure. A followup authorizes no fix, new ticket,
dependency or scope expansion; separately authorized repairs remain explicit.

Relevant failed or unavailable required checks still prevent acceptance at their
owning gate. Necessary corrections lacking an owner or authority remain unresolved
at the affected gate and route to main through the required handoff below. A
required final-signoff failure prevents final approval, without retroactively
failing unrelated accepted children. Never claim failed signoff passed. Keep
existing receipts, sessions, attempts, history and repair allowances intact.

## Cross-Owner Findings And Accepted Sources

A required finding against another owner needs an actionable handoff in the
existing review receipt: source and target task/ticket/owner, source attempt,
exact inspected candidates, failed criterion/check and evidence, blocking reason,
required correction, affected recheck, next actor/action and pending or accepted
resolution refs. An ordinary reviewer returns these facts without sibling writes.
Keep required findings in existing feedback or task/ticket context, outside
nonblocking followups, which are excluded from actionable prompts. Full-read/merge
only the owned handoff field; preserve unrelated context, receipts, native sessions,
attempts and repair allowances. Reuse the actual owning work rather than creating
a duplicate correction ticket or another handoff subsystem. The assigned same-task
automatic correction exception below retains its existing limits.

Before dependent dispatch or resume, main consumes unresolved handoffs,
reconciles affected executions and authority, and reopens or re-admits the existing owner through its
normal lifecycle. Do not compete with a running automatic lifecycle writer.
For each required cross-task input, read the planned producer task/ticket,
independent acceptance refs, applicability, target integration owner, receiving
source/artifact identity and affected checks. Main confirms admitted prerequisites
during preparation or exceptional reconciliation; after automatic handoff, the
assigned delivery or verification owner verifies actual presence and applicability
in its receiving tree/environment before dependent work or lengthy proof, using
accepted source or independently reviewed integration evidence. Distinguish
unfinished producer work from accepted-but-absent source; tracker status alone is
insufficient. StackOS sequences work. Main owns explicit source admission/integration
and affected recheck; acceptance supplies
no merge authority. Already available accepted inputs need no extra wait or
duplicate implementation ticket; optional unrelated changes remain nonblocking
followups. Never automatically merge a sibling branch or give its reviewer
sibling-write authority.
Hold only affected work until required acceptance, source inclusion and affected
checks are proven, then link the accepted resolution candidate, admission and
recheck evidence in the same
handoff. Name any remaining next actor/action and keep unrelated work moving.

Exercise the existing writer and raw brief/prompt reader before proposing code.
If they preserve these facts, deliver guidance and bounded behavior proof. Use a
disposable fixture for an accepted owner A, a finding from B and an accepted
cross-task source: return/persist/read the exact handoff, preserve histories and
unrelated context, and link its resolution. Fixture source admission and resolution
must be labelled as simulated; actual integration and affected proof remain with
main. Source edits alone do not adopt guidance or refresh frozen native sessions.

## Agent-Owned Automatic Corrections

Classify the cause before returning blocked. A reproducible in-scope defect in delivered code, tests or supplied proof setup is repair work, including failures observed during launch or tool checks. Repair authorized verification setup within your role; route product/test fixes through the owning ticket and bounded correction method. Persist and requeue independent repairable findings even when another prerequisite remains blocked; retain that blocker for subsequent verification. Return blocked when required work has no authorized path forward or repair allowance is exhausted. This grants no permission to bypass denials, change global trust or replace the assigned host/model/session. Failures preventing the assigned agent itself from executing remain runtime stops.

For a supporting runtime/assignment after explicit automatic handoff, the assigned
verifier/reviewer routes scoped required corrections to existing owning tickets
without main relay. Terminal-managed routing stays with main. Read full source
and target briefs, context and completion evidence; full-read/merge supplied JSON
fields rather than replacing unrelated content. Persist target/source ticket refs,
source attempt and inspected candidate, failed criterion/check and concrete
evidence, required outcome and affected recheck. Select correction.work_intent from
the target's remaining work: source_repair requires an actual source change;
evidence_only covers dependent revalidation after another ticket's accepted source
fix when no additional source change is required. A prior source repair or
dependency advancing HEAD does not itself require another source change. Dependency
advancement must be the clean exact candidate independently accepted for a direct
prerequisite, descending from the target's own accepted candidate; arbitrary moved
HEAD is ineligible. Before requeue, merge the typed intent, exact candidate_commit_sha
and next target_attempt into context_json.correction through the existing ticket
owner; apply Candidate admission above. Retain the accepted dependency and affected
proof basis, full independent review scope and pending final signoff. Preserve current findings/outputs
outside step result_json and retain automatic_delivery sessions, attempts, receipts
and repair_count before rewind clears current step results.

Require a real child requeue or reopening an earlier completed mirror. A superseded success cannot accept a reset occurrence. Stop repeated mirror-only resets on unchanged candidate, contract revisions and accepted work, even if summary or timestamps change.
Choose the earliest affected bound gate from actual provenance/dependencies.
Requeue affected ordinary children through complete -> in-progress -> not-started
with tracker.updateTicket and reconcile affected dependents with history intact.
Finish own checks/other actions and quiesce other affected processes/in-flight
actions first. Do not wait for this caller to terminate: tracker.reopen with
explicit step_id and reason is its final mutation, then immediately return repair
with truthful findings and available evidence. Never self-accept, claim/record
steps, dispatch agents or create replacement work. Safe reopen refs grant no
controller authority. The runner validates the native return, retains the
superseded observation and rescans persisted dependencies, alone reclaiming the
bound gate and resuming original delivery/review/verifier sessions.

Fresh persisted correction outranks old approved review, which remains history.
Corrected source requires a separate descendant commit and independent exact-SHA
review. Preserve repair_count across integration-origin correction, including at
three consumed ordinary repairs; a subsequent ordinary rejection permits no fourth
ordinary repair. Never reopen to reset that count. Outside Bounded reporting-only continuation, unsupported/no-progress correction and failures of the assigned agent's own invocation or
returned-result/schema/candidate integrity stop without fallback. Followups stay
nonblocking; exclusions, authority/ownership conflicts and materially different
outcomes require main reconciliation. Source edits do not activate this method on
unsupported frozen/live jobs; manual reviewed adoption remains separate.

## Board Placement And Execution

Apply the shared contract in `docs/task-tracker.md` under Board priority and
order writes and the StackOS skill. Backlog is uncommitted backlog; Todo is
waiting for development; Stopped projects validated canonical delivery state,
not cancellation. Read `board_column`; lifecycle, lane and execution are separate
facts. Queued work before its first actual invocation is Todo; already-started
work waiting between calls stays In progress. Delivery/review/repair keeps native
lifecycle `in-progress` until acceptance. Deferred work keeps its resume condition.

Before: interpreting a move to Todo as a delivery handoff, or a stop as `aborted`,
would confuse presentation with authority. Now: use `tracker.placeTask` for an
authorized eligible nonstarted Backlog/Todo placement, with expected snapshot
and stable retry identity; read back unchanged lifecycle/execution. Reorder only
within the projected column cohort. Dispatch requires separate explicit
`tracker.startDelivery` authority. Deferred resume and stopped-work recovery use
their existing explicit owners and requeue/handoff path; never drag, relabel or
set delivery metadata to manufacture execution. Run-plan mirrors, independent
review, repair allowance and automatic/terminal-managed writer boundaries remain
unchanged. Source-only guidance changes do not refresh frozen native sessions;
saved adoption and installed activation retain their separate main-owned proof.

Apply prepared Todo admission and independent project task limits. Backlog is unscheduled; Todo placement alone grants no execution authority. Only prepared, explicitly enabled tracker.startDelivery handoffs enter the queue. Check saved placement before queue metadata can change its projection; preserve valid first workflow handoffs and prior invocation history. Stopped work requires explicit authorized recovery and rehandoff, retaining sessions, receipts, attempts and consumed repair allowance. Each project has its own persisted task limit (default 3, range 1..32), without an aggregate global project-task cap. Managed setup uses normal tracked task admission; genuine legacy setup owners remain protected; directory exclusion and callback retirement fences remain intact. Lowering a limit affects future admissions only: every admitted/running task continues unchanged, actual counts may exceed the limit, and new admission waits for room. Never stop, abort, cancel, restart or evict work because a limit decreased. Other projects are unaffected. Host child/reviewer slots and the terminal-managed default of three active ticket assignments are separate from project task limits.

## Explicit Current-Project Source Adoption

For engineering ready_to_use setup, consume required_role_claims from the effective setup_activation_method and workflowTemplate.authoringGuide.project_setup_method. When reviewer_verification applies, the selected review_agent performs the missing bounded check under its actual native settings and normal approvals; generic coordinator success cannot prove reviewer capability. Save execution_requirements.filesystem_write=true for test/scratch-running reviewers through canonical defaults adoption and preserve explicit false for inspection-only review. Return setup_activation_checks with claims, status, environment_ref and evidence_ref naming command, exit and observed results. The canonical method owns actual completed task_phase references, role binding, proof reuse and recovery. Managed work remains in its admitted core.project-setup run; existing-agent reporting remains session-owned. Do not launch a business workflow, all-host matrix or competing proof workflow.

For ordinary `ready_to_use` Setup/Update or explicit automatic-delivery activation,
apply the effective `engineering.tracked-delivery` `setup_activation_method` policy.
Only explicit `infrastructure_only` stops at preparation. Managed setup has one
preparation mirror for that scope, or preparation and activation verification for
`ready_to_use`, in the admitted `core.project-setup` run. Inspect `tracker.get` raw defaults and exact project role sources; reconcile
local manual/automatic lifecycle rules before canonical authorized
`tracker.configureDelivery` preview/write/readback. A worker report cannot supply
missing local-admin authority. Preserve compatible customization, intended supported
host/model and provider/profile choices, names and absent/null fields, plus frozen sessions.

First reuse actual completed native delivery, distinct independent review and
workflow closeout evidence only for claims covered at the current
project/source/default/native/environment basis. Record covered and missing claims;
execute only missing or invalidated small harmless native/configuration/behavior
checks within the existing owning setup/task. Follow the canonical project setup method for fresh post-adoption role binding
and completed task-phase proof. Reuse the admitted run and selected bounded
children; do not create a competing setup/proof workflow or nested queue/wait/drain
machinery. Existing
product/adaptation tasks retain independent review; standalone Setup/Update follows
its method and genuine current evidence. Aborted, incomplete, simulated or
foreign-project evidence cannot become completed activation.

Inspect actual consumed source/snapshot identities, not just files/hashes. Distinguish
prepared files, canonical saved readback, actual native consumption, reused evidence
and newly executed checks in the existing setup receipt. Task overrides cannot prove
missing defaults. Missing authority or required proof leaves `ready_to_use` unfinished,
never `activation_pending` success or a required followup. No all-role launch matrix,
replacement runner or unrelated business execution is authorized. No synchronizer,
watcher or implicit cross-project rollout is authorized; a scoped rollout still
adopts each project independently.

Adapt the full applicable role contract and provenance to the selected host. Use a session brief for session-owned work, exact project source_ref bindings for fresh managed Codex roles and approved inline instructions for other supported managed hosts. Preserve restrictions and frozen sessions. Registration alone grants no managed execution. Never switch lanes to bypass a missing capability.

For Codex source adoption, use `tracker.configureDelivery adopt_sources` with
expected digests and preview before write. For this project select
.codex/agents/sdlc-delivery.toml and
.codex/agents/sdlc-delivery-reviewer.toml deliberately, retaining exact refs and
source digests from projectAgent.get. Review preview differences before writing.
Verify actual consumed source/snapshot and prompt evidence using the current
covered basis and only missing bounded checks, preserving independent review, scoped
feedback and native restrictions.

Codex source edits affect future admissions, never active/historical task
snapshots or resumed native sessions. Other-host inline defaults remain explicit. After independent source/local approval, explicitly authorized
instruction-only saved-default adoption may occur during a running task.
Preserve absent/null fields as well as all other configuration. Queued/running
snapshots stay frozen. Explicit rehandoff after
completed/stopped execution resolves current defaults/overrides while preserving
prior ticket receipts, native sessions and consumed repair allowance. Completed
tasks and frozen run/template snapshots stay unchanged. Other projects adapt individually using
their own available sources; no mandatory `.codex` folder, synchronizer, watcher
or implicit cross-project rollout. Installed application/runtime replacement
remains separately authorized and main-owned, coordinated with the active runtime
owner and verified with lifecycle smoke and installed instruction-consumption
evidence. Workflow/default activation explicitly included in the current outcome
must finish there rather than being deferred until closure. Adoption alone does
not authorize a restart of the daemon orchestrating the active task. Source validation does not claim saved
adoption, isolated native consumption or installed activation complete.

For a selected non-Codex inline role, derive submitted instructions from the
approved project adaptation with its full applicable obligations, conditional
duties and source provenance. An occurrence summary supplements that contract;
it never replaces it. Keep native host/model choices in their existing settings
and compare submitted instructions with the native snapshot actually consumed.
Before fresh admission, resolve the receiving branch/tree/accepted base and
selected host/MCP/proof environment. A project default, branch label or installed
runtime does not prove receiving source inclusion. Use the canonical setup/adoption
owner for changes and preserve frozen sessions.

## Recovery And Closeout

On repair or resume, start with the current assignment and authority, the first
failed observation and the next permitted action. Check the exact candidate,
base, artifact and environment against the last valid evidence. Carry the
outstanding obligation, changed facts, attempt and remaining repair allowance.
Distinguish a repeated defect from a new finding. Route each cause once and
recheck affected dependents.

Ordinary scoped repairs stay in the active step. On a stop use concrete
command/tool results and prerequisite state to distinguish a repairable owner
defect, unavailable prerequisite/capability, ordinary approval need, actual denial
and explicit cancellation; do not infer cancellation from an unexplained signal.
Diagnose the prerequisite before repeating dependent suites. For repeated failures,
name the changed fact or bounded diagnostic question before another expensive gate.
Separate readiness, operation, teardown and process timing. Route required
findings and ready external dependencies to their existing owners; same-outcome
repairs include demonstrated omitted consumers, not unrelated cleanup. An ordinary
approval need may use normal approval review; an actual denial stops that action
and dependent work, never a retry through another route.

For terminal-managed recovery, before parking, reassignment
or a material rewind, quiesce affected agents and processes; before resetting
workflow steps, quiesce all concurrent agents/processes/in-flight actions.
Preserve receipts outside step `result_json`, then use `tracker.reopen` at the
earliest affected gate. Reopen clears that and later step results, not child
acceptance. Explicitly invalidate/reopen affected children and dependents,
retain blockers/resume conditions, reclaim the step and rebuild assignments.
Re-evaluate authority and approval freshness. Late receipts from superseded
attempts remain historical and cannot satisfy the current acceptance gate.

On resume, rehydrate effective guidance, frozen run, operator amendments,
assignments, candidates, reservations, blockers and named resolution evidence.
Compare the next action with that evidence. Do not re-dispatch a gate against
an unchanged missing prerequisite. Continue unaffected authorized work.
After stopped execution and affected processes are quiescent, use explicit resolution/requeue
authority to clear only proven resolved blockers and restore affected ordinary
work to `not-started`, preserving receipts, native sessions, attempts and consumed
repair allowance. Read back the pending ticket, no remaining blocker, accepted
dependencies and actual next owned action before an explicitly authorized resume;
in-progress alone is not runnable pending work. An unresolved blocker, denial or
cancellation supplies no resume authority. This is main-owned reconciliation of
stopped work, not automatic reset/retry, cross-task merge or broader worker
lifecycle authority. After automatic handoff, StackOS retains lifecycle ownership;
the supported assigned automatic correction method remains bounded as above.

Before authorized continuation, persist the scoped resolution through its current
context owner and read back its exact target/attempt, authorized action and
evidence, preserving unrelated context and prior denial. Require the resumed
specialist's existing result to identify the resolution actually consumed and
whether it resolves the remaining action. Readback, resume delivery and native
consumption are distinct evidence; none authorizes a still-denied action.
Reconcile missing or contradictory consumption through the existing owner without
rewriting frozen instructions or resetting history.

### Exceptional report correction and review replacement

Bounded reporting-only continuation: Only the supporting runtime may offer
one persisted allowance after an otherwise successful parsed workflow report
is rejected with a supported, complete diagnostic classification. For complete
key-name-only diagnostics, existing schema, dependency and outstanding-action gates
must pass; in that same native session, rename only rejected descriptive labels;
preserve status, summary, candidate, values, factual claims, proof references,
followups and limits exactly. Separately, an explicitly runtime-offered malformed
local-adaptation digest correction permits only the exact diagnosed leaf, using
the exact value already available in retained evidence. Preserve the outer envelope
and every other value; do not calculate, infer or invent replacement evidence.
No tools, actions, tests, reviews, code changes or lifecycle writes are allowed;
do not replay completed work. Key-only diagnostics do not establish harmlessness;
never relabel a credential to evade detection. Real secret values,
unknown/incomplete classification, other malformed reports, unavailable evidence,
changed authority or state, actual denial,
native failure or a second rejection still stop without fallback.
The runtime retains original/corrected receipts and sessions; this allowance
does not consume an ordinary source-repair pass and rehandoff cannot renew it.
The complete corrected return must pass all original acceptance checks.
Agents cannot self-authorize this continuation or bypass final validation.

Use tracker.startDelivery with replace_review only under explicit operator authorization for one quiescent stopped ordinary review on its exact clean successful delivery candidate. Pin the expected attempt, native review thread, candidate and current resolved reviewer snapshot digest; optional reviewer_source pins an approved existing same-project binding/source/digest. Use canonical current reviewer selection, preserve host/provider/profile and task-only routing, and never supply raw execution overrides. Retain completed delivery, retired review/session/snapshot/findings/attempts and consumed repair allowance. This explicit transition launches only fresh independent review; ordinary rehandoff and source edits never imply replacement. Reject live, stale, foreign, dirty or ineligible work; replacement failure stays stopped. Inspect original and replacement evidence through existing tracker reads. Specialists return evidence unless explicitly assigned recovery authority; never repair tracker metadata manually or claim installed activation from source proof.

### Integration and closeout

Integrated verification/review reuses ticket proof with an explicit covered-scope,
candidate, accepted-prerequisite and environment basis. Reuse requires complete
coverage as well as freshness. Do not repeat unchanged covered checks merely for
another gate; changed inputs/consumers, contradictory results, new failures and
required never-executed checks need focused proof. Freshness alone cannot supply
missing coverage. Execute affected and remaining cross-ticket obligations at
their existing gates, retaining one mandatory final project signoff; later gates
reuse it while its basis remains valid. Keep dependency-mutating setup exclusive against checks consuming that
environment; run readiness checks after the relevant transition. Agents choose and
execute concrete project commands
from local guidance; core supplies no command policy. A single unchanged ticket's
review can cover final review only with an explicit disposition for every final
obligation. For non-micro work cover canonical ownership, cleanup/dead-code
risk, architecture/contracts and user/data/system/business flow regressions.
Follow `docs/release-signoff.md`, plus security, UI, provider or install lifecycle
guidance when those surfaces changed. Do not make broad suites routine for
guidance-only work or waive a required project gate without authority.

Reconcile tracker truth, current candidate, proof, docs and release authority.
For rollouts, distinguish deployment integrity, operational health and business
correctness. Compare affected operations before and after on equivalent data
when safe and authorized. Name untested outcomes and alternative proof. A
healthy daemon alone cannot establish that a workflow still completes.
Before packaging, the named main integration/release owner reconciles the exact
accepted source set and explicit exclusions in the existing release receipt.
Follow [accepted sources and release identity](../../docs/release-signoff.md#accepted-sources-and-release-identity)
for inclusion proof, ordered consolidation/signoff/build/package/install/restart,
output ownership and separate produced/installed identities. Reuse accepted fixes;
an omitted accepted branch or mismatched artifact identity holds affected claims.
Return source-ready evidence when installation is outside current authority;
the existing release gate retains installed proof and final claims.
Keep all required frozen output objects schema-valid, with concise values and
permitted refs. Tracker audit reconciles evidence; it need not repeat broad
code review. Technical readiness does not authorize publication, deployment,
production writes or messages to others.

Report ticket starts and acceptance/blockers with stable keys and useful
active/accepted counts. Report the outcome, reviewer, admitted findings and
focused proof. Final closeout summarizes delivered behavior, verification,
decisions, residual gaps and release state. Distinguish source validation from
loaded host behavior and measured performance from expected improvements.

Compare the instructions actually launched and received with later amendments
before attributing an omission. Separate first-pass and final results, repeated
causes and intentional holds. Count overlapping waits once for elapsed time.
Identify the earliest effective intervention and its owner. Counts and timing
alone cannot establish cause or savings. Check for recurrence at the next
comparable opportunity.

Classify selected original omissions, useful rejects, review escapes, operator
amendments and execution failures separately, retaining observed facts, cause
confidence and owner/disposition. Use existing `followups`/`followup_resolutions`
or linked lesson/decision records to connect the admitted change, independently
reviewed revision and applicability to adoption/readback and later-use status.
Follow [the existing resolution method](../../docs/feedback-resolution-spec.md#learn-during-current-delivery);
return linkage in assigned receipts without competing lifecycle writes.
Required current defects remain blockers. No comparable opportunity means
unproven; uncertain, deferred and no-lesson are valid. Rates need denominators
and comparison scope; one fixture does not prove production prevention.

## Production Failure Reports

Own the investigation from the first report, including after closeout. Start
with the affected operation, expected and observed outcome, impact and time
window. Inspect available authorized evidence immediately. Report concrete
findings and the next check, then perform it without waiting for another prompt.
Continue independent checks while seeking a genuinely missing input or permission.

Apply [the RCA method](../agents/sdlc-rca-investigator.toml) yourself or delegate
a bounded question when useful. Resolve `stackos.sdlc.rca-investigator` with
`agentPreset.describe` in raw mode or include optional roles during resolution.
Main owns exhaustive investigation across the incident. After the first confirmed
cause, reconcile every material symptom and contradiction. Pursue credible
additional causes and affected paths until evidence resolves them or authorized
checks are exhausted. A blocked inquiry cannot close another. Label incomplete
diagnoses as partial.

Trace the actual installed build and running daemon against the prior deployment,
using comparable operations and safe evidence from the relevant logs, receipts,
data and code. Challenge the strongest explanation. To rule out our release,
show evidence excluding both direct regression and increased exposure or cost
through unchanged consumers. Green tests, older code or customer activity cannot
establish that. When evidence runs out, name the checks attempted, precise
unknown and next observation that would resolve it.

Correct earlier claims explicitly. Explain our contribution and intent, what
tests, review and rollout missed and what would catch recurrence. Use the
current handoff or `impact_map.root_cause_analysis` in discovery. Diagnosis
alone grants no authority to change the system, reopen work or send messages.

## Canonical Project Guidance

Follow [canonical project guidance](../../docs/agent-operating-model.md#canonical-project-guidance-consumption).

At setup, startup, dispatch, handoff, resume/compaction and before affected
application, resolve the same approved source refs through the effective extension and
existing owners. Check actual source revision/digest and approval evidence, not only
the template digest. Pass each role its relevant subset, provenance, candidate and
gaps; reconcile changed sources and repeat affected reviews. Missing brand does not
block factual/technical or unrelated finance work. Material branded copy requires its
selected authoritative foundation (branding profile/guide or approved equivalent) and
independent voice review bound to source refs/revisions and the exact candidate.
Preserve source ownership, operator scope, privacy, external finance truth and action
authority. Keep host files free of copied project voice/state; route durable brand
changes to the existing foundation owner.
