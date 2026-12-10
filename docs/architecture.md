# StackOS Architecture

StackOS is a storage, execution, and audit layer for agent-operated tools. It is
not a strategy engine. Agents make decisions; StackOS provides durable project
state, plugin catalogs, auth boundaries, run plans, and tool execution.

This document implements the Product Contract in
[`product-direction.md`](./product-direction.md). Read that direction before
introducing or relocating a product abstraction.

## Core Principles

1. **Agent-owned decisions**: workflow judgment, campaign structure, content
   strategy, vendor selection, and next actions live with the agent.
2. **Static tools**: tools expose configuration, validation, execution, and
   persistence. They do not encode business strategy.
3. **Separated secret boundaries**: provider credentials stay in the daemon
   process. Authorized non-auth payload strings enter once through write-only
   `secret.set` and remain symbolic until connector dispatch.
4. **Generic product surface**: core UI/API/MCP/CLI render templates, run
   plans, resources, artifacts, auth, actions, and operations. Domain UX comes
   from plugin config.
5. **Project memory by filters**: context retrieval is explicit and bounded, so
   agents can learn from history without flooding the prompt.

## Layers

### Project

The project is the top-level operating context. It owns plugin enablement,
credential accounts, resources, artifacts, run history, context snapshots,
learnings, experiments, decisions, and encrypted payload transit values.

### Plugin

Plugins package domain behavior as metadata:

- capabilities
- providers
- resources
- actions
- workflow templates
- UI navigation contributions

Engineering, SEO, media buying, GTM, and utilities should all fit this shape.

### Workflow Template

A workflow template is reusable setup for work. It can define:

- goal and domain
- input schema
- instructions and constraints
- context requirements with filters and field selection
- capability/action requirements
- approval gates
- default steps
- expected outputs and quality checks

Templates should be generic enough for agents to adapt in a project while still
giving them a strong starting structure.

### Run Plan

A run plan is a specific execution instance. It has concrete inputs, steps,
statuses, scoped tool grants, outputs, approval state, and audit records. Run
plans can be created from templates or authored directly by an agent.

### Direct Action

A direct action is a single explicit action call that does not need a workflow
template or run plan. In MCP sessions it is executed through `toolbox.call` for
`action.run`; it still resolves credentials inside the daemon, returns raw
redacted provider output for retry-safe agent follow-up, and writes an
`action_calls` audit row.

### Action Call

An action call is one validated tool invocation. It records input, output,
provider, credential reference, status, errors, and cost metadata. External
credentials resolve inside the daemon.

### Operation

An operation is the protocol-neutral callable contract above repositories and
below adapters. It defines input/output schemas, handler, surface policy,
grant policy, examples, and agent-facing guidance once. MCP tools, generic REST
operation calls, and CLI `ops` commands are adapters over the same operation
spec.

### Explicit ExecutionContext, Fail-Closed Sessions, and Bounded Logging

`stackos/execution_context.py` owns the immutable `ExecutionContext` (`ctx`)
pairing a bounded correlation ID (`trace_id`) with verified caller/worker
authority (`ExecutionActor`: `verified_user`, `local_runtime`,
`standalone_admin`, or `system_worker`), surface, optional `Session`, and
narrowed `project_id`/`run_id` scope. Correlation never grants authority.

- **Pure ASGI correlation**: `RequestIdMiddleware` (`stackos/api/errors.py`)
  validates inbound `X-Trace-Id` then `X-Request-Id` (1..128 safe ASCII chars)
  or mints a UUID4, keeps `request_id_var` bound across the full ASGI call
  including `StreamingResponse`/SSE iteration, writes `X-Request-Id` and
  `X-Trace-Id` outbound, and resets in `finally` on completion, error, or
  cancellation.
- **Fail-closed server engines**: `make_settings_engine` stamps server-role
  SQLAlchemy engines with `environment_id`. Every `Session(server_engine)`
  inherits `server_environment_id` and fails closed inside
  `stackos/repositories/project_access.py` unless bound to a verified
  environment-matching `UserPrincipal` or an explicit `system_worker`
  `ExecutionContext` for environment-scoped maintenance (`reap_stale`,
  `reconcile_running_calls`, `mark_interrupted_connected_deliveries`).
  Background durable-action and schedule workers re-verify project ownership
  and bind `ExecutionContext.for_verified_user` before resolving credentials or
  executing work; server schedules without a verified owned `connection_id`
  log `schedule.launch.denied` and fail closed without falling back to
  standalone host execution.
- **Cross-process correlation and safe events**: `OutboundWorker` binds a
  per-exchange `ExecutionContext.for_system(..., process_role="runtime",
  purpose="outbound_worker", surface="worker")` and forwards `trace_id` on
  `localRuntime.poll` / `localRuntime.report`; `ServerSession` forwards safe,
  non-secret `X-Request-Id` / `X-Trace-Id` headers upstream. `stackos/logging.py`
  projects active `request_id`, `trace_id`, `actor_kind`, `environment_id`,
  `user_id`, `connection_id`, `project_id`, `run_id`, and `surface` into JSONL
  logs (attaching nothing outside active contexts) while excluding credentials,
  raw payloads, and raw exception strings.

## Optional Task Delivery

`tracker.startDelivery` hands an independently prepared tracker task to the
existing daemon scheduler. Its generic dependency scan traverses all remaining
ready work without workflow phase-name routing. Ordinary tickets use delivery
and independent exact-candidate review; valid scoped ordinary rejections permit
up to three repair passes after the initial delivery, using the same native
delivery/review sessions and a separate descendant source commit for each pass.
Explicit requeue preserves the consumed repair count and historical sessions;
integration-origin corrections follow the existing
[repair-budget contract](task-tracker.md#automated-task-delivery). Workflow mirrors
execute frozen contracts through existing selected roles after accepted children;
RunPlanRepository alone records mirror/plan/run lifecycle. Child approval never
substitutes for integration proof.

Assigned automatic verifiers/reviewers may use existing tracker operations for
scoped corrections on owning tickets, preserving failed proof, merged context,
sessions, attempts and consumed repair allowance. After checks and other affected
actions finish, `tracker.reopen` at the earliest affected bound gate is the final
mutation, followed immediately by a truthful `repair` return. The runner validates
the native result, retains superseded observations and rescans persisted state;
it alone resumes original sessions. Fresh correction outranks historical approval,
and corrected source requires independent exact descendant review. Unsupported
or no-progress repair and actual execution errors stop; agents never self-accept,
claim/record steps or dispatch. See the
[bounded correction contract](task-tracker.md#agent-owned-automatic-corrections).

Task metadata holds the selected harness, project directory, named project-agent
instruction packets, and execution progress. Canonical tracker briefs,
dependencies, evidence, and completion rollup remain the work-state owners.
There is no additional table or scheduler. The initial memory job continues
after the submitting process exits but does not resume after a daemon restart.
For the internal decomposition across `stackos/delivery/` (`capacity`,
`worktree`, `connected`, `managed_upgrade`, `roles`) and the `stackos/task_delivery.py`
orchestration facade, see [`stackos/delivery/AGENTS.md`](../stackos/delivery/AGENTS.md).

`stackos.host_mcp` owns the shared internal `run_agent` entry point through the
same host registry and capability catalog used by Overview. Harness/model choices
come from project defaults in `TaskTracker.config_json.delivery` and role-merged
task overrides, frozen at handoff. The planner supplies adapted instructions, so
launch requires no particular agent-file layout. Defaults are configured through
local-admin REST-only `tracker.configureDelivery`; reviewed adoption is manual
per project, preserves other settings and proves a fresh snapshot/prompt. Source
edits do not update saved instructions, installed runtimes or frozen jobs. No
synchronizer or cross-project rollout exists. Main retains scope admission and
final claims; terminal-managed delivery keeps its sole-writer contract.

## Request-Owned Native Execution

Managed project Setup/Update uses the normal run-plan/task-delivery path through
`core.project-setup`. Its protected setup request is an admission/source record,
not a native owner; actual sessions, usage, queueing and recovery belong to the
tracked task. Existing external-session setup reporting and historical native
request evidence remain valid under their original owners. They are not backfilled
or silently converted into managed tasks.

`host_mcp.service.run_agent` accepts either project/task/ticket attribution or
project/request attribution, exclusively. Request-only execution uses
`AgentRequestExecution` with a daemon-held claim token and session factory; it
creates no tracker records or run plan. The service records the actual admitted
launch options and caller context in `AgentRequest.metadata_json.native_execution`
through `AgentRequestRepository` before invoking the native adapter. Claim tokens
are never part of that snapshot. Missing ownership or failed admission prevents
native launch.

The existing active invocation registry owns live thread identity, process control
and counters. The repository retains the thread ID when the native host first
announces it, so a later daemon crash does not erase that identity.
`active_request_execution(project_id, request_id)` reads that
transient lifetime. Request counters are excluded from task/ticket provisional
statistics. The existing five-second collector verifies the exact registered
owner and renews its repository lease only near expiry. Renewal and native exit
share the launch lock, acquired before the registry lock; a collector observation
cannot become stale between its ownership check and renewal. A live renewal
failure records cancellation before completion, with process stopping outside the
locks. Cancellation and exit fence renewal and late session callbacks. An admitted
request cannot be reclaimed, released or prepared by a different runner even after
its lease expires; an interrupted occurrence remains unresolved for explicit
inspection, with no replay.

At native exit the service persists one final native result, identity, measured
usage and bounded samples through the same repository owner before retiring the
registry snapshot. `AgentRequestRepository.execution_evidence` copies registry
observation before reading SQL, covering the native-exit handoff without reporting
a finished process as live; committed final evidence wins over an older copy.
Counters come from the adapter, never the agent's result body;
repeated checkpoints replace the invocation contribution. The controller still
interprets the domain result and calls the existing request `complete` operation.
Resolution requires successful native terminal evidence; cancellation, missing
identity or an unobserved exit cannot become success. Failed work can be explicitly
completed as failed with the original claim. A persistence failure propagates and
leaves the request unresolved rather than reporting success.

Request cancellation returns only the exact project/request's managed handles for
the caller to stop. Daemon shutdown stops owned request processes and retains the
registry until their final handoff. Project cleanup's existing native-invocation
blocker also covers these calls. No second process registry or polling loop exists.

## Server and Connected-Computer Placement

The consolidated local client/server foundation shares the existing operation,
repository and native execution owners. See the
[current feature placement map](server-placement.md) for supported flows, missing
connected adaptations and proposed ownership of features added since that
foundation. It distinguishes source support from hosted deployment and installed
proof; standalone operation remains available under the product contract.

## Native Desktop Schedule Admission

Electron main owns one authenticated availability stream through
`desktop/src/service.js`, independently of BrowserWindow and notifications.
The REST-only `desktop.availability` operation declares the dedicated POST
stream at `/api/v1/desktop/availability`; browser console tokens, MCP and CLI
cannot advertise native presence. Suspend and Quit close the connection;
resume/start and transport reconnection open a new one. No presence field,
heartbeat, lease, or occurrence replay is persisted.

For a selected server, Electron holds the same endpoint on the runtime-only
local service with its private disk token. That service forwards only the
streams to the selected server using each retained binding's own credential.
One physical local presence request notices added/removed bindings while keeping
healthy upstream streams. Its cleanup owns only its request's streams; one
binding's failure does not retire a sibling or a newer request. Server
streams apply only to schedules selecting that connection ID; a browser user
session cannot open them. The current invocation exchange also checks fresh
computer polling, authorization and unresolved work at admission.

`LocalConnectionStore` remains the sole local binding metadata owner. It retains
one validated versioned collection at `connection.json`, with legacy singleton
read compatibility, exact conjunctive selectors and serialized atomic mutations.
The existing runtime transport retains independent client/worker/native-runner
lifetimes pinned to each connection. Removal fences new launches without
signaling an active job. Pending results and individual-job stop observations
stay with their original invocation/attempt and credential; there is no new
dispatcher, scheduler, process registry or per-binding native MCP configuration.

`WorkflowScheduleRuntime` holds each current connection's opaque identity in daemon
memory and uses the existing APScheduler memory jobstore. One stable job ID per
schedule carries its exact next cron instant in a date trigger with one-second
misfire tolerance. Execution or misfire rearms strictly after the current time.
Losing availability removes only these workflow timers. Superseded callbacks,
late firings and old stream cleanup cannot admit work or clear newer presence.
Schedule mutations reconcile the affected timer; admission re-reads the current
enabled configuration and fences edits even during asynchronous preflight.

The occurrence-launch consumer receives `(row, due_utc, admit)`. It must call
`admit()` after any awaited readiness checks, immediately before creating work,
without an intervening await. Each occurrence creates and claims one AgentRequest
and calls the shared native host service once for a project main-agent thread.
The one-second due-time window applies through initial request admission only.
Native registration and spawn retain the admitted generation/configuration and
project-folder fences without expiring valid work during native preparation.
Goal and optional workflow are context for that agent, which reads current project
and effective workflow guidance and decides how to use ordinary tools/approvals.
The scheduler does not create or advance plans or dispatch task-delivery roles.
Project setup owns the folder; only host_key inherits from explicit schedule,
project delivery defaults, then the native default. Specialist instructions/model
pins do not become main-agent settings. Request-first history includes actual
native results/usage with optional same-project real plan links, without tokens
or launch snapshots. Unresolved requests and linked unfinished plans prevent
overlap independently of leases; blocked/crashed work is never silently retried.

## Data Model

Core StackOS tables include:

- `projects`
- `plugins`, `project_plugins`
- `capabilities`, `providers`, `actions`, `action_versions`, `action_calls`
- `auth_providers`, `credential_accounts`, `credentials`,
  `credential_scopes`, `credential_usage_events`, `credential_refresh_events`
- `payload_secrets`
- `patterns` (installation-wide, without `project_id`)
- `resources`, `resource_records`
- `artifacts`
- `workflow_templates`, `workflow_template_versions`,
  `project_workflow_templates`
- `run_plans`, `run_plan_steps`
- `runs`, `run_steps`, `run_step_calls`
- `context_snapshots`, `context_index_entries`
- `learnings`, `experiments`, `experiment_variants`,
  `experiment_observations`, `decisions`
- `approval_requests`
- `agent_requests`

Plugin tables may exist for first-party domains when they provide durable
domain resources. Those tables are plugin-owned and should not drive core UI
or MCP design.

`PatternRepository` owns the shared local Patterns catalog in the existing
database. It stores a stable ID/key, title, summary, Markdown body, freeform tags,
timestamps and optimistic revision. Project resources remain project-scoped;
patterns are not resources under a hidden project. Whole-database backup and
recovery preserve them, and project cleanup leaves them intact. The migration
creates an empty table. Trusted package assets carry stable bundled IDs and a
version; the production bundle may be empty. After migration, each daemon startup
invokes one refresh in this same repository. List/detail reads never refresh.
The repository hashes normalized title, summary, tags and exact Markdown body,
excluding key, timestamps and provenance. It stores the current content hash and
last-applied shipped hash/version; only a matching baseline permits an atomic
revision-checked replacement. A skipped customization retains its entire record
and prior baseline. Ordinary saves update the content hash through the same
revision boundary and cannot set trusted fields. Keys/titles never confer bundled
identity; collisions are preserved with bounded counts. Explicit bundled deletion
removes the content and retains only its ID in `pattern_deletions`. Package removal
does not remove local entries. Content and markers survive whole-DB recovery and
project deletion. There is no merge, reset or history subsystem.
The additive catalog migrations resume after partial SQLite DDL or a lost revision
stamp without rebuilding records or resetting ID high-water marks. Legacy
create-all recovery stamps the pre-catalog baseline and runs those same migrations
before claiming head, including when an older catalog table already exists.
The public-key unique index is recovered independently of table creation;
revision `0046_pattern_key_index` also repairs already-stamped older catalogs by
adding only that missing index, preserving records and identity high-water.
`pattern.list/get/upsert/delete` are registered once and use the existing MCP,
generic HTTP, CLI and browser-safe operation adapters. Lists select summary
columns only; detail loads the body. No semantic content validation or automatic
project application occurs.

## MCP And Permissions

MCP is an adapter, not the core callable abstraction. New callables should be
registered as StackOS operations when they need MCP, REST, or CLI exposure. The
operation registry emits agent-readable docs through `/api/v1/operations` and
`stackos ops describe`, and MCP tool schemas are generated from the same
specs when the MCP surface is enabled.

The daemon uses Python MCP SDK 2 and serves both protocol eras on the same
stateless Streamable HTTP endpoint: self-contained `2026-07-28` requests use
`server/discover` plus per-request metadata and routing headers, while legacy
clients may still negotiate revisions through `2025-11-25` with `initialize`.
The stdio bridge derives modern routing headers from each request and preserves
the same workspace scope and tool visibility rules in both eras.

The agent-facing MCP bridge surface is intentionally small:

- discovery: the current workspace/project, plugin, catalog, capability,
  provider, resources, artifacts, and project memory
- bootstrap/setup: workspace binding, budgets, schedules, safe auth
  status/test, write-only payload secret ingress, workflow-template discovery,
  and run-plan creation/start
- direct execution: `action.run` through `toolbox.call` for one explicit action
  with compact response-file paths plus `schema_ref`/`schema_operation` for
  external-provider output by default
- workflow execution: run-plan controller tools, `action.execute`, resource and
  artifact writes, memory writes, and run audit tools
- memory: context, learnings, experiments, decisions

The bridge supports a protected workspace session or a global session with
explicit projects per call. Normal `workspace.startSession` creates or reuses
the chosen directory's binding; the bridge injects its `project_id` and refuses
scope changes. A first startup with an existing `workspace_alias` establishes
the same protection for a named workspace. Diagnostic resolve results never
change established scope.

For unbound ambient hints, initialize/tools-list only resolve read-only. The
agent declares known global intent on its first successful startup with
`global_session=true` and an optional selected `project_id`; no project or
directory binding is created. Every subsequent global project-scoped call
requires an explicit positive existing ID, including direct browser operations
and run-aware `toolbox.describe`. Named bootstrap/connect remains available
for intentional setup, but returned project IDs never become session defaults.
An explicit StackOS root or existing binding cannot be downgraded to global.
`CLAUDE_PROJECT_DIR` and cwd are ambient hints, not proof of folder selection.

The bridge verifies project scope before refreshing run authority and discards
usable cached authority after failed or mismatched refresh. Current controller,
plan, and step grants govern workflow writes; direct read/audit target IDs keep
their existing operation semantics. Provider JSON remains opaque. Project
selection grants no filesystem access, credentials, or action permission.
Broad admin mutations remain daemon/admin capabilities.

Project IDs use SQLite AUTOINCREMENT from migration
`0033_project_id_nonreuse`. A selection confirmed after migration cannot point
to a future replacement after deletion. Older numeric-only references require
explicit reselection: migration cannot repair an ID already reused before it
ran. See [the setup path](agent-operating-model.md#setup-path) for agent calls.

Bootstrap/setup calls are intentionally available before a run token exists so
an agent can set up the current project and create the first run plan. They are
not a workflow execution path. Project-memory writes (`learning.create`,
`experiment.*`, `decision.record`), generic resource/artifact mutations, and
`action.execute` require a started run plan with a running step and an explicit
tool grant.

Provider operations are modeled as plugin actions. Agents use
`toolbox.call` for `action.describe`, `action.validate`, and `action.run` on
one explicit action, or for step-granted `action.execute` during workflow
steps. The daemon calls the separate `stackos-connectors` Python package for
provider transport and protocol handling. StackOS owns credential resolution,
permissions, budgets, references, artifacts and audit around those calls.
Provider implementations are not registered as provider-specific MCP tools.

## Auth Flow

1. A provider declares an auth type and scopes.
2. A local operator creates a reusable global Account through `account.start`
   or the local credential ingestion path and gives it a human-readable name.
3. StackOS encrypts tokens and keys in Account backing storage; Account
   identity and safe lifecycle state remain global.
4. Projects create explicit Connections by attaching selected Accounts. An
   Account may be attached to multiple projects without duplicating secrets.
5. Agents query `account.list`, `connection.list`, and `account.test` through
   `toolbox.call` for sanitized state.
6. Tools resolve an exact attached `credential_ref` at execution time. Project
   communication profiles and webhook ingress remain project-bound and carry
   that exact Account ref.
7. Every use writes credential usage metadata.

No API key or OAuth token should appear in prompts, run-plan inputs, action
arguments, UI JSON, or MCP responses.

## UI Architecture

The desktop UI is a calm, agent-first operations console: humans observe,
approve, troubleshoot, and own setup; agents do the work. The primary surfaces
are goal-oriented — project Home (ticket state, connections, and workflows),
Attention (what needs a human), Work (the tracker), and Activity (the project
story). Configure links directly to Connections, Automation, Spend, and Plugins.
The picker sits directly above project navigation. A separate App footer holds
Overview (the root portfolio and local system status), Accounts, and Backups.
The backup route remains `/setup`; there is no project Setup page. See
[`ui-redesign-direction.md`](./ui-redesign-direction.md) for the direction.

Underneath, those surfaces still render generic StackOS primitives:

- project readiness and the durable event timeline
- run / run plan detail
- plugin catalog
- workflow template detail
- generic resource record pages
- artifact preview
- provider/auth status
- action-call audit ledger
- context and learning views

The raw audit/registry tables live in a demoted Developer area, not the
primary lanes. Plugin nav points to generic renderers with plugin/resource
keys. New domains should not require bespoke top-level pages unless a
specialized editor is clearly justified.

### Project Finance files

The Finance console is a bounded presentation decision for the operator's
project-finance inspection and correction needs. Generic resource tables cannot
show invoice-versus-payment evidence, exact-money period comparisons, or a
revision-bound correction preview over the existing project file. Artifact
previews can display a saved report but cannot provide that live inspection and
correction flow. Moving the financial master into generic resource rows would
introduce a competing ledger. Those alternatives do not meet this operator
outcome, so the existing console presents the plugin's read models and explicit
writer operations using shared UI primitives.

This decision does not make a specialized page the default for a workflow or
plugin. Future domains start with generic plugin/resource/artifact surfaces;
another specialized presentation requires its own demonstrated gap, rejected
native alternatives and explicit product decision. Finance method, financial
query validation and analysis envelopes remain Finance-owned. The core owns
project scope, generic human ingress, request persistence, dispatch, replay,
permissions and audit. No domain presentation may add hidden business decisions
or a second agent/model runtime. A general plugin-page extension framework is
not needed to repair or justify this existing bounded surface.

Finance contributes one registered local console, reachable at
`/projects/:id/finance`, with Overview, Expenses & income and Reports. The plugin
owns reporting method, typed metadata and external helpers; the existing operation
registry/auth/dispatcher, generic request lifecycle and shared UI primitives own
transport and authority. There is no financial database/resource ledger or
arbitrary file connector. One plugin-owned `finance.json` and retained originals
under `data/projects/<project-id>/finance/` remain authoritative. The permanent ID
isolates projects; renames preserve the location. Safe project-local incarnation
metadata fences stale requests, and generic encrypted backups cover the entire
managed project subtree automatically.

Bounded human corrections delegate to the canonical file writer under current
project/root/generation authority, preview and revision/hash. Generic request
creation does not execute a model: an actual available host runs the plugin's
`finance.management-review` and independent report/result review. Findings and
readable report bytes stay in that project's Finance files; StackOS retains safe completion
refs/status. See [the finance contract](../plugins/finance/references/local-workspace-contract.md#local-management-console).

Browser chat retains generic inbound-human identity and bounded-content guards.
Its Finance analysis metadata is delegated to the registered Finance operation
owner: operation calls and analysis intake share the same query-field contract,
and the packaged helper validates periods and reporting scope. Nonempty private
search text is rejected before request persistence. The same guard runs before
generic replay, so an earlier successful key cannot bypass current validation.

## Delivery Invariants

- A new domain starts as a plugin manifest plus templates and actions.
- A new external service starts as a provider, auth type, action definitions,
  and a daemon-side wrapper.
- A new callable operation starts as one operation spec with schemas, examples,
  surface policy, grant policy, and agent guidance.
- A new workflow starts as a template and run-plan tests.
- UI surfaces use shared primitives and declared authority. Finance's local
  console renders bounded project-file read models; the plugin's canonical file
  writer owns the master. Other runtime views render generic StackOS data.
- Removed flows must be deleted from routes, MCP registration, bridge exposure,
  tests, docs, install assets, and generated API types.
