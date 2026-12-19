---
id: stackos-operations-schedules
status: active
type: guide
domain: operations
applies_to:
  - stackos/operations/project_setup.py
  - ui/src/views/project-detail/SchedulesTab.vue
tags: [schedules, automation]
---

# Project folders and scheduled work

Use the [operation registry](./operations.md#discover-operations) to inspect
the [schedule contracts](../stackos/operations/project_setup.py). Check
[timer and admission tests](../tests/integration/test_jobs/test_workflow_schedules.py)
and [console tests](../ui/src/views/project-detail/SchedulesTab.spec.ts)
when changing scheduling behavior.

## Project workflow schedules

Project folder setup has one owner: `Project.primary_workspace_binding_id`.
Folder-backed bootstrap records its chosen binding; connecting task worktrees or
starting sessions does not change it. Existing projects deliberately remain
unselected after migration. Setup selects an existing same-project directory
binding from `workspace.listBindings` through the local-admin `project.update`
patch `{"primary_workspace_binding_id": <binding_id>}`. This does not rebind a
workspace or grant filesystem access. `project.get` returns that exact
`project_dir`, `project_folder_status` (`ready`, `directoryless`, `missing`,
`unavailable`, or `conflict`) and an actionable `project_folder_issue` when local
files cannot be used. No selected primary with no directory bindings means a
supported directoryless project; an unselected existing directory or a stale
primary reference needs explicit setup. Unavailable roots and cross-project
conflicts fail closed without selecting a newer worktree. Reads and retries do
not repair data or change a session binding.

`schedule.list`, `schedule.set`, `schedule.toggle`, `schedule.remove` and
`schedule.runs` share `ScheduledJobRepository` through MCP, registered REST
operations, the project schedule REST URLs and `stackos ops call`.
ID-based mutations require the matching project; a foreign job is missing
before any effect. Writes retain their existing local-admin setup boundary.
Compact responses retain identity/state and repair context; use raw to read back
the concrete goal, supplied inputs and native execution configuration.

`schedule.set` replaces configuration under a stable project `kind` key.
It accepts `name`, `goal` (instructions), five-field `cron_expr`, IANA
`timezone`, `enabled` and an optional existing workflow `template_key`.
`inputs_json` retains supplied context, including migrated workflow inputs.
The main agent resolves concrete workflow inputs, method and roles; schedule
setup does not validate business input completion or require role mappings.

The actual launch folder always comes from project setup. Optional
`execution_json.host_key` constrains the shared main-agent preference resolver
used by setup. New occurrences inherit saved `delivery.main_agent` model,
reasoning, provider and profile choices supported by the selected host. Host
selection falls through the saved main-agent host, project delivery host, then
Codex. An explicit different schedule host clears incompatible inherited launch
choices. Delivery/reviewer instructions, source refs and model pins are never
inherited. Admitted occurrences retain their native selection after preference
changes; a later occurrence resolves current preferences. An explicit Codex
`mcp_config_ref` uses the shared
validated task-local route contract. The retained optional
`execution_json.project_dir` only fences a saved legacy folder: if it differs
from project setup, enabling fails until the operator confirms the configured
folder and saves without the old fence. It cannot select a different target.

Schedules default to disabled and incomplete inert drafts are permitted.
Supplied shape, cron/timezone, workflow reference and no-secret rules still
validate. Enabling checks name, goal, timezone, the canonical project folder,
workflow existence when selected and native host capability/readiness.
It creates no request, plan or task. Raw secrets are rejected even in drafts;
opaque credential refs and exact secret markers retain their normal rules.
Cron uses APScheduler: numeric weekdays run Monday (`0`) through Sunday (`6`);
named weekdays such as `mon` avoid ambiguity. Next-fire times are UTC.

Migration `0042_schedule_main_thread` moves existing active setup once:
goal/instructions are recovered from saved inputs, all input context and
schedule identity/history remain, and role/step dispatch settings are removed.
Missing goal/folder or an explicitly different saved folder disables the
schedule with an actionable setup issue. It never rewrites admitted or
historical request/plan/native snapshots. New occurrences use only the main
thread path; historical plans remain readable and can still prevent overlap.

Electron main holds the authenticated REST-only `desktop.availability` stream
at `/api/v1/desktop/availability`. Browser tokens, MCP and CLI cannot advertise
presence. Quit, suspend or disconnect removes future timers while admitted work
continues. Reconnection arms future instants only. The existing memory scheduler
uses exact next cron instants, one-second jitter tolerance, and generation/config
guards; edits/removal are checked again at native process spawn. No missed ticks
are replayed.
The one-second jitter window gates request admission. Once admitted, native
preparation may take longer; generation, configuration, presence and project-folder
checks still fence registration and spawn.

Each eligible instant creates and claims one existing AgentRequest under
`schedule:<id>:<due-UTC-ISO8601>`, then calls shared
`host_mcp.service.run_agent` once with request ownership. Its domain-neutral
bootstrap carries project/request identity, goal, context and optional workflow
reference. It tells the main agent to read current repository/project and
effective workflow guidance and use ordinary tools and approvals. The scheduler
never creates, starts, claims or advances a workflow plan, and never calls
`startDelivery`. Explicit task delivery remains available for deliberately
selected tracked work.

The native service retains actual session, process lifetime, terminal result
and measured counters in the request, renewing only the exact owner's lease.
The controller interprets `status`, `summary` and optional `run_plan_id`.
A real returned plan is same-project validated before linking; prompt-only
results have null plan/task/run refs. Success resolves only with canonical
successful native evidence. Failed launches/crashes remain failed with
diagnostics; blocked or unobserved exits remain unresolved for explicit
inspection. Existing occurrence keys never retry. Unresolved requests prevent
overlap even with no plan, an expired lease or an interrupted last-request
pointer write; linked unfinished real plans/tasks also prevent overlap.
No fallback runner or automatic resume/replay exists.

`schedule.remove` deletes configuration and reconciles its timer, returning
`{project_id, job_id, removed}`. It does not cancel admitted work or delete
history. Schedule IDs are never reused (`0037_schedule_id_nonreuse`).
Every mutation reaches the daemon's `schedule_reconcile(project_id, job_id)`
seam after commit.

`schedule.runs` pages scheduled requests first (limit 1–200, descending
request-ID cursor `after_id`, optional `schedule_id`). Safe output retains
schedule name/ID snapshots after rename/removal, request status, actual native
identity/session, outcome/summary/error, timestamps/duration and measured usage,
plus optional real workflow/run/task links. Historical workflow-only records
retain their canonical task status, usage and recorded `work_duration` projection
(also exposed as nullable `duration_seconds`). Native rows retain their own
process duration, separately from linked task work time. Main-thread usage does not add
linked child-task totals. Missing usage remains unknown. Claim/run tokens,
prompts, launch snapshots and arbitrary request metadata are never projected.
Skipped ticks create no row; there is no second occurrence or usage ledger.

For example, save an inert prompt draft with
`stackos ops call schedule.set --input automation.json`:

```json
{
  "project_id": 1,
  "kind": "weekly-review",
  "name": "Weekly review",
  "goal": "Review project context and report useful updates.",
  "cron_expr": "0 9 * * mon",
  "timezone": "America/Los_Angeles",
  "enabled": false
}
```

Add `template_key` for a workflow hint. Normal grants and approvals apply to
any work the main agent chooses; enabled configuration alone is not evidence
of desktop availability.
