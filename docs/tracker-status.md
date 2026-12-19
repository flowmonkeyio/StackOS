# Task status, activity and notifications

Start with the [task lifecycle](./task-tracker.md#model). Use the
[activity operations](./operations-tracker.md#agent-activity-reads) for scoped
reads and the [notification tests](../desktop/scripts/test-notifications.cjs)
to check the [desktop consumer](../desktop/src/notifications.js).

## Status Events

### Home active-task reads

The Home bulk responses include an opaque nullable `read_token` equality fence,
also present in the lightweight UI stream baseline when its sources remain
stable through that poll. It covers the existing event position (including
project identity), project/tracker revisions and bounded native live counters.
Only the initial baseline may acknowledge an already-started matching read;
later updates still invalidate it. It conveys no authority or cursor ordering.
Absent or unequal tokens retain the ordered replacement path. Existing fields,
daily groups, coverage and operation permissions are unchanged.

`tracker.activeTasks(project_id)` and local-admin-only `tracker.activeTasksAll`
return bounded pages of tasks whose lifecycle is `in-progress` or `failed`.
Queued and stopped execution remain visible. Backlog, Todo, complete, aborted,
deferred and skipped tasks stay out of the list.
Global scope includes active projects without incomplete cleanup.
Project reads require an available project. Bound MCP callers cannot use the
global read or override their project binding.

Overview and project Home open on **All**. A current invocation takes precedence.
**Failed** includes failed tasks and stopped deliveries whose public
`stop_context.code` is `agent_failed`, `native_failure`, `output_validation`,
`candidate_validation` or `repair_limit`, even if the parent remains in progress.
Other stops stay under **Stopped**, with `agent_blocked` shown as **Blocked**.
Queued work appears under **Waiting**. Past ticket counts and free-text reasons
never establish the current outcome. These groups only affect Home presentation.
Board columns, task status and recovery rules are unchanged.

Both accept `limit` (1–200, default 100) and `after_id` (the returned
`next_cursor`), in stable ascending task-ID order. Identity is the composite
`(project_id, key)`, never the task key or project display name alone. Pages
include `scope`, `project_id`, `as_of`, project metadata and whitelisted task
facts from the existing task-index projection: ticket rollup, whole-task usage,
actual active/Last execution, canonical `work_duration` and lifecycle dates.
Home uses the same measured interval union and complete/partial/unavailable
coverage as Board, Graph and details; lifecycle dates never substitute for
missing recorded work. A minimal
`delivery` object retains validated handoff status, ticket key and recorded stop
reason without returning frozen instructions, native paths or raw receipts.
Selected agents alone do not establish automation. Missing usage retains its
canonical coverage and unknown values. Compact and raw preserve the same full
bounded projection; ack is unavailable. Reads create no tracker or other state.

The shared `useActiveTasks` Home reader loads pages atomically and subscribes
once through `usageUpdates`. Lifecycle, execution and usage frames invalidate
that scope's bulk read, including global frames with no replaceable project
metrics. A current successful read and healthy shared transport are both needed
for fresh presentation; errors retain previous rows and expose the error.
Disconnects, hidden surfaces and reads crossed by invalidation cannot restore
Live from stale facts. Canonical project-store metadata and removed-ID fences
continue to govern row names and visibility. No per-row read or token aggregation
is added; focused Board/Graph subscriptions keep their existing scope.

Task inspection uses `tracker.taskActivity` and `tracker.taskResults` through
the shared MCP, REST operation and CLI adapters. Both require `project_id` and
`task_key`, accept `limit` (1–200, default 50) and an opaque `cursor`, and return
the exact task scope, canonical source IDs, `next_cursor`, coverage and warnings.
Compact and raw retain the same bounded projection; ack is unavailable. Cursors
bind the project, task and source filter, ordered by descending source timestamp,
source kind and row ID. Pass the returned cursor unchanged for older items.

Activity reads existing task/ticket/run-linked project events and only structured
delivery lifecycle revision deltas. It writes no history and makes no complete
internal-audit claim. Missing historical phases remain absent. Existing live
timeline transport may invalidate/refetch the active read; these operations add
no poller or durable event store.

Results accepts an optional `source_kind`: `resource_record`, `artifact`,
`learning`, `decision` or `experiment`. It follows explicit same-project tracker
membership/links, run-plan/run links, execution-context links (including inactive
contexts), artifact associations, top-level typed provenance fields
(`task_key`, `ticket_key`, `run_plan_id`, `run_id`, `context_ref`), validated
artifact resource links, decision runs, learning snapshot runs and experiment
run arrays. One result retains all valid association reasons and the existing
canonical payload for shared Library details. Titles, arbitrary metadata,
completion prose and nested lookalike keys never establish an association.
An association does not imply approval or exclusive production; unlinked records
remain available through Library. Broken or foreign references never create
placeholder results.

Tracker task and ticket status changes are also written to the project timeline
as append-only `project_events` rows:

- `tracker.task.status_changed`
- `tracker.ticket.status_changed`

These events are emitted through the shared StackOS event emitter only after a
real persisted status transition. Dry-run updates, same-status updates, and
non-status edits do not emit status events. Parent task status changes caused
by ticket aggregation and workflow run-plan mirroring emit the same task event
as direct task status updates.

Timeline metadata includes the entity key, old/new status, and tracker URL
path, plus event-envelope metadata such as `schema_version` and actor when
supplied by the producer. Event rows preserve source provenance with `source_type` set to
`tracker_task` or `tracker_ticket` and `source_id` set to the persisted tracker
row id. Ticket status events remain available for audit and UI timelines;
they do not produce native per-ticket notifications.

### Desktop actionable task notifications

The existing desktop controller reads `tracker.changed` with
`projection="notifications"`. This is a typed scalar projection of atomic
`TrackerRevision` before/after snapshots, not another event store or scheduler.
The default full revision contract remains unchanged. The projection includes
project ID/name, stable task ID/key/title, revision and before/after lifecycle
and validated delivery status. It never returns prompts, raw outputs or stop
reason prose. The task graph retains the actual reason and failure details.

| Type | Canonical transition | Title | Body |
| --- | --- | --- | --- |
| `complete` | Task lifecycle changes to `complete` | 🟢 {project name} - Task completed | “{task title}” is complete. |
| `stopped` | Nonterminal task delivery changes from non-stopped to validated `stopped` | 🟡 {project name} - Attention needed | Delivery stopped for “{task title}”. |
| `failed` | Task lifecycle changes to `failed` outside an already-notified stop | 🔴 {project name} - Task failed | “{task title}” failed. |

When delivery and the task both reach `complete` in the same revision, the body
reads “Delivery completed for ‘{task title}’.” When a task fails and delivery
stops in the same revision, it reads “‘{task title}’ failed and delivery stopped.”

`update_task`/`_record_revision` own lifecycle snapshots; automatic delivery's
`_update_delivery` uses the same mutation owner. Independent child-ticket
aggregation records its task transition in that same transaction; workflow
terminal mirroring retains its existing task snapshot. A repeated stopped write is
quiet; resume followed by stop is another incident. Failure plus stop in one
revision selects failure; failure during a retained stop or a later stop of a
failed task does not duplicate that incident. Progress, review chatter, task
creation and unchanged lifecycle are quiet. Service/auth/update alerts retain
their existing owners. There is currently no standalone actionable approval or
input-needed producer: pending future approval rows and prose do not create
notifications. Adding one remains a separate extension of that existing owner.

Omitting `since_rev` returns an empty baseline at `current_rev` without scanning
history. Subsequent reads inspect at most `limit` revisions (1–200, default 50),
including quiet writes and removed targets; `next_cursor` continues a partial
page and otherwise `current_rev` is the checkpoint. Compact and raw preserve
this entire bounded contract. Scalar SQL projection avoids decoding full
revision/task evidence or counting history. Missing, foreign and replaced task
identities cannot appear as valid targets.

The controller follows project catalog pages and reads at most four 50-revision
pages per project per poll. Remaining catch-up continues on the next poll. It
checkpoints each processed revision/page atomically, so a later project/page
failure or a normal app restart cannot replay already-processed work. Version 2
`projectRevisionCursors` in `notification-state.json` are independent of old
`projectEventWatermarks`; migration preserves those event IDs as history and
baselines the revision cursor quietly. A first historical load never replays.
The OS display and local checkpoint are separate operations; an abrupt process
failure precisely between them cannot provide transactional exactly-once OS
delivery. Normal restart/reconnect and partial-read retries retain deduplication.

Clicks use the existing task deep link, first re-reading that exact project/key
through `tracker.get`'s lightweight UI projection with empty metric demand and
checking its stable task ID. Missing/deleted/reused/foreign targets and failed
reads perform no navigation, rather than selecting another task by default.
The native macOS adapter/visuals remain the existing owner; presentation proof
belongs with changes to the presentation surface.

The same controller forwards its bounded presentation to the trusted desktop
renderer's existing toast queue, without another read loop or notification
history. Both surfaces use the catalog wording above and retain project/task
identity; each name is normalized and limited to 100 Unicode characters with
an ellipsis. Missing names use “Task”/“Project”, never internal keys or IDs.
Native macOS notifications use the packaged StackOS app identity/icon and system
layout with a colored circle at the start of the title. In the app, one
theme-aware status icon replaces the circle. A small “In-app only” label
keeps native delivery diagnostics separate from the task description.
New notices replace a retained native/toast notice for the same task;
the active presentation is bounded to three notices. In-app completion is
success-toned and expires after five seconds; stopped is warning-toned and
failure is danger-toned, both retained until dismissed or replaced. `UiToast`
owns the accessible severity, wrapping and “Open task” action. That action uses
the same exact-target revalidation as a native click, via main-frame-only IPC.
An unavailable task produces a readable in-app message without changing target.
The fixed in-app stack sits 16px from the top right, stays within the viewport
and scrolls when needed. Keyboard
focus can reach every retained notice and action without dismissing other notices.

Native support is not proof of permission or visible delivery: macOS notification
settings, Focus and system policy control display. The controller reports native
support/failure separately from polling, keeps in-app delivery available when the
native adapter is unsupported or fails, and does not retry historical events to
work around system settings. It cannot detect a silently disabled macOS banner.
Plain browser and older desktop shells without the subscription remain unchanged.
There is no dedicated approval notice until an authoritative actionable source
exists; a future pending approval is never presented as a current request.

The browser UI consumes selected-task status changes through the project
timeline stream:

```text
GET /api/v1/projects/{project_id}/context/timeline/stream?task_key=...
```

The stream emits sanitized `ProjectEventOut` payloads as
`event: tracker-status` frames and optional `event: heartbeat` frames. Normal
browser streams start from the latest matching tracker status event so opening a
task does not replay historical status changes into the chart. Debug and tests
may pass `replay=true` with `max_events` to read a bounded historical batch.
Stream filtering is task-scoped so two tabs on different active tasks can
subscribe independently.

Admission, initial/reconnect cursor reads and each poll's synchronous database
and usage projection run in the existing thread pool. Each operation creates,
uses and closes its own Session in that worker; no live Session crosses an
await. A stream awaits one read at a time and discards a late result after
disconnect. Cursor polling skips the unused lifetime event count and seeks the
existing event table by ID (project-scoped reads use the project/ID index).
Repository callers that need a total retain the default counted page contract.
A private read watermark also covers unmatched events, so quiet task streams
do not repeatedly scan other tasks' newer history. It never becomes an emitted
status ID or heartbeat/reconnect cursor; paged matching events remain ordered
and are fully drained before that private watermark moves past them.
Global streams retain the watermark event's owning project identity. Project
purge can free event IDs for reuse, so a missing/replaced anchor resets only
private read progress to the last emitted status cursor, even when new events
have already regrown past the old watermark. Durable cursors never retreat.
