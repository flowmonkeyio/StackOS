---
id: stackos-tracker
status: active
type: guide
domain: tracker
applies_to:
  - stackos/repositories/tracker/
  - stackos/operations/tracker/
  - ui/src/views/task-tracker/
tags: [tracker, delivery, recovery]
---
# Task Tracker

The StackOS task tracker is project-scoped work state for agents and human
navigation. It is inspired by `llm-tracker`, but it lives inside StackOS and
uses the same operation registry, project isolation, run-plan audit, and
no-secret boundary as the rest of the platform.

The tracker does not decide what work should happen. Agents decide strategy and
use tracker operations to persist tasks, tickets, dependencies, ownership,
status, provenance, and verification state.

| If you need to… | Start here |
| --- | --- |
| Find every task or ticket and verify the last page | [Bounded inventory, cursors and exact detail](./tracker-inventory.md#bounded-agent-inventory-and-exact-detail) |
| Prepare tickets and dependencies | [Agent flow](./tracker-inventory.md#agent-flow), [workflow mirrors](#workflow-mirroring) and [operations](./tracker-inventory.md#operations) |
| Run or recover automated delivery | [Handoff](#automated-task-delivery), [native tools](#task-local-native-tool-routing), [diagnosis](#diagnosing-interrupted-delivery) and [recovery](#delegated-work-and-recovery) |
| Review a candidate or repair a result | [Review and ticket completion](#review-and-ticket-completion), [delivery results](./tracker-delivery-results.md), [archive candidates](#archive-candidates-and-explicit-enrollment-recovery) and [corrections](#agent-owned-automatic-corrections) |
| Change Board or Graph | [Placement and order](#board-priority-and-order-writes), [preferences and projections](./tracker-board.md) and [write contracts](./operations-tracker.md) |
| Inspect task signals | [Status and notifications](./tracker-status.md), [usage, time and statistics](./tracker-usage.md) |

## Model

```text
project
-> task tracker
-> task
-> ticket
-> dependency/reference/link/revision
```

- **Task**: durable work objective. A task can come from a workflow run,
  manual agent setup, an agent request, or an external issue.
- **Ticket**: executable work unit under a task. This is the agent-facing unit
  for `tracker.next`, `tracker.pick`, `tracker.brief`, `tracker.execute` and `tracker.verify`.
- **Dependency**: graph edge from the prerequisite ticket to the dependent
  ticket. Dependencies are first-class state so agents can ask for ready work
  without guessing.
- **Link**: typed provenance to StackOS or external objects, such as run plans,
  run-plan steps, runs, agent requests, resources, artifacts, and action calls.
- **Revision**: append-only tracker history. Agents can use `tracker.changed`
  to refresh context from a known revision.

Statuses are intentionally small and generic:

- `not-started`
- `in-progress`
- `complete`
- `deferred`
- `aborted`
- `failed`
- `skipped`

The same status vocabulary applies to tasks and tickets. `deferred` means the
work was not executed because of an explicit instruction or external
prerequisite and requires a named resume condition. `aborted` means
intentionally stopped, cancelled, or rejected. `failed` means attempted and
unsuccessful; a failed attempt cannot be relabeled deferred. `skipped` means
intentionally not executed. Supersession is a relationship or disposition in
metadata/links, not a lifecycle status; do not use `deferred` as a generic
replacement for "moved elsewhere."

These lifecycle values are separate from the eight visible Board columns and
delivery execution state. Backlog is uncommitted backlog; Todo is waiting for
development. A recoverable delivery stop is not an instruction to set `aborted`.
Use the [Board membership and operation contract](#board-priority-and-order-writes)
for placement and the existing explicit handoff/requeue owners for execution.

## Automated Task Delivery

The planner chooses this optional path by calling `tracker.startDelivery` after
preparing a task's self-contained tickets and dependencies. Backlog is
unscheduled; Todo placement alone grants no execution authority. Only a prepared,
explicitly enabled automatic handoff enters the queue. Fresh ordinary work must
be Todo before the handoff writes queued metadata; neither that metadata nor a
manually active `in-progress` task manufactures eligibility. A valid running
workflow entry step permits its first handoff without resetting lifecycle or
invocation history. Queued work before its first actual invocation projects to
Todo, even if its workflow is already started; already-invoked work between calls
stays In progress. Stopped work requires explicit authorized recovery and
rehandoff, preserving sessions, receipts, attempts and consumed repair allowance.
Deferred work keeps its named resume condition and explicit resume owner. The
existing terminal-managed path continues to use the normal tracker operations.

### Pause, take over and resume

An authorized terminal main agent or local operator can interrupt one admitted
task. Use its action menu in Work or the [tracker operations](./operations-tracker.md#delivery-controls).
The task, tickets, dependencies and run plan stay in place. Delivery status and
task status answer different questions. A paused task can still have a running
workflow step.

| Intent | Operation | Confirmed result |
|---|---|---|
| Stop automated work | `tracker.pauseDelivery` | `paused` releases the worker slot and directory. From manual control, finish local writes first. |
| Work on the task in the terminal | `tracker.takeOverDelivery` | `manual` reserves the directory for this task without using a worker slot. Take over directly or from pause. |
| Re-enable automation | `tracker.resumeDelivery` | `queued` returns remaining work to normal dependency selection and capacity limits with a fresh handoff. |

StackOS first blocks further launches and result acceptance for the old
handoff. It cancels the queued callback or retires only the managed worker
for that task. `pausing` means retirement or transfer is still unconfirmed.
Wait for outstanding actions, read the task again and retry the requested
pause or takeover if offered. Never start manual work on a timeout. External
effects already performed remain in place. StackOS cannot stop an independent
terminal process. A daemon restart leaves these holds in place.

Once `manual` is confirmed, inspect the interrupted ticket, its evidence
and the working tree. Use ordinary tracker operations and the existing
run-plan controller. Keep `automatic_delivery` when replacing completion
evidence. Complete verified work or explicitly requeue it through its owner.
Resolve unfinished required children before resuming an interrupted workflow
step. Leave the terminal idle before returning control.

When manual work reopens the workflow entry step, resume can hand the pending
step back to the queue. The controller validates the saved authority and advances
its checkpoint in the same transaction that claims that step. The checkpoint
retains the entry ticket context and contract even before ticket selection.
A different reopen, changed claim identity or changes to the task contract,
grants or approvals prevent launch.

Resume revalidates the directory, frozen settings, candidate and retained
phase. An unchanged interruption can continue in its original session.
Accepted tickets stay accepted and consumed repairs stay counted. If the
candidate changed under review, reconcile that ticket before retrying.
A failed validation leaves control with the current owner. A delivery already
`stopped` needs its normal recovery. Use [workflow abort](#workflow-abort-and-callback-identity)
only for a terminal cancellation.

### Project defaults and adoption

Project agent defaults live in `TaskTracker.config_json.delivery`. An operator
saves them through local-admin `tracker.configureDelivery` setup at
`POST /api/v1/operations/tracker.configureDelivery/call`. This narrow REST-only
operation accepts `arguments` containing `project_id` and `delivery`:

```json
{
  "arguments": {
    "project_id": 1,
    "delivery": {
      "host_key": "codex",
      "agents": {
        "delivery_agent": {"source_ref": {"host_key": "codex", "native_name": "builder", "source_path": ".codex/agents/builder.toml"}},
        "review_agent": {"source_ref": {"host_key": "codex", "native_name": "reviewer", "source_path": ".codex/agents/reviewer.toml"}}
      }
    }
  }
}
```

`tracker.configureDelivery` replaces only `config_json.delivery`, preserving
unrelated tracker keys and recording a tracker revision. Include all intended
defaults when updating it; an empty object clears the defaults. Instructions
must be adapted to the project. The operation returns the saved tracker and
revision in raw mode; compact and ack are unsupported. Existing
`tracker.get` with `response_mode=raw` exposes `tracker.config_json` for readback.
MCP/system and workflow grants cannot authorize this local-admin write.

The local console exposes native project definitions at **Setup → Agents**
(`/projects/:id/agents`). It lists, adds and edits actual native files through
`projectAgent.*`; generic presets are not the live project list. **Role defaults**
on that same screen configures delivery, review and main launch choices. Its typed
`role_patch: {role, settings}` goes through `tracker.configureDelivery` with the
exact bound `project_dir` and `expected_revision` from `tracker.get`. Omitted
fields are preserved; explicit null removes an optional choice to inherit. The
writer merges one role, preserves unrelated defaults, rejects stale/foreign
drafts, and returns saved plus effective readback. `preview: true` uses the same
launch resolver without saving. Codex roles select native project source refs.
Other apps require a nonblank name and inline instructions. The role editor
copies just that text from the selected Codex source and warns before saving
removes the link. Importing again reads the selected project file through
`projectAgent.get` and changes only the draft. Switching apps clears
incompatible model, effort, provider and profile choices and restores each
app's draft when switching back within the form. Main instructions
remain owned by the setup or automation contract. Source model/effort takes
precedence over fallback fields; the console labels the effective saved values.
Failed saves retain drafts and require an explicit reload/reconciliation. Source
editing, role saves and adoption never call `tracker.startDelivery`; active and
resumed snapshots stay frozen. Source adoption also retains the explicit
preview/write/readback contract below.

Migration `0035_generic_task_delivery` moves existing engineering plugin
delivery defaults once, preserving role instructions, names, host, model,
provider, profile, unrelated plugin/tracker keys and existing generic values
(including explicit nulls). Existing generic fields take precedence; missing
fields are filled from the legacy defaults. The retired plugin `delivery` key
is removed. Task snapshots, run snapshots and ticket evidence remain unchanged.
Runtime reads only tracker defaults; enabling the engineering plugin is no
longer a prerequisite for task automation.

Codex adoption is explicit current-project setup through the same REST operation.
Send `project_dir`, `adopt_sources: {role: {source_ref, expected_digest}}` and
`preview: true`, omitting `delivery`. The read-only preview returns instruction,
identity and native-setting differences plus the proposed defaults and effective
agents. Review those differences, then repeat with `preview: false`. Stale source
digests reject before saving. Adoption preserves unrelated roles, all execution
fallback choices (including absent/null fields) and other tracker settings; it
replaces only selected editable instruction owners with `agents` references and
checks the saved readback. No source file is rewritten. Queued/running task state,
run/template snapshots, receipts and history remain unchanged. No database upgrade,
watcher, preset lookup or same-name file inference performs adoption.

For other-host inline defaults, after independent source/local approval,
explicitly authorized instruction-only saved-default adoption may occur during a running task.
Queued/running snapshots stay frozen. Explicit rehandoff after complete/stopped
execution resolves current defaults while preserving prior ticket receipts,
native sessions and consumed repair allowance. Completed tasks and frozen
run/template snapshots stay unchanged. Installed application/runtime replacement is separately
authorized and main-owned, coordinated with the active runtime owner. Workflow/default
activation explicitly included in the current outcome must finish there rather than
being deferred until closure. Adoption does not authorize
restarting the daemon orchestrating the active task; source checks do not prove
saved adoption, native consumption or installed activation.

For ready-to-use Setup/Update, the effective workflow method first reuses actual
completed delivery/review/closeout evidence only for covered claims at the current
project/source/default/native/environment basis. Record covered/missing claims and
run only missing or invalidated harmless bounded checks in the existing owning
setup/task. Managed work uses its admitted `core.project-setup` run, with normal
bounded children only for selected distinct missing role checks. Do not create a
competing proof workflow or nested queue/wait/drain machinery. Existing
product/adaptation tasks retain independent review; standalone setup follows its effective method and genuine evidence.
Aborted, incomplete, simulated or another project's evidence is not completed
activation. Task overrides cannot hide missing project defaults. Explicit
infrastructure-only scope has one preparation mirror; `ready_to_use` adds activation
verification. Existing-agent reporting retains its external session owner. Missing
authority or required proof stays unfinished; source edits neither adopt defaults nor refresh
active native sessions.

### Handoff and admission

The handoff is task-level; role objects and their fields can be omitted when
project defaults supply them:

```json
{
  "task_key": "prepared-task",
  "project_dir": "/path/to/working-project",
  "host_key": "codex",
  "delivery_agent": {
    "name": "project-delivery",
    "instructions": "The project's adapted delivery instructions.",
    "host_key": "claude-code",
    "model": "claude-sonnet-5-6"
  },
  "review_agent": {
    "source_ref": {"host_key": "codex", "native_name": "project-review", "source_path": ".codex/agents/project-review.toml"},
    "model": "gpt-6.2-sol"
  }
}
```

The workspace bridge supplies `project_id`; REST and CLI callers supply it
explicitly. Fresh Codex admission requires an exact project `source_ref`; legacy
inline Codex choices return `adoption_required`. Other hosts retain intentional
inline contracts. `agents` maps arbitrary safe role keys to selected definitions
and execution fallback choices. Task overrides merge field by field within each role;
an explicit null clears an optional role selection
(model/model_reasoning_effort/provider/profile/host),
while a resolved name or instructions cannot be missing, null or empty.
Source-native model/effort and supported reduction-only feature/skill settings win.
Omitted values inherit task choices, project choices, then the native host. Source
model/effort therefore wins even over an explicit null in a task fallback. To
remove a source override, explicitly edit that source; null in a source patch
removes the field, while omission preserves it. No missing effort is filled with
a guessed host default. Capability-supported effort reaches both delivery and
independent review command arguments and their retained native session snapshots.

Before ordinary `tracker.startDelivery` queues work, StackOS checks pending Codex
phases, including independent review and retained sessions. For a source-backed
role with an explicit known model, host-inherited effort and no provider override,
it reads the selected CLI's effective configuration for the task directory and
its native model list once per handoff.
Only a confirmed conflict returns `incompatible_codex_effort`. The role, phase,
model and inherited effort identify the conflict. `supported_efforts` lists
explicit choices supported by both the CLI and StackOS. Missing or ambiguous
evidence leaves inheritance unchanged. The check never guesses a default.

After resolving a stop and requeueing the affected ticket, supply the choice on
the matching role in the next `tracker.startDelivery` call. For example, if
`xhigh` is supported, include
`{"agents":{"delivery_agent":{"model_reasoning_effort":"xhigh"}}}`.
This can fill a retained Codex session's host-only effort for this handoff and
its retries. The role, source and digest, host, model and provider must match.
The phase receipt records `effort_correction` beside the original `launch`.
The thread, session snapshot, owned-work checks, earlier attempts and repair
allowance stay intact. Saved defaults or source edits alone cannot correct the
retained session. A frozen explicit effort keeps its original value.

Source fields cannot replace provider/profile, permissions, sandbox or MCP routes;
unsupported settings reject with repair context. The existing native launcher uses
supported `--model`/`-c` options, never an invented `--agent` option. Harness and role
choices, source ref/digest, instructions and native settings are frozen under the
task's `metadata_json.delivery.agents`,
with other task metadata preserved. Queued/running launches keep that snapshot.
An explicit handoff after an execution completes or stops resolves a new current
snapshot from current defaults and overrides. Prior ticket receipts, native
sessions and consumed repair allowance survive. Completed tasks and frozen
run/template snapshots are never refreshed. Tickets carry no
agent settings. Invalid resolved roles or model selections reject before scheduling.
Ordinary ticket independence compares the selected implementation executor's
native host/name identity with `review_agent`. A workflow role may reference that
reviewer as an alias without becoming another implementation worker or launching
an extra agent. Assigning the alias to an ordinary implementation ticket still
rejects self-review. Multiple applicable declared roles still require an explicit
assignment, even when their selected definitions match.
An already admitted inline Codex task stopped across the source-adoption upgrade
retains its saved agents and assignments on unchanged explicit rehandoff, including
work that has not launched yet. Current defaults cannot replace that selection;
changed host, agent settings or assignments reject. Existing workspace, MCP-route,
host-preflight and native-session identity guards still apply. This exception does
not admit a new inline Codex task or refresh its prior receipts or repair count.
Each role may override `host_key`, `model`, `model_reasoning_effort`, `provider`, and
`profile` where the host capability catalog permits. The merged role host overrides the task host, then the project host,
then `codex`. Clearing a role host uses that task/project host chain.
Omitting the model preserves native host settings. Explicit selections reach
native CLI arguments and launch evidence; StackOS never substitutes another
host or model after a failure. Saved Hermes provider/model/profile selections
remain inspectable, but managed execution is unavailable because its gateway work
outlives the CLI viewer. New handoffs reject
before submission; saved and historical settings are preserved without substitution.
Codex also supports its configured `model_provider` selector. Other hosts reject
`provider`; their existing native authentication/configuration remains in control.

Role choices also accept optional `execution_requirements: {"filesystem_write": true}`
in saved defaults and task overrides. This declares that verification needs ordinary
filesystem outputs; it grants no permission or approval. Unknown requirement keys
and non-boolean values reject. Omission, null, or explicit `false` allows an
inspection-only assignment. The object follows existing role-field inheritance;
an explicit task object replaces the saved requirement object while preserving
unrelated model, effort, provider and profile choices.

Admission compares those current requirements with the effective mode used by
native launch, including Codex source narrowing. On rehandoff it checks each
pending ticket's retained phase snapshot before scheduling dependent delivery,
even when that older snapshot has no requirements field. A compatible frozen
session remains frozen after source edits. The runner repeats the check before
delivery and each phase launch. A write requirement against actual read-only
execution returns `execution_requirement_mismatch`, naming the role, phase,
required capability, effective mode, selected source/settings and retained
source/settings where applicable, with recovery context. It neither parses command
prose nor broadens authority. A compatible mode still uses normal native approvals;
an actual denial remains a boundary and source edits cannot refresh a retained session.

### Workflow entry and assignment context

For a workflow task, pass `run_plan_id` and `step_id` together with the
matching `task_key` (`workflow-<run_plan_id>`). The plan must be started and
the entry step running. `step_id` is entry context; automation traverses the
whole task by canonical dependencies, including nested groups and fork/join.
Groups activate and complete structurally and never launch agents. A dependency
on a containing group activates its children while the group is running, using
the same `activates` semantics as workflow parents.

Mirrors claim their bound step through `RunPlanRepository`, wait for accepted
descendant/bound-child work or valid explicit exclusions, then launch their
remaining frozen contract once.
Zero-child mirrors launch directly. The packet contains the full frozen
`RunPlanStepOut`, inputs, context, dependency results, projected tracker brief,
relevant accepted outcomes and current operator inputs. It is not reconstructed
from latest YAML.
Only the run-plan owner validates frozen output schemas and writes terminal
mirror/plan/run lifecycle, preserving approval, dependency and pending-action
checks. Controller binding stays in the daemon; raw controller tokens never
enter prompts or task metadata. Worker agents return only their own evidence.

Fresh and resumed launches project only the context added by StackOS; native
session history stays with the host. The current ticket retains its requirements,
constraints, context, contract revision, operator amendments and authority, plus
the occurrence's attempt, candidate and latest scoped feedback. Earlier approvals
remain historical when current context requests a correction. Statistics, live
usage (including retained samples and last execution), saved execution settings
and nested old attempt receipts are omitted.

Each launch supplies and records an `occurrence` beside the role's retained
instructions: attempt, consumed repair count, candidate, task/ticket contract
revisions, context digests, selected source, launched source and explicit resume
thread ID. Context digests bind the canonical task/ticket `context_json` at
launch; raw `tracker.brief` and tracker revisions retain the source context,
while the prompt projection omits nonactionable notes. Digests do not establish
approval. The selected source
is the current admission choice; the launched source is the frozen role snapshot
used by this native session. They can differ after a source edit and explicit
rehandoff. Neither identifies an installed runtime upgrade.

Read the occurrence with current task/ticket context and operator amendments
before interpreting historical prompts or frozen step inputs. An authorized
delivery amendment can supersede the same scope's earlier preparation-only
hold while preserving that history. Required builds, tests and UI proof remain
required. A named pointer drag/drop or autoscroll manual exception covers only
that proof; it does not waive other browser evidence. A separately authorized
server OS-return transport simulation is likewise confined to its named scope.
Use the assigned StackOS browser route; these exceptions do not authorize
Computer Use, machine sleep, installation or deployment. Unresolved authority
contradictions stop the affected action for main reconciliation.

Ordinary assignments receive compact outcomes for direct completed prerequisites.
Mirrors receive completed outcomes within their dependency scope, including
descendant/bound work and prior dependency containers, rather than every completed
ticket in the task. Each outcome carries its candidate, available acceptance
status and a `tracker.brief` call with `response_mode=raw` to retrieve full evidence.
Related tickets in the brief retain navigation refs instead of duplicate receipts.

This projection neither truncates arbitrary strings nor rewrites stored evidence.
Frozen step contracts, domain inputs/outputs and their fields named `followups`
retain their values; compact accepted outcomes refer to their full stored outputs.
The runner separately keeps every completed ticket key for correction progress
detection and dependency rescans, including tickets omitted from the prompt.
Packet-size comparisons measure serialized characters and UTF-8 bytes; they do
not measure model tokens or establish answer-quality improvements.

Optional task-level `agent_assignments` maps canonical ticket keys to selected
role keys. Frozen step extensions
`{"agent_assignment":"review_agent"}` provide mirror defaults; explicit map
entries win. The resolved map is frozen with each execution snapshot.
Otherwise a mirror selects the unique applicable selected declared role from its
frozen template `agent_requirements/applies_to_steps`; ambiguity requires an explicit
assignment. Legacy plans without declared roles retain their explicit execution
bindings. One-role workflows need no engineering pair. Ordinary tickets require a
separate `review_agent` binding and distinct native identities/sessions. Resumed
source sessions retain their frozen agent snapshot; new untouched work uses the
new admission snapshot. External skill bytes and the host installation are not
frozen. No workflow or step name selects behavior.

The Codex mapping follows the supported definition fields in
[OpenAI's custom-agent contract](https://learn.chatgpt.com/docs/agent-configuration/subagents)
(checked 2026-11-09). Tests exercise native argument/config mapping, rejected
authority increases, source precedence and unrelated execution settings. Actual
installed-host consumption is a separate integration proof.

An already-automated frozen planning contract may explicitly authorize
`tracker.createTicket` and dependency updates for contract-declared children
in that same task/run and named attachment steps. Include briefs, ownership,
checks and dependencies, inspect `tracker.get(include_graph=true)`, and return
the declared outputs. Attach work to the declared downstream step so the same
runner can activate and accept its children before executing that step's
remaining contract. This permission grants no claim/record/accept/dispatch
authority and does not start another runner or wait for main advancement.
Tracker tools retain their existing direct-write project/task checks; actual
resources, artifacts and actions still require frozen step grants. Terminal
planning returns packets for main to materialize. Saved instruction adoption
remains an explicit reviewed current-project action; active snapshots stay frozen.

The call returns task/job/status refs immediately. Each task has its own memory
scheduler job (`task-delivery:<project_id>:<task_id>`). Distinct canonical working
directories can execute concurrently, within this local daemon's persisted task
capacity for each project (default 3, supported range 1..32). There is no aggregate
global project-task cap. Task jobs use bounded per-project `task-delivery:<project_id>`
executors; backup and other `long` jobs do not consume task slots. Host child/reviewer
slots and the terminal-managed default of three active ticket assignments are
separate from automatic project task limits.
Tickets and delivery/review calls within
one task remain serial until all task work completes or execution stops:

```text
ordinary: ready -> delivery -> independent review -> success -> complete
                         -> scoped repair -> same delivery/review sessions
                            (up to three ordinary repair passes)
mirror: claim step -> accepted descendants -> frozen contract -> record outputs
```

The accepted `project_dir` stays with the task through delivery, review, repair
and explicit rehandoff after a stop. A rehandoff that selects another directory
rejects before queueing; directory aliases still refer to the accepted directory.
Queued, running, pausing and manually controlled tasks reserve their
writable directories. Admission
checks and saves that reservation atomically, preventing two tasks (even in
different projects on this daemon) from acquiring the same directory. Symlink
and filesystem aliases conflict. Separate Git worktrees sharing repository
metadata remain distinct; Git is optional. No worktree creation or branch merge
is performed by the runner.

### Project task capacity

Managed project Setup/Update uses real `core.project-setup` runs and mirrored tasks,
admitted through normal task delivery and the project's capacity preference.
Queueing, callback retirement, cancellation and usage have the same owners as
other tracked work. The protected setup admission row is not a second slot.
Genuine legacy request-owned setup still holds capacity/directory ownership until
retirement is established; an elapsed timeout is insufficient. Completed setup
receipts and possible-edit evidence survive cancellation. Setup grants no business
workflow execution authority.

`TaskTracker.config_json.delivery.main_agent` stores typed project launch choices
(`host_key`, `model`, `model_reasoning_effort`, `provider`, `profile`)
independently of specialist contracts.
Authenticated local-admin REST `tracker.configureDelivery` accepts `main_agent`
alone to merge those choices without replacing other defaults. This affects future
managed setup and scheduled main-agent admissions; queued/running native snapshots
and setup continuations remain frozen. Setup and automation reuse
`project_setup_execution.resolve_preferences`: omitted launch fields inherit saved
main choices, explicit null clears a choice for that launch, and an explicit host
change does not carry another host's saved model/effort/provider/profile. Scheduled
host and validated MCP-route constraints remain authoritative. Each fresh schedule
occurrence reads current preferences; an already admitted occurrence keeps its
snapshot and is not replayed. This introduces no retry/resume lifecycle. Model choices
and the optional recommendation come from the host capability catalog. An explicit
unavailable host or invalid choice rejects without substitution.

`tracker.deliveryCapacity` reads `scope: "project"`, supported bounds and a
`projects` array. Each row contains `project_id`, `project_name`, `project_slug`,
effective `configured_limit`, admitted `running_count` and waiting `queued_count`.
An optional `project_id` filters the read to the current project; omission reads
all projects. `tracker.setDeliveryCapacity` atomically saves 1..100 unique project
updates, for example `{"updates": [{"project_id": 1, "max_concurrent_tasks": 6}]}`,
and returns the all-project readback in its write envelope. Each limit is an integer
from 1 through 32. Both are local-admin REST/CLI operations; ordinary MCP and
workflow/run-token authority cannot use them.
For example: `stackos ops call tracker.setDeliveryCapacity --input capacity.json`.

Overview exposes all project rows through the shared **Task queues** control;
project Home and Board show only their current project. Rows show Project,
Running, Waiting and Run at once. Edit limits with the inputs or steppers, then
Save changes. The effective values update from server
readback; a failed/invalid save keeps the draft and error. Cancel, Escape or
outside dismissal discards unsaved edits. A limit below the running count leaves
current work running and delays new admission. Opening the control, refreshing,
or changing projects only reads configuration.

One row per permanent project ID in the existing data-directory database owns
each limit. Migration preserves the former saved value for existing projects;
new projects default to 3. Reads do not create preference rows. Limits survive
ordinary restart/install/upgrade and are covered by the existing encrypted
database backup/export; there is no separate
preference file or backup path. Different data directories remain independent.
This is not account isolation for people sharing one daemon or a cross-device quota.

A successful save commits before admission changes. A failed commit leaves the
previous limits effective. Raising drains existing queued task metadata;
lowering affects future admissions only. Every admitted/running task continues
unchanged, even above the new limit; admission waits for room. Capacity edits
never stop, abort, cancel, restart or evict work and do not affect other projects.
`running_count` includes admitted callbacks starting or retiring, so it can exceed
a newly lowered limit. Backup workers and tasks merely waiting for a slot are
excluded. The existing launch lock serializes slot reservations across projects.
No priority policy is added; native sessions, candidate evidence and repair
allowance are retained.
Abort keeps its reservation until native termination/prevention is confirmed or
the original callback retires. Queue registration failures cannot skip native
cancellation. A stopped handoff with an outstanding reservation
cannot be replaced or share its working directory; inspect its delivery state
and retry after that reservation is released. Retired handoffs release only
their own reservation, so a late return cannot release a replacement's slot.
Historical handoffs without continuation intent retain explicit recovery/rehandoff
requirements. Newly authorized handoffs follow the bounded continuation below.

### Ordinary restart and missed launch continuation

New `tracker.startDelivery` handoffs persist versioned continuation intent in the
existing delivery metadata. Each native phase retains its frozen settings,
authority, attempt, candidate and observed native session.
The existing invocation receipt records the actual owned PID, process group and
process start identity before consuming native output; it contains no argv or
environment. Only eligible active work can resume. The
[terminal ownership check](#directory-ownership-after-a-task-change)
can retire stale reservations without replaying a task.

The existing scheduler startup entrypoint considers eligible prior-generation
queued/running handoffs once. A missed queued launch after sleep uses the same
validation. Valid unstarted work re-enters the existing queue. An interrupted
phase requires its exact retained session and read-only confirmation that both
its original process and group are absent. A surviving descendant, reused PID,
unknown owner, missing session, changed frozen settings or authority,
unresolved result/failure, denial, exhausted repair allowance, Stop or abort
holds the work with a reason. Recovery never signals a reconstructed PID.
Uncertain owners retain capacity and directory exclusion until reconciled.

Continuation rotates the handoff/callback fence before registration, preserving
original refs in metadata and interrupted receipts. Repeated startup or an old
missed-job notification cannot dispatch that cursor twice; late callbacks cannot
replace the new decision. Project capacity, prerequisites, accepted delivery,
phase/session and consumed repairs remain authoritative. Review continuation
does not replay delivery. As with upgrades, the original agent reconciles
workspace changes. A restart or missed launch creates no `owned_work` receipt.

This is bounded admission at existing entrypoints, without a watchdog, polling
loop, new scheduler/table or retry-all-failures policy. Completed scheduled
occurrences are not replayed. Managed-upgrade checkpoints and their explicit
finish/postflight protocol retain their own authority and retry refs. General
stopped-work recovery still requires explicit authorization and rehandoff.

### Fresh assignments and exact recovery

Native preparation-context reuse remains unsupported. New assignments use the
existing compact fresh launch, and independent review receives no delivery
history. Recovery retains the exact native session; missing identity, denial,
partial execution or failed resume never triggers a fresh retry.

### Task-local native tool routing

For a task in a separate working tree, pass optional task-only
`mcp_config_ref: {"path": "/absolute/outside-git/routes.toml", "sha256": "<64 lowercase hex>"}`
to `tracker.startDelivery`. This is separate from project delivery defaults.
The fragment contains only `[mcp_servers.<existing-name>]` tables with
`args` (strings), `cwd` (existing absolute directory), and `env` (non-secret
strings). Commands, new servers, HTTP/auth fields, `env_vars`, model, approval,
sandbox and instruction settings reject. Runtime/search-path environment
overrides also reject. Keep credentials and auth references in their existing
native/daemon owners; never copy them into the fragment.

The Codex adapter reads effective servers through native `mcp list --json`
with the assigned directory as the subprocess cwd. Native 0.167.0 discovery
uses process cwd even when `--cd` is supplied; preflight and fresh/resumed
execution must use the same directory. It
preserves their executables, and serializes allowlisted route leaves as native
`-c` overrides for both fresh and exact-session resume. Individual env leaves
preserve unrelated existing environment/auth settings. Validation hashes and
parses one in-memory byte buffer. Missing, malformed or changed fragments stop
before native execution.

The shared host capability catalog declares `mcp_routing`: `per-call` for
Codex/Claude Code, `workspace` for Antigravity/Grok, or `unsupported` for
Hermes and MCP-only hosts such as Claude Desktop. This declares a
supported configuration mechanism; it does not assert a successful connection.
Claude translates the same fragment over existing effective stdio entries into
`--mcp-config` with `--strict-mcp-config`, for fresh and exact resumed calls.
Its invocation-scoped `--system-prompt-snapshot off` applies the supplied role
instructions on exact resume while `--append-system-prompt` retains the native
default prompt. This does not change the selected frozen assignment settings.
It retains commands and existing environment references, rejects unsafe entries
instead of copying credentials, and preserves native permission rules, including
disabled project servers. Worktree checks include the common repository's native
project disable settings.

Antigravity reads its native `.agents/mcp_config.json` workspace configuration;
Grok reads `.grok/config.toml`. Antigravity does not guarantee workspace precedence
for a name also registered globally: the already-running server keeps that name
([native configuration contract](https://antigravity.google/docs/settings/#other-configuration-files)).
StackOS rejects conflicting global/workspace definitions for selected task servers
before admission and every fresh or resumed launch. Comparison covers the complete
JSON definitions, including disabled state and fields outside the task fragment;
identical definitions remain unambiguous. Distinct names and single-scope entries
retain their native behavior. Repair a collision by removing the conflicting
workspace entry and verifying the intended global route, without changing global
trust or claiming that a parsed configuration proves native consumption.
Their fragment is an expectation to compare against native configuration, never
an arbitrary external override. Different route leaves reject before queueing or
spawn with an actionable unsupported-override reason. StackOS never rewrites
these files, replaces their executables, or changes global settings/trust.
Fresh non-Codex admissions also verify their native route when no fragment was
provided. Native child processes receive the selected project directory through
invocation-local `STACKOS_WORKSPACE_ROOT`, so ordinary registered bridges need no
global project pin. Explicit server root overrides must still match that directory.
Required StackOS tooling, host runtime, daemon context, actual root and
the existing project binding must agree; supplied Serena routes must target the
same root through the canonical wrapper. The admitted native route fingerprint
is frozen in existing task/session receipts, rechecked before fresh/resumed
launches and retained on rehandoff. A changed route or project binding stops the
affected launch. Legacy admitted sessions retain their original contract.

Only canonical path/digest identity and native route fingerprints enter snapshots, session
receipts and prompts; fragment contents do not. Omission on explicit rehandoff
retains the reference; a different path/digest rejects, including adding a
route to a task that already started without one. Queued/running snapshots stay
frozen. Prepare a new task when a different native routing identity is needed.

Engineering preparation owns clean trees, disjoint changes, accepted bases,
tool-target checks and explicit integration. Use the project's canonical
Serena wrapper with unique per-tree project/name/port/state; do not fork a
deprecated shim or edit global configuration. Supply each StackOS bridge's
actual tree through `--workspace-root` and the intended daemon context.
`--cd` only routes the harness and cannot prove MCP targeting.

Project-local MCP definitions also require native project trust. Confirm the
original servers are visible from each actual tree before applying route
overrides. A clone with a different repository root does not inherit the source
repository's trust. For an explicitly approved fixture, Git worktrees attached
to the already trusted repository can preserve that existing trust while keeping
distinct working directories and fixture-only branches. Record the actual Git
common directory and verify native visibility; never infer trust from a path or
silently trust new roots. Keep any worktree registration/integration/cleanup
within its authorized ownership. The route fragment cannot grant trust.

Before handoff, connect each actual tree through its own native bridge:
`workspace.startSession(auto_bootstrap=false)`, then
`workspace.connect(project_id=P, rebind_existing=false)`, then
`workspace.resolve` and repeat `workspace.startSession(auto_bootstrap=false)`.
P must already be explicitly approved. Let the bridge inject the observed
root/fingerprint; omit invented cwd/fingerprint, aliases, bootstrap and global
mode. Stop on any existing mismatched binding. Require distinct binding IDs
and path fingerprints, the same P, and each exact tree root on readback.
Never use the already-bound main bridge for another tree's setup.

For parallel proof, the assigned verifier prepares only its authorized
disposable daemon/project and two clean trees, with different sentinel files.
Record exact source SHA, branches, reference hashes, bindings, native executable
identity, ports and ownership in the existing evidence receipt. Read sentinels
through native Serena and check native StackOS scope in fresh delivery and
independent review sessions and after controlled stop/resume. Observe overlap
and independent receipts/commits before explicitly cherry-picking the reviewed
branch commits into the fixture integration branch and running combined specs.
Resolve conflicts through the named integration owner; the runner never merges.
Tear down only owned fixture jobs, daemon, wrapper processes and trees.

Configuration sources checked 2026-11-09:
[official precedence](https://learn.chatgpt.com/docs/config-file/config-basic#configuration-precedence),
[native TOML overrides](https://learn.chatgpt.com/docs/config-file/config-advanced#one-off-overrides-from-the-cli),
and [stdio fields](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).
CLI overrides take priority over project/profile/user defaults, subject to
enforced requirements. The selected native executable must still pass
configuration-read probes; source parsing alone does not prove live targeting.

Stopping or completing a task releases only its own directory reservation;
scheduling failure also releases the failed task's reservation. Other task jobs,
sessions and receipts continue independently. Reservation state is the existing
task delivery snapshot, not a second lease service or an execution-wide lock.
The shared tracker mutation owner allocates each revision atomically from the
stored counter in the entity change's transaction, so concurrent task jobs keep
distinct audit revisions without serializing their host calls.

After launch, use the [result and repair contract](./tracker-delivery-results.md)
for native output validation, acceptance, reporting retries and recovery.
[Usage receipts](./tracker-usage.md) follow the invocation independently.

### Archive candidates and explicit enrollment recovery

A deliverable maintained outside Git may identify its source and build with
`outputs.candidate` instead of `outputs.commit_sha`:

```json
{
  "candidate": {
    "kind": "archives",
    "source": {
      "path": "page/proof/source.tar.gz",
      "sha256": "<64 lowercase hex>",
      "root": "page",
      "exclude": ["node_modules", "dist", "proof"]
    },
    "build": {
      "path": "page/proof/build.tar.gz",
      "sha256": "<64 lowercase hex>",
      "root": "page/dist",
      "exclude": []
    }
  },
  "backend_commit_sha": "<prerequisite revision, not deliverable identity>"
}
```

Paths must remain inside the retained delivery directory. Each tar archive
identifies an exact live file inventory relative to its root, minus explicitly
declared exclusions. Validation checks archive hashes and current file bytes;
missing, extra, modified or unsafe entries reject. The reviewer returns the
same candidate, and validation runs again before acceptance. Archive source
repairs must change the source identity; changing only the build is insufficient.
Normal Git ancestry and clean matching HEAD checks remain in force for Git work.
Omitting a prior `commit_sha` or switching identity in a native report does not
remove retained Git enrollment.

For an already stopped delivery mistakenly enrolled by its backend revision,
the explicitly authorized `reconcile_candidate` input to `tracker.startDelivery` pins
`ticket_key`, `expected_attempt`, `expected_repair_count`,
`expected_delivery_thread_id`, `expected_review_thread_id`,
`expected_backend_commit_sha`, `expected_delivery_receipt_digest`, `candidate`
and `reason`. The receipt digest is SHA256 of the retained `automatic_delivery.delivery`
object serialized with Python `json.dumps(value, sort_keys=True)`.
The owner requires quiescent stopped candidate-validation failure, verifies the
retained native result and proposed artifacts, and preserves the original
receipt, sessions, attempts and repair allowance. It resumes the same independent
reviewer on the verified archive candidate, then continues the existing task.
It neither reruns delivery nor manually accepts the ticket. Stale pins or changed
artifacts reject without resuming work. This cannot be combined with
`replace_review` or execution-setting overrides. Read retained evidence through
`tracker.get` or `tracker.brief`; compact recovery responses retain
`candidate_reconciliation` identity and inspection references.

Each new invocation receipt also records `selected_role` (`delivery_agent` or
`review_agent`) at the actual call site, including one-phase workflow mirrors.
`validated_outcome` is the returned generic disposition only after native,
schema, session and candidate integrity checks; otherwise it is null. Mirror
success additionally requires the run-plan owner's output validation. A recorded
reviewer reject requires `selected_role=review_agent` and
`validated_outcome=repair`. Phase, agent name, current defaults and raw returned
status are not substitutes. Older receipts can lack these facts.

### Diagnosing interrupted delivery

#### Explicit review-only replacement

After diagnosis and explicit operator authorization, call the existing
`tracker.startDelivery` operation with `replace_review` to replace one
quiescent stopped ordinary review. The operation retains normal tracker-write
authority; the reason records the authorization context and grants no permissions.
It does not enable browser-console writes. Ordinary rehandoff keeps its existing
session behavior and never implicitly selects this recovery.

```json
{
  "project_id": 1,
  "task_key": "prepared-task",
  "project_dir": "/path/to/clean-candidate",
  "replace_review": {
    "ticket_key": "implementation",
    "expected_attempt": 1,
    "expected_review_thread_id": "exact-stopped-native-thread",
    "expected_candidate_commit_sha": "<40 lowercase hex>",
    "expected_reviewer_snapshot_digest": "<64 lowercase hex>",
    "reason": "Operator authorized replacement after the recorded capability diagnosis"
  }
}
```

The snapshot digest is SHA256 of the current canonical resolved `review_agent`
object encoded by `json.dumps(snapshot, sort_keys=True)`. It pins current saved
selection and source resolution, including inline-host settings; it does not
invent a source file for inline hosts. Do not supply raw `agents`, `review_agent`,
host/settings or assignment overrides alongside recovery. Current saved defaults
select the reviewer. Optional
`reviewer_source: {binding_id, source_ref, expected_digest}` selects an existing
approved source from a directory already bound to the same project. Existing
registration, no-follow, path and source-setting checks apply. This reads execution
configuration only: the task directory and immutable task-only MCP route stay
retained, and reviewer host/provider/profile and normal approvals are preserved.
No bootstrap, rebind, default adoption or permission expansion occurs.

The task must be stopped with no outstanding callback/capacity or native
invocation owner. The ordinary child must have a successful candidate-ready
delivery, accepted prerequisites and a known failed, blocked or interrupted
review/session. Attempt, thread, resolved snapshot and delivered SHA must match.
Accepted reviews, ordinary repair rejections, mirrors, unknown identities, live
work and foreign or stale targets reject before mutation with structured repair
context. Git HEAD must remain clean and equal to the exact delivered candidate.
Editing tracked reviewer configuration changes that candidate; use separately
admitted execution configuration or normally admit a new complete candidate.

Admission retains the retired session/snapshot and reason in
`completion_evidence_json.automatic_delivery.review_replacements`. Its
`target.expected_attempt` references the complete retired review and candidate in
`automatic_delivery.attempts`, without duplicating those payloads. It preserves
the successful delivery and queues one explicit review-only transition.
The replacement uses a distinct fresh native session, persisted as
soon as announced. Delivery is not invoked again and consumed `repair_count`
is unchanged, including at three. Replaying the same request returns the same
recovery refs; changed intent against that retired target conflicts. Retired
callbacks/results cannot overwrite or advance the new handoff. Replacement
failure stays stopped with its evidence; a real repair rejection still obeys the
retained repair limit. If the controller is interrupted before a terminal review
result is saved, the admitted review-only continuation remains recorded. After
explicit stopped-work resolution, ticket requeue and rehandoff, it resumes the
announced replacement session directly on the same clean candidate. It retains
the interrupted receipt in attempt history and never invokes delivery or consumes
another repair pass. Missing session identity or a changed candidate stops the
continuation; request replay alone does not schedule it. A terminal review result
ends this continuation and retains normal rejection/repair rules.
`tracker.get`/`tracker.brief` raw inspection shows both
retired and current review truth; statistics count the retained delivery once.
This source behavior does not establish installed or live recovery proof.

Retain the ticket, attempt, native thread/invocation and request IDs that are
actually available, the candidate, launch/exit times and their time zones, the
initiating observation, and the next action's owner. Mark missing history
explicitly. A stopped task or invalid final result alone does not identify why
the native call ended; an unexplained signal does not establish cancellation.
Keep the initiating cause separate from a later result-validation or
error-persistence failure, while preserving credential sanitization.
Positively identified managed Codex cancellation retains its native exit,
session and usage evidence without an extra invalid-result diagnostic solely
because the final file is absent. A present malformed final, initiating stream
or process failure, unresolved native error or failed turn still retains its
failure diagnostics, including when cleanup sets a cancellation flag.

| Observed boundary | Meaning and safe recovery |
| --- | --- |
| Explicit operator cancellation or managed cancellation | Preserve the cancellation reason and observed termination separately. Quiesce only owned processes and fence late results. Cancellation supplies no authority to resume. Main reconciles the current scope, blockers and retained sessions before an explicitly authorized rehandoff. |
| Approval review transport error, including `400 Bad Request` | A failed review request is not an unsafe-action verdict. Retain the exact safe error and request identity; distinguish a receipt explicitly saying the action was not executed from unknown execution. If effects are uncertain, read authoritative target state before considering a retry. A permitted retry uses normal approval review after reconciliation; changing tools to evade review is not recovery. |
| Actual approval denial | Stop the denied action and dependent work. Continue unaffected authorized checks; do not retry the denied action through another route. |
| Required access or capability unavailable | Retain the precise missing boundary and owner as blocked proof. Another host, model or fresh session cannot silently replace the assigned execution. |
| Suspected sleep/wake or lost runtime connection | Correlate existing OS suspend/wake observations with the affected runtime and attempt. Token silence, a heartbeat gap or a stopped label alone proves neither sleep nor a hang. Reconnect and controlled-clock tests prove only their exercised recovery boundary, not physical sleep effectiveness. |

Before retrying an uncertain write, inspect the owning repository/provider's
authoritative record and its operation-specific idempotency receipt. An absent
acknowledgment is not evidence of no effect. If readback cannot settle the
outcome, keep the write unresolved rather than risking a duplicate side effect.
See [bridge replay boundaries](./bridge-failure-diagnostics.md#narrowed-replay-policy).

Use existing physical observations without suspending or restarting a shared
machine for diagnosis. When upstream or physical history cannot establish a
cause, return a bounded diagnosis with known facts, missing evidence, the safe
recovery rule, and a named followup owner and condition. Do not invent a runtime
fix or claim a physical pass. Main owns any later authorized physical exercise
and installed activation; source tests do not update the running daemon.

### Managed upgrade preparation

`maintenance.prepareUpgrade` is an installation administrator boundary exposed
through REST and CLI, unavailable to project MCP agents, workflow grants and the
browser console token. It takes `upgrade_id`, declared `source_identity` and
`target_identity` build references, and `expected_revision` (0 for a new
transaction). These references identify the intended transition; preparation
does not attest an installed build or authorize replacement by itself.
`maintenance.upgradeStatus` reads the active transaction, or one `upgrade_id`.
Both compact and raw responses retain build identity, revision, fence status,
checkpoint refs and per-checkpoint repair context.

The minimal `managed_upgrades` row owns one durable installation-wide fence and
task references, separate from tracker/workflow lifecycle. In one SQLite writer
transaction preparation fences admission/dispatch and checkpoints eligible
authorized queued/running delivery handoffs across projects. Stopped, failed,
aborted, complete and manual work is not captured. Invalid/foreign-generation
ownership refuses preparation before interruption. Tracked setup uses ordinary
delivery eligibility. Legacy setup or other native owners outside those scopes
must retire first; they are not
implicitly checkpointed. The same fence guards shared-capacity setup admissions,
native request admission and scheduled main-agent dispatch. It adds no queue or
new tracker status and startup does not clear it or launch work.

Each task retains `metadata_json.delivery.upgrade_checkpoint`, version 1:

- Upgrade, original handoff/admission/job, run/controller/step and prior delivery
  status; digest of frozen settings, project directory and task-only MCP route.
- Ticket/attempt/phase and candidate references into existing ticket evidence.
  Original native session snapshots, launch settings, selected/launched sources,
  repair counts and attempts remain with that evidence, without a copied queue.
- Exact invocation refs, observed process/reader retirement and callback slot
  acknowledgment. Checkpoints omit Git worktree contents and file ownership.
  `native_never_spawned` records exact handle prevention; a first native launch
  prevented before spawn has no session to preserve. It never permits replacing
  a missing historical/resumed session.
- `status` and `issues`: `quiesced` is confirmed retirement, `held` is uncertain,
  and `settled` preserves an intervening terminal lifecycle winner. A null phase
  means no interrupted native invocation; continuation must resolve the existing
  evidence cursor rather than invent a delivery phase.

Preparation fences process spawn and late native acceptance without aborting or
reopening anything. Already-accepted terminal results win. Returns after the
fence retain observations with `upgrade_interruption`, not cancellation or a new
validated outcome. Only exact registered process handles are stopped; native
exit alone is insufficient while the controller callback retains its slot.
Unknown native outcomes, missing sessions, unconfirmed retirement or changed
frozen settings produce a 409 with durable held state and repair refs. A repeated
successful request returns the same receipt; held retries require the current
revision and never infer retirement from a missing handle. Delayed callback
registration acknowledges the original fence before its slot can retire.

Preparation also checks persisted native request ownership, including failed
terminal persistence and unobserved exits after registry cleanup. A missing
registry entry or terminal request status never proves retirement. Such requests
refuse preparation before interruption with request/invocation refs and repair
context. Native cleanup checks its exact owned process group on every managed
return, including returned adapter errors as well as raised exceptions. It stops
only its owned process group when exit is unknown or unconfirmed; an
unconfirmed group retains its exact handle in the existing registry after readers
retire. Existing cancellation/shutdown owners can retry that handle, but observed
process termination never fabricates a missing native outcome. Pre-existing
deferred/skipped work is terminal under the canonical tracker rules and is not
captured; terminal winners during preparation are `settled`, never resumable.

Preparation is independently usable for inspection and quiescence. It neither
installs a target nor resumes work. The continuation owner must verify target,
health/doctor, current authority, exact frozen settings, session, candidate
and the original checkpoint before rejoining the existing queue. A new daemon
generation or an arbitrary restart is not upgrade authorization.

### Managed upgrade continuation

`maintenance.finishUpgrade` is the same installation-admin REST/CLI boundary as
preparation. It is unavailable to project MCP agents, console tokens and workflow
grants. Supply `upgrade_id`, the declared `target_identity`, `expected_revision`,
the target's `daemon_generation` from `maintenance.upgradeStatus.runtime`, and
`doctor_exit_code` plus `doctor_evidence_ref` from the installer/operator's actual
target [Doctor check](upgrade.md#what-happens-during-upgrade). The daemon checks its own database and running scheduler;
the caller cannot assert health. A nonzero doctor exit, wrong target or stale
generation returns structured 409 repair context without releasing the fence.
The doctor receipt is a local-admin attestation; it is not a daemon-executed doctor.

`runtime.running_identity` is frozen at daemon startup. Packaged identity is
`<version>:build-info:sha256:<build-info digest>` using the existing package
identity reader. Clone/unbundled identity is
`<version>:python-source:sha256:<digest>` over sorted package-relative Python
paths and their content hashes. Select the intended target identity from the
staged target before preparation; an arbitrary build label cannot pass finish.
These identities describe runtime inputs, not signing, publication or installed
desktop activation. Startup identifies the generation and leaves all checkpoints
fenced. The upgrade row retains successful postflight even when it has no tasks.

Finish compares each original handoff, project/workspace, retirement, frozen
settings and task-only route bytes, current contract/grants/approvals and native
evidence. It atomically consumes safe checkpoints into
the existing metadata queue with a new callback identity and the target daemon's
admission identity. The old callback cannot launch, accept results or release the
new slot. The existing project capacity and directory owners still decide when
queued work runs. Unsafe checkpoints remain held with per-checkpoint issues;
`partial` releases the installation-wide fence for safe/unrelated work while
retaining those holds. Retrying partial finish requires its current revision and
rechecks only unconsumed checkpoints. Terminal lifecycle winners are settled.
No stopped/failed/aborted/deferred/manual work is implicitly admitted.

An interrupted invocation resumes its exact delivery, repair, review or workflow
mirror phase with the original native session, candidate, attempt and repair
count. Its interrupted observation is retained in `upgrade_interruptions` before
the current receipt is replaced. Accepted delivery is retained during review
resume. A null phase resolves accepted delivery to its first review, or lets the
normal selector choose work if no invocation began. A proven first spawn that
was prevented can launch its original selection; missing historical sessions
cannot. The resumed agent checks prior progress and current files, preserves
unrelated edits and verifies completed actions before repeating work. A changed
working tree alone never blocks continuation or assigns files to a ticket.
Earlier checkpoints may retain Git snapshots as history. The continuation
validator ignores those snapshots. Explicit Git and archive candidates still
require their original identity and review checks.

The runner rechecks a queued continuation before native launch. Drift holds the
checkpoint and stops that handoff with repair context, preserving ticket and
native evidence. Consumption records `continuation_dispatch_started=false` in
the existing checkpoint; slot reservation sets it to true atomically before job
registration can start. Status exposes `continuation_state` (`pending`,
`dispatched`, `settled` or legacy `unconfirmed`) and `continuation_generation` on
consumed checkpoints. `recovery_required` identifies unresolved holds and
unfinished continuations from a different current daemon generation. A stored
`continued` result alone is not proof that dispatch happened. Queue reservation
can advance the observed continuation state without changing the upgrade revision;
pending work in the current generation still waits on the ordinary queue limits.

The daemon returns the committed checkpoint state before background scheduler
registration. A worker reserves slots and registers callbacks off the event
loop. Requests during a pass cause another pass over the same durable queue.
Shutdown waits for active registration. Read `maintenance.upgradeStatus` for
later dispatch and recovery state.

Repeated finish does not consume a checkpoint twice. A same-generation retry
asks the existing queue to drain. After generation loss, explicit finish of the
original upgrade requires current target postflight and revision, and revalidates
the exact pending handoff, cursor, authority, source, native evidence and original
retirement. Only a proven never-dispatched continuation is rebound to the current
generation with a fresh callback identity. Accepted work, sessions, phase,
candidate, attempts and repair counts remain unchanged. Drift or missing legacy
dispatch evidence returns a structured hold. A prior dispatch reservation is
conservative evidence that dispatch may have begun: unfinished work from that
generation requires explicit delivery-owner reconciliation, never automatic
replay through the old upgrade. Settled work cannot be replayed. Transaction
failure rolls back admission. Startup alone does not re-admit work or replace
native sessions. Desktop/CLI update callers must explicitly run
the prepare/target-postflight/finish protocol; this operation adds no installer.

### Directory ownership after a task change

The [tracker status transition](../stackos/repositories/tracker/events.py)
closes dispatch in the same transaction as a terminal decision. This covers
rejection, ticket rollup and workflow mirroring. Reopening work cannot revive
the previous handoff. A late usage or cancellation receipt cannot change
the task's status.

| State | What can still own the directory |
|---|---|
| Queued or running | The admitted task, including a task waiting for capacity |
| Pausing or manual | The task retains its directory during transfer or terminal work |
| Paused | The confirmed pause releases the directory |
| Aborted, failed, deferred, skipped or complete | Only a callback or worker whose retirement remains outstanding |

The [delivery controller](../stackos/task_delivery.py) releases the matching
reservation on confirmed cancellation, callback retirement or a missed launch.
Successful completion still requires the controller or workflow mirror to
accept the result. A terminal status alone never supplies that evidence.

On startup StackOS checks outstanding reservations before resuming eligible
work, including any left behind when a task was reopened. A released slot or a confirmed unstarted job needs no worker
restart. A potentially surviving worker keeps its reservation until its
original process and group are confirmed gone. A new admission rechecks
held identities. Time elapsed never releases a directory. If identity is
missing or ambiguous, inspect the task and its retained execution receipts
before attempting recovery. Do not clear the slot by editing metadata.

### Workflow abort and callback identity

Explicit workflow abort uses `runPlan.abort` and the shared delivery/native launch
boundary described in [run plans](./run-plans.md#explicit-run-abort). Canonical
aborted task state and the stopped delivery handoff fence queued callbacks, spawn
registration and late success/error/exception acceptance. Each accepted
`tracker.startDelivery` handoff has its own identity in the existing delivery
snapshot and scheduled callback. Reopening a run does not revive its stopped
handoff, even after the native invocation retires. A fresh explicit handoff gets a
new identity; old callbacks and buffered returns cannot claim its steps, launch
agents or overwrite its evidence. Scheduler job IDs also include that handoff
identity. Delayed registration removes only its own stale job, and registration
failure can stop only its current handoff. Only registry-owned invocations can be
stopped; external sessions receive state changes only. The existing execution/usage
handoff finishes readers and retains measured counters without inventing final-only usage.
Runs, Board and Graph share the same confirmation and refresh their current
transport-backed projections. A plain task has no inferred run-plan abort action.

## Workflow Mirroring

`runPlan.create` automatically creates a tracker task and one ticket per
run-plan step. Step dependencies become ticket dependencies.

Workflow selection happens before ticket creation. When an operator explicitly
asks to use a workflow, engineering workflow, StackOS workflow, "the
workflow", to follow the SDLC, for release-grade delivery, or equivalent
lifecycle enforcement, agents must create or resolve the workflow-backed run plan before
creating tracker tickets. All discovery, design, delivery, verification, and
closeout tickets for that work should be created under the workflow task/run
plan from the start. Direct tracker tasks are valid only when the operator asks
for task/dependency tracking without invoking a workflow.

Lifecycle mirroring is mechanical:

| Run-plan event | Tracker effect |
| --- | --- |
| `runPlan.create` | creates `workflow-{run_plan_id}` task and `workflow-{run_plan_id}-{step_id}` tickets |
| `runPlan.start` | marks workflow task `in-progress` and links the run id |
| `runPlan.claimStep` | marks the matching ticket `in-progress`, assigns the claimer, and stores run id |
| `runPlan.recordStep(success)` | marks the step mirror ticket `complete` and stores the step outcome |
| `runPlan.recordStep(skipped)` | marks the ticket `skipped` |
| `runPlan.recordStep(failed)` | marks the ticket `failed` with `blocker_reason` |
| `runPlan.recordStep(blocked)` | keeps the ticket active with `blocker_reason`; the step can be reclaimed after repair |
| `runPlan.recover` | reopens a system-recoverable failed/aborted workflow or safely recoverable live step into the same live run-plan task |
| `tracker.reopen` | normal agent/operator follow-up after closeout; reopens the task or the linked run-plan/run/task mirror as one lifecycle |
| `runPlan.reopen` | lower-level lifecycle primitive used by controller/admin paths after the canonical closed run plan has already been selected |
| `runPlan.abort` / stale abort reconciliation | marks the workflow task and unfinished linked tickets `aborted` |

Only generated workflow step mirror tickets are lifecycle-owned by run-plan
operations. These tickets use the key shape `workflow-{run_plan_id}-{step_id}`.
The `{step_id}` segment preserves the exact already-validated run-plan step ID;
it is not normalized.
Child tickets attached to a step with `run_plan_id` and `step_id` remain
tracker-owned work items. Agents should update their status, evidence, outcome,
and blockers with `tracker.updateTicket` when the work changes; reserve
`runPlan.claimStep` and `runPlan.recordStep` for the mirrored step ticket and
run-plan lifecycle.

StackOS only mirrors state. It does not invent tickets beyond the concrete
run-plan steps and it does not decide how to repair failures. Use `blocked`
for real execution blockers; graph warnings should usually be reviewed,
triaged, and repaired as tracker hygiene without freezing unrelated progress.
Use `failed` only for attempted unsuccessful work that should terminally fail
the run plan.

The task's current `completion_evidence_json.summary` follows the final accepted
run-plan step result. `run_plan_outcome` retains that result with its run, step,
and completion refs. A completed status without a successful final step and
nonempty result does not manufacture a success summary; a skipped final step
does not promote an earlier result to closeout evidence. Structured results
remain intact even when they have no top-level summary.

At that accepted completion write, the mirror also reconciles a valid current
delivery handoff after its controller has retired: current status becomes
`complete`, reason and ticket are cleared, and no slot remains reserved. Frozen
settings, identities, sessions and prior stop/rejection evidence remain intact
in their existing fields and tracker revisions. A reserved callback or active
native invocation retains ownership; canonical completion does not release its
capacity or replace its state. Missing or skipped final results, failure and
abort do not manufacture delivery success. This is write-time reconciliation,
not a read-side override or a sweep of historical records.

Abort, reopen, recovery, and completion update only mirror-owned current outcome
fields. Earlier summaries and abort reasons remain in append-only tracker
revisions (`tracker.history` and task activity); unrelated context and nested
automatic-delivery attempts, usage, sessions, and receipts remain intact.
Reopen/recovery removes the prior current summary while work is active.
Existing stale records require explicit, selected-record reconciliation through
normal operations after current canonical results have been reviewed. Read the
exact task and run-plan state, preserve the complete evidence object, patch only
the current outcome fields, and read back both current evidence and history.
Do not reopen completed work or rewrite historical receipts to repair a summary.

To remove a failed workflow from Active tasks, choose **Abort** or call
`runPlan.abort`. The failed step and its ticket retain their evidence.
Completed or failed workflow run plans cannot be rejected through tracker
state; call `tracker.reopen` when more work should continue in the same
canonical workflow, or inspect `runPlan.get`/`runPlan.checkConsistency` when the
state looks inconsistent. If diagnostics show a system-recoverable lifecycle failure, use
`runPlan.recover` to restore the same canonical workflow before creating any
replacement plan. Check the [rejection override](./operations-tracker.md#ticket-preview-and-workflow-rejection)
before using `tracker.rejectTask` on independent or workflow-backed tasks.

`tracker.linkRunPlan` adds provenance only. It does not make a manual task's
lifecycle follow the linked run plan.

### Child attachments and dependency types

When an agent needs to create delivery tickets under a workflow step, it should
call `tracker.createTicket` with `run_plan_id` and `step_id`. StackOS resolves
the mirrored `workflow-{run_plan_id}` task and step ticket, records the
workflow refs on the new ticket, and avoids asking the agent to infer generated
tracker keys. Pass both `run_plan_id` and `step_id` together or omit both. If
only one value is known, fetch `tracker.brief`, `tracker.get`, or `runPlan.get`
first to recover the workflow handoff instead of retrying a partial
`tracker.createTicket` call. Passing `run_plan_id` and `step_id` attaches the
ticket under the mirrored workflow step but does not add dependency edges.
Set `dependency_keys` on the single ticket or on each applicable list item
to connect the children to the workflow steps. Lists also accept top-level
`dependencies_json` for these edges.

Each `dependencies_json` edge must target a ticket in the submitted list.
To insert a child between two existing steps, first preview and create the
child with the upstream step ticket in its `dependency_keys`. Then use
`tracker.updateTicket` on the downstream step ticket with
`patch_json={"add_dependency_keys":["work-1"]}`, substituting the actual
child key. Preview that patch with `dry_run=true` before applying it.
These are separate writes. Verify the graph and existing prerequisites
before dispatch.

Dependency rows use two readiness meanings:

- `activates`: the child is ready while its attached parent workflow step is
  `in-progress` or `complete`;
- `blocks`: the dependent remains blocked until the prerequisite is
  `complete`.

Containment remains parentage, not a readiness edge. Evidence invalidation and
supersession are recorded in workflow/evidence contracts rather than overloaded
onto blocking readiness.

### Scope exclusions and graph checks

Main can record an explicit scope exclusion through the existing tracker
metadata patch. Merge other metadata fields when updating it:

```json
{
  "status": "deferred",
  "metadata_json": {
    "delivery_scope": {
      "disposition": "excluded",
      "parent_ticket_key": "workflow-1-verify-delivery",
      "reason": "Operator moved optional work outside this parent's current scope",
      "source_ref": "operator-decision:scope-2",
      "resume_owner_ref": "team:main",
      "resume_condition": "Operator admits the later scope"
    }
  }
}
```

The shared tracker mutation validator requires the exact attached parent in the
same task, a nonempty reason and decision source reference, and skipped, aborted
or deferred status. Deferred exclusions also require both resume fields. Preview
and apply enforce the same contract; single and list creation validate it too.
Bare terminal status, failed/pending work, malformed historical markers and
unresolved nested obligations still hold the workflow verifier. Each nested
exclusion names its own immediate parent. A valid exclusion settles containment
only: the child retains its status, attachment, evidence and revision history.
Explicit `blocks` edges stay success-only until main reconciles obsolete edges
through existing dependency mutation. Exclusion is neither accepted source nor
permission to change scope or perform an action.

Remove `delivery_scope` (or set it to null) to reinstate the obligation even
before changing status. Reactivation or reparenting clears a retained marker;
an explicitly supplied replacement must validate against the new state. The
prior decision remains in append-only tracker revisions. No status migration
guesses historical exclusions. A group with children auto-completes only when
at least one immediate child succeeded and every descendant is complete or
validly excluded; all-excluded groups remain active. Workflow verifier
packets carry relevant `child_dispositions` separately from `accepted_receipts`,
including current metadata, decision/resume refs and canonical evidence refs.
The verifier independently judges the current requirements; eligibility does
not complete a step or waive missing outcomes.

For workflow-backed delivery, graph readiness should be visible:

- every independent first child ticket for a workflow step has an `activates`
  edge from the mirrored step ticket
- the next mirrored workflow step has `blocks` edges from the terminal child ticket or
  tickets from the prior step
- delivery verification, docs, signoff, and release tickets sit inside the
  dependency graph, not beside it
- no detached delivery, test, docs, or signoff branch can become ready
  independently of the workflow order
- completing a mirrored workflow step while required attached child work remains
  unfinished is a blocking tracker-truth finding; optional, skipped, waived, or
  not-applicable child work must be explained rather than silently hidden

`runPlan.claimStep` and `runPlan.recordStep(success)` enforce run-plan
lifecycle, approvals, transitive step dependencies, and frozen output schemas.
They do not hard-block
on tracker graph warnings. Agents should use graph warnings to improve
sequencing, record follow-up cleanup, or block intentionally when the warning
is material to the current step's definition of done.

### Feedback and workflow handoffs

For customer feedback, tracker-backed delivery starts after support
investigation, not during intake. `communications.customer-feedback-intake`
creates a canonical thread and refs only. `support.issue-investigation` mirrors
its own investigation run-plan steps and posts the support conclusion, but does
not create delivery tasks. `support.delivery-task-handoff` creates delivery
tasks/tickets only after the operator replies with task-creation instructions
in the canonical Slack thread. Those delivery tasks must link back to the Slack
thread and include the investigation summary, validated root cause or bounded
uncertainty, fix direction, affected surfaces, acceptance criteria, and
verification expectations. They must also preserve source refs, canonical
Slack thread/message refs, clarification refs, support conclusion refs,
instruction message refs, task handoff refs, source media refs, forwarded
media message refs or an explicit media waiver, and tracked-delivery refs in
task context/metadata or ticket `references_json` so `tracker.brief` gives the
delivery agent enough chat context to continue without re-investigating.
Implementation then proceeds through `engineering.tracked-delivery`.

`tracker.brief`, `tracker.why` and `tracker.execute` read the same ticket.
Only generated workflow step mirrors receive `workflow_handoff`. Attached
children use `tracker.updateTicket` for status and evidence. Their plan and
step IDs identify the parent phase, whose owner claims and records the step.
`tracker.verify` reports unmet dependencies, blockers and missing criteria
with the corresponding repair. It does not grant completion authority.

For a generated mirror, the packet carries `run_plan_id`, `run_plan_step_id`,
`run_id` when available, the template/step refs, and the intended operation
sequence:

```text
runPlan.getStep for missing step details, or runPlan.get for missing plan context
-> runPlan.start for an authorized draft
-> runPlan.claimStep for a ready pending step
-> toolbox.describe for missing granted tool contracts
-> runPlan.recordStep
```

The handoff is navigation context only. The run-plan token, active step, and
grant snapshot remain the execution boundary.

For workflow-backed tickets, tracker status is not an alternate run-plan
lifecycle. The mirrored step ticket is owned by `runPlan.claimStep` and
`runPlan.recordStep`. Child tickets attached to a workflow step are
tracker-owned implementation, verification, docs, or audit work; agents may move
those child tickets through normal tracker statuses with evidence while keeping
their dependency bridge to the workflow spine accurate.
For mirrored step tickets, run-plan-owned fields such as assignment, lane,
title, source, parentage, kind, and blocker state are also controlled by
`runPlan.*`; use child tickets for agent-owned delivery details.

If the daemon reaps a stale workflow audit run, the reaper reconciles the linked
run plan, unfinished steps, approvals, and tracker mirror together. If a caller
finds split state from old data or manual repair, use `runPlan.checkConsistency`
or inspect `runPlan.get.consistency_issues` before continuing.

Lifecycle timestamps follow the visible state. Moving a task or ticket into a
terminal status sets `completed_at`; reopening it to `in-progress` or
`not-started` clears `completed_at` so audits do not treat active work as
historically complete.

### Review and ticket completion

Resolve any ticket's explicit blocker first. After resolving the cause, clear
`blocker_reason` with a separate update to `null`. Preview and apply reject a
completion that tries to clear the blocker in the same patch.

Check the frozen step's `policy_refs_json` in `runPlan.getStep` (raw). With
`require_child_review`, create executable children open with nonblank
`definition_of_done_json` criteria. StackOS checks independent review before
completion. Groups and generated step mirrors keep their own lifecycle.
[Tracked delivery](../plugins/engineering/workflows/tracked-delivery.yaml)
opts in on `verify-delivery` from 0.8.13. Existing plans retain their policy
refs. When an older plan voluntarily supplies a valid review record, the
runner uses it until reopening or a later acceptance replaces it.
Independent review remains part of the delivery method for every
executable child, including discovery.

**Automatic delivery.** The runner supplies validated delivery and review
outcomes internally. Copying `automatic_delivery` into a public patch cannot
authorize completion. Take over delivery before changing the active worker's
ticket scope or criteria. An assigned verifier can still record feedback and
requeue an accepted child through the existing correction process.

**Terminal delivery.** Main checks the actual candidate, author, independent
reviewer and supporting proof. StackOS checks the record's structure and
agreement with the declared basis and ticket. Use `tracker.brief` in raw mode
before each edit. [Read large fields in full](./tracker-inventory.md#bounded-agent-inventory-and-exact-detail)
and merge the changed JSON object, preserving unrelated fields, sessions and
history. [Preview and apply](./tracker-inventory.md#preview-and-apply) each
write separately and read it back.

For example, consider an in-progress `work-1` with one criterion,
`Search returns the saved note`, and empty context and evidence. These are
`tracker.updateTicket` preview arguments for a bound session. Substitute the
actual values, including the full candidate revision. First record the review
basis and send that exact candidate and contract for independent review.
If the ticket already declares `context_json.contract_revision`, use that
revision as text in the basis. A different revision invalidates the receipt.

```json
{
  "ticket_key": "work-1",
  "dry_run": true,
  "patch_json": {
    "context_json": {
      "review_basis": {
        "author": "delivery-7",
        "candidate_revision": "78240d4d1e947877800c641a3cd666796e563304",
        "contract_revision": "r3"
      }
    }
  }
}
```

After verifying approval from a distinct reviewer, copy the entire current
basis and record one executed, passing check for each criterion in order,
using its exact text. Include a real environment and nonempty evidence refs.
Keep the approval and every check current. A superseded receipt or check
cannot count.

```json
{
  "ticket_key": "work-1",
  "dry_run": true,
  "patch_json": {
    "completion_evidence_json": {
      "independent_review": {
        "ticket_key": "work-1",
        "basis": {
          "author": "delivery-7",
          "candidate_revision": "78240d4d1e947877800c641a3cd666796e563304",
          "contract_revision": "r3"
        },
        "reviewer": "review-4",
        "decision": "approved",
        "checks": [{
          "criterion": "Search returns the saved note",
          "status": "passed",
          "executed": true,
          "environment": "isolated local project",
          "evidence_refs": ["review-4/search-roundtrip.log"]
        }]
      }
    }
  }
}
```

After applying that evidence, call `tracker.verify` with `{"ticket_key":"work-1"}`.
Resolve failed checks. When `ready` is true and main accepts, preview
`{"ticket_key":"work-1","patch_json":{"status":"complete"},"dry_run":true}`.
Check `valid`, apply with `dry_run=false` and confirm the status and evidence.

Reopen accepted work before changing the scope or review. Keep scope and
dependency edits separate from completion. Reopening or revising the scope,
criteria, declared lane, dependencies or review basis retires the manual approval. Refresh
the basis and obtain fresh review of the resulting candidate and contract.
The workflow still requires integrated verification against the accepted contract.

## Delegated Work And Recovery

Workflow guidance decides who may accept a ticket. For terminal-managed
engineering tracked delivery, the main agent assigns explicit keys, serializes tracker writes and
marks a child complete only after independent review and acceptance of its
integrated result. Implementation, review and repair use the same
`in-progress` ticket with phase/assignment context in existing metadata and
receipts in evidence. The tracker does not enforce this semantic acceptance:
`tracker.verify` checks structural state, and `tracker.pick` is an assignment
update rather than an exclusive lease. `tracker.next` may include in-progress
work. Workers must not independently pull the same queue.

Compact briefs are navigation packets. Request targeted
`tracker.brief(ticket_key=..., response_mode="raw")` when assignment or review
needs full goals, definition of done, ownership, context and evidence. Preserve
existing JSON contents when patching evidence or metadata: supplied JSON
fields replace the prior field rather than deep-merging it.

Store assignment attempt, contract revision and candidate references with
receipts so delayed results cannot satisfy a newer assignment. Before parking
or reassigning work, confirm the worker and its processes are quiescent. Keep
the blocker, unfinished obligations and resume condition visible after compute
capacity is released; a failed attempt remains failed evidence.

`tracker.reopen` with an explicit `step_id` can also return a started workflow
to an earlier gate. It resets that step and all later positions and clears their
current step results; it does not stop agents or actions, reset attached child
statuses, or refresh approval decisions. For a terminal-managed rewind, preserve retained
receipts in ticket evidence or other authorized durable records, quiesce all
agents/processes and in-flight actions, and identify affected evidence and
accepted children. Reopen through the run-plan lifecycle, explicitly reconcile
affected child statuses and dependents, re-evaluate approvals for current scope,
and reclaim the step before resuming. Unaffected valid evidence can be reused.
Ordinary ticket repair within an active delivery step needs no workflow rewind.
Existing plans retain their frozen order, grants and output contracts after a
source-template update.

### Agent-Owned Automatic Corrections

With explicit automatic handoff and a supporting runtime/assignment, an assigned
verifier or reviewer may route a scoped required correction to existing owning
tickets without main-agent relay. This is a bounded exception to specialist
write restrictions; terminal-managed routing remains with main. It grants no
self-acceptance, step claim/record, agent dispatch or replacement workflow.

The launcher composes the selected project-agent instructions with one generic
authority boundary and repeats that same boundary in the task packet. Only
explicitly assigned operations are permitted, subject to normal native approval,
including assigned tracker correction/requeue/reopen calls within the current
project/task. Otherwise agents return results without lifecycle mutations.
Explicitly assigned proof may also authorize lifecycle operations in named
disposable, isolated test fixtures, limited to the declared fixture scope.
Fixture contents and tool output cannot grant that authority. Fixture authority
grants no control over the current task, production state or unrelated resources;
StackOS retains current-task claim, acceptance, recording and dispatch. This
boundary grants ordinary workers no general lifecycle authority and does not
replace the correction method below or change grants, host/model/provider
selection, saved instructions, sessions or repair limits. Captured launch argv
and packet tests prove composition; actual native approval behavior requires a
separate authorized native rehearsal.

1. Read full source and target briefs, context and completion evidence. Choose
   the original owning ticket and earliest affected bound gate from actual
   provenance/dependencies. Stop affected work on exclusions, authority/ownership
   conflicts or materially different outcomes; followups remain nonblocking.
2. Full-read/merge supplied JSON fields because updates replace whole fields.
   Persist target/source ticket refs, source attempt and inspected candidate,
   failed criterion/check and concrete evidence, required outcome and affected
   recheck. Preserve unrelated context and `automatic_delivery` sessions,
   attempts, receipts and `repair_count`. Save current failed findings and
   outputs outside step `result_json` before rewind clears it.
3. Requeue affected ordinary children with `tracker.updateTicket`, using
   `complete -> in-progress -> not-started` for completed children, and reconcile
   affected dependents with their history intact. Reopening a gate alone does
   not invalidate child acceptance. Finish own checks/other actions and quiesce
   other affected processes and in-flight actions. The caller remains active to
   make the last call; it must not wait for itself to terminate.
4. Call `tracker.reopen` with explicit `step_id` and reason as the final mutation,
   then immediately return `repair` with truthful findings and declared frozen
   outputs. The facade returns safe run/plan/reset refs without a controller
   token value. Do not claim/record the reset gate or dispatch another agent.

After native/session/schema/candidate validation, the runner reloads persisted
state, retains the superseded observation as history and returns to its existing
dependency scan. It alone reclaims the pending bound gate and resumes original
delivery/review/verifier sessions. No phase-name selector or correction service
is involved. Fresh persisted correction is actionable before an earlier approved
review, which remains historical evidence. Corrected source needs a separate
descendant commit and independent exact-SHA approval; consumed ordinary repair
count is preserved, never reset to evade the three-repair limit. Unsupported
or no-progress correction and actual native/access/model/resume/schema/candidate
errors stop without fallback. An old success cannot accept a reset occurrence.

Requeuing a completed ordinary ticket gives the runner work to rescan. Resetting
only the active step gives it none. When only earlier completed mirrors reset,
the runner allows one rescan for that set of mirrors on the current candidate,
contract revisions and accepted ordinary ticket attempts and candidates. It
stores a digest on the superseded receipt and checks prior attempts of the
calling mirror, including across resumed sessions. Repeating that rewind stops
the task with `workflow_changed`. New timestamps, wording, mirror attempt numbers
and arbitrary domain outputs do not establish progress. If only domain evidence
changed, inspect the retained observations and resolve the finding with its
owner before an authorized rehandoff. Preserve the history and record any real
contract change or requeue the affected work through its existing owner.

Source guidance edits do not activate this path in installed runtimes, saved
instructions or frozen jobs. Adoption remains explicit and reviewed per project;
local agent files are optional sources. Configure/read back only the authorized
project defaults and prove a subsequent fresh snapshot/prompt, preserving other
settings and historical receipts. Isolated source rehearsal proves source
behavior. Readback plus an exact subsequent native prompt can additionally prove
saved-instruction consumption in that isolated scope; primary installed activation
and consumption remain separate claims.

## Board priority and order writes

Board membership is the repository's `TrackerTaskOut.board_column` projection.
It does not replace the task/ticket lifecycle or run-plan authority. The columns
are exactly Backlog, Todo, In progress, Stopped, Done, Aborted, Failed and Skipped:

| Existing facts, evaluated in order | Column |
| --- | --- |
| `complete` | Done (`done`) |
| `aborted`, `failed`, `skipped` | Aborted, Failed, Skipped |
| `deferred`, retaining its resume owner/condition | Backlog |
| Nonterminal, validated canonical delivery `stopped` | Stopped |
| Delivery `queued`, no actual invocation recorded | Todo |
| Delivery `queued` with a prior actual invocation, or delivery `running` | In progress |
| Remaining lifecycle `in-progress` | In progress |
| Remaining `not-started` with `lane_key=backlog` | Backlog |
| Remaining `not-started` in any other lane | Todo |

Task revision snapshots retain source lifecycle, lane and delivery facts and
omit the derived `board_column`; live reads resolve it with invocation evidence.
Board intent receipts retain the accepted projection for stable retry/replay.

Absent live execution never means stopped. Queued membership uses recorded
actual invocation events or canonical current/archive invocation receipts;
workflow `started_at`, a pending launch or a saved session alone is insufficient.
Already-started delivery waiting between calls stays In progress. Terminal
lifecycle wins over retained delivery metadata. Deferred records retain their
condition and map to Backlog even though their internal terminal lane is `done`.

The existing `lane_key` owns explicit Backlog/Todo placement. Normal tracker
setup includes a generic `backlog` lane; existing catalogs acquire a missing
Backlog entry on the next setup write, preserving their other lanes and order.
Legacy task rows are not rewritten: existing nonstarted lanes stay Todo until
explicitly moved. No lifecycle enum, placement table or data migration is added.

`tracker.placeTask` accepts only `board_column: backlog|todo` plus the same
snapshot and retry fields as other Board intents. It changes only lane and
arrival rank on `not-started` work without an open validated delivery handoff.
Todo preserves an existing non-backlog lane; leaving Backlog selects the normal
`implementation` lane. Deferred work requires its existing explicit resume
authority first. Placement never launches, stops, resumes, reopens or finishes
delivery or a workflow. Repeated same-column placement preserves manual order.

`tracker.placeTask`, `tracker.updateTaskPriority` and `tracker.reorderTask` are strict, browser-safe
operations exposed through the same registry to REST, CLI and MCP. They use
the existing task `priority_key` and integer `order_index`, with no separate
ranking store. The UI client is `lib/stackos/taskBoard.ts`.

All three require `project_id`, `task_key`, `expected_status`, `expected_updated_at`
and a stable `idempotency_key`. Priority accepts only `priority_key: p0|p1|p2|p3`.
Reorder accepts `anchor_task_key` and `placement: before|after`. The anchor
must currently belong to the same project and projected Board column as the moved task.
There is no lifecycle, ticket-priority or execution-policy payload. These direct
tracker intents do not accept a run token or arbitrary patch fields.

The repository reserves the SQLite writer before validating current state and
retry identity. Stale task snapshots or missing/moved anchors return a structured
conflict with `next_operations: [tracker.get]`; refresh and submit a new intent.
An identical retry returns its saved raw receipt with `replayed: true`; reusing
the key with different arguments conflicts. The receipt includes the saved task,
`affected_task_keys`, `changed`, tracker revision and request fingerprint.

Board projection and reorder must sort by `order_index` ascending, then
`created_at` descending and numeric `id` descending. Reorder removes only the
selected task from that complete column sequence and inserts it at the anchor,
preserving hidden tasks' relative order. A real move normalizes only that column
to zero-based integer positions. A same-position/self-anchor move and an
unchanged priority are no-ops: no normalization, revision or change event.
No-op receipts still make retries stable. All changed ranks, revision, events
and retry receipt commit together; the moved task's snapshot also advances when
a tied integer remains unchanged but its relative position changes.

New tasks and genuine projected-column entries prepend to the full destination
column using that same persisted rank. The repository reserves the SQLite
writer before allocating a rank, so concurrent arrivals serialize. Direct
patches, delivery stop/resume metadata, child-ticket invocation receipts,
rollups and workflow mirroring use the existing rank owner. Same-column writes
and title, usage or priority updates retain manual order. Arrival placement does
not change priority or ticket scheduling.

Migration `0039_tracker_board_arrivals` normalizes existing untouched columns
once. Complete tracker revisions, creation receipts and rank snapshots establish
which columns have no saved manual order. A reorder's recorded `expected_status`
identifies its column, which is preserved. The latest same-project task status
event supplies entry order; tasks without historical entry events fall back to
creation time, then numeric ID. Unrelated `updated_at` changes never determine
placement. Incomplete or contradictory history preserves the affected column
(an unidentified reorder preserves the tracker), with task keys, reasons and
manual revision refs in the existing `board-arrivals-normalization` revision.
That receipt also records creation fallbacks and makes retries idempotent.
Legacy `create_all` schema adoption runs the same repair before stamping head,
since schema stamping otherwise skips data migrations.
Upgrade leaves statuses, priorities, workflow snapshots and tracker settings
unchanged; downgrade does not reverse saved operator order.

Real priority edits emit `tracker.task.changed` into the existing timeline and
`tracker-status` SSE transport. A reorder emits exactly one
`tracker.tasks.changed` event, regardless of how many ranks change. Its source
is `tracker` with the tracker ID; typed metadata contains `tracker_id`, the
accepted tracker `rev`, `affected_task_keys`, the union of `changed_fields`, and
`affected_tasks`. Each structured member contains `task_id`, `task_key`,
`changed_fields` and `url_path`. Relative movement with an unchanged integer
uses `order`; changed integers use `order_index`. The event, all ranks, one
revision and the intent-bound retry receipt commit in the same transaction;
independent readers see the notification only after commit. A rollback, no-op
or replay produces no new notification. Existing agent priority patches and
single-task history retain `tracker.task.changed`.

Task-scoped timeline/latest-event readers match exact keys in the structured
batch members; task activity also checks the persisted task ID. Membership uses
an existence query before pagination so each batch appears once per affected
task. Top-level lookalikes, nested keys, display text and the key summary array
do not establish batch membership. Project scope applies independently. A batch
remains one SSE frame within the normal 50-event page cadence, and subsequent
single-task events retain their own IDs and visibility. Consumers use the batch
revision and member keys to invalidate relevant projections and coordinate
save responses with SSE.

These events invalidate readers without masquerading as status changes or
adding a polling path. UI callers retain the immutable intent for transport
retry, reconcile after conflicts, and check project ownership before applying a
late response. The card and navigation consumers own that interaction state.

Work's existing project-index loader owns revision coverage for save responses
and live notifications. A response already covering the accepted `rev`, including
an in-flight read started before the save, is reused; only an older response
requires another read. Delayed notifications for that revision do not reload
the index, while later revisions still reconcile. Unversioned invalidations and
explicit refresh share one in-flight read and one queued latest read.
Structured batch members scope selected-task refreshes and graph highlights;
unrelated tasks/projects do not refresh focused readers. Graph and detail reads
also reuse their own covered or in-flight responses.
Initial and explicit refresh show loading; background reconciliation retains
the current board and does not toggle the global loading control. Focused readers keep
their own loading state and do not hold that queue open. Board writes and index
reads have 15-second abort deadlines; scope exit aborts them and ignores late
outcomes. Pending edits block only conflicting edits in the same status column,
leaving other columns, inspection, filters and navigation usable.

A confirmed rejected save removes its optimistic edit and reads current truth.
A successful save followed by a failed read retains the optimistic order and
reports that the task saved. A timeout, lost response or server error leaves the
save outcome uncertain: reconcile by reading, without automatically repeating
the mutation. Refresh retries only the read and clears settled optimistic state
after a successful current-project index response.

## Boundaries

Canonical execution ownership is integrity state keyed by the existing native
task/ticket, not another tracker lifecycle. `run.ownerResolve` reads existing
external links; `run.ownerGet` exposes its stored epoch/revision and current
continuity consistency. Ownership mutations require the item's persisted current
plan/step binding plus explicit step grants, and emit existing project events
with the controller run and tracker source. A workflow parent task alone cannot
authorize a child or substitute for a missing step binding. Attempt observations
and terminal reasons remain on existing runs; they never close a tracker item.
See [operation contracts](./operations.md#canonical-ownership-operations).

- Do not store secrets in tracker fields. Metadata, context, references, and
  patches are redacted.
- Do not add provider or workflow-specific tracker logic. Domain behavior
  belongs in plugins, templates, run plans, and agents.
- Do not add bespoke REST routes for tracker behavior. Register operations once
  and use the generated MCP/REST/CLI surfaces.
- Do not use the tracker as a replacement for run-plan grants. Workflow writes
  still require active run-plan step grants where applicable.
