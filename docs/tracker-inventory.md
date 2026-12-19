---
id: stackos-tracker-inventory
status: active
type: guide
domain: tracker
applies_to:
  - stackos/repositories/tracker/bounded_reads.py
  - stackos/operations/tracker/specs.py
tags: [tracker, pagination, dependencies]
---

# Tracker inventory and ticket operations

Start with [paged reads](#bounded-agent-inventory-and-exact-detail) for a complete
inventory. Use [workflow mirroring](./task-tracker.md#workflow-mirroring) to
choose the owner of a status change and [agent flow](#agent-flow) to plan
ticket writes. [Operation specs](../stackos/operations/tracker/specs.py)
define the callable surfaces for each request.

## Operations

Tracker behavior is registered once as StackOS operations. MCP, REST, CLI, and
UI consume the same contracts.

### Project reads

- `tracker.status`
- `tracker.ticketCounts` (current seven-status ticket counts without loading the
  full work graph)
- `tracker.get` (use [pages](#bounded-agent-inventory-and-exact-detail) for
  inventory and raw mode for a complete selected field or graph detail)
- `tracker.activeTasks`
- `tracker.agentStats`
- `tracker.taskActivity`
- `tracker.taskResults`
- `tracker.next`
- `tracker.blockers`
- `tracker.brief`
- `tracker.why`
- `tracker.execute`
- `tracker.verify`
- `tracker.history`
- `tracker.changed`
- `tracker.search`

The local-admin `tracker.ticketCountsAll` read provides the same counts across
active, archived, or all projects. Both count default-tracker ticket rows,
including manual, group, and workflow-mirrored tickets, without adding task or
run totals. `project.portfolio` supplies per-project counts and can select
projects with tickets in one status before pagination. These are current
snapshots, not historical trends; blocked remains a separate condition rather
than a lifecycle status. Overview and project Home use these reads to open the
corresponding Work status filter.

See [activity reads](./operations-tracker.md#agent-activity-reads) for
`tracker.activeTasksAll` and `tracker.agentStatsAll`, which also require
local-admin read authority.

### Project writes

- `tracker.createTask`
- `tracker.createTicket`
- `tracker.updateTask`
- `tracker.placeTask` (eligible Backlog or Todo placement)
- `tracker.startDelivery` ([explicit automatic handoff](./task-tracker.md#automated-task-delivery))
- `tracker.updateTaskPriority` (bounded task priority; MCP/REST/CLI/browser)
- `tracker.reorderTask` (same-status neighbor placement; MCP/REST/CLI/browser)
- `tracker.updateTicket`
- `tracker.patch`
- `tracker.rejectTask`
- `tracker.reopen`
- `tracker.pick`
- `tracker.release`
- `tracker.linkRunPlan`

The [human content editor](./operations-tracker.md#human-task-content) uses
`tracker.updateTaskContent` through local-admin REST/CLI. Only the local-admin
REST route exposes [delivery defaults](./task-tracker.md#project-defaults-and-adoption)
through `tracker.configureDelivery`.

### Preview and apply

REST callers use the generic operation adapter:

```http
POST /api/v1/operations/tracker.get/call
POST /api/v1/operations/tracker.patch/call
POST /api/v1/operations/tracker.rejectTask/call
POST /api/v1/operations/tracker.reopen/call
```

Ticket list creation and review reuse the same operation names. Do not add
parallel tracker endpoints for list behavior.

1. Call `tracker.createTicket` with `dry_run=true` to validate a single
   `key` and `title` or a `tickets_json` list. Previews leave tracker state
   unchanged, including workflow attachments and tracker lanes. For one
   ticket, set `dependency_keys` to its prerequisite keys. For a list,
   put `dependency_keys` on individual tickets or declare edges in top-level
   `dependencies_json`, each with a list `ticket_key` and its
   `depends_on_ticket_key`. Misplaced dependency fields reject the request
   before creation.
2. Review the returned `results`, `errors`, and `warnings`. Use `tracker.get`
   with `task_key`, `ticket_keys`, `ticket_ids`, `block_state`, or
   `dependency_ticket_key` when the review needs existing tracker state.
3. Create the same ticket or list by calling `tracker.createTicket` again with
   `dry_run=false` or without `dry_run`.
   Validate the exact final semantic payload; any semantic edit after preview
   requires revalidation. Only dry-run and reviewed idempotency/response controls
   may differ on apply. After an uncertain failure inspect authoritative tickets,
   relations and revision before retrying; read back the intended graph after
   success. Source atomicity tests do not establish the behavior of an older
   installed daemon.
   Dry-run and apply share reference validation, including the required `ref`
   in every `references_json` entry. Errors identify the ticket index/key and
   reference field. Creation is atomic: a failed single or list create leaves
   no new tickets, relations, revisions, or task rollup changes, including a
   late dependency-cycle failure. Repository `create_ticket(commit=False)`
   keeps successful writes under the caller's transaction control and preserves
   unrelated caller work when creation fails. Validation failures retain their
   structured errors in raw, compact, and ack requests; successful ack stays minimal.
4. Patch many tickets by calling `tracker.updateTicket` with `updates_json`.
   Each entry identifies one ticket by `ticket_key` or `ticket_id` and supplies
   a `patch_json`. List updates retain per-item success/error behavior; creation's
   all-or-none boundary does not change them. Updates are patch-only: omitted
   fields are preserved.
   Dependency edits can use `add_dependency_keys` and `remove_dependency_keys`
   for small atomic edge changes. Use `dependency_keys` only when intentionally
   replacing the full dependency list; it cannot be combined with add/remove
   dependency fields in the same patch.
   Terminal child-ticket updates can roll up the parent task status when the
   task's remaining tickets are terminal. Ticket evidence is not copied to the
   task: compact mutation responses expose `task_rollup` and
   `completion_evidence_present` so agents can see when task-level closeout
   evidence still needs an explicit task patch.
5. Before a large dependency cleanup, call `tracker.updateTicket` with
   `dry_run=true` on the same `patch_json` or `updates_json`. The tracker
   returns `dependency_preview` entries with current, final, added, removed, and
   kept dependency keys, plus advisory warnings for suspicious bulk removals.
   Dry-run preview does not write tickets, dependencies, history, timestamps, or
   tracker revisions.
   Preview and apply use the same read-only ticket validation for status
   transitions, workflow mirror ownership, field values, references and dependency
   changes. A skipped ticket cannot move directly to aborted; both paths return
   the canonical transition error with the current, attempted and allowed
   statuses. Preview validates list items in order against earlier successful
   items, including their dependency changes; failed items leave that projected
   state unchanged. Apply retains per-item savepoints and outcomes. List errors
   preserve structured repair context in `results[].error_data`,
   including in compact and ack responses. This does not change create-list
   atomicity or make list updates all-or-none. Revalidate after any intervening
   state change before applying the exact previewed payload.
6. For explicit task rejection, use `tracker.rejectTask` with `task_key` or
   `run_plan_id` plus a reason. Review the [cascade and workflow restrictions](./operations-tracker.md#ticket-preview-and-workflow-rejection).
   For a [run abort](./run-plans.md#explicit-run-abort), use `runPlan.abort`.
   A failed plan retains its failure evidence. Completed plans are protected.
7. When an operator wants closed work reopened, call `tracker.reopen` with
   `task_key`, `run_plan_id`, or linked `run_id` plus a reason. StackOS decides
   whether to reopen only the task or the mirrored run-plan/run/task lifecycle
   together.

```json
{
  "project_id": 1,
  "task_key": "manual-comms",
  "tickets_json": [
    {
      "key": "manual-comms-schema",
      "title": "Add tracker schema",
      "completion_evidence_json": {
        "changed_files": ["stackos/repositories/tracker/mutations.py"]
      }
    },
    {
      "key": "manual-comms-docs",
      "title": "Document the tracker schema",
      "dependency_keys": ["manual-comms-schema"]
    },
    {
      "key": "manual-comms-ui",
      "title": "Expose tracker UI",
      "dependency_keys": ["manual-comms-schema"]
    }
  ],
  "dry_run": true
}
```

```json
{
  "project_id": 1,
  "dry_run": true,
  "updates_json": [
    {
      "ticket_key": "manual-comms-schema",
      "patch_json": {
        "status": "complete",
        "completion_evidence_json": {
          "changed_files": ["stackos/repositories/tracker/mutations.py"],
          "summary": "Schema persisted and tested."
        }
      }
    },
    {
      "ticket_key": "manual-comms-ui",
      "patch_json": {
        "assignee": "codex",
        "add_dependency_keys": ["manual-comms-docs"],
        "remove_dependency_keys": ["manual-comms-schema"]
      }
    }
  ]
}
```

After reviewing the preview, send the same payload without `dry_run` to apply
the patch.

CLI aliases exist for common calls but still use the same operation adapter:

```bash
stackos tracker status --project 1
stackos tracker next --project 1
stackos tracker brief workflow-7-review --project 1
stackos tracker pick --project 1 --assignee codex
stackos tracker create-task manual-comms "Manual communications" --project 1
stackos tracker create-ticket manual-comms send-ack "Send ack" --project 1
stackos tracker patch --project 1 --input tracker-patch.json
```

## Agent Flow

For workflow work:

```text
workflowTemplate.describe
-> runPlan.create(workflow_key=...)
-> tracker.status or tracker.brief
-> tracker.createTicket(run_plan_id=..., step_id=...) when extra delivery tickets are needed
-> bridge workflow-backed tickets with explicit dependency_keys or dependencies_json
-> tracker.get(run_plan_id=..., include_graph=true) and review workflow-spine warnings
-> runPlan.start
-> runPlan.claimStep
-> do the step
-> runPlan.recordStep
-> tracker.verify
```

Workflow-backed task graphs should have exactly one root: the first workflow
step mirror ticket. Create child tickets with `run_plan_id` and `step_id` from
the start, then dependency-bridge them into the step chain. Ordinary non-workflow
tasks may still have several independent roots when the work is genuinely
parallel.

For engineering SDLC workflow work, the mirrored tickets should preserve the
requirements-to-release order instead of collapsing everything into one
implementation ticket:

```text
scope-work
-> define-requirements
-> discover-impact
-> design-approach
-> design-tests
-> plan-tickets
-> review-design
-> verify-delivery
-> review-delivery
-> audit-tracker
-> release-closeout
```

New engineering plans attach implementation tickets to `verify-delivery`.
After readiness, claim that step as the automatic handoff entry. Its first
children activate from the mirror; terminal children block `review-delivery`.
The runner accepts required attached children and accounts for valid explicit
exclusions before dispatching the verification agent, so children must not block
their own mirror. Terminal-managed delivery reconciles the same scope and
evidence before running integrated verification. Delivery
commits and review evidence remain on each ticket without a summary-only step.

The tracker is the durable execution map. It is not the proof that work is
correct. Completion evidence should point to the code, commands, manual checks,
docs, run-plan steps, artifacts, or reviewed decisions that make a ticket true.
If the evidence is missing, the ticket should remain open or move to the
specific terminal status that matches reality.

For workflow-backed work, graph warnings are planning and audit signals. After
creating or updating child tickets under a workflow step, run `tracker.get` with
`include_graph=true` for the run plan and triage workflow-spine warnings.
Repair material warnings when they hide required work or make ready-state
misleading; otherwise record the risk or cleanup item and keep moving.

For direct/manual work:

```text
confirm the operator asked for task/dependency tracking without invoking a workflow
-> tracker.status
-> tracker.createTask
-> tracker.createTicket
-> tracker.next
-> tracker.pick
-> tracker.brief
-> do the work
-> tracker.updateTicket or tracker.patch
-> tracker.updateTask/updateTicket(status=deferred) when the operator parks resumable work
-> tracker.rejectTask when the operator rejects or aborts the task
-> tracker.verify
```

## Bounded agent inventory and exact detail

For a workflow overview, use `tracker.get` with `run_plan_id`,
`include_graph=true` and no page or detail options. Check `scope_complete`,
warnings and truncation. To inspect `dependencies[].dependency_type`, use
`response_mode=raw` with the relevant `ticket_keys`. A filtered graph cannot
establish the plan-wide root count.

For pages and field reads keep the default `projection="full"`. Page sizes
range from 1 to 50.

For project inventory, call `tracker.get` with `task_index_only=true`,
`include_graph=false`, `page_size=20` and `response_mode="compact"`. For a task's
ticket inventory, supply its exact `task_key` instead of `task_index_only`.
Follow `page.next_cursor` as `page_cursor` with the same query and page size.
The repository selects stable numeric IDs with a SQL limit before hydrating
records. Pages support task status/workflow filters and, for tickets, explicit
keys/IDs, lifecycle status, run plan and assignee. Derived `block_state` and
dependency-neighborhood filters remain scoped graph/brief or unpaged reads;
explicit pages reject them rather than silently changing their meaning.

`page.returned_count` counts this page, `page.total_matching` counts the selected
scope, and `page.has_more=false` marks the end of that traversal. `scope_complete`
describes only the current response: a final page after earlier pages is not a
complete snapshot. Cursors are bound to the project, tracker, query and tracker
revision. `tracker_page_stale` requires restarting without the cursor; never
combine pages from different revisions. Changing a query or project rejects the
cursor with `tracker_page_scope_mismatch`. Revisions fence tracker membership and
primary state, not independently changing live usage. A busy project may require
a fresh traversal; there is no automatic infinite retry.

For a complete inventory, compare the distinct returned keys across all pages
with `page.total_matching`. Check [bounded reads](../stackos/repositories/tracker/bounded_reads.py),
[task and ticket traversal](../tests/integration/test_repositories/test_tracker_bounded_reads.py),
[cursor and revision checks](../tests/integration/test_repositories/test_tracker_bounded_contract.py)
and [MCP page and detail tests](../tests/integration/test_mcp/test_mcp_tracker.py).

Explicit compact pages retain every selected member. Legacy unpaged compact
snapshots still summarize at most 12 tasks and 25 tickets and expose truncation.
Compact usage retains authoritative totals, nullable/unknown coverage, review
counts and actual execution identity. When coverage is explicitly empty with
zero attempts and no live work or samples, repeated empty field breakdowns are
omitted. Use `board_column` to distinguish Todo and Stopped even if their lane
is identical. Compact usage omits historical `samples` and nested
intervals, sets `samples_included=false`, and reports `available_sample_count`
for the retained source series. `usage_detail` supplies an exact read. Compact
search uses inventory fields instead of full goal/description/outcome bodies.
Raw reads and `projection="ui"` retain usage history; the UI projection remains
complete and rejects paging/detail arguments. A saturated search is not proof
that no additional or duplicate work exists.

### Read a large field

When one record is too large, use `tracker.get` with its exact `task_key`,
`include_graph=false`, and either `task_index_only=true` (task) or one
`ticket_keys` entry (ticket). Set `detail_field` to one existing top-level field,
such as `completion_evidence_json`, `context_json` or `agent_stats`. This is not a
JSON-path expression. `detail_max_bytes` defaults to 8192 and allows 4–16384.
The `kind="tracker_detail"` result contains UTF-8 JSON text in `content_part`,
with `offset_bytes`, `returned_bytes`, `total_bytes`, `sha256`, `has_more` and
`next_offset_bytes`. Continue with that offset as `detail_offset_bytes` and the
same `detail_sha256`. Concatenate the exact UTF-8 bytes, verify length/hash, then
parse JSON. Individual chunks are not standalone JSON; `value_complete` means
that one response contains the entire selected value. A changed selected value
returns `tracker_detail_changed`; unrelated record changes do not invalidate a
stable field. Volatile usage can change between reads and must not be presented
as a single frozen history. Invalid UTF-8 offsets reject without skipping bytes.
These reads create no exports, files or artifacts and retain normal project and
grant checks.

Use `tracker.brief` with the exact `ticket_key` and `response_mode=raw`
before working a ticket. A numeric `ticket_id` cannot select a brief.
Agent tracker reads such as
`tracker.status`, `tracker.next`, `tracker.blockers`, `tracker.brief`,
`tracker.why`, `tracker.execute`, `tracker.verify`, `tracker.history`,
`tracker.changed`, and `tracker.search` default to compact response mode: keys,
titles, statuses, dependency keys, run-plan refs, non-empty counts, links,
checks, compact history summaries, and suggested next actions. Use
`response_mode="standard"` or `"verbose"` only when diagnostics need the full
tracker rows with timestamps, metadata, definitions, and source payloads. Use
`tracker.changed` when you know a previous revision and only need new context.
For either projection pass each `next_cursor` as `since_rev`. Save `current_rev`
only once the page has no continuation. Saving the head earlier skips revisions.

### Supervise ongoing work

Routine supervision starts with compact activity and `tracker.changed` from the
last observed revision. Without a known revision, use a scoped current read to
establish the baseline. Expand changed or unknown relevant tickets, receipts,
blockers and guidance; an unchanged tracker revision does not prove that host
execution or guidance is unchanged. Judge progress from actual invocation,
tool and receipt evidence, never token silence alone. Before final claims,
refresh the relevant state rather than reporting an earlier observation as current.

Keep no-change observations in the current occurrence summary. Update task
context only for changed decisions, actions or blockers and only under the current
writer contract; after automatic handoff, observers do not compete with StackOS
lifecycle writes. Read/merge complete supplied JSON fields before an authorized
write, preserving unrelated context and history. Measure actual reads/writes and
available usage over a named scope; smaller response payloads alone do not prove
less work or token savings. This uses existing operations and receipts, with no
new monitor, scheduler, persistent cache authority or ledger.

`tracker.status` and `tracker.blockers` report active blockers for executable
work: non-terminal tickets with an explicit blocker reason or incomplete
dependencies. Historical blocker notes on terminal tickets are kept for context,
but they do not make the project look actively blocked.

Use `tracker.get` only when the caller needs a project tracker snapshot, a
filtered task/ticket set, or the UI graph projection. It returns a compact
snapshot by default; request `response_mode: raw` only when the full dependency,
link, and graph payload is needed for UI/debug/list review audits. Normal agents
should prefer `tracker.status`, `tracker.next`, `tracker.brief`,
`tracker.verify`, `tracker.search`, and `tracker.changed` to keep context small.
Operator task selectors may call `tracker.get` with `task_index_only=true`,
`include_graph=false`, and `response_mode=raw`. That projection returns all
matching tasks with `ticket_summary` rollups (status counts, terminal/in-progress/
blocked totals, actual `blocked_by_titles`, assignees, and searchable ticket terms) while omitting ticket rows,
dependencies, links, and graph data. Ticket-scoped filters are intentionally
rejected in this mode; load one focused task or a normal filtered snapshot when
ticket detail is required.

Task and ticket reads expose nullable `active_execution` from the host execution
service's in-memory invocation registry. It contains the configured project-agent
name, selected model (nullable when inherited), host, current call start, invocation
identity and owning ticket key. After a resumed call attaches to its exact native
session, `resume_confirmed` lets Home and Work show the active role even when a
restart left no token baseline. Live usage stays unavailable until measured.
Task-index and focused/detail reads use the same projection.
Persisted `in-progress`, assignment, selection and workflow-parent
state do not establish a live process. Every registered call is removed in
`finally`, including native errors and cancellation; daemon restart begins empty.
Start/finish events (`tracker.execution.changed`) travel over the existing tracker
SSE connection even when lifecycle status stays unchanged. These are two lifetime
notifications per call, not usage samples or ticket lifecycle writes.

### Scope filters and graph diagnostics

Bounded overview surfaces that do not need a complete selector may also pass
`task_statuses` (for example, `not-started` and `in-progress`). This filters the
top-level task rows while retaining aggregate summaries across each returned
task's tickets; it is distinct from `statuses`, which filters ticket rows.
When `include_graph=true`, the graph projection may include advisory warnings.
These warnings are produced by core tracker analysis. Generic warnings call out
review issues such as sparse dependency plans, many isolated active tickets,
likely pre-implementation gate direction mistakes, or large dependency removals
surfaced by dry-run preview. Workflow-spine warnings are stronger tracker-truth
signals: missing child bridges, detached child branches, next-step handoff gaps,
and open children under a workflow step should be investigated and may be
blocking for tracker audit or release closeout when they hide required work.

Workflow gate diagnostics use the declared child attachment, gate lane
(`verification`, `review`, `release`, `docs`, or `qa`), and dependency paths.
The `done` lane is a lifecycle display state, not a role change. Diagnostics
recover the latest non-`done` lane declaration from ticket revisions, preserving
gate identity on completion and requeue. Explicit later lane declarations
supersede earlier ones. Initially terminal creations record their supplied lane
in the same revision history. Legacy tickets with no retained declaration remain
unknown: graph diagnostics advise checking the role and omit it from gate-role
containment comparisons. Activation, reachability and handoff checks still
apply; names do not fill the role gap.
An ordinary implementation ticket can discuss review, tests, verification, or
release without acquiring a gate role. Unrecognized lanes do not imply a gate;
missing activation, reachability, and terminal-child handoffs are still checked
for every attached child. The generic pre-implementation direction advisory is
limited to declared gate lanes and asks for review rather than asserting a
dependency defect. Diagnostics do not change runtime dependency eligibility or
replace run-plan lifecycle checks.
