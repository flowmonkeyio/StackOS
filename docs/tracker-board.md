---
id: stackos-tracker-board
status: active
type: guide
domain: tracker
applies_to:
  - stackos/repositories/tracker/ui_projection.py
  - ui/src/views/task-tracker/
  - ui/src/lib/task-tracker/graphModel.ts
tags: [tracker, board, graph]
---

# Task Board and Graph

Use the [Board write rules](./task-tracker.md#board-priority-and-order-writes)
for placement and eligibility. For display changes check the
[server projection](../stackos/repositories/tracker/ui_projection.py) against
[repository tests](../tests/integration/test_repositories/test_tracker_ui_projection.py)
and the [Graph model tests](../ui/src/lib/task-tracker/graphModel.spec.ts).

## Execution indicators

Board and Graph cards use the approved Concept 3 anchored execution footer, with
a fixed 56px track to keep two identity lines clear of the bottom-edge badge.
Graph nodes are 328×224; Board cards remain 224px tall at the current column width.
Actual current host/role/model/start replaces ordinary assignment. A retained
`agent_stats.last_execution` is explicitly Last, with no live indicator or current
start label. Full recorded provenance remains available on hover/focus and in
details. Manual work omits usage; automated work preserves fixed mini-canvases
before, during and after execution. Board and task header use whole-task lifetime
values/trends; Graph tickets use their own receipts. The task header retains
status/completion and Task details while removing redundant ticket/dependency counts.
The lightweight rollup supplies actual prerequisite titles only when all open
work waits on real dependencies; an active occurrence suppresses the Board badge.
Ticket reads also expose `blocked_by_titles` from the same dependency owner, so
a focused Graph read retains titles for prerequisites belonging to other tasks.
Stop/approval/proof reasons stay separate from prerequisites. Focus, selection
and persisted status alone never register a native call or start collection.

## Board local preferences

`TaskTrackerView` owns the existing `BoardFilterState` through explicit control
commands in `task-tracker/boardFilters.ts`. One small localStorage record per
project, `stackos:work-board-filters:<project_id>`, saves clauses, completed
visibility and hide-empty columns. Plain Work navigation, reload and app
reopening restore the same preferences. Project switching restores the target
project's record instead of carrying preferences from the previous project.
Storage access and parsing are guarded; absent, malformed or invalid records
use the existing defaults. Storage failure leaves controls usable in memory.
There are no Vue watchers or server/account preference settings.

Saved version-2 task Status clauses use `board_column` identities in the same
eight-column order. Ticket status clauses still use lifecycle values. On reading
an older unversioned inclusion, Not started expands to Backlog/Todo/In progress/
Stopped, In progress expands to Todo/In progress/Stopped, Deferred becomes
Backlog and Complete becomes Done; other terminal values are retained. A legacy
exclusion hides a column only if all its possible lifecycle cohorts were excluded.
Ambiguous filters deliberately broaden so retained queued, deferred or stopped
work is not silently lost when columns combine lifecycle values. The next explicit
preference save records version 2. Per-project scope and hide-empty choices remain.

| Preference | Meaning |
| --- | --- |
| Text | Substring across task and ticket/index search fields, case insensitive |
| Status, priority | OR within a field, AND between clauses; `is` or `is-not`; priorities are `p0` through `p3` |
| Workflow, assignee | One workflow key or assignee with `is` or `is-not` |
| Ticket status, blocked | Removable ticket-status and blocked clauses |
| `completed` | `all`, `past-day`, `past-week`, `past-month`, or `none` |
| `hideEmptyColumns` | Hide columns without any projected tasks |

Missing status/completed choices default to Status is not Aborted and Completed
Past week. Clear all saves empty clauses and Completed All, retaining the
empty-column display choice. Done selected explicitly with Completed None
reconciles to All in controls and storage readback.

Filter edits do not navigate or create history entries. URL `view`, `task`,
`detail` and `ticket` continue to own Board/Graph placement and inspection;
changing a filter preserves an open detail draft. Old filter query parameters
are no longer read or written. Home ticket-count links use a one-shot
`work_entry=tickets:<status>` navigation intent, generated/interpreted by the
same board helper. It replaces conflicting saved clauses with the existing
default view plus the requested ticket-status clause, saves the result and
removes the intent with route replacement while preserving navigation identities.
Plain links restore saved choices. Graph task selection and graph-only filters
retain their existing owners and do not depend on Board preferences.

Completion windows apply only to tasks whose actual status is `complete`,
using `completed_at` and the existing StackOS UTC timestamp parser. Windows
include their lower boundary and exclude future or unknown/invalid timestamps;
Past month means 30 rolling days. All includes unknown dates. Other statuses,
including reopened tasks, are unaffected by completion dates.

Board rows sort by persisted `order_index`, then newest `created_at` and
descending ID, matching the reorder repository. Graph's picker retains its
unfiltered newest-first order. Project switching preserves Board/Graph view
placement and restores the destination project's local Board preferences.
Task/ticket selections and one-shot entry intents are cleared.

## UI

The Work UI provides two views, Board and Graph. It renders:

- Board by default, with eight projected columns (empty columns can be hidden
  through the display choice): Backlog, Todo, In progress, Stopped, Done,
  Aborted, Failed and Skipped. The [membership contract](./task-tracker.md#board-priority-and-order-writes)
  owns their mapping; labels are not lifecycle values. Explicit Backlog/Todo
  placement uses `tracker.placeTask`; ordering uses `tracker.reorderTask` within
  the projected column. Neither changes lifecycle or execution authority.
- a Board / Graph switch in the same top-right page-header position in both
  views. Board has one filter bar: Filter opens Text, Status, Priority,
  Workflow and Assignee editors; applied chips support edit and removal.
  Excess chips collapse into a +N filters popover without wrapping or horizontal
  scrolling. Clear all, result count and Display keep their reserved space.
  Display contains Completed tasks and Hide empty columns. Returning from Graph
  refreshes the task index while retaining the mounted Board and its scroll.
  There are no separate Stories or Tickets views.
- project-wide task cards with leading identity, title, status and completion
  progress, followed by quiet usage for automated work and an anchored execution
  footer. A current occurrence shows its actual host logo, readable role, exact
  recorded model and actual start time. A retained occurrence is explicitly
  `Last:`; otherwise the footer shows ordinary assignment without inventing a
  model or start time. Host and recognized owner marks use the same canonical
  logos as Overview, with a neutral user icon for other assignments. Genuine
  prerequisite titles appear in a bounded bottom-edge `Blocked by:` badge with
  full titles available for inspection. A task with active execution or ready
  work is not labelled wholly blocked because one child waits. Stop, approval
  and proof reasons remain separate from prerequisite badges; full workflow and
  dependency context remains in inspection. Only `complete` tickets count as
  complete; other terminal statuses do not. Search, workflow and assignee filters
  narrow the Board.
  Task-status filters apply to tasks; Home ticket-count entry links explicitly filter
  tasks containing tickets with that status.
- a small semantic info `Automated` badge on Board cards, the Graph toolbar,
  and beside status in task details when the task has a persisted
  automatic-delivery handoff record. Its subdued tint stays distinct from
  lifecycle status in both themes.
  Queued, running, stopped and completed executions retain the badge: it names
  the delivery method. Project agent defaults alone do not add the indication.
  The server's public `delivery` projection is the shared identity for full and
  lightweight reads, board membership, placement guards and notifications. It
  recognizes the admitted frozen `agents` map regardless of role names, including
  one-role workflows. Historical records without that map retain their validated
  delivery/review pair; an explicit null, empty or malformed map cannot fall back
  to aliases. The UI consumes the public projection and never infers automation
  from raw metadata. Frozen prompts remain excluded from lightweight responses.
- compact muted Input / Cache / Output metadata only for those automated
  tasks and their tickets, using `isAutomaticDeliveryTask` as the eligibility
  owner. Parent task identity reaches graph nodes and both ticket inspectors;
  workflow names, defaults and nonzero measurements never imply automation.
  Manual work shows no usage labels, zeros, N/A or empty copy. Automated work
  retains fixed slots with compact muted N/A until measurements exist, including
  no launches, main-thread planning and pending native receipts; N/A does not
  attribute work to a particular thread. Measured zero remains visible as 0.
  Each compact metric keeps fixed number and mini-canvas slots. K/M/B value
  changes do not wrap the row, change its geometry or hide a chart; unusually
  long compact values may elide while their full exact values remain available.
  Exact values, N/A and measured-field coverage agree on keyboard focus and hover.
  Board, the contextual Graph task header and task details use lifetime task
  projections; ticket nodes and ticket details use their own ticket projection.
  Graph filtering changes visibility without recomputing usage. Title, status
  and progress remain primary.
- a task selector only in Graph, independent of Board filters and
  including terminal tasks. After the project index loads, an explicit URL
  selection takes precedence over the last valid selection remembered for
  that project, then the first task in the unfiltered picker (newest creation
  first, descending task ID for ties). The automatic selection replaces the
  current URL entry. Invalid explicit selections remain unavailable; loading,
  failed and empty indexes do not invent a selection.
- one focused Vue Flow dependency graph loaded on demand, with ticket nodes
  laid out left-to-right by prerequisite/dependent relationships and
  dependency edges kept visually quiet at large scale.
- graph-local status and block filters. Status filters select tickets by
  lifecycle status. Block filters use unresolved dependency state, with open
  `blocker_reason` treated as blocked; terminal notes are not counted as active
  blockers. The blocked view keeps the immediate blocking
  ticket visible so the dependency edge still explains why work is blocked. The
  map toolbar reports the visible ticket and dependency counts when filters are
  active, not the full task totals.
- edge click highlighting for the selected dependency chain. Unrelated nodes
  and edges dim while upstream and downstream dependencies remain readable.
- node click or keyboard activation selects and highlights work within the map
  and shows its selection card. Only the card's Details action opens the
  existing ticket side inspector. Selecting a node or edge, clearing selection,
  or clicking the canvas closes that inspector. These interactions do not
  change the Board popup URL or open a centered popup.
- a minimap and controls for navigating large task graphs
- small graphs initially fit all nodes. Large graphs focus on the selected or
  in-progress ticket and its dependency context. Refresh preserves the user's
  viewport, and switching back to Board preserves its filters and scroll.
- ticket nodes show lifecycle status as text plus color, and active or recently
  updated nodes may animate. Motion must respect reduced-motion preferences.
- project-wide status events refresh the Board without requiring a task
  selection. Graph uses the selected task's timeline stream to
  refresh its graph and mark touched nodes as recently updated.
- one centered, persistent task/ticket detail popup using the shared
  `UiDialog layout="detail"` preset. Its viewport-bounded frame stays the same
  through loading, errors, editing and disclosure changes; the body scrolls
  while header and footer remain visible. The ticket list shows at most six
  40px rows in a 240px scrolling region, with every record reachable.
  Board task cards open that task's Graph in one click. Their existing card menu
  and the map's explicit Task details action open a task popup independently of
  the map selection. Ticket details inside it offer
  Back to task; View graph opens the map for that exact task. URL
  history preserves these identities, and unavailable tasks are explicit.
  Task-to-ticket inspection starts at the ticket heading; Back restores the
  task's body/list scroll, expanded sections, editor draft and originating row
  focus. Choosing another task resets that reading state. Final close restores
  the popup opener.

The UI is for humans to navigate and inspect. Agents use tracker operations
directly for lifecycle writes. The Work detail popup also permits a bounded
human content correction through `tracker.updateTaskContent`: edit the task's
description or append additional input. Title, goal, status, ownership,
dependencies, run bindings, constraints and evidence remain read-only there.
The popup shows input history, preserves drafts on errors or conflicts, and
protects unsaved text when closing, changing task or navigating away. Those
actions are blocked while a save is in flight. Inspecting a ticket and returning
within the same task retains the draft without discarding it. After saving, it fetches current details and Board
summaries rather than treating a mutation receipt as current display state.
Save progress, success, errors and conflict-repair actions appear in the pinned
footer beside the content actions, so long input histories cannot hide them.
After a save or latest-content refresh, focus stays on that feedback when the
same task pane is active; finishing a save does not move focus out of ticket
inspection. Labels distinguish editing a description, adding input and saving
both together without splitting the atomic submission.

The content operation takes `project_id`, `task_key`, the task's current
`expected_updated_at`, a stable `idempotency_key`, and `description` and/or
`additional_input`. An empty description clears it; additional input must be
nonblank. Both strings are limited to 20,000 characters and use the existing
secret-text redaction. Inputs are appended under `context_json.operator_inputs`
with server-owned `id`, `text`, `created_at` and `actor` fields while preserving
the task's other context. The existing tracker revision history records the
before/after state. No new task store or schema migration is required.

This is an exact-path browser-safe, MCP-disabled local console operation, not
permission to expose the broader `tracker.updateTask` patch surface. It accepts
no actor, run token, arbitrary JSON or execution fields. A serialized transaction
checks the task timestamp and saves content, revision and the canonical raw
retry receipt together. A stale timestamp returns a conflict with the current
timestamp; the UI keeps the draft for review after refresh. Identical retries
return the original receipt with `replayed=true`; a reused key with different
intent fails. Content editing never resumes work or changes lifecycle, and
workflow mirroring preserves these description/input additions.

## Graph Projection

`tracker.get(projection="ui")` is an additive summary contract. Default `full`
and raw agent/detail reads retain every primary field. UI discovery uses
`task_index_only=true, include_graph=false`; it returns every matching task's
identity, lifecycle, projected Board column, rank, workflow/owner/search facts,
dates and complete ticket rollup. The task scope is complete independently of
metric demand. Existing Board clauses and completed-display preferences select
demand from these facts; no new hidden-column controls are needed.
Summary `metadata_json` contains only the string-valued
`delivery_scope.resume_condition`, preserving the existing deferred Board
subtitle. All other metadata stays with full inspection; no full task metadata
or receipt JSON is hydrated for that fact.

`metric_demand: {task_keys: [], ticket_keys: []}` names at most 200 identities,
including any caller overscan, in one batch. Empty demand means no metrics.
The backend adds **zero overscan**: only exact demanded keys enter receipt reads,
decoding, duration and usage aggregation. Unrequested `agent_stats`,
`work_duration` and `active_execution` are null, meaning **not requested**, never
zero, unavailable measurement coverage, or Live. Demanded values use the same
canonical receipts, partial coverage, invocation identity and final precedence
as full reads. `projection`, `scope_complete`, `metric_scope="demand"` and echoed `metric_demand` describe
that distinction explicitly; compact mode preserves the complete UI projection.
UI consumers own a measured viewport allowance within the 200-identity cap,
coalescing Board/filter/completed-display or selected Graph demand at the shared
reader. Hiding a column or selecting Graph removes its Board metric keys.

A selected UI graph requires `task_key` and reads that task directly, without
hydrating unrelated task JSON. It retains lightweight ticket hierarchy,
dependencies, counts and safe external link navigation; graph node data contains
record identity references instead of a second copy of context/evidence or card
metrics. Task/ticket summaries omit primary instructions, context and evidence;
full focused inspection remains the owner of those fields. A current full
focused graph may supply the detail dialog's primary records directly when its
project/task/revision covers the current index and requested revision. Summary
graphs, foreign scope and older revisions require a full detail read. Secondary
context/results/history panes retain their existing reads and hierarchy.

The existing project/global timeline stream accepts `ui_demand`, JSON encoding
`{"projects":{"1":{"task_keys":["core-tracker"],"ticket_keys":[]}}}`.
Composite project/key identity and a combined 200-identity cap apply. Project
streams reject foreign project demand; missing/foreign tasks or tickets reject
before streaming. UI frames retain complete lightweight selected scope and
revision/dirty facts, but metrics only for explicit demand. Each frame is a
current replacement (`replace=true`), including cleared demand and hidden
entities' null metrics. Global scope includes active available projects, with
per-project revisions; the project store remains display-name/deletion truth.
Admission rejects unavailable or foreign demand. Once admitted, a global stream
reconciles its frozen demand with the current active/available projects: archive,
cleanup or deletion removes that project's metrics and transient executions from
the next complete replacement, while surviving status events keep their durable
cursor. A scope change itself triggers a transient replacement without advancing
that cursor. Reconnecting performs strict admission again.
Omitting `ui_demand` preserves legacy unscoped and task-scoped feed semantics,
durable timeline cursors, and transient usage-frame identity. This option does
not change stream execution-thread or polling ownership.
`ui_demand` and legacy `task_key` cannot be combined: the shared UI transport
keeps complete project/global discovery and expresses selected-view demand only
through explicit metric keys.

Storage is normalized and not Vue Flow-specific. `tracker.get` returns an
optional graph projection so the UI can compose Vue Flow without rediscovering
relationships:

```json
{
  "graph": {
    "nodes": [],
    "edges": [],
    "warnings": [],
    "layout_hints": {
      "direction": "LR",
      "group_by": "task"
    }
  }
}
```

The mechanical mapping is:

- task -> task/group node
- ticket -> ticket node
- task/ticket relationship -> containment
- ticket dependency -> dependency edge
- StackOS/external links -> provenance metadata or link edges
