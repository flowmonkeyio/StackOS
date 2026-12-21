# Task and ticket operation contracts

Use the [tracker guide](./task-tracker.md) for lifecycle and dependency
rules and the [inventory guide](./tracker-inventory.md) for paged reads.
Check [operation registrations](../stackos/operations/tracker/specs.py) and
[MCP tests](../tests/integration/test_mcp/test_mcp_tracker.py) for grants,
visibility and retries. The [shared operation contract](./operations.md)
owns transport and response modes.

## Ticket preview and workflow rejection

Reuse `tracker.createTicket` and `tracker.updateTicket` for single and list
writes. Follow [preview and apply](./tracker-inventory.md#preview-and-apply)
for dependency edits, transaction boundaries, rollup and evidence handling.
Resolve explicit blockers in a separate update before completing a ticket.
Read the step's frozen `policy_refs_json` and use `tracker.verify` to check
readiness. For `require_child_review`, follow the
[review and ticket completion example](./task-tracker.md#review-and-ticket-completion)
to record terminal acceptance or leave automated acceptance to the runner.

`tracker.rejectTask` takes a task key or run-plan ID and a reason. The
[handler](../stackos/operations/tracker/write_handlers.py) routes draft,
started and already aborted workflow plans through `runPlan.abort` first.
The [rejection override](../stackos/repositories/tracker/mutations.py)
marks the parent and **every child** aborted with rejection evidence,
including previously finished tickets. Use `deferred` for resumable parked work.
Completed and failed plans reject this override. To retire a failed workflow,
use [run abort](./run-plans.md#explicit-run-abort) directly to retain failed
steps and ticket evidence. Completed workflows cannot be aborted.

Rejection closes automated dispatch. StackOS can stop only the task's own
registered workers. A conflict with `cancellation.status = stop_unconfirmed`
means the abort committed while retirement remained uncertain. Read
`tracker.get` before retrying. Check the [directory ownership rules](./task-tracker.md#directory-ownership-after-a-task-change)
before starting other work in the same tree. Use pause or takeover when
the goal is to continue the task.

`tracker.linkRunPlan` is a provenance link only and does not transfer lifecycle
ownership from tracker to the run plan.

## Task Board writes

Task Board writes use `tracker.placeTask`, `tracker.updateTaskPriority` and
`tracker.reorderTask` through the registered MCP/REST/CLI surfaces. Placement
accepts only Backlog/Todo for eligible nonstarted work; reorder uses the shared
projected Board column. Neither grants delivery execution authority. All retain
strict snapshots, intent-bound idempotency and raw save receipts. See
[Board membership and order writes](task-tracker.md#board-priority-and-order-writes).

## Human task content

`tracker.updateTaskContent` is an exact-path browser-safe REST/CLI operation
with MCP disabled and `local-admin-console-write` authority. Its strict input
accepts an existing project/task, `expected_updated_at`, a stable
`idempotency_key`, and `description` and/or `additional_input`. It cannot write
task title, goal, lifecycle, ownership, dependencies, run bindings or arbitrary
JSON. The handler derives the operator actor and atomically persists the
content, tracker revision and intent-bound retry receipt. Stale snapshots and
reused keys with changed intent return structured conflicts without mutation.
The raw-only response keeps the saved task, revision, input receipt and replay
status; ACK and compact modes are not available. See [task content](tracker-board.md#ui)
for storage and UI behavior. Broader tracker operations remain agent/controller
surfaces and do not become browser-safe through this exception.

`tracker.updateTaskPriority` and `tracker.reorderTask` expose bounded task Board
edits through MCP, REST (including the local browser) and CLI, with one repository
transaction owner. Strict inputs require the task's status/timestamp and an
intent-bound retry key; they cannot supply lifecycle or arbitrary patches.
See [Board priority and order writes](task-tracker.md#board-priority-and-order-writes)
for neighbor placement, ordering, conflicts and existing-stream invalidation.
Each accepted reorder commits one tracker revision and one
`tracker.tasks.changed` timeline/SSE event with structured affected task
membership and that revision. Priority edits retain `tracker.task.changed`.
The raw Board receipt's `affected_task_keys` and `rev` identify the same accepted
mutation; retries and no-ops do not emit another event.

## Agent activity reads

Overview reads subscription data through the local-console REST operation
`hostMcp.subscriptions`. Its timestamped snapshot contains each supported
host's plan and quota windows with scope, percentage remaining and optional
reset time. An unavailable host reading is null. Native registration, agent
selection and Doctor do not invoke subscription checks.

Antigravity's reader runs bounded `agy --print /usage --output-format json`
(12 seconds, 1 MiB per output stream). Only an exit-zero `SUCCESS` usage command
is eligible. Its `command.data.groups[].buckets[]` supplies bucket `id`, `name`,
`window`, `remaining_fraction` and `reset_time`. The verified weekly buckets
become separate group/window meters, retaining zero/full remaining fractions
and valid reset instants. The console shows used percent as
`(1 - remaining_fraction) * 100`. Unknown windows and invalid buckets stay
unavailable; valid sibling buckets survive. No plan, credits or email is
inferred. Timeout, sign-in text, native error and malformed output leave only
that host's reading null, independently of MCP connectivity and healthy siblings.
The source fixture is a sanitized agy 1.5.13 capture; it proves the mapping,
not installed activation or native model execution.

Each host resolves its selected account before its native read and again after
all native readers finish. A changed account reference or generation discards
only that host's reading and returns its current selection. If a selected
profile cannot be resolved, that host's reading is null and its entry is omitted
from `selections`; no native default or empty selection is substituted. Healthy
siblings retain their own readings and selections. A native reader failure alone still returns the
resolved selection with a null reading.

For Home connected tools, existing `account.list` and `connection.list` accept
`summary_only=true` (also on their existing GET routes). This skips provider
setup inventory construction and returns the exact same safe Account records:
status/setup-required, auth method, expiry/revocation, last-test diagnostics,
scopes, safe identity and project attachments remain complete in compact/raw
mode. `providers` is empty and `summary_only` is explicit. Default setup APIs
retain the full provider inventory. Home display names come from the current
project store or `project.get`, not `project.portfolio` supervision.

Work summary and exact metric demand use the existing `tracker.get` and timeline
stream owners. See [UI summary/demand](./tracker-board.md#graph-projection) for
complete lightweight scope, null unrequested metrics and legacy compatibility.

Home uses `tracker.activeTasks` (`project_id`, direct-read) and
`tracker.activeTasksAll` (local-admin-read) to list in-progress and failed tasks.
Both are read-only registry operations exposed through REST/CLI/MCP. The global
read is denied to project-bound MCP callers. `ActiveTasksOut` preserves bounded task-index facts
and project/task identity in compact/raw mode, without prompts or receipt
payloads; ack is unavailable. Pass `limit` and then the returned `next_cursor`
as `after_id` for another page. See [Home active-task reads](./tracker-status.md#home-active-task-reads)
for lifecycle, scope and refresh semantics.

```json
{"arguments":{"project_id":1,"limit":100,"response_mode":"raw"}}
```

Use this payload at `/api/v1/operations/tracker.activeTasks/call`. Local admin
may call `/api/v1/operations/tracker.activeTasksAll/call` with
`{"arguments":{"limit":100}}`.

`tracker.agentStats` (`project_id`) and `tracker.agentStatsAll` (`is_active`:
true/false/null for Active/Archived/All, default true) expose one tracker-owned
projection of recorded invocation receipts. The project operation uses
`direct-read` with project scope; the global operation uses `local-admin-read`,
so project-scoped MCP callers cannot read it. Registry-generated MCP, REST and
CLI surfaces share `TrackerAgentStatsOut` and support compact/raw, without ack.

Both return scope, `as_of`, `totals` and grouped `rows`, preserving all numeric
usage and missing/classification coverage in compact responses. No private
receipt payloads are returned, and reads change no state. See
[metric semantics](./tracker-usage.md#recorded-agent-statistics).

`delivery_trends` adds one shared set of period totals and daily buckets for
completed tasks/tickets, first-review acceptance, changes requested, stop
occurrences and summed task work time. Both scopes reuse this read; six widgets
must not query or aggregate receipt history individually. Existing token and
recorded agent/model grouping fields keep their meanings. Compact/raw retain
the same trend facts and coverage; ack remains unavailable.

```json
{"arguments": {"project_id": 1, "response_mode": "compact"}}
```

Use that payload at `/api/v1/operations/tracker.agentStats/call`. Local admin
may call `/api/v1/operations/tracker.agentStatsAll/call` with
`{"arguments":{"is_active":null}}` for all projects.

## Local task admission capacity

`tracker.deliveryCapacity` and `tracker.setDeliveryCapacity` use the same
registry-owned local-admin console boundary as other explicit settings controls.
They are REST/CLI-only, browser-safe operations with compact/raw readback and no
ack mode. Neither accepts workflow run-token authority. Read with `{}` for all
projects or `{"project_id": 7}` for one project. Both return `scope: "project"`,
`projects`, `supported_min: 1` and `supported_max: 32`. Each project row preserves
`project_id`, `project_name`, `project_slug`, `configured_limit`, `running_count`
and `queued_count`. Running includes admitted task callbacks through retirement,
including tracked setup tasks, plus genuine legacy setup reservations; it can
exceed a lowered limit. Waiting counts current-daemon queued tasks without a
reservation. A tracked setup admission row is not counted again as a native owner.

Save with `{"updates": [{"project_id": 7, "max_concurrent_tasks": 6}]}`. The array
accepts 1..100 distinct positive project IDs and strict integer limits 1..32.
Unknown projects or invalid input reject the entire request. Only changed rows
are written, in one transaction; drain runs only after a successful changed-row
commit. Failed commit leaves every prior limit effective and triggers no drain.
Lowering affects future admission without stopping or cancelling admitted work.

The existing capacity table owns each project's preference. Migration copies the
saved legacy limit (or default 3) to every existing project, including inactive
ones; new projects default to 3 without read-side writes. Permanent project
deletion removes only its capacity row. Ordinary restart/install/upgrade and
encrypted database backup retain the settings. No separate settings file,
global quota, ordinary MCP mutation surface or workflow authority is added.
Downgrade to the singleton schema is allowed only when all effective project
limits agree; divergent limits reject before schema or preference changes.

## Delivery controls

Read `tracker.get` for one project and `task_key`. The task's `delivery`
includes `status`, `handoff_id` and `allowed_actions`. Use the matching
operation for `pause` (`tracker.pauseDelivery`), `take_over`
(`tracker.takeOverDelivery`) or `resume` (`tracker.resumeDelivery`).
An empty list offers no transition. Refresh after each change. See
[ownership and recovery](./task-tracker.md#pause-take-over-and-resume).

Use the same input on MCP, CLI and HTTP. This example pauses a running task.
Replace both expected values from one current read and supply a fresh key.
Omit injected project scope on a bound bridge. For a run-scoped call pass
the matching controller's outer `run_id`. A step grant cannot delegate control.

```json
{
  "project_id": 1,
  "task_key": "workflow-42",
  "expected_status": "running",
  "expected_handoff_id": "01ab23cd45ef678901ab23cd45ef6789",
  "reason": "Check the review candidate before continuing",
  "idempotency_key": "pause-workflow-42-1"
}
```

Call through `toolbox.call`, `stackos ops call tracker.pauseDelivery --project 1 --input pause.json`
or `POST /api/v1/operations/tracker.pauseDelivery/call` with the input under
`arguments`. Compact and raw replies include the task key, resulting status
and handoff ID. Replay only the identical request for a lost response. A
replayed receipt describes the original transition. Check current ownership
again before working. A stale request cannot interrupt a later handoff.
Never patch delivery metadata to force a transition.

## Automated delivery results and manual instruction adoption

For ordinary `tracker.startDelivery`, a proven mismatch between inherited Codex
effort and the selected model returns `incompatible_codex_effort` before enqueue.
Read `role`, `phase` and `supported_efforts`, then pass an explicit
`agents.<role>.model_reasoning_effort` for that handoff. See the
[task delivery contract](./task-tracker.md#handoff-and-admission) for
retained-session limits and the separate `effort_correction` phase receipt.

`tracker.startDelivery` also accepts explicit `reconcile_candidate` for a stopped
archive delivery mistakenly enrolled in Git validation by a backend revision.
The shared operation pins the failed receipt, attempt, sessions, backend and
consumed repair count, verifies archive hashes and live file inventories, and
resumes the retained independent reviewer. It preserves history and never
accepts the work or resets repairs. See [archive candidate recovery](task-tracker.md#archive-candidates-and-explicit-enrollment-recovery)
for the candidate and recovery fields. Git candidates retain ancestry checks;
`backend_commit_sha` alone is prerequisite context. Compact/raw responses retain
reconciliation identity and inspection refs; errors retain repair context.

`tracker.startDelivery` accepts operator-authorized `replace_review` through the
shared typed MCP, REST and CLI contract. See
[review-only replacement](task-tracker.md#explicit-review-only-replacement) for
eligibility, pinned identities, source selection, retained evidence and recovery.
Raw execution overrides reject; browser-console permissions remain unchanged.
Compact and raw receipts preserve `review_replacement` identity, candidate/snapshot
digest and inspection refs; errors retain structured repair context.

The generic `stackos.task_delivery` module owns task execution.
Its host calls register actual agent/model/start lifetime at
`stackos.host_mcp.service.run_agent`. Tracker task-index, ticket and detail reads
expose the same nullable `active_execution` projection; persisted status never
substitutes for an active call. Registration/cleanup publish
`tracker.execution.changed` through the existing tracker SSE feed without changing
ticket status. The same host-service registry owns live usage observation for
active Codex calls: one five-second collector reads appended native counters
from the exact rollout source, with a fixed prior-call baseline on resume.
No active calls means no collector timer or native reads. Other hosts retain
their existing final collection; unproven live counters remain unavailable.

The existing context timeline SSE transport also sends replaceable
`tracker-usage` frames, without durable event IDs or per-sample database writes.
Project streams retain project scope; `/api/v1/context/timeline/stream` supplies
the same local-admin transport for Overview's global scope. Reconnect sends the
current transient state; durable tracker events retain their existing cursor.
UI subscribers share the transport and refresh owner; usage-only Work updates
patch metrics and execution in place without rebuilding the page or graph.
Native exit immediately closes readers and removes live identity. Bounded measured
samples and counters remain readable through the synchronous usage-to-receipt
handoff, which persists them with the actual execution identity in the existing
invocation receipt. Subsequent registry cleanup releases that in-memory snapshot,
including when notification fails; durable receipt history remains available for
task/ticket projections. Native result and candidate acceptance are still validated
afterwards. Receipt-statistics changes publish `tracker.usage.changed` atomically
with that write, including evidence-only
updates. The stream includes affected task/ticket projections after persistence;
the UI does not treat that usage event as another page-reload request. There is
no per-sample event write, separate history collector or new retry policy.
Statistics readers copy provisional counters before loading fresh receipt
evidence, so a request overlapping the handoff cannot lose both contributions.
Recorded usage wins over an older request copy; the existing SSE refresh shares
that copy across its task/ticket metrics. No database read holds the registry
lock or extends an invocation's reader/sample lifetime.
`tracker.configureDelivery` is the narrow local-admin REST-only setup write for
`TaskTracker.config_json.delivery`; it replaces that object while preserving
unrelated tracker configuration. Send `arguments` with `project_id` and
`delivery` to `POST /api/v1/operations/tracker.configureDelivery/call`. The raw
response includes saved configuration and tracker revision; MCP, CLI, workflow
grants, compact and ack are unsupported for this setup write. Read current
defaults through `tracker.get` with `response_mode=raw`. Changes affect explicit future handoffs. Queued/running executions keep their
snapshot; an explicit rehandoff after complete/stopped execution resolves current
defaults and overrides. Historical task/run snapshots and ticket evidence retain
their settings. Migration `0035_generic_task_delivery` transfers the retired
engineering plugin defaults once and preserves existing generic values.

The existing Agents console can instead send `role_patch: {role, settings}` for
`delivery_agent`, `review_agent` or `main_agent`, with exact bound `project_dir`
and current `expected_revision`. This typed patch merges only supplied fields
at that same defaults owner: omission preserves, null clears to inheritance.
The compare-and-swap rejects concurrent stale saves; foreign project folders
reject before mutation. `preview: true` returns effective settings through the
existing specialist or main launch resolver without a write. Successful saves
return tracker configuration/revision plus `role_settings` with effective values
and scope. Codex source values retain precedence. Switching a specialist to
another app clears `source_ref` and requires an inline `name` and `instructions`.
The console can import those fields from a project file before saving.
Incomplete resolved roles return `missing_agent_fields` with the role and
missing field names. Main contracts remain setup/automation-owned. These forms retain the
same browser-safe, authenticated local-admin REST-only boundary and never
dispatch work or rewrite active/resumed snapshots.

`tracker.startDelivery` freezes project defaults, task overrides and optional
`agent_assignments` into one execution snapshot. The map identifies canonical
ticket keys and selected arbitrary role keys in `agents`; frozen step
extension `agent_assignment` supplies mirror defaults and explicit entries win.
Otherwise admission uses the unique applicable selected declared workflow role;
ambiguity rejects. Ordinary tickets retain a separate independent reviewer.

New handoffs also persist bounded
[ordinary restart/missed-launch continuation intent](task-tracker.md#ordinary-restart-and-missed-launch-continuation)
in existing metadata and phase receipts. Startup and missed queued launches reuse
the existing queue/checkpoint owner, with exact retained sessions and process
retirement checks. Historical admissions, stops/failures, denial and unknown or
surviving owners retain their recovery fences. This does not retry completed
scheduled occurrences or replace managed-upgrade finish authority.

Each role can declare `execution_requirements: {"filesystem_write": true}`.
Requirements are typed assignment needs, separate from native authority. They
survive saved/default/task round trips; false or omitted permits inspection-only
review. Admission and launch use the host's effective sandbox resolution, including
source restrictions and actual retained phase settings. An incompatible requirement
rejects before scheduling delivery with structured `execution_requirement_mismatch`
repair context containing role, phase, required/effective permissions and selected
versus retained source identities. Native settings, session history and normal
approval behavior remain unchanged; no command inference or automatic escalation follows.

Fresh Codex admission reads exact project source refs through the bounded source
owner and freezes instructions/digest/supported native options. Source model and
effort override execution fallbacks; no source field grants permissions, provider
or MCP changes. Legacy inline Codex configuration needs explicit adoption.
`tracker.configureDelivery` also accepts `project_dir`, `adopt_sources` with exact
refs/digests, and `preview` in place of `delivery`. Preview compares without writes;
explicit adoption preserves unrelated settings and verifies saved readback. See
[source adoption](./task-tracker.md#project-defaults-and-adoption).
For workflows the running `step_id` is entry context. The existing job traverses
all dependency-ready work, activates nested groups without launching them,
claims mirrors through the run-plan owner, runs accepted descendants and then
launches each remaining frozen mirror contract once. Zero-child mirrors launch
directly. Only `RunPlanRepository` records terminal mirror/plan/run state.
Bound controller context stays daemon-held; worker packets carry no raw token.

Every native result has `status` (success/repair/blocked/failed), `summary`,
`outputs` (a JSON-encoded object string), and `followups` (text objects).
This closed envelope transports arbitrary output contracts through native
harness restrictions. Malformed JSON/nonobjects reject; mirror outputs pass to
the canonical frozen-schema validation. Agents explicitly map domain conclusions
to status. Runtime has no domain verdict table. Only success accepts a gate;
unfinished non-ready work stops. After native validation, a valid success or
repair result following supported persisted correction/reopen returns to
dependency scanning without accepting the superseded occurrence. Mirror repair
without persisted progress stops; mirrors do not enter a duplicate ordinary-ticket
review loop. See the
[agent-owned correction method](task-tracker.md#agent-owned-automatic-corrections).

Ordinary tickets retain independent review and up to three scoped repairs in the same
delivery/review sessions, with persisted rejection, attempt receipts and consumed
repair allowance surviving requeue. Reviewers execute planned specs and relevant
integration checks; failures report repair, unavailable required checks blocked.
Unrelated notes stay in nonactionable followups and never enter repair prompts,
dependencies or automatic work.

Git is optional. Supplied `outputs.commit_sha` evidence retains clean-current-HEAD,
ancestry and exact review identity checks. Observation may cite unchanged HEAD;
project guidance requires separate commits for source changes/repairs.
Non-Git tasks invoke no Git commands; Codex uses `--skip-git-repo-check`.
Native/access/model/resume/schema failure, candidate mismatch or rejection after the third repair
stops the same task, with no fresh-session, host or model fallback.
See [delivery results](./tracker-delivery-results.md#native-session-identity-and-review) for session/followup
storage and native execution modes.

### Adopt reviewed sources

Use the [project defaults and adoption rules](./task-tracker.md#project-defaults-and-adoption)
for authorization, timing and frozen snapshots. The local-admin
[configuration handler](../stackos/operations/tracker/write_handlers.py)
distinguishes source adoption, a single role patch, main-agent settings and
full `delivery` replacement. Use `adopt_sources` for reviewed Codex role
sources. For this repository inspect the [delivery](../.codex/agents/sdlc-delivery.toml)
and [review](../.codex/agents/sdlc-delivery-reviewer.toml) definitions.
Other projects select their own sources.

For an approved inline role on another host, compare the full adapted
instructions and verify every unrelated value, including absent and null
settings. Retain the approved refs, revisions, candidate and saved readback.
Verify what a subsequent new handoff actually consumed. See the
[adoption procedure](../.codex/orchestrator/sdlc-delivery-orchestrator.md#explicit-current-project-source-adoption)
and [preview and write tests](../tests/integration/test_routes/test_task_delivery_routes.py).
