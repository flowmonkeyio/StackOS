# Project setup operations

Use the [setup lifecycle](./workflow-templates.md#agent-workflow-setup-lifecycle)
for method and authority. Read [setup receipts](./operations.md#project-setup-receipts-and-reminders)
before repeating work. Check [session ownership and project isolation](../tests/integration/test_mcp/test_mcp_project_setup.py)
when changing the bridge or setup.

## Session entry

`workspace.startSession` also returns `project_setup`: a compact projection of the
selected project's eligibility, setup/update counts, current attempt reference,
repair diagnostics and shared `workflowTemplate.authoringGuide` reference. Profile
readiness remains separate. Startup creates no setup request, native invocation,
workflow run or tracker task, and does not edit local guidance. An unselected global
session has no project summary; selected global calls still require explicit project
IDs. A summary neither changes workspace binding nor grants filesystem access.

`projectSetup.start` supports existing-session agent-MCP entry and authenticated
console REST entry with `entry_kind: "managed_ui"`. `projectSetup.report` remains
agent-MCP only; CLI cannot start setup. Existing-session entry uses
the session ID returned by startup (`id` in raw; `agent_session_id` in compact).
The bridge injects and fences `client_session_id`; it must match that session and
project. For example, through `toolbox.call`:

```json
{"tool_name":"projectSetup.start","arguments":{"session_id":123,"mode":"setup","workflow_keys":["engineering.tracked-delivery"],"idempotency_key":"setup-this-session"}}
```

## Scope and activation evidence

New Setup and Update calls default `requested_scope` to `ready_to_use`. Select
`infrastructure_only` explicitly to finish at preparation. Stored attempts and
receipts without the field retain historical infrastructure semantics; reads do
not upgrade them. Attachment preserves the existing owner's scope, and replay
binds scope as part of the original intent. Neither scope grants additional
operation, local-admin or business-action authority.

`VerifiedSetup.activation_proof` records the selected `method_ref`, required
claims, missing claims, status and bounded checks labelled `reused`, `executed`
or `simulated`. Each check identifies project/binding, effective source-set,
saved delivery-default and local-adaptation digests plus its environment ref.
Digests use SHA256 of canonical JSON, as for source snapshots. `saved_defaults`
and `native_consumption` are minimum coverage; workflow method may require more.
Simulation cannot cover required claims. Deferred per-run inputs remain in the
separate readiness tuple.

Checks reference an exact completed task/ticket phase, native request/invocation
or workflow/step and the canonical JSON digest of its result. The receipt owner
rechecks project, observed outcome, source/default basis and completion; failed,
cancelled, live, foreign or changed evidence cannot receive positive coverage.
Native coverage requires canonical request resolution, a result validated against
its frozen output schema and a successful logical outcome, including the wrapped
managed setup report. Process exit alone is insufficient. Failed, blocked or
missing outcomes can be retained as failed checks without covering activation.
This validates reference integrity. The workflow's agent and independent review
still judge what the underlying evidence actually covers, including loaded source
and environment.
No additional proof workflow is required beyond managed setup's control run.
A ready-to-use attempt cannot report final success until every selected workflow
has current verified activation coverage
and observed loading. Missing coverage returns `complete_activation` with the
workflow and missing claims. Preparation results and other completed workflows
remain inspectable while required activation is pending or blocked.

`report.adoption_proposal` contains only the observed project/root/binding,
expected saved-delivery digest and bounded role selections with provenance.
Use the scoped `projectSetup.get.delivery_defaults_digest` for the proposal's
`expected_delivery_digest`. Refresh it before reporting; the managed owner still
rejects stale proposals. This does not grant access to the console-only
`resolve_launch_preferences` preview or authorize a defaults write.
Codex selections use exact source refs/digests; supported other hosts retain
their native inline contracts. The repository validates and retains the proposal
without writing defaults. It cannot supply trusted-local-admin context or an
arbitrary operation payload. Authorized adoption and readback remain with the
existing managed/defaults owners. Compact workflow reads include requested scope,
activation status and missing claims; raw receipts retain detailed proof.

## Managed admission

Authenticated managed `ready_to_use` admission retains narrow adoption authority
in one protected `AgentRequest.metadata_json.project_setup.workflow_admission`.
The row links the actual `core.project-setup` run and task; it is an admission/source
record, not an execution owner. Public run/task metadata is only a locator and
cannot grant bootstrap or adoption authority. Generic request mutations and the
legacy `projectSetup.report` writer cannot operate on this tracked admission.

At accepted preparation, the setup adapter rechecks the protected admission,
folder/binding, actual native receipt, proposal sources and saved-default digest.
It composes canonical adoption/readback, pending verification bindings, setup
receipts and run-plan step acceptance in one transaction. Failure rolls them all
back before safe failure evidence is retained. Compatible role preferences,
explicit nulls and unrelated settings remain intact; queued/running snapshots
are untouched. This does not expose `tracker.configureDelivery` over MCP or CLI.
Configured delivery hosts are checked against saved role/project inheritance
before proposal overrides, independently of the setup agent's host. Matching
inline updates retain omitted role hosts so future project-host changes still
inherit; a conflicting proposal cannot silently replace that preference.

Managed native results use the normal status/summary/outputs/followups envelope.
JSON-encoded `outputs` contains `setup_report` and, for an assigned check,
`setup_activation_checks`. Preparation records selected missing `workflow_checks`.
The canonical method binds a never-started verification mirror to one missing role,
or uses normal children for multiple distinct roles and final Main aggregation.
The owner derives exact completed `task_phase` references from unchanged native
receipts, fills only matching predeclared slots and applies existing activation
validation. Generic success never establishes a missing specialist claim. There
is no completion-only native turn, successor-request chain or second proof store.

The agent chooses workflows under the shared guide and inspects unknown legacy
adaptations before deciding what to change. Admission is serialized with the
project owner. Its protected, versioned setup namespace retains selected workflows,
observed receipt revisions, progress, outcomes and questions. Generic request
create/claim/release/prepare/link/complete/ignore operations cannot own this namespace.
Unknown legacy native ownership remains a blocker until explicitly reconciled;
historical records are not backfilled with invented tracker work.

## Existing agent claims and questions

For `existing_agent`, the first start returns a private claim token for its
executing session. Do not put it in artifacts or guidance. Use a stable idempotency
key to recover the original response after an uncertain retry. A concurrent start
attaches as an observer to the existing attempt and receives no writer token.
Attach does not replace the owner, change its workflow selection or grant report
authority. There is no expired-lease takeover. Managed start instead returns real
`run_plan_id`, `run_id` and `task_key` references with no worker claim token.

Existing-agent setup replay rechecks the bound session and original normalized
request before
returning any cached response. The key binds the session, attempt, token, expected
revision and complete report; changing only `response_mode` preserves an exact
retry, including compact-to-raw recovery. Foreign or changed-intent reuse returns
structured repair context and never exposes the owner's token. A cached start is
usable only while its original attempt/claim remains active. Exact terminal-report
retries return that historical request without restoring its claim or changing a
successor; cached running progress cannot represent a finished attempt. Older cache
entries lacking original-intent evidence reject for inspection.

`projectSetup.report` is for existing-agent attempts and requires that session,
token, `request_id` and the expected
attempt revision. Its typed `report` includes a status, bounded progress message
and evidence ref, optional checked workflow results, and a concrete question only
for `needs_input`. Each workflow result carries `workflow_key`, its expected receipt
revision and the existing `SetupResult` proof contract, with the exact attempt ref.
Successful workflow writes advance only after source, role, obligation and readiness
validation. Failed/unfinished outcomes retain prior success and possible partial
edits. A report is atomic; a stale/foreign/invalid item changes neither attempt nor
receipts. Attempt success additionally requires current verified success for every
selected workflow, including a source/receipt freshness recheck at completion.

Existing-session questions carry `question_id`, `revision`, `prompt`, affected
`workflow_keys`, `answer_state: "pending"` and `response_channel: "existing_agent"`.
The agent asks and receives answers in that session, then reports subsequent work.
Home can display the question and status without promising an external conversation
link or accepting a browser answer for this entry kind. Report history retains
question/progress/result refs; sibling native execution metadata stays untouched.

## Console entry and control run

Managed console entry needs only the selected project and setup/update mode;
`workflow_keys` can be omitted so the coordinator chooses from the operator goal.
Optional typed `preferences` contain only `host_key`, `model`,
`model_reasoning_effort`, `provider`, `profile`. Omitted fields inherit saved
main-agent choices on the same host; explicit null clears that field for this
launch. Changing host discards inherited host-specific choices. Changing model
discards inherited reasoning unless reasoning is also explicitly supplied.
Save these choices through local-admin `tracker.configureDelivery({"project_id":1,
"main_agent":{"host_key":"codex","model":"gpt-6.2-sol"}})`. That form merges
only `delivery.main_agent`, preserving specialist roles, unrelated settings and
already admitted snapshots. `projectSetup.get.launch_preferences` reads saved choices;
`hostMcp.status.agent_execution` supplies supported and recommended models from the
existing host catalog. Neither catalog nor recommendation proves account model access.
`hostMcp.status` defaults `include_models` to true for selection consumers.
Overview requests false: it keeps fresh connection/runtime/version checks while
skipping native model lists; any packaged model suggestions remain explicitly
unverified. Web and desktop share this demand, including desktop's CLI fallback
(`mcp-host-status --no-include-models`). This read option does not change fresh
launch validation, subscription reads, account selection or retained sessions.
When the console needs an inherited host for the launch dialog, it requests
`projectSetup.get` with `resolve_launch_preferences: true`. This local-console-only
read returns effective choices in `launch_preferences` through the same resolver
as launch, retaining explicit saved fields and invalid choices for editing.
Ordinary reads still return saved preferences without inspecting native hosts.
With no saved or explicit model/effort, native defaults are retained without
guessing their effective values; recommendation metadata is advisory. Launch
overrides do not save project defaults. The `main_agent` configure form replaces
only that preference object, so omitted/null fields there really clear saved
choices. Native provider/profile names select host configuration, never credentials.

`agent_execution.reasoning_efforts` maps explicit model IDs to verified native
effort choices. Missing model entries (including native-default and custom
models) permit only native reasoning. The launch dialog consumes that same
catalog, shows model and reasoning in its summary, and puts optional native
provider/profile selectors in Advanced options; required provider/model remain
visible. Unsupported pairs reject before native execution. Codex uses its
validated `model_reasoning_effort` config override; Claude uses `--effort`; Grok
uses `--reasoning-effort`. Antigravity model slugs carry native effort; separate
effort overrides are unverified. Hermes retains native reasoning because this
runner has no verified per-invocation override. Claude
rejects a conflicting inherited `CLAUDE_CODE_EFFORT_LEVEL`, whose native priority
would otherwise override the selection. Normal permissions and auth stay native.

`agent_execution.mcp_routing` declares the supported native configuration mechanism:
`per-call`, `workspace`, `profile`, or `unsupported`. It is separate from connection
readiness. Task admission verifies the intended root/project and freezes route
identity through the existing delivery owner; a declared mode does not prove that
native tools loaded or ran. See [task-local routing](task-tracker.md#task-local-native-tool-routing).

One managed attempt creates or attaches to one `core.project-setup` control run
and its real mirrored Work task. Explicit `infrastructure_only` composes one
`prepare` ticket; ordinary `ready_to_use` adds `activate-verify`. Both use the
canonical task-delivery queue, native session/usage receipts, cancellation and
recovery. Navigation does not cancel work. `projectSetup.get.work` projects actual
run/delivery state and available controls; setup receipts separately prove readiness.

The bootstrap Main snapshot comes from the shared authoring method and saved
Main preferences. It works before project role files exist without relaxing
ordinary source-backed Codex admission. Invalid hosts or unavailable/mismatched
folders fail before native spawn, without host/model fallback. After accepted
adoption, only never-started verification bindings may consume newly selected
sources; active and resumed sessions remain frozen. A first scheduling failure
retains truthful stopped work for explicit recovery, not a fabricated session.

## Cancellation and recovery

Managed cancellation uses canonical `runPlan.abort`; `projectSetup.cancel` is a
bounded console adapter to the same owner. It cancels queued work before spawn and
keeps native ownership until retirement. Late results cannot restore authority.
Completed workflow receipts and evidence of possible edits remain visible; no
rollback is implied. Unconfirmed legacy native work still blocks competing
admission and cleanup. Cancelling does not launch replacement work.

For an `existing_agent` attempt, the same console operation requires the exact
`expected_revision` and strict boolean `external_work_stopped: true`. Stop the
previous setup work in the agent app before acknowledging it. StackOS atomically
cancels that record and revokes its claim under the project writer reservation;
the acknowledgement does not establish observed native retirement, stop a process,
or rebind a session. It preserves original identity, receipts, reports, questions,
answers and possible file changes. A changed revision requires a fresh decision.
Cancellation retries bind the project/request/revision/acknowledgement intent;
exact replay returns only the historical target, even after another attempt starts.
Old start/progress replays and late reports cannot restore the revoked claim.
Home keeps the cancelled record inspectable even when retained receipts are current.
**Set up again** opens a separate launch decision; cancellation never starts it.
MCP, CLI and run-step authority cannot cancel setup.

The setup detail page also exposes a fresh launch after partial, failed or
interrupted external attempts, and after completed, failed or aborted tracked
runs once native work has retired. Retired legacy managed attempts require an
explicitly released reservation. This keeps earlier reports and workflow
results inspectable; it does not resume or erase the previous attempt. Active
or uncertain owners, conflicting attempt diagnostics and unavailable folders
still block a replacement launch. Eligible projects can also enter Setup/Update
directly from the detail page without returning Home.

## Answer and continue

Console-only `projectSetup.answer` takes `project_id`, current `request_id`,
`expected_revision`, `question_id`, `question_revision` and a bounded `answer`.
It validates the protected run/task and pending question, records the answer once,
then uses canonical recovery and rehandoff after retirement. Existing-agent questions
stay in their original session. Stale, foreign or duplicate input rejects without
launching work. Stable idempotency keys support exact response replay; changed
intent under the same key rejects. Compact/raw retain real work refs and repair
context, never a worker token. MCP and CLI cannot invoke these console controls.

`projectSetup.continue` takes the same project/request/revision fields without an
answer. It recovers remaining stopped work in the same run/tickets, preserving
accepted preparation, receipts and exact retained sessions/settings. A pending
question requires `answer`. Confirmed never-started work can retry its first launch;
possibly started work cannot bypass missing native identity or uncertain retirement.
Source/default changes require current validation and cannot relabel frozen proof.
A completed control run is not reattached as new work: a later Setup/Update gets a
new run while preserving earlier per-workflow evidence.

These managed answer/continue controls require tracked work. Legacy managed
questions remain readable; their live owner can be explicitly cancelled, and
confirmed retired work can start a new tracked setup. The removed coordinator
does not resume. Existing-agent reporting and cancellation keep their separate
session/acknowledgement contract.

Continuation and cancellation retain successful workflow outcomes and possible
partial edits. Readiness still requires current checked reports; task completion
alone is insufficient. Browser rendering and setup journeys consume the shared
`projectSetup.get` work projection and per-workflow receipts.

Both operations support compact/raw and refuse ack. Compact retains claim/attempt
refs, revision, outcomes, question and repair context; raw also retains report history.
Source verification does not establish native loading or installed activation, and
structural setup readiness does not imply that deferred per-run inputs are supplied.
This operation family grants no business execution, provider or repository-file authority.
