# Run Plans

A run plan is a concrete, auditable execution plan for one run. It is usually
derived from a workflow template, then authored by an agent for the project,
goal, context, and approval requirements at hand.

Run plans are the concrete-execution layer of the canonical
[`Product Contract`](./product-direction.md#product-contract). They make an
agent's adapted plan, authority, progress, evidence, and recovery state durable
without moving strategy into StackOS.

The mechanics are intentionally agent-first. Humans and scripts can bootstrap,
inspect, approve, and administer through UI, CLI, or REST, but the normal
execution user is an agent creating a precise run plan, claiming steps, calling
granted actions, and recording results.

## Lifecycle

1. Use the bootstrap/setup MCP surface to choose or create the project and set
   non-secret configuration such as schedules and budgets.
2. Discover or describe a template with `workflowTemplate.*`.
3. Draft a concrete plan from the template or an agent-authored object.
4. Validate it with `runPlan.validate` using `workflow_key` for a template-derived run.
5. Create it with `runPlan.create` after reviewing errors and warnings.
6. Start once with `runPlan.start` and retain the returned `run_id`.
7. For controller and granted operations, pass `run_id` beside `arguments`
   in `toolbox.call`. Direct daemon callers pass `run_token` from startup.
   Use the compact `runPlan.claimStep` response for execution. Complete all
   granted writes before `runPlan.recordStep`.
8. For missing detail inspect `runPlan.getStep` by plan and step ID.
   Use `runPlan.get` for plan-level inputs and `runPlan.checkConsistency`
   for reconciliation. Re-read durable state after interruptions.

The exact `operator_authorization` field in plan metadata (including step
metadata) may record a nonsecret operator instruction. Workflow template root
metadata accepts the same field. This does not grant execution authority or
exempt its contents from secret validation: nested credential fields, bearer
text, passwords and private keys still reject. Other authorization-like field
names retain their secret checks. Opaque credential selectors and exact
`$secret_ref` markers keep their existing run-plan paths; templates still cannot
embed concrete credentials.

Run-plan repository secret rejections retain `rule: "raw_secret"` and the
existing safe `paths` array. They also include `findings`, each containing a
safe `path` and a `kind` of `key_name` or `value_pattern`, plus
`classification_complete`. One canonical traversal produces both forms;
path-only callers keep the existing interface. Diagnostics never include
arbitrary raw keys, values or matched text. Paths retain the fixed diagnostic
vocabulary, masking, eight-finding limit and 256-character per-path limit.

The scan stops at eight findings and conservatively marks every saturated
result `classification_complete: false`, including one with exactly eight
findings. Later values may be unexamined. Callers must treat missing, unknown
or incomplete classification as ineligible for key-only reporting correction;
the displayed paths alone cannot establish absence of value-pattern findings.
Complete key-only classification describes the rejection cause, not the safety
of the value. Suspicious keys still reject numeric, boolean and prose values;
no field allowlist or semantic prose exemption is introduced. Secret validation
precedes step/result and tracker-mirror writes, so a rejected `recordStep`
commits none of those changes. Successful results retain the existing
validation and transaction path.

Automatic delivery may use complete trusted key-only diagnostics for one
[report-only continuation](./tracker-delivery-results.md#stops-and-reporting-corrections) in the same
retained session. It prepares the comparison basis using the runner's admitted
workspace semantics before consuming the allowance: committed Git work retains
its fingerprints; non-Git and unborn work need no invented commit or directory
snapshot. It persists the allowance before resuming, preserves the
candidate, proof and work state, and omits rejected bodies from receipts. Missing
proof, unsettled actions, incomplete classification or any value finding is
ineligible. Corrected results still enter `recordStep` through all original
schema, secret, dependency, authority and lifecycle checks, with one accepted
write. No accepted step or action is replayed by this reporting path.

`runPlan.create` also mirrors the plan into the project task tracker: one task
for the run plan and one ticket per concrete step. Agents can use
`tracker.next`, `tracker.brief`, and `tracker.verify` to navigate work without
scanning the full run-plan payload every time.

For mirrored workflow tickets, `tracker.brief` includes a compact
`workflow_handoff` packet. Treat it as the bridge from tracker navigation back
to run-plan execution: inspect `runPlan.get`, start the plan if no run exists,
claim the matching step, inspect granted tools, then record the step result.
The tracker packet does not grant execution by itself.

For explicit taskwide `tracker.startDelivery` handoff, the running step is entry
context rather than a traversal limit. The existing generic runner selects all
remaining dependency-ready task work. It claims mirrors through RunPlanRepository,
waits for accepted required descendants or valid [explicit child exclusions](task-tracker.md#workflow-mirroring),
and launches each remaining frozen contract once. Exclusions settle containment
without satisfying success dependencies or becoming accepted source.
Zero-child mirrors launch directly; groups never launch. The selected agent
returns declared outputs without claiming or recording its own step. Only the
run-plan owner validates frozen schemas and writes mirror/plan/run terminal state.
Frozen step `extensions.agent_assignment` may select `delivery_agent` or
`review_agent`; explicit task `agent_assignments` take precedence. There is no
phase-name dispatch table. Models and instructions remain project/task settings.
The current result envelope is status/summary/outputs/followups; outputs is a
JSON-encoded object string. Agents map domain conclusions to explicit generic
status; only success accepts a gate. A supported persisted correction/reopen
returns to dependency scanning after native validation; mirror repair without
progress stops. Integration and final
workflow gates still need actual proof, without observation-only commits.
Git identity is optional evidence: a noncoding gate can run in a dirty Git folder
without a fabricated commit. Supplied candidate SHAs retain current-HEAD,
cleanliness and ancestry checks. Project, role and frozen workflow guidance owns
the permitted work and source-commit method; the generic mirror launch does not
prohibit source edits universally. Existing owned-work receipts retain strict
ticket/session/base/snapshot matching and never adopt pre-existing dirt.
An explicit rehandoff after a completed/stopped job may refresh that task's
execution settings. It never rewrites frozen templates, grants, outputs or
completed task snapshots, and preserves prior ticket receipts/sessions/repair
allowance. Queued/running execution snapshots never refresh silently.

An assigned automatic verifier/reviewer can use the bounded
[agent-owned correction method](task-tracker.md#agent-owned-automatic-corrections)
when the runtime and assignment support it. Full-read/merge feedback and retain
current findings/outputs outside step results, reconcile affected ordinary
children, finish checks and quiesce other affected work, then call `tracker.reopen`
at the earliest affected bound gate as the final mutation and immediately return
`repair`. The caller must remain active for that last call. RunPlanRepository
still owns reclaim/record; the runner retains superseded observations and resumes
original sessions through persisted dependencies. Fresh correction outranks old
approval; descendant source commits require independent exact review, preserving
history and consumed repair allowance. No self-acceptance, dispatch, controller
token or phase-specific repair engine is introduced. Terminal-managed writers
remain unchanged, and source updates never rewrite frozen jobs or grants.

When the operator has already made an explicit approval decision, the agent
records it with `runPlan.update` through the normal workspace-bound MCP toolbox.
Pass the exact `run_plan_id`, `approval_key`, and `approval_status`. Retain the
operator identity in `decided_by` and available safe evidence references and
original decision time in `decision_json`; `decided_at` is the time StackOS
records the status transition. The operator's existing verbal decision is
valid authority to record; do not ask for it again solely to unblock storage.
Recording a decision does not invent authority or broaden what the operator
approved. If a decision is missing or its scope is unclear, the gate stays
unresolved.

Each step exposes its relevant canonical `approval_requests`, selected by
`approval_refs_json` or the approval's step binding within the same project and
plan. Initial automatic dispatch and native-session resume carry these records,
including the original decision source, scope, effects, limits and consumed
allowances saved in `decision_json`/`metadata_json`. They do not reset allowances
or turn a budget into permission. Compact reads preserve complete small approval
payloads; oversized payloads explicitly report truncation and the raw recovery
call. `runPlan.getStep` with `response_mode=raw` returns the full step records.
Approval status, tool grants and native permissions retain their existing owners;
opaque decision fields are context, not a new budget enforcement engine.

Approval `decision_json` may include the optional root fields `prior_tokens` and
`cumulative_planning_exposure_tokens`. Each must be an integer from `0` through
`9007199254740991` inclusive; booleans, floats, strings, null, containers, and
secret-reference markers are rejected. Either field may be supplied alone, and
no relationship between them is enforced. This bound preserves exact JSON/JavaScript
integer representation; it does not authorize execution or define a token budget.
Accepted numbers are preserved in raw update/get responses and new idempotent
replays. Other keys, nested copies, spelling variants, and other run-plan payloads
retain the existing secret checks. The complete update is validated before changing
approval state or accompanying metadata, so rejected patches leave both unchanged.
This write validation does not sanitize pre-existing rows or cached responses.

This uses the existing approval writer and status transitions. A controller
token scopes the mutation to its project before any write; direct daemon MCP
calls without a token must supply `project_id`. No active step grant, new run,
REST detour, or replacement approval service is required. Pending/rejected
approvals continue to block matching step claims and action execution, and the
normal grants, credentials, and audit boundaries still apply after approval.

Run-plan execution has one canonical lifecycle. A started run plan is durable
workflow state, not a five-minute daemon job. The stale-run reaper preserves
live started run plans and leaves the linked audit heartbeat unchanged so normal
long-running agent work, browser checks, or local tests do not get aborted just
because no run-plan operation was called for a few minutes. If a linked audit
run is already terminal, StackOS reconciles the linked run plan, unfinished
steps, pending approvals, and tracker mirror together. A stale audit run must
not leave `run_plans.status='started'` while the run is `aborted`.
`runPlan.get` includes `consistency_issues` when the read side sees a mismatch,
and `runPlan.checkConsistency` returns the same diagnostics as a compact
agent-facing check.

`runPlan.claimStep`, `runPlan.recordStep`, and recovery refresh the linked audit
run heartbeat, but agents do not need to keep calling `run.heartbeat` during
normal workflow-backed delivery. Run detail shows this recorded audit activity;
neither the heartbeat nor a recorded status verifies worker progress, success,
termination, or settled effects. Preserving an old timestamp does not abort a
resumable plan, and historical heartbeats refreshed by older maintenance sweeps
cannot establish when actual work last occurred.

### Workflow contract changes on upgrade or resume

`runPlan.get`, `runPlan.getStep`, `runPlan.start`, recovery/reopen results, and
`runPlan.claimStep` return `workflow_contract` for template-backed plans. It
compares the frozen template snapshot with the currently installed effective
workflow (including project template overrides). The comparison uses normalized
contract contents, including instructions and output schemas, not just the
version label. Identical version labels can still produce `status=mismatch`.
Compact and raw responses retain both versions, SHA-256 digests, up to 40 changed
JSON paths, their total count, and continuation guidance. `status=unavailable`
means the installed or frozen contract cannot be resolved or validated; it does
not establish compatibility. Plans without a template have no such diagnostic.
The generic run-plan UI surfaces mismatch and unavailable warnings.

This is an inspection/resume warning, not a silent migration or a replacement
grant. The saved snapshot, step instructions, results, approvals, and audit
history remain frozen. Before further side effects, describe the installed
workflow and compare the changed contract with the current step and existing
external evidence. Record the review and any unresolved blocker through the
existing tracker/step evidence path. Continue the existing run only when the
remaining work satisfies the current contract within its frozen grants. If it
cannot, leave it blocked and prepare explicitly scoped follow-up work that
references the original run and existing external objects. Do not rerun object
creation or delivery to make an old run look current. In particular, an invoice
workflow must retain existing invoice identities and reconcile their current
provider state; a workflow upgrade never authorizes a duplicate invoice or send.

`runPlan.recordStep(blocked)` is a recoverable pause. It keeps the run plan and
linked run active, mirrors the step ticket as an active blocker, and lets the
same step be claimed again after the blocker is repaired. Use `failed` only
when the step should terminally fail the run plan. `runPlan.recordStep(success)`
enforces lifecycle, approvals, transitive run-plan step dependencies, and the
step's frozen required output keys and JSON schemas before changing state.
Invalid output packets leave the step running with repair paths.
After a rejection, inspect `runPlan.getStep` by `run_plan_id` and `step_id`.
Claim an eligible pending step or explicitly reclaim a blocked step by ID
after resolving its blocker. For a running step, match `expected_outputs_json`
directly in `result_json`. A required `report` object belongs at
`result_json.report`. Use `outputs` as a field when the contract declares it.
Keep the active `run_id` beside `arguments` in `toolbox.call`. If the outcome
is uncertain, inspect the stored result before considering another write.

Recording `success` or `skipped` also rejects linked action calls that are still
running, returning their action-call IDs and `actionCall.get` polling context
without changing the step, grants, or tracker state. Poll until their stored
status is terminal before recording successful completion. This does not block
the existing `failed` or `blocked` recovery paths.
`runPlan.recordStep` does not hard-block on tracker graph warnings; agents
should use graph warnings as planning and audit signals, and only block
intentionally when a warning is material to the current step's definition of
done.

`runPlan.recover` is the self-healing path for system-recoverable terminal
states, not a general history rewrite. Use it after `runPlan.get` or
`runPlan.checkConsistency` when an old daemon/controller bug terminally failed
a step that should have been `blocked`, or when a `daemon-restart-orphan` abort
closed the canonical workflow that should continue. It restores the same
run-plan/run audit row to `started`/`running`, reopens stale-aborted future
steps and approvals, and mirrors tracker state back to active work. It can also
reset safely recoverable live blocked steps to pending when no child work has
progressed or when an out-of-order blocker must be unwound.

Use `tracker.reopen` for normal operational follow-up after closeout. It accepts
`task_key`, `run_plan_id`, or linked `run_id`; for workflow-backed tasks it
delegates to `runPlan.reopen`, revives the linked audit run, resets the selected
step and later steps to pending, and mirrors `workflow-{run_plan_id}` back to
`in-progress`. If the target is a manual tracker task with no run plan, only the
task is reopened. Agents should not decide which side of the mirror to patch.
Pass `step_id` for the earliest affected gate. When omitted, reopening selects
the first failed or blocked step, otherwise the last step; no workflow phase
name receives special treatment.

Agents must not use tracker mirror ticket status as a second workflow execution
path. Mirrored workflow step tickets are controlled by `runPlan.claimStep` and
`runPlan.recordStep`. Child tickets attached to a workflow step may track
delivery details and can progress as tracker work with normal provenance.
Evidence, metadata, dependencies, and references can be edited without
advancing workflow lifecycle.
Completed or failed run plans cannot be converted to rejected tracker tasks.
Use follow-up tracker work for rejected outcomes after terminal execution.
The [rejection override](./operations-tracker.md#ticket-preview-and-workflow-rejection)
aborts the workflow before marking every child ticket aborted. It can change
already finished tickets, unlike a plain run abort.

## Explicit run abort

An operator can abort a draft, started or failed workflow. Aborting a failed
workflow retires the task and its linked run while preserving the original error,
failure time, finished steps and ticket evidence. It skips unfinished steps
without retrying them. Completed workflows remain protected.

`runPlan.abort` uses the existing plan/run/tracker lifecycle owner and coordinates
automatic delivery at its launch and result-acceptance boundaries. It cancels the
matching queued job and stops only the exact invocation registered by StackOS for
that project and task, using its private native process handle. On POSIX, the
invocation owns a new process group; termination uses bounded TERM then KILL waits.
It never finds processes by name, model, PID search or native session identifier.
External sessions, including the operator's main agent, remain open.

The response's `cancellation.status` distinguishes `managed_stopped` (owned work
exited and observation retired, or launch was prevented) from `state_only` (no
managed invocation). An unconfirmed stop returns a structured conflict with
`status=aborted` and `cancellation.status=stop_unconfirmed`: the durable abort has
already happened, but native termination is not claimed. A saved unfinished
managed launch without a live handle also reports this uncertainty. Retrying can
check a still-owned invocation; it never reconstructs ownership after restart.

Late success, errors and exceptions may retain their session, receipt and actual
available usage, but cannot accept work, mark it failed, requeue, launch review or
advance an aborted plan. The runner retains the original invocation's cancellation
signal through result validation and exception handling after native registry
retirement. Reopening the plan cannot revive that cancelled result or launch its
reviewer; fresh work requires its own explicit delivery handoff.
Completed work, previous receipts and schedules remain;
aborting one occurrence does not disable later future ticks or undo external effects.
The linked audit-run abort and workflow rejection adapters use the same coordinator;
tracker rejection retains its separate rejection semantics.

Runs row menus, Board task menus and the Graph task header use one shared Abort run
confirmation. Only real run-plan links receive the action. Pending requests disable
repeat submission, while a stop error remains visible with an explicit retry.

## Grants

Run-plan grants are frozen in `run_plans.grant_snapshot_json`.

The daemon dispatcher requires:

- the `run_token` returned by `runPlan.start`
- a started plan
- exactly one running step
- matching `project_id`
- an explicit grant for the requested tool/action/resource/context fields

For [Inbox writes](./project-inbox.md#grant-a-workflow-permission-to-send), declare each
mutation on the step that uses it. A send grant names the destination
project, independent of the project that owns the run.

### Canonical ownership grants

Canonical ownership operations use the same frozen grant owner. Each
`run.ownerAcquire`, `run.ownerCheckpoint`, `run.ownerStop`,
`run.ownerReassign`, `run.ownerConsume`, or `run.ownerRecordAttempt` grant must
declare exact `targets` such as `ticket:231`; an unscoped `step_tools` entry
cannot grant these writes. The canonical ticket must already carry this plan
and active step's IDs. A task fallback needs both IDs explicitly in its existing
`source_json`; workflow parentage alone grants nothing. Existing templates and
grant snapshots are unchanged by this source addition. New eligibility in the
tool catalog is not an issued grant.

```json
{"step_id":"write","tool":"run.ownerCheckpoint","targets":["ticket:231"]}
```

This illustrates a future reviewed snapshot, not permission to change the
current run. Ownership writes revalidate current grants and canonical continuity
inside their transaction before audit/commit. Read-only `run.ownerResolve` and
`run.ownerGet` require no started workflow and grant no execution.

## Validation Warnings

`runPlan.validate` separates structural validity from executable readiness.
`valid=true` means the plan shape, refs, grants, approvals, and secret hygiene
are acceptable. The `warnings` array tells the agent where a valid plan may
still fail during execution because a step names work contracts but lacks the
MCP grants needed by `runPlan.claimStep` and later tool calls.

In a compact validation result, compare each step's planned work with
`plan.steps[].allowed_tools`. An empty list means the step has no proposed
MCP tool grants. Check `plan.grant_snapshot_json` in the raw result for
argument restrictions. A browser requirement in a step's instructions grants
no access. Verify the active step's actual grants before calling a tool.

For provider/setup readiness, call `readiness.check` with the selected
`workflow_key` or concrete `action_ref` before asking for broad credential
status. This is intentionally separate from run-plan structural validation:
`readiness.check(workflow_key=...)` identifies missing selected project
sources, providers, budgets, or connectors, while still allowing `runPlan.create` when
the workflow can be planned before credentials are connected.

Workflow readiness reports `structurally_ready`, `context_status`,
`required_providers_ready`, and `execution_ready` separately. `context_status` may be
`not_evaluated` because provider readiness does not silently query every
business record. There is no catch-all `ready` alias. Provider alternatives
appear as required or optional `route_groups`; one complete route satisfies a
required group, while optional groups do not block preparation. Top-level
`missing` contains blockers; unavailable optional and unselected routes remain
visible in their detailed action/route records.

Claimed steps carry their complete active expectations, resolved values for
declared input refs, bounded selected context, expected output contracts, and
bounded `direct_dependency_handoffs`. A handoff includes the direct dependency's
step id, status, declared outputs, and concise `result_json`. Inputs, context, or
results larger than their context budget retain a key list with a targeted raw
`runPlan.getStep` recovery hint. This keeps agents from loading an entire plan,
reconstructing the current
brief or prior step from chat and repeating discovery.

Common warning codes:

- `missing_action_execute_grant`: a step declares `action_refs`, but no
  `action.execute` grant covers the same concrete action refs.
- `missing_resource_upsert_grant`: a step declares `resource_refs`, but no
  `resource.upsert` grant exists for that step.
- `missing_context_query_grant`: a step declares `context_refs`, but no
  `context.query` grant with explicit `sources` and `fields` exists.
- `missing_artifact_create_grant`: a step declares `output_refs`, but no
  `artifact.create` grant exists for persisted output artifacts. Templates with
  `metadata.artifact_grant_policy: explicit` intentionally suppress this
  warning because their `output_refs` can be logical workflow outputs rather
  than StackOS artifacts.

Template-derived plans often start with planning contract refs, such as
`send_email`, before the agent resolves them to executable action refs, such as
`communications.smtp.email.send`. Treat warnings as the review checklist before
`runPlan.create`: resolve contract refs, add the exact `mcp_tool_grants`, then
validate again.

Direct context reads use the safe field set. Advanced context fields,
resource/artifact mutations, memory writes, workflow-scoped communication sends,
and `action.execute` require step-scoped grants.

For `action.execute`, the active step must declare the target action ref and
the matching `mcp_tool_grants` entry must include that exact ref in
`action_refs`. A step that declares `utils.image.generate` cannot execute a
different action, and a grant snapshot that names a different action cannot be
used to satisfy the step.

For `communication.send`, the matching `mcp_tool_grants` entry must include
`targets` such as `communication-target:ops-alerts`. This keeps workflow
notifications and handoffs explicit while still allowing simple non-workflow
messages through the direct `communication.send` path.

For `communication.reply`, the matching `mcp_tool_grants` entry must include
`sources` such as `telegram`, `slack-bot`, or a specific stored source
surface. The daemon checks the request origin before allowing the reply.

The run plan is not used for StackOS bootstrap itself. Creating a project,
selecting it, setting non-secret budget/schedule configuration, and creating or
starting the run plan are direct setup operations. Once execution begins, the
run-plan grant snapshot is the boundary for workflow writes and tool execution.

When a claimed step declares provider `action_refs`, `runPlan.claimStep`
returns `action_execution_guidance`. Agents should use that guidance to
describe the action, discover or create an execution context for repeated
provider scope, validate payloads, and then call the step-granted
`action.execute`.

## Audit

Runs store top-level execution state. Run steps and tool calls store the
fine-grained audit trail for agent activity and daemon-side execution.

Use `run.insertStep`, `run.recordStepCall`, `run.listSteps`, and
`run.listStepCalls` for audit grain outside the run-plan controller path.

Use [`task-tracker.md`](./task-tracker.md) for project work state. The tracker
is not the grant boundary; it is the navigation and lifecycle mirror for tasks,
tickets, dependencies, and verification.

## UI

Open [Work](../ui/src/views/TaskTrackerView.vue) to inspect the project
tracker in Board or Graph, filter by workflow and status, and follow ticket
details and dependencies. For scheduled occurrences, open
[Automations → Runs](../ui/src/views/project-detail/SchedulesTab.vue).
Use the [page layout map](./ui-page-layout-map.md#route-and-wrapper-ownership)
for navigation ownership. Workflow-specific views should use plugin or resource
renderers unless a signed-off task scopes a bespoke page.
