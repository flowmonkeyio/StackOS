# StackOS Desktop Product and Experience Direction

Status: canonical product contract for the desktop redesign

Use the [page layout map](./ui-page-layout-map.md) for current navigation,
route ownership and first-screen hierarchy. The [console design guide](../ui/src/design/DESIGN.md)
and [component inventory](./ui-component-inventory.md) cover implementation.
The current layout replaces the early frames, screen studies and usability audit.

This document defines what the StackOS desktop app is, what it is not, which
actors own each action, the user flows the app must support, and the boundaries
that each implementation change must preserve.

It supersedes the earlier website-led redesign direction. That direction
incorrectly treated StackOS as an AI assistant that could receive a user request
and perform work. Current delivery follows the actor boundaries below and the
tracked scope of the change, not the state of that earlier implementation.

Authoritative foundations:

- [`architecture.md`](./architecture.md): StackOS is storage, execution, and
  audit for agent-operated tools; it is not a strategy engine.
- [`agent-operating-model.md`](./agent-operating-model.md): an agent is the
  MCP/tool consumer; the agent decides what should happen.
- [`product-direction.md`](./product-direction.md): humans set up, approve,
  inspect, and repair; agents execute.
- [`ui-design-system.md`](./ui-design-system.md): the product UI is calm,
  dense, predictable, observer-first, and operational rather than promotional.

## 1. Product constitution

StackOS is a local operating layer used by AI models, agents, automations, and
scripts through MCP, REST, or CLI. It provides:

- project-scoped durable state;
- plugin, capability, provider, workflow, and operation catalogs;
- daemon-held credentials and safe credential references;
- workflow templates, concrete run plans, scoped grants, and approvals;
- tracker tasks, tickets, dependencies, and evidence;
- explicit provider action execution;
- resources, artifacts, decisions, learnings, and context;
- complete redacted audit history;
- local lifecycle, MCP registration, readiness, and repair.

StackOS can validate, persist, resolve credentials for, and execute an explicit
call. It does not reason, choose strategy, invent a plan, select the next action,
or initiate business work on its own.

The desktop app is the human console for this runtime. It makes agent behavior
legible and manageable. It does not replace the agent.

The control loop is:

```text
human intent in an AI host
-> AI model or agent decides what to do
-> agent calls StackOS through MCP
-> StackOS validates, persists, executes explicit calls, and audits
-> desktop shows state to the human
-> human sets up, approves, inspects, or repairs when required
-> agent continues through MCP
```

### Non-negotiable language rule

The desktop must never imply:

- “Ask StackOS to do something.”
- “StackOS created your plan.”
- “StackOS is working on your request.”
- “Start a workflow” when the click would turn the human into the workflow
  operator.
- “AI assistant,” “chat,” or other language that assigns agency to StackOS.

Correct subjects are explicit:

- “Your agent created a run plan.”
- “This run is waiting for your approval.”
- “Claude Code is connected through MCP.”
- “The daemon executed this action using credential ref …”
- “Open your AI tool to request new work.”

## 2. Actors and responsibilities

| Actor | Owns | Does not own |
| --- | --- | --- |
| Human in a supported agent host | Business intent, judgment, risk decisions, outcome review | StackOS operation sequencing |
| AI model or agent | Strategy, workflow selection, run-plan authorship, tracker lifecycle, next actions, provider payloads | Secrets or daemon state internals |
| Agent host | Conversation, project files, host-local skills/agents, filesystem tools | StackOS project scope or credential custody |
| StackOS MCP bridge | Workspace resolution, project scoping, compact tool routing | Strategy or cross-project choice |
| StackOS daemon | Validation, persistence, grants, credential resolution, explicit execution, audit | Autonomous business decisions |
| Desktop app | Local-admin setup, readiness, observation, approvals, recovery, audit | General workflow execution or agent replacement |
| Provider connector | One validated external operation | Workflow judgment |

## 3. Desktop mutation boundary

The default UI posture is read-first and observer-first.

### Desktop-owned writes

These are valid because they are local administration, human policy, or
lifecycle responsibilities:

- create or connect the first deliberate project/workspace;
- create and edit local project notes, move them, send them to trash and
  restore them through the project-scoped note operations. A draft grants no
  workflow authority. Export saves a standalone Markdown copy;
- mark a message read or archive it for the project in
  [Library → Inbox](./project-inbox.md). Opening a message leaves its state unchanged.
- maintain shared Patterns through the installation catalog. Keep a project
  note scoped to its project. The [agent write rules](./project-notes.md)
  still apply to tools used by agents.
- connect, test, refresh, or revoke provider credentials;
- configure static communication profiles, surfaces, targets, routes, and
  ingress when the UI is the approved local-admin surface;
- approve, deny, reject, or cancel where the operation contract explicitly
  requires a human decision;
- configure budgets, schedules, notification preferences, and other explicit
  policy when registered as local-admin operations;
- install, repair, restart, update, back up, restore, or uninstall StackOS;
- repair MCP registration for supported agent hosts;
- retry a lifecycle or credential diagnostic owned by the human side.

### Finance local console exception

Finance has a bounded human console exception: explicitly select/revoke an
existing private external root and modes, preview a sourced local correction,
then commit through the registered external writer with current authority and
revision/hash. Overview, Expenses & income and Reports use shared UI primitives
and one source snapshot. This does not authorize provider mutations, financial
adoption, run lifecycle control or a separate financial master. Private originals
and source-bound reports preserve their coverage/currentness; unknown revenue
does not become zero. Clear search text and apply filters before sending a safe
analysis request. An actual capable host plus independent control reviewer must
produce the externally published result; the UI reports waiting/blocked/stale
states rather than executing a model. See
[the operator flow](../plugins/finance/README.md#manage-finance-in-the-local-console).

### Agent-owned writes

These must remain in the MCP/operation path unless a separately reviewed
operator override exists:

- choose or adapt a workflow;
- create, validate, start, claim, or record a run plan;
- create and update normal tracker tasks and tickets;
- decide the next step or business strategy;
- execute provider actions;
- create resources, artifacts, decisions, learnings, experiments, or evidence;
- retry or alter agent execution logic.

### Required audit before delivery

Classify each UI mutation by its authorized owner before delivery. The task
drawer no longer calls `tracker.updateTask`. Keep lifecycle changes with
the agent or run-plan controller. Generic transport grants no write authority.

### Audited implementation boundary

Use these decisions alongside the [UI write controls](../ui/src/read-only-ui.spec.ts)
and [daemon authorization](../stackos/api/operations.py). Check the actual
operation and grant policy for each additional exception.

| Surface | Owner | Decision |
| --- | --- | --- |
| Rename, reorder or permanently delete a project | Local administrator | Require catalog scope and explicit deletion confirmation |
| Task priority, order and placement | Human operator | Follow [Board write limits](task-tracker.md#board-priority-and-order-writes). Placement cannot start delivery. |
| Delivery capacity and role configuration | Local administrator | Keep project settings separate from task status and runtime control. |
| First deliberate project creation | Local administrator | Keep as the bounded first-use exception |
| Provider credential store/edit, authorization start, test, and revoke | Local administrator | Keep under Connections/Setup |
| Communication profile upsert | Local administrator | Keep as static communication setup |
| Ingress configure, refresh, and sync | Local administrator | Keep as connectivity setup and repair |
| Tracker task status mutation | Agent or run-plan controller | Removed from the task drawer |
| Task description and additional input | Human operator | `tracker.updateTaskContent` only: description edit and appended input, with revision and conflict protection |
| Project Notes | Project operator | Edit managed Markdown and recover trashed notes through [Library](./project-notes.md) |
| Project Inbox | Project operator | Read messages and explicitly mark them read or archive them. Sending belongs to the agent tools. |
| Shared Patterns | Installation operator | Edit reusable guidance through [Patterns](./operations.md#shared-patterns) |
| Tracker, run, request, catalog, and execution-context reads | Observer | Keep read-only |

`ui/src/read-only-ui.spec.ts` keeps raw writes centralized in the project/auth
stores and generic operation client. The daemon then authorizes operation calls
from the operation registry. Reads follow `read_only`. Inbox reads and
reviewed local setup and human content writes also require `browser_safe=True`
on their REST surfaces. For task content, title, goal, lifecycle,
ownership, dependencies, run bindings and evidence remain read-only. Editing
a description or appending input leaves execution and acknowledgement unchanged.

## 4. People and their management jobs

### First-time owner

Needs StackOS installed, the daemon healthy, an AI host registered through MCP,
a real project bound, and only the credentials needed by current agent work.

### Business operator

Needs to see what agents are doing, what requires a decision, what failed, what
finished, and where the result is, without understanding internal schemas.

### Team lead

Needs cross-project health, active work, risk, approvals, ownership, cost, and
recent outcomes.

### Technical operator

Needs exact run plans, steps, grants, credential refs, action calls, inputs,
redacted outputs, artifacts, events, and diagnostics.

### Agent-assisted user

Starts work in an AI host. Opens the desktop only to set up a missing
prerequisite, approve or inspect a consequential action, monitor progress,
repair infrastructure, or review evidence.

## 5. Correct end-to-end user flows

Each flow identifies the initiating actor, the desktop job, and the source of
truth. Empty, partial, error, recovery, and deep-link states are required.
These are acceptance scenarios. Check the [route map](./ui-page-layout-map.md)
for available views. Approval notifications, human requests and action
inspection below express required outcomes wherever supported. Route
availability and signed-off coverage must be verified separately.

### F1. Install and first launch

```text
human opens StackOS.app
-> branded operational splash
-> initialize or verify local state
-> start or connect to daemon
-> verify database, launchd, bundled assets, and browser runtime
-> register supported MCP agent clients
-> open lightweight readiness / project selection
```

The splash reports lifecycle phases. It must not resemble an AI thinking or
chat state. Failure explains the problem and offers the canonical repair path,
not raw JSON.

Source of truth: desktop lifecycle service and structured doctor/readiness
results.

### F2. Register an AI host

```text
Check host status in Home or Doctor
-> healthy, missing, stale, unsupported, or restart-required
-> repair registration when StackOS owns it
-> verify the saved stdio MCP bridge command and runtime
-> explain host restart when required
```

This is neutral connectivity. StackOS does not install global domain behavior
or pretend to own the host’s filesystem/project guidance.

Check [Home host status](../ui/src/views/home/useHomeAgentHostStatuses.ts)
against the [host lifecycle service](../stackos/host_mcp/service.py) and
[Doctor](setup.md#health-checks). Registration and headless execution are
separate capabilities.

### F3. Connect or resolve a project

```text
agent calls workspace.startSession from a real workspace
-> daemon reuses or creates a deliberate binding
-> desktop portfolio shows the project and bound workspace
```

For a deliberate folderless session, follow the [workspace selection rules](agent-instructions.md#workspace-and-project-selection).
Start with `workspace.startSession(global_session=true)`, optionally naming
the chosen project. Use `project.list` for discovery. Pass the existing
project ID on each scoped call. Named connection or explicit bootstrap
does not set a default or switch a bound session.

The desktop must not silently bind `Resources`, `Contents`, `MacOS`,
`StackOS.app`, `/`, or another app-internal folder as a project.

Source of truth: daemon-owned workspace bindings and project metadata.

### F4. Connect a provider requested by an agent

```text
agent selects a workflow or action
-> readiness.check returns one scoped missing provider
-> agent gives human the exact Connections link
-> desktop explains why the provider is needed
-> human connects and tests the account
-> desktop shows safe account/ref/status only
-> human returns to the AI host
-> agent rechecks readiness and continues
```

The desktop does not ask users to connect every possible provider. It does not
send secrets back to the agent.

Source of truth: auth provider contracts, credential-account state, scoped
readiness, and auth test diagnostics.

### F5. Agent starts workflow work

```text
human asks the AI host for multi-step work
-> agent resolves a workflow template and project guidance
-> agent checks readiness and adapts required presets
-> agent validates, creates, and starts a run plan through MCP
-> workflow steps mirror into tracker state
-> task state is visible in Home and Work
```

Desktop role: observe the concrete state, explain it, and link to technical
truth. There is no desktop request composer and no generic “Start workflow”
button.

Source of truth: workflow template/version, run plan, run, tracker, grants, and
audit.

### F6. Agent performs a direct action

```text
human asks the AI host for one explicit action
-> agent describes/checks readiness for the action
-> agent confirms intent and calls action.run through MCP
-> daemon resolves credential and executes
-> action call and cost/audit records appear in desktop
```

Desktop role: show what happened, the target, safe credential ref, result,
idempotency/retry status, and any repair guidance.

Source of truth: action spec/version and action-call audit row.

### F7. Inspect recorded work

```text
Home active-task list
-> selected task graph in Work
-> see goal, source agent/host when known, current step, elapsed time,
   blockers, approvals, grants, and recent evidence
-> open run / tracker / action detail for technical depth
```

The UI must say “the agent” or name the host/actor when known. It must not say
“StackOS is doing …”.

Source of truth: tracker, run plans, runs, steps, approval requests, links, and
evidence records. Human summaries may join durable relationships but must not
invent intent or outcomes. A persisted running run or registered MCP host is
not proof that an agent is currently working. Home opens on All and keeps
in-progress and failed tasks visible, including stopped and queued work. Live requires an
actual current invocation and a healthy shared feed. Rows preserve canonical
task totals and current/Last execution; Work and audit provide technical depth.

### F8. Human approval or rejection

```text
agent reaches an approval gate or high-risk action
-> durable approval request and notification where enabled
-> authorized decision surface opens the exact context
-> human sees requested action, reason, scope, target, risk, and consequence
-> approve or deny through the registered approval operation
-> agent observes the decision and continues or stops
```

Source of truth: approval request, policy/grant snapshot, related run step, and
decision audit.

### F9. Agent request or question

```text
agent creates a request for human input
-> present the question with its request context, separately from failures
-> human reads full context and responds through the supported channel/path
-> request status changes durably
-> agent resumes through its host/session
```

Source of truth: agent request and related project/run/tracker refs.

### F10. Failure and repair

```text
run, credential, action, daemon, or MCP registration fails
-> show the affected record and any applicable alert
-> desktop classifies ownership:
   human setup / lifecycle repair OR agent execution repair
-> show exact evidence and safe next action
-> correct actor performs repair
-> original state remains auditable
```

The desktop may repair daemon, registration, credentials, or static setup. It
must not silently rewrite an agent plan or retry an external side effect without
the operation contract and human intent permitting it.

### F11. Completed work, result, and evidence

```text
agent completes work
-> record terminal task state and notify when eligible
-> inspect task results in Work
-> human opens outputs, artifacts, decisions, affected resources, action calls,
   cost, and verification evidence
-> technical audit remains one click away
```

Source of truth: terminal run/tracker state, resource/artifact links, action
calls, decisions, and completion evidence. The UI does not synthesize a success
claim that is absent from durable evidence.

### F12. Browse what agents can use

```text
Plugins and workflow details, or agent contract discovery
-> inspect the selected plugin, workflow, operation or preset
-> availability, required provider, readiness, grants, example request,
   expected outputs, and contract detail
-> open exact setup surface OR copy/open a starter request in the AI host
```

This is discovery and inspection. It is not a second workflow engine. Labels
are “Available to agents,” “Setup required,” “Inspect contract,” and “Open in
AI host,” not “StackOS will do this.”

### F13. Multi-project supervision

```text
root portfolio
-> projects with binding, readiness, active work, attention, and last outcome
-> select a project
-> project-scoped Home
```

System health is global and compact unless it blocks entry. Project activity
and readiness must never leak across project scope.

### F14. Update, repair, backup, and uninstall

```text
desktop reports update or lifecycle issue
-> explain impact and preserved state
-> optional backup before risk
-> update or repair: reconcile registrations, restart, verify health and Doctor
-> return to prior project context
```

For [uninstall](setup.md#uninstall), verify that managed wiring is gone.
Do not restart or re-register. Preserve the database and user state unless
destructive cleanup is explicit. Test the [two removal paths](lifecycle-smoke-verification.md#uninstall)
independently. For update and repair, check the [installer flow](desktop-distribution.md#installer-flow)
and [upgrade requirements](upgrade.md#what-happens-during-upgrade).

## 6. Information architecture

The primary project navigation answers four high-frequency human
questions:

1. **Home** — What tasks are in progress, what usage was recorded, and what
   tools are connected?
2. **Work** — What work have agents created, what is active or blocked, and
   where are the results?
3. **Automations** — What recurring work is configured and what ran?
4. **Library** — What information, files, notes and messages belong to this project?

The project picker sits immediately above project navigation. The masthead
holds Overview, Accounts, Backups and Patterns in an App group, available
without a project. Overview opens the workspace dashboard with AI tools,
active tasks, delivery activity and Usage. The [route map](./ui-page-layout-map.md#route-and-wrapper-ownership)
owns project selection, global destinations and their URLs.

**Setup** contains Connections, Spend, Agents and Plugins. On desktop,
**Enabled plugins** starts open and links directly to enabled domain pages.
Operators can collapse the group. Keep the chooser and footer in view while
long lists scroll. On narrow windows **Project pages** has its own search
and disclosure. Finance stays after Library even before enablement. Its
landing page owns setup. The Plugins catalog offers inspection. Domain pages
expose their workflows, Library content and contextual workflow details.

Work shows task results and history contextually. Finance inspects the original
analysis request at its origin, including pending/failed requests without a
tracker task. The old global inspection/catalog/data pages and agent-defaults
form are removed without aliases. Shared APIs and source records remain agent
accessible. There is no Settings, Diagnostics or Advanced category replacement.
Runtime and host status belongs to App Overview; integration availability
belongs to Plugins. The [route map](./ui-page-layout-map.md) is the current
human-route contract; earlier journey sketches below are historical rationale,
not authorization to restore removed destinations.

## 7. Screen contracts

| Surface | Primary inspection question | Valid human actions |
| --- | --- | --- |
| Overview | Is the local runtime ready, and what work is in progress across projects? | Open task graphs, inspect existing Usage and connected tools, refresh host status; lifecycle repair in the desktop app |
| Home | What work is in progress in this project? | Open task graphs, inspect existing Usage and connected tools, manage connections |
| Work | What agent-created work exists and what state is it in? | Inspect, filter, navigate; explicit operator override only if authorized |
| Automations | What recurring work is configured? | Inspect/edit schedules and inspect their recorded runs |
| Library | What information, files, notes and messages belong to this project? | Inspect records and files by typed identity. Write, search, export and recover project notes. Review incoming messages. |
| Patterns | Which guidance can be reused across projects? | Find, read, add, edit and delete shared recommendations. |
| Backups | Is this installation and its enrolled data covered? | Inspect coverage and configure automatic backups through local-admin controls |
| Accounts | Which saved accounts are available across projects? | Set up, test, manage and revoke an account |
| Connections | Which services and messaging accounts can this project use? | Add, attach, manage, detach and repair connections |
| Agent clients | Which MCP hosts are registered and healthy? | Repair StackOS-owned registration, explain restart |
| Agents | Which native project definitions are available? | Add/edit actual sources and explicitly adopt saved defaults |
| Plugins/domains | Which enabled domain/workflow or integration is available? | Inspect domain pages, workflow details and integration readiness |
| System | Is the local runtime healthy? | Install, doctor, restart, repair, update, backup, uninstall |

Every page should answer one inspection question in its first viewport. Use
master/detail for large inspectable collections. Keep metrics compact and do not
push the list or selected object below promotional content.

On a wide dashboard, Current work, AI tool connections and Delivery activity
share the first row. Active tasks spans the full dashboard. Keep Task queues
with the work controls as the layout narrows. Project Home places setup and
update choices in the work summary. Usage and Connected tools follow.

Lead each task row with its full title. Group priority, the project on
Overview, the task number and any Automated label below it. Keep delivery
warnings visible. Show ticket completion as a continuous bar with the exact
fraction. Preserve lifetime usage, current or last execution and work time.
Selecting a task opens its graph directly.

In Graph, switch tasks from the selected title. Show the full selected
ticket title, its prerequisites and the work it unlocks. Keep the camera
steady while the operator reads details or returns to the graph.

Accounts and Connections use one card per matching service. A local
switcher keeps large account lists compact. Search reaches every matching
account. Switching the displayed account leaves defaults and project
attachments unchanged. Show connection status and the latest test separately.
Keep Test in global Accounts and allow inspection from either directory.

Task lifetime figures and membership remain independent of aggregate Usage's
date, grouping and global Active/Archived/All project controls. Global active
reads remain local-admin-only. A blocker remains a separate work condition,
not a new lifecycle status. Detailed action history stays on its audit surface.

Local service summarizes runtime health beside Projects in the rail footer.
Select the status or open Local service in Project pages or Help for the inspector
with runtime facts, Refresh, Restart, Run doctor and Install or repair. In a
browser, authenticated status remains available and the desktop-only lifecycle
buttons are visibly disabled with an explanation. The browser never invokes
unavailable native handlers.

Project rows show tracked work and ticket counts. Connection status comes from
attached Accounts, and configured workflows from project extensions, not the
available template catalog. Empty and failed reads stay distinguishable.

## 8. Visual and interaction direction

The website and app share the StackOS name and mark. The desktop console
prioritizes scanning operational data, choosing the right scope and reading
results. Follow the [console design guide](../ui/src/design/DESIGN.md) and
[current semantic tokens](../ui/src/design/colors_and_type.css).

- Use Inter for interface copy, tabular figures for changing metrics and JetBrains Mono for technical identifiers.
- Size controls for legibility, keyboard focus and pointer access. Standard medium text buttons start at 38px and fields at 39px.
- Use quiet borders, soft neutral panels and the shared radius scale. Give menus and dialogs distinct elevation.
- Use ink for selected navigation and primary actions. Keep coral for focus and labeled data series. Reserve semantic status colors for real state.
- Keep labels, statuses, timestamps, sources and selections visible in both themes. Support reduced motion, visible focus, zoom and WCAG AA contrast.
- Use compact page headers and metric groups. Keep decorative backgrounds, marketing headlines and promotional workflow cards away from operational data.

Use the same five stacked stones with the angled orange stone second from
the bottom on the Mac app icon, console header, favicon and recovery screens.
Keep the larger splash artwork centered through the transition from native
startup to the console.

### Splash contract

Show the current startup or repair phase beneath StackOS. Use the shared
launch styles at normal and Retina scale. The native track follows actual
milestones. Keep its final fill steady while the console waits for the local
service. A direct browser visit shows an indeterminate track. Announce the
phase and respect reduced motion. Open the requested screen or last valid
project when ready. On failure, show the recovery action in place of the
loading artwork.

## 9. Human-facing read models

New projections are justified only when they join durable StackOS truth for
more than one consumer. They must not invent strategy, intent, or outcomes.

Potential generic reads:

- project supervision summary: binding, readiness, active runs, attention, last
  terminal outcome;
- attention list: approvals, agent requests, blocked/failed runs, credential and
  lifecycle problems with exact refs;
- work queue: tracker tasks/tickets joined to run plans/runs and terminal
  evidence;
- activity timeline: existing events grouped only where provenance remains
  complete;
- agent-client readiness: supported host registration and restart/repair state;
- scoped setup/readiness: missing provider, plugin, client, or lifecycle
  prerequisite for a known workflow/action.

Each projection must be:

- operation-backed and domain-neutral;
- read-only unless its operation explicitly represents a human admin decision;
- project-scoped;
- safe-ref only;
- available through allowed adapters consistently;
- tested for missing, partial, stale, error, and large-history states;
- traceable to source objects.

Do not use page-specific client fan-out to infer critical meaning when a shared
read model is required. Do not add a projection merely to rename internal state
or create a marketing story.

## 10. Delivery re-entry and cleanup

Use [tracked engineering delivery](../plugins/engineering/workflows/tracked-delivery.yaml) for scoped
UI changes. Review the affected actor boundaries, flows and registered mutations
against this contract; preserve unrelated operator changes. Correct only the
identified implementation slice and retain verification evidence in the tracker.
The historical rejected redesign is not a standing instruction to reset the
worktree, repeat its rollout waves or pause unrelated work.

## 11. Verification contract

### Product-boundary proof

- No screen addresses StackOS as an AI actor.
- No primary UI control creates/starts agent work without an explicitly reviewed
  operator contract.
- Every mutation is classified as local admin, human approval/policy, lifecycle,
  or agent-owned.
- The existing restricted-write test is extended to cover operation names and
  view-level intent, not only raw HTTP verbs.

### Flow proof

- Verify F1-F14 for happy, empty, partial, error, recovery and deep-link cases.
  On project changes, retain applicable view modes, clear stale object IDs
  and verify data is fetched for the destination. Preserve partial results,
  failed decision context, actor identity and credential-safe diagnostics.
- First launch proves MCP client registration and real workspace binding.
- Provider setup proves credentials stay daemon-side and the agent can resume.
- Workflow and direct-action flows start in an AI host and appear in desktop
  only after durable StackOS state exists.
- Approval and failure flows prove the correct actor owns the next action.
- Results prove traceability to artifacts, action calls, decisions, and
  completion evidence.

### Visual and accessibility proof

- 1280x800 and 1440x900 operational desktop captures;
- compact-window behavior without hiding labels or state;
- keyboard navigation, visible focus, screen-reader names, reduced motion,
  zoom, and WCAG AA contrast;
- first-viewport main-object review for every route;
- normal and Retina splash/startup capture;
- no promotional composition inside operational pages.

### Engineering proof

- UI build and complete unit/component suite;
- focused operation/repository tests for new read models;
- browser route and deep-link smoke;
- desktop doctor and focused lifecycle tests;
- packaged unsigned development build;
- install/repair smoke and manual restart from the installed app before desktop
  signoff;
- tracker graph with no detached implementation or verification branch;
- docs, implementation, tracker status, and evidence agree.

## 12. Definition of done

The redesign is complete only when:

- a first-time user can install StackOS, understand its relationship to their AI
  host, connect a real project, and repair MCP registration without developer
  vocabulary;
- a returning operator can identify active agent work, human attention, setup
  problems, recent outcomes, and runtime health within seconds;
- the desktop never presents StackOS as the agent;
- agents remain the owners of strategy, run-plan execution, tracker lifecycle,
  and provider action intent;
- humans can safely set up, approve, inspect, and repair;
- technical operators retain complete generic audit and registry access;
- the product UI is visually aligned with the StackOS identity while remaining
  dense and operational rather than promotional;
- splash, startup, failure, notifications, deep links, update, repair, and
  installed-app lifecycle feel like one product;
- all required tests and packaged evidence pass;
- the tracker tells the same story as the code and this document.
