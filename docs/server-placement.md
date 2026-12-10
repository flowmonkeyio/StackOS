# Server and connected-computer responsibilities

Source baseline: `74d140a8c82f7effd2063bbaa886741980720d4a`, consolidating
workflow 796 with current main. The reviewed work is retained on the separate
`codex/server-consolidated-796` branch; it is not present in main's current tree.
This is the current capability map and proposed
placement for an explicitly selected server installation. It does not claim
hosted deployment or complete feature parity. Update it with affected deliveries.

The [product contract](product-direction.md#product-contract) remains canonical:
standalone use stays available, agents make operating decisions, and operations,
repositories and plugin owners remain shared. Provider credentials may move to
server custody only through an explicit managed-custody choice. Native harness
login credentials and repository access stay on the connected computer.

## Allocation

The selected computer serves its packaged catalogue during temporary upstream
outage, including cold start with an existing valid folder binding. Its finite
local-readiness probe checks local custody without contacting the server;
`configured` is not execution authorization. Default health, Doctor and native
execution retain current server checks. See [runtime readiness](setup.md) for
the transport/502/503/504 boundary and preserved binding/report recovery.

| Responsibility | Proposed location | Existing owner |
| --- | --- | --- |
| Projects, private ownership, templates, extensions, resources, runs, tickets, receipts and audit | Server, for projects deliberately created or moved there | Existing repositories, operation registry and grant checks |
| Delivery sequencing, independent review, schedule admission and request state | Server | `task_delivery`, `WorkflowScheduleRuntime`, run-plan and request repositories |
| Native agent launch/resume/stop, harness accounts, subscriptions, model discovery, Git and adapted guidance files | Connected computer | `host_mcp`, project-agent/file owners and local runtime transport |
| Provider HTTP actions and private generated files | Server when the Account is explicitly placed in server custody | Auth repository, action executor, connectors and managed file owner |
| Browser process, persistent profile, local-only tools and repository files | Connected computer | Existing browser and native execution owners |
| Screens, approvals, status and recovery controls | Browser or desktop rendering the selected environment | Same operations and state; native desktop integrations remain local |

```mermaid
flowchart LR
  UI[Server browser] --> Server[Selected StackOS server]
  Desktop[Local desktop renderer] --> Catalogue[Finite local auth and catalogue adapter]
  Catalogue --> Server
  Server --> State[Private state, receipts and files]
  Server --> Actions[Authorized provider actions]
  Runtime[Connected computer] -->|Authenticated outbound transport| Server
  Runtime --> Native[Native harnesses and browser]
  Native --> Repo[Repository and local guidance]
```

The transport moves explicit invocations, observations and results. It does not
create another scheduler, reviewer, project database or business controller.
An offline computer prevents work that needs that computer; it need not prevent
browsing server state or independently authorized server actions.

## Current feature coverage

“Supported” means source implementation with relevant automated proof, not a
signed-off installed or publicly hosted product. Denied operations need their
actual owner and consumer adapted; widening an allowlist is insufficient.

| Area | Current behavior and remaining gap | Source owners |
| --- | --- | --- |
| Sign-in and private projects | Desktop uses a local packaged sign-in/catalogue with shared native session custody (`CatalogueRoot.vue`, including browser handoff links for Forgot password? and Create an account plus a toast host) and explicit owned-project selection into Desktop Work and Automations. Entry never auto-selects or mounts the full shell. Server-browser project creation (`ProjectCreateDialog` via `stores/projects.ts` -> `project.create` from Overview and `ProjectSwitcher`) and list/read are supported; `ProjectSwitcher` hides unadapted rename/move/delete controls (`project.update/delete/reorder`) in server mode so they cannot emit `403`. Adapt owner-aware updates and cleanup before admitting them. Projects start fresh; signup does not adopt local projects. Hosted identity/origin configuration and installed onboarding remain unverified. | [Auth](../stackos/auth.py), [local adapter](../stackos/local_runtime/catalogue.py), [project access](../stackos/repositories/project_access.py), [project UI](../ui/src/stores/projects.ts), [ProjectCreateDialog](../ui/src/components/ProjectCreateDialog.vue), [ProjectSwitcher](../ui/src/components/ProjectSwitcher.vue), [setup](setup.md#browser-and-desktop-server-sign-in) |
| Database and durable state | Private PostgreSQL schema, migrations, per-owner `Project.slug` & `order_index` scoping (`0055_project_owner_slug_and_order_scope`, per-owner `pg_advisory_xact_lock`), `UserSessionRepository` with configurable short-TTL principal verification caching (`auth_verify_cache_ttl_seconds`, default `0.0`), dialect-aware `PatternRepository` inserts, tenant-guarded repositories, typed JSON readers and current statistics queries are integrated. Runtime processes have no application database. Standalone SQLite remains separate. | [Database](../stackos/db/connection.py), [slug/order migration](../stackos/db/migrations/versions/0055_project_owner_slug_and_order_scope.py), [user sessions](../stackos/repositories/user_sessions.py), [JSON expressions](../stackos/db/json_expressions.py) |
| Overview and Project Home | Owned project summaries and project statistics are implemented. Server Overview (`HomeView.vue`) lists owned projects with `ProjectCreateDialog` (`New project` / `Create project`) and hides global charts (`AgentActivitySection` / `useAgentStats`), machine diagnostics (`HomeSystemStatusCard`), `ActiveTaskList`, and `DeliveryCapacityControl`. Project Home (`HomeConsoleView.vue`) displays `ComputerConnection` and gates out unadapted `projectSetup.get` (`useProjectSetup`), `ActiveTaskList`, `DeliveryCapacityControl`, and `ProjectSetupLaunchDialog` for zero-`403` rendering in server mode. `App.vue` also exposes a mobile Overview link (`/`). Unadapted `tracker.activeTasks*`, delivery-capacity, and `projectSetup.*` operations stay disabled in server mode until their owners are adapted. | [Home](../ui/src/views/HomeView.vue), [Project Home](../ui/src/views/HomeConsoleView.vue), [active tasks](../ui/src/composables/useActiveTasks.ts), [operation admission](../stackos/repositories/project_access.py) |
| Work, delivery and independent review | Browser `auth.mode === 'server'` and Desktop `catalogueMode` share connected-computer Work controls (`useServerWorkControls`, `useConnectedComputers`, `TrackerConnectedDeliverySection`): manual task creation (`tracker.createTask`, refreshing the board on uncertain timeout/5xx rather than auto-retrying with a new key), explicit computer selection from `localRuntime.list` (zero silent default computer), connected delivery start (`tracker.startDelivery`, supporting optional inline Codex `delivery_agent` and `review_agent` name/instructions entry via `allowsInlineDeliveryAgents` for fresh ordinary tasks in both browser server mode and `catalogueMode` without `source_ref`, preserving reviewed 422 diagnostics), ordinary connected delivery stop via confirmed `tracker.rejectTask` (30s timeout, omitting caller `actor`, refusing workflow tasks, and refreshing canonical state on `409` unconfirmed termination), workflow run abort (`runPlan.abort`, omitting `actor` and local-console wording in server mode and resetting shared abort state on auth change), explicit uncertain-outcome reconciliation (`localRuntime.reconcile` passing explicit `invocation_id`, `confirmed_stopped: true`, and non-empty `outcome_note`), and 401/403/404 private-state retirement. Both server browser and Desktop hide `DeliveryCapacityControl` and `useTrackerExecutionContexts` / Task context (`executionContext.*`). Desktop catalogue additionally renders the Work board in interactive `catalogueMode` as a manual-refresh UI task-index snapshot (`metric_demand.ticket_keys: []`), with bounded Board mutations (`tracker.updateTaskPriority`, `tracker.reorderTask`, `tracker.placeTask`), pointer/keyboard card selection emitting `openTask` (never Graph navigation) into a focused full `tracker.get` read (`projection: 'full'`, `task_index_only: false`, `include_graph: false`) with H2 content editing (`tracker.updateTaskContent`), ticket receipt drilldown (`?detail=...&ticket=...`), task results (`tracker.taskResults`) with CSRF-authenticated Blob artifact download/preview (`ArtifactRenderer`, deferring Blob object-URL revocation so Electron/Chromium finishes reading downloads before cleanup), and task history (`tracker.taskActivity`), while keeping Graph mode (`include_graph: true`), SSE streams, shared usage-cache merges, `/api/v1/resources` schema lookups, and `localStorage`/`sessionStorage` board-filter persistence disabled (routes admit only `{}`, `{detail}`, or `{detail, ticket}` without `#hash`). Server-only Create Task and Connected Delivery/Reconcile controls stay strictly gated out of standalone mode. Late reads and mutations retire on task/project/session changes; transient outages mark retained snapshots stale. The existing controller separately dispatches connected delivery/review and retains receipts, measured usage and ordinary retry history. Context-edit/capacity controls are not admitted remotely. Unknown outcomes require explicit reconciliation, never automatic replay. | [Delivery](../stackos/task_delivery.py), [exchange](../stackos/local_runtime/exchange.py), [host service](../stackos/host_mcp/service.py), [tracker operations](../stackos/operations/tracker/specs.py), [Work UI](../ui/src/views/TaskTrackerView.vue), [connected computers](../ui/src/composables/useConnectedComputers.ts) |
| Recovery and maintenance continuation | Connected ordinary Git retry is covered. Archive candidates and archive candidate reconciliation refuse connected use before server archive/Git access. A returned unsupported archive result retains its failed receipt and stops without accepting a candidate or consuming another repair. Local archive validation and retained review recovery remain supported. Evidence-only candidate recovery, reviewer replacement and reporting-only continuation also explicitly refuse unsupported connected use. Server/runtime upgrade and account-switch continuation parity require work at existing owners. | [Delivery](../stackos/task_delivery.py), [runtime lifecycle](../stackos/cli/local_commands.py), [upgrade contract](upgrade.md) |
| Project Setup/Update | Use the same tracked setup workflow on the server, with adaptation, native proof and file writes on the computer. Current `projectSetup.*` operations and launch UI are not adapted to this route; `HomeConsoleView.vue` gates `useProjectSetup` and launch controls out of server mode so they do not issue denied calls. Do not introduce a background setup controller. | [Setup repository](../stackos/repositories/project_setup.py), [setup operations](../stackos/operations/project_setup.py), [setup UI](../ui/src/views/project-setup/useProjectSetup.ts) |
| Agent settings and guidance | Durable selections belong with the project; exact host files and native capabilities belong with its computer. `tracker.configureDelivery` and `projectAgent.*` still depend on local administration/filesystem context; server navigation (`nav.ts`, `App.vue`) hides the `Agents` item (`/projects/:id/agents`) in server mode. Server role selection does not complete this flow. | [Project agents](../stackos/operations/project_agents.py), [navigation](../ui/src/lib/stackos/nav.ts), [project guidance](agent-operating-model.md#canonical-project-guidance-consumption), [agent presets](agent-presets.md) |
| Multiple repositories and harnesses | One runtime retains multiple explicit project/folder bindings for one origin/environment/owner in the existing private connection file. Exact selectors, binding-pinned independent workers, targeted disconnect, exact browser health and per-binding presence preserve siblings. Connected native execution remains Codex-only; standalone hosts do not establish connected support. Source support is separate from final payload/native proof and installed activation. | [Connection](../stackos/local_runtime/connection.py), [native adapter](../stackos/local_runtime/native.py), [worker](../stackos/local_runtime/worker.py) |
| Harness accounts, quotas and model catalogs | Native credentials, account selection, CLI installation and process restart stay on the computer. Server Overview omits these local probes. Remote observations/controls and model selection still need explicit computer routing; do not upload harness homes or login files. | [Host layer](../stackos/host_mcp/), [Overview](../ui/src/views/HomeView.vue), [host setup](setup.md) |
| Provider Accounts and Connections | Private server Accounts and project attachments have adapted APIs. Credential custody is explicit, not migration of existing secrets. `ConnectionsView.vue` in server mode exposes only `Services` and `Computers` (`useConnectedComputers` / `ComputerConnection`), hides unadapted messaging/ingress/diagnostics tabs (`Bots`, `Channels`, `Destinations`, `Handoff rules`, `Connectivity`, `Diagnostics`) without issuing `communication.*` or `ingressEndpoint.*` reads, and uses server-custody copy instead of local-daemon copy. Server navigation still hides global Accounts; machine-bound auth methods need separate placement. | [Account access](../stackos/auth_providers/repository/access.py), [credentials](../stackos/auth_providers/repository/credentials.py), [auth API](../stackos/api/auth_providers.py), [Connections UI](../ui/src/views/ConnectionsView.vue), [auth guidance](auth-providers.md) |
| Connectors and provider actions, including ElevenLabs | The same manifests, connector package and action executor run HTTP calls with admitted Accounts and grants. Current media, Slack, Telegram and durable-file consumers enforce project file custody. Native dependencies and unavailable local input files still need their real execution target. | [Action executor](../stackos/actions/repository/execution.py), [shared files](../stackos/actions/media_artifacts.py), [ElevenLabs](../stackos/actions/elevenlabs.py), [action contract](action-executor.md) |
| Resources, artifacts, context, learnings and decisions | Admitted operations store private project truth on the server; host adaptations remain local materializations of approved guidance. Catalog mutation/admin operations are not all admitted; read support does not imply every edit path works. | [Operation admission](../stackos/repositories/project_access.py), [resources](../stackos/repositories/resources.py), [context](../stackos/context/repository/queries.py), [run grants](../stackos/workflows/run_plan_grants.py) |
| Plugins, workflows and presets | Shared definitions ship with the deployed package and synchronize safely across threads and PostgreSQL processes (`_builtin_sync_lock` + `pg_advisory_xact_lock`). Server-mode project plugin activation (`plugin.enable`, `plugin.disable`) is adapted for direct verified project owners via `POST /api/v1/operations/{plugin.enable,plugin.disable}/call` (server browser REST and CLI `ServerSession`, never MCP, run tokens, local-runtime tokens, or legacy `/api/v1/projects/{id}/plugins/{slug}/{enable,disable}` routes). Verified-user `plugin.enable` rejects any `config_json` key (`403`/`-32007` fail-closed) and preserves pre-existing `config_json` on enable/disable; standalone daemon-admin retains `config_json` authority. Direct opt-out `plugin.disable` on default-enabled plugins (such as `utils`) writes an explicit disabled row governing downstream `AuthRepository` and `ActionRepository` seams, while strict opt-in `finance` retains `409 ConflictError` when disabled without an existing row. Exact project-scoped catalog REST `GET`/`HEAD` reads (`/api/v1/plugins`, `/api/v1/plugins/{slug}`, `/api/v1/catalog`, `/api/v1/catalog/{slug}`, `/api/v1/capabilities`, `/api/v1/providers`, `/api/v1/actions`, `/api/v1/actions/{key}`) require a single owned `project_id`, and default compact `plugin.list` retains `enabled_for_project`. On `/projects/{id}/plugins`, `PluginsView.vue` and `PluginDirectoryCard.vue` expose server-mode enable/disable controls via `stores/plugins.ts` (`setPluginEnabled` -> `plugin.enable` / `plugin.disable` without `config_json`, refusing `core` disable and reconciling on success or `409`), while standalone mode keeps `/projects/{id}/plugins` read-only (`ui/src/read-only-ui.spec.ts`) and Desktop Catalogue (`CatalogueRoot.vue`) still omits plugin controls. `J-patterns` (`pattern.*`), Node I (remaining setup/catalog mutations), and Node K (`finance.*`) remain separate slices; local setup still must consume the same source identity without a second catalog. | [Registry](../stackos/operations/registry.py), [PluginRepository](../stackos/repositories/plugins.py), [plugin API](../stackos/api/plugins.py), [Plugins UI](../ui/src/views/PluginsView.vue), [permissions](../stackos/mcp/permissions.py), [project admission](../stackos/repositories/project_access.py), [setup contract](workflow-templates.md#agent-workflow-setup-lifecycle) |
| Finance | Proposed server placement covers private records, originals, reports and request state; native analysis executes locally. Server-mode `plugin.enable`/`plugin.disable` for `finance` (without `config_json`) and the `FinanceConsole._project` enablement seam are adapted for direct verified owners, while `finance.status/query/report.render` and Finance request/chat operations remain unadapted (Node K, `403`). When `finance.status` returns `403` without a `finance_code` in `auth.mode === 'server'`, `FinanceView.vue` renders an informational server-unsupported callout instead of a local-storage error alert. Node K (`finance.status`) is still required before Finance data views and the in-view Enable Finance CTA become reachable on `/projects/{id}/finance`. Preserve the plugin/file owner. | [Finance operations](../stackos/operations/finance.py), [managed files](../stackos/plugins/builtin_finance.py), [Finance UI](../ui/src/views/FinanceView.vue), [Finance contract](../plugins/finance/references/local-workspace-contract.md) |
| Schedules | Browser `auth.mode === 'server'` and Desktop `catalogueMode` share Automations with explicit connected-computer selection (`ScheduleEditor.vue` via `useConnectedComputers` -> `localRuntime.list`, omitting local folder selection in server mode and requiring an explicit authorized connection ID when enabled, without a default or inferred replacement). Existing list/editor/toggle/confirmed removal and bounded, manually refreshed Runs use server operations. Server timing/request admission and computer execution retain their existing owners; future changes preserve dispatched work. Desktop catalogue additionally omits usage streams, abort and graph controls. Standalone retains its local folder selector and controls. | [Schedule runtime](../stackos/jobs/workflow_schedules.py), [editor](../ui/src/views/project-detail/ScheduleEditor.vue), [connected computers](../ui/src/composables/useConnectedComputers.ts), [availability](architecture.md#native-desktop-schedule-admission) |
| Communications and public ingress | Provider-neutral state, webhook verification and authorized sends should live with the server. `communication.*` is not owner-adapted; server auth does not inherit legacy public webhook exemptions. Native Telegram auth is refused for server-owned Accounts, and daemon startup needs explicit placement. HTTP file tests do not prove a functioning server Telegram account. | [Communications contract](integration-contracts/communications.md), [credentials](../stackos/auth_providers/repository/credentials.py), [startup](../stackos/server.py), [auth middleware](../stackos/auth.py) |
| Notifications | Task facts belong with the server; presentation belongs with clients. Server desktop mode skips the local notification controller/IPC. Adapt the existing cursor/deduplication owner rather than adding another queue. | [Desktop main](../desktop/src/main.js), [notifications](../desktop/src/notifications.js), [tracker changes](../stackos/repositories/tracker/notification_changes.py) |
| Patterns | Bundled recommendations are shared package content. Customizations/deletions currently belong to the installation; choose server ownership before admitting `pattern.*`. Recommended direction: private user customizations over bundled guidance, retaining explicit project application. This is proposed, not implemented scope. | [Product contract](product-direction.md#product-layers), [operation admission](../stackos/repositories/project_access.py), [registry](../stackos/operations/registry.py) |
| Browser automation | Connected execution keeps the real browser/profile on its computer; server operations retain project authorization and metadata. The server itself does not launch a desktop browser. | [Runtime browser](../stackos/local_runtime/browser.py), [browser repository](../stackos/repositories/browser.py), [browser contract](browser-automation.md) |
| Files and transfers | Managed private server files, authorized checksummed downloads (`artifact.download`, `actionCall.download`) to explicit new local destinations, hardened direct server file downloads (`stackos/server.py` + shared `sanitize_download_media_type` / `safe_download_headers` in `stackos/artifacts/files.py` downgrading active HTML/SVG/JS/XML to `application/octet-stream` with `X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox`), authenticated Desktop Catalogue artifact file download/preview (`GET /api/v1/projects/{project_id}/files/artifact/{artifact_id}` through `local_runtime/server_session.py:ServerSession.file_request` with CSRF, 50 MiB limit, shared MIME/disposition sanitization, `nosniff`, `Content-Security-Policy: sandbox`, and post-response session fencing consumed by `ArtifactRenderer` via Blob URLs with deferred download revocation), and Node F/G authorized local-to-server file upload/publication (`POST /api/v1/projects/{project_id}/files/upload` plus step-granted native MCP bridge `artifact.upload` with canonical `--env-file` matching, host-side single-fd `source_path` streaming, `O_NOFOLLOW | O_NONBLOCK`, pre/mid/post `fstat` TOCTOU guards, no-redirect/no-auto-retry transport, private `managed_file_json` custody, atomic intent-bound idempotency, and `project.delete` cleanup) are implemented in source with deterministic combined coverage ([Node G combined suite](../tests/integration/test_routes/test_node_g_combined.py)) and an explicitly gated live PostgreSQL/Codex E2E suite ([Node G live suite](../tests/integration/test_node_g_live_flow.py)). A local path is still not a server file; Finance receipt intake and domain local-file actions still need consumer adaptation to consume uploaded artifact refs, and live-fixture execution, isolated unsigned desktop payload verification, installed `/Applications/StackOS.app` replacement, and hosted deployment remain separate proof boundaries. | [File boundary](../stackos/artifacts/files.py), [operations](../stackos/operations/files.py), [MCP downloads](../stackos/mcp/bridge/downloads.py), [MCP uploads](../stackos/mcp/bridge/uploads.py), [Artifact renderer](../ui/src/components/renderers/ArtifactRenderer.vue), [artifacts](resources-and-artifacts.md) |
| Backups, restore and cutover | Existing backups and TDLib account restore are standalone-only; `stackos/server.py` skips scheduling `run_due_backup` and calling `restore_telegram_accounts` when `process_role != "standalone"`. Server custody still needs coordinated database, encryption-seed and managed-file backup/restore. No historical import or automatic rollback exists. | [Backup service](../stackos/backups/service.py), [startup](../stackos/server.py), [availability](backups.md#availability), [setup limits](setup.md#first-connected-flow-and-manual-attention) |
| Install, repair, upgrades and release | Runtime startup/install/repair use existing CLI, launchd and host-registration owners. `desktop/src/service.js:prepareConnectedRuntime` starts only the isolated local runtime daemon without invoking global `stackos install --mcp-only`, preserving standalone `~/.codex` / `~/.claude` / `~/.gemini` MCP configurations. CLI commands (`install`, `migrate`, `rotate-seed`, `doctor`) guard `settings.db_path` by `process_role`, and `host_mcp/bridge.py` recognizes `--env-file` in `_bridge_context`. Isolated unsigned `desktop/dist/mac-arm64/StackOS.app` payload verification proves only the built unsigned bundle against a disposable `STACKOS_ENV_FILE` fixture without mutating `/Applications/StackOS.app`, launchd, `~/.codex`, `~/.gemini`, or standalone data; it does not replace `/Applications/StackOS.app` or substitute for signed/notarized release installation, installed-app upgrade/restart proof, or hosted deployment. | [Lifecycle](../stackos/cli/local_commands.py), [desktop service](../desktop/src/service.js), [distribution](desktop-distribution.md), [release signoff](release-signoff.md) |

## Desktop/server module contract (HCv1)

This section adopts the accepted project 1 `engineering-decision` record 26
(resource 52, external ID `workflow949-horizontal-contract-v1`, HCv1,
SHA256 `7b54a40aab825f844290b324f4f26fb87852ec88855f51ed8818eceae068c5cc`).
The record is decision history; this document owns the maintained contract and
the capability map above. H1 implements shared Projects and Work read transport.
H2 adds `tracker.updateTaskContent` as the first verified-owner semantic write.
Desktop Work (Nodes C/D/E -> G) extends that finite desktop adapter and
`TaskTrackerView` (`catalogueMode`) with interactive Board mutations, focused
full task/ticket/activity/results inspection, authenticated artifact file
downloads, manual task creation, explicit connected-computer delivery handoff,
workflow run abort, and uncertain-outcome reconciliation. Its source
implementation remains separate from installed activation or hosting.

### Placement and finite transport

In a deliberately selected server environment, existing server repositories own
entities, relationships, schedules, requests, run/ticket state, receipts and
audit. The computer owns packaged UI/local API, native harnesses, subscriptions,
Git, adapted guidance, repository files, browser profiles and machine credentials.
Existing server delivery/schedule owners sequence work; the computer performs
explicit native invocations and returns observations. There is one controller
per behavior. Provider Account custody remains an explicit choice; moving
metadata never moves credentials. Custody/offline webhook choices gate their
affected modules only.

Standalone is explicitly selected. Server outage must never select standalone
SQLite, create a shadow application database or queue hidden writes. Local
readiness during outage grants no server execution authority.

The default entity path is:

`existing UI module -> callOperation/apiFetch -> finite local adapter -> ServerSession -> canonical operation -> existing repository`.

UI modules choose operations and arguments, never upstream URLs, cookies, a
second HTTP client or a remote repository facade. Existing project/auth REST
routes remain explicit exceptions. New entity admission uses its registered
operation contract. `local_runtime/catalogue.py` owns exact local method/path,
canonical input schema and narrower presentation restrictions; being read-only,
server-admitted or project-scoped does not automatically admit an operation.
Validate canonical raw path, Host/Origin, CSRF, body/query limits, unsupported
fields and caller credential/forwarding headers before attaching native
credentials. Unsupported requests make zero upstream calls. Arbitrary upstream
URLs, paths, methods and credentials are never accepted.

`ServerSession.data_request` shares selected target, native cookie/CSRF,
identity validation, timeout/no-redirect/no-environment-proxy policy, response
decoding and post-response fencing for Projects GET, the three admitted
`tracker.get` POST shapes (UI index with empty `metric_demand.ticket_keys`, UI
focused, and focused full `projection: 'full'`), the exact
`tracker.updateTaskContent` POST, seven fixed automation POSTs
(`schedule.list/set/toggle/remove/runs`, `workflowTemplate.list` and
`localRuntime.list`), and ten bounded interactive Work POSTs
(`tracker.updateTaskPriority`, `tracker.reorderTask`, `tracker.placeTask`,
`tracker.createTask`, `tracker.taskActivity`, `tracker.taskResults`,
`tracker.startDelivery`, `tracker.rejectTask` with a 30s timeout, no caller
`actor`, and local rejection of `workflow-*` keys, `runPlan.abort` with a 30s
timeout and no caller `actor`, and `localRuntime.reconcile` requiring exact
`connection_id`,
`task_key`, `handoff_id`, nullable `invocation_id`, `confirmed_stopped: true`,
and non-empty `outcome_note`). `ServerSession.file_request` admits only exact
canonical `GET /api/v1/projects/{project_id}/files/artifact/{artifact_id}`
downloads with single `X-CSRF-Token`, a 50 MiB stream cap, safe MIME/disposition
sanitization (downgrading active HTML/SVG/JS/XML to `application/octet-stream`),
`X-Content-Type-Options: nosniff`, `Cache-Control: no-store`, and post-response
session fencing; `ArtifactRenderer` fetches managed artifacts via CSRF Blob URLs
rather than direct anchor navigation. Automation and Work operation requests use
raw canonical arguments, positive exact IDs, duplicate-key rejection, and a
512 KiB body limit. Workflow and computer reads admit only project scope;
connected execution settings exclude server-selected folders, `source_ref`
overrides, and MCP configuration. Content requires the canonical raw arguments
envelope, rejects duplicate JSON keys and uses a 512 KiB body cap for both
20,000-character fields, including escaped Unicode. The read and login limits
remain separate.
Auth/session/refresh/logout retain their separate
decoder and CLI logout caller. Native availability, maintenance and filesystem
authority stay outside the data path. CLI `_api_request` retains its separate
presentation/local-browser routing responsibility.

### Results and lifetimes

Use existing output policy, `ErrorResponse` and UI `ApiError`; add no error
language or success-header API. Current success support remains HTTP200 JSON
objects. The dispatcher serializes `schedule.list`'s list handler as
`{"items":[...]}`; the adapter validates that array against `ScheduledJobOut`,
rather than assuming the legacy project REST array. Set/toggle use write
envelopes, remove confirms the exact job, Runs uses its page, and workflow
choices use their templates object. Computer results are narrowed to ID,
project, authorization and connection state after checking native
owner/environment/origin. Malformed or mismatched results fail closed.
Other success contracts require deliberate proof before admission.
Safe canonical status, code, diagnostics and the existing error request ID
survive; arbitrary upstream responses/headers, HTML, exception text, paths,
cookies and auth material do not. Canonical shape alone does not prove safety.

H1 strictly consumes declared core error types and recognizes 409/412 with
code -32008, 422/-32602, 404/-32004 and 403/-32007. Work404 retains
`project_unavailable` so its UI clears private content. Recognized auth and
perimeter middleware codes (`401` session/auth codes, `403`
`password_reset_required` / `project_access_denied` / `owner_boundary_required` /
`csrf_failed` / `origin_failed` / `runtime_scope_denied`, `404`
`project_access_denied`, `422` `ambiguous_identifier`, `429` `retry_later`) stay
distinct in `stackos/local_runtime/server_session.py`. Unknown/malformed/internal500
errors become sanitized503. Known4xx with unsafe optional diagnostics keeps its4xx
with controlled detail. Only reviewed literal read-producer details survive;
other prose becomes a fixed class message and unsupported hints become null.
Boolean `retryable` and null/nonnegative integer `retry_after` are descriptive,
never replay authorization.

Data projection is deliberately small: the matching Work `tracker.get` or
admitted Work-operation name; reviewed literal operation error details and
bounded diagnostics (`task_key`, `anchor_task_key`, `current_status`,
`current_updated_at`, `board_column`, `code`, `run_plan_id`, `status`,
`cancellation`, `next_operations`); structural validation `loc/type/msg` with
known schema/wrapper locations, recognized Pydantic error types and controlled
messages; and paired `expected_etag/current_etag` tokens matching
`[A-Za-z0-9][A-Za-z0-9._:-]{0,127}` on non-Work/non-content routes. Unknown
fields, submitted input/context, private prose and unsupported token pairs are
omitted. Apply existing exact native cookie/value/CSRF and generic redactors
after projection. Intentional auth CSRF output stays separate. Only one bounded,
noncredential upstream `x-request-id` may accompany a canonical error;
invalid/multiple IDs are omitted, never replaced to imply upstream correlation.
New diagnostics require deliberate admission with their actual producer and
consumer, not guessed universal support.

Every pending request belongs to environment/user/session/project and, where
applicable, entity/generation. Native identity is checked after success and
failure; retired outcomes cannot publish into or sign out a replacement session.
Existing UI lifetime owners retire old success and error on account/project/task
change, close/unmount and newer reads. Clear private state on auth/ownership
loss; label retained content stale during transient outage. Refresh stays explicit
unless an existing admitted subscription owns updates. Add no global cache or
event/state owner. The existing content conflict branch already used409 status;
H1 adds safe fields and412/422 transport, not a new content-edit experience.

Automation writes retain full replacement by stable kind and exact job identity.
Only one mutation is pending; a timeout, auth refresh or lost response never
replays it. An uncertain outcome retains the draft/intent and blocks another
write until explicit authoritative list refresh. Matching readback confirms
state, not its writer; differing state requires review before another explicit
action. This adds no optimistic revision or atomic receipt guarantee.

### Authority and future semantic writes

`OperationSpec -> OperationDispatcher -> project/Account access -> applicable grants -> repository`
remains the server path. Resolve principal/environment at the server; derive
scope from persisted owners and actual controls, including nested/bulk child
references. Supplied project IDs, actor labels and business JSON grant nothing.
Foreign and missing targets remain indistinguishable. Adapt missing scope
ownership before admitting an operation.

| Caller | Authority | Boundary |
| --- | --- | --- |
| Signed-in human | Verified environment-matching principal, admitted REST contract, persisted owner and operation rules | No local-admin/machine authority or unrestricted workflow writes |
| Workflow/agent | Existing project/run/active-step grants and admitted surface | A cookie or actor label grants no human-console authority |
| Bound computer | Finite runtime credential, connection and exact invocation scope | No arbitrary entity edits or another computer's work |
| Standalone console | Existing trusted local-console policy in standalone mode | No server ownership bypass |

Direct human task-content mutation reuses the existing Account pattern: server
role, verified matching principal, REST, `verified-user`, no run token, persisted
ownership and operation constraints. Never set `trusted_local_admin` for that
user or relax principal-plus-admin rejection. Workflow writes retain grants.
Share identical predicates only at their existing permission owner when actual
selected consumers demonstrate the need. Principal-derived future human audit
identity is `server-user:<environment_id>:<user_id>` in the existing actor field;
standalone retains `local-user:operator`. Caller labels are annotations, never
authenticated identity. Task-content input accepts no caller actor. Its exact
`direct-human-content-write` policy admits no other operation. Ownership and
availability are refreshed inside the existing reserved transaction before task
or receipt lookup. The stable authenticated environment/user is included only in
server fingerprints; local fingerprint bytes and historical receipts stay intact.
Server receipts persist only the five-field task-content projection described in
[task content](task-tracker.md#ui). Native publication strictly checks the target,
digest, actor and advancing timestamp; malformed success is an uncertain 503.

One semantic request keeps its transaction at the owning repository; SQL calls
do not cross the transport. Each mutation packet must identify transaction owner
and atomic entity/revision/audit/receipt changes, precondition (or reason none
exists), stable-intent/fingerprint and changed-intent rejection, replay result,
in-flight/timeout/unknown-outcome reconciliation, and external-effect owners.
Generic dispatcher idempotency reserves before a committing handler, rolls back
staged writes before cleanup on failure/cancellation, checks a deterministic
SHA-256 request digest on replay, and maps concurrent duplicate inserts or
payload mismatches to `409 ConflictError`; it is still not atomic with a
separately committing handler transaction or a universal exactly-once guarantee. Reuse stronger existing serialized
content/Board mutation and revision/receipt guarantees where needed; prove the
claimed database path. SQLite tests cannot prove PostgreSQL locking.

Transport never automatically retries writes after renewal, timeout or lost
response. Bounded GET/HEAD renewal remains; operation POST is not inferred safe
from its name. Explicit retry reuses intent only where its owner guarantees it;
otherwise reconcile uncertainty first. Preserve delivery sessions, source and
candidate identity, cancellation history and repair allowances under their
existing lifecycle owner.

### Native execution, files and adoption

The server selects the available computer and explicit invocation; existing
connection/exchange/native owners validate environment/user/project/folder and
invocation. The computer launches/resumes/stops its process. Preserve receipt
ordering, native sessions, repair counts and uncertainty reconciliation. Offline
or unsupported execution is explicit: no catch-up replay, duplicate scheduler,
unknown-outcome relaunch or implicit kill.

Connected publication persists the task uncertainty marker before offering the
in-memory invocation. The canonical execution-state reader joins both under
the existing `managed_launch_lock`; poll retains that lock through its dispatch
decision. Status, list and schedule admission share that reader. Lock order is
`managed_launch_lock` before the exchange lock, with neither held over native
result or stop waits. A publishing invocation must not appear unresolved, while
genuine missing, stopped or mismatched work still fences dispatch and preserves
the exact owned-stop relay.

A local path is not a server file reference. Durable references need managed
server custody, project ownership and content identity; publication/upload uses
the existing file owner with authorized transfer/checksum proof. Downloads keep
explicit local destinations and verification. Metadata migration moves neither
bytes nor credentials. Current connected Codex, explicit multiple bindings, download support, and
authorized project-scoped `artifact.upload` publication do not imply arbitrary
path adoption, unadapted domain consumers, other harnesses, or every recovery
transition.

Each bounded module packet carries exact source/HC revision, existing caller,
operation/repository, admitted controls/fields/authority, local/server effects,
read lifetime or mutation guarantees, response/error contract, affected retained
consumers, actual prerequisites, decisive owner/foreign/failure proof and
exclusions. Update affected existing schemas/adapters/tests/docs together.
The 22-family map above distinguishes desktop admission gaps from server
capability; broad historical counts do not confer whole-family acceptance.

After H1, H2 is an operation-specific verified-owner mutation application, not a
platform-wide refactor or automatic task-edit selection. Prove its first selected
application with owner/foreign, stale/conflict, intent-reuse and actual database
checks before depending on it. Entity modules then follow their applicable
H1/H2 prerequisites. Execution and files are separate branches; schedules need
execution admission, not the full task/review/artifact demo. Activation does not
depend on Patterns; plain-text sends do not depend on upload, attachments do;
webhook verification depends on custody, not all outgoing sends.

Integrated acceptance combines relevant entity/execution/file behavior, restore
against final schemas/custody, and packaged lifecycle proof. Refresh changed
evidence. Hosted workflow798 follows local acceptance and explicit deployment
inputs/authority. Scope/import choices remain release decisions. Required proof
distinguishes precredential zero-call denials, real owner/foreign/missing/child
and wrong-environment checks, safe versus malformed errors, late identity
outcomes, no automatic replay, retained standalone/native authority and any
claimed database concurrency/atomicity. Mocked transport cannot prove server
ownership or transactions. Final signoff, fresh payload and actual consumer
proof remain separate from ticket-local checks and independent review.

No generic proxy, repository/CRUD framework, registry, scheduler, controller,
cache/sync/event bus or artifact system is introduced. No blanket operation
enablement follows this contract. Custody, Patterns, harness, import, execution
and hosting gaps remain with their affected owners and scoped future delivery.

## What blocks a hosted deployment

Current [settings](../stackos/config.py) accept only an isolated local Supabase
environment for server/runtime roles. They require local fixture identity/ports
and loopback HTTP, and reject public HTTPS origins. Desktop URL selection
accepting HTTPS does not remove that server-side restriction.

The next work is more than putting the current binary into Docker. Continue
deployment planning in the existing workflow 798, refreshing its old assumptions
from consolidated source. This map is not an automatic handoff or a set of
oversized implementation tickets.

1. **Hosted foundation.** Add the selected hosted settings path, Compose,
   TLS/public origin, Supabase auth/database configuration, private secrets,
   durable files, health and deployment recovery. Retain standalone and isolated
   development safeguards. Establish backup/restore before depending on server
   custody; correct the invalid standalone backup registration at its owner.
2. **Project/computer execution.** Support multi-project binding and native
   harness dispatch through existing owners. Make computer selection consistent
   across delivery and schedules, retaining native settings/source identity.
   Address newer recovery/maintenance transitions with explicit capability
   presentation until supported.
3. **Current product surfaces.** Adapt actual Home/Work consumers, tracked
   Setup/Update, agent configuration, provider Account navigation and Finance.
   Select proof through each real screen/operation. Review authorization and
   state/filesystem effects before admission; mocked UI success is not server
   feature proof.
4. **Inputs and supporting services.** Adopt authorized local-file upload in
   affected domain flows (such as Finance receipt intake and attachment-sending
   actions). Resolve communications/webhook and native Telegram
   placement, notifications and private Patterns scope. Preserve current file,
   auth, request and notification owners.
5. **Cutover and installed proof.** Decide fresh projects versus explicit import
   of selected projects, Accounts, files and history. Confirm credential custody
   and retention before copying anything. Prove restore, browser-to-app return,
   install/repair/restart and real connected delivery/review on the intended
   package/environment before claiming readiness.

These are dependent work areas for bounded planning, not new runtime layers.
Operator choices still include hosting/domain, the first hosted feature set,
credential custody, custom Patterns scope and fresh start versus data migration.
Features excluded from an initial deployment must be coherently unavailable in
its UI, not clickable controls that fail. Ordinary standalone operation is not
removed or silently converted.

## Consolidation evidence and limits

Workflow 796 delivered the local client/server foundation. Its accepted source
was merged with newer recovery, tracked setup, harness management, Finance,
scheduler and performance changes in `74d140a8`. Their standalone availability
does not establish connected parity, as the table records.

Integration passed 9,731 backend tests (20 explicit skips), 1,939 UI tests across
183 suites, the production UI build, desktop checks, Ruff and mypy. Remaining UI
signoff targets were rerun after replacing the integration worktree's dependency
link with its own locked install; the completed backend gate was retained.
Separate disposable real-PostgreSQL checks covered migrations, private auth and
Accounts, admission, typed readers and canonical revision-to-statistics behavior.

A final private-file correction passed affected media, communications and
durable-action suites, plus 26 independent boundary tests. It threads persisted
project identity through the existing resolver and removes duplicate parsers;
it adds no provider-specific permission framework. Independent review approved
source tree `02dcd4e784d8aac24089fc5e8d4190e7b7dc04f5`.

The premature main merge was reverted without rewriting history. The separate
server branch includes restored main and preserves the reviewed source; merging
it into main requires a later explicit decision.

No installed app was replaced, production database migrated or hosted service
deployed, and workflow 798 was not started. Earlier browser-to-app return proof
remains simulated until exercised on the intended installed package.

### Node G connected-flow coverage and proof boundaries

Node G connects interactive Desktop Work (`catalogueMode`), connected `mcp-bridge`
`artifact.upload`, and authenticated Desktop Catalogue artifact download into one
end-to-end local server/runtime flow:

- **Source and deterministic integration coverage.** `stackos mcp-bridge --env-file`
  canonicalizes `--env-file` and `STACKOS_ENV_FILE` paths before comparison,
  Desktop Work (`catalogueMode`) allows optional inline Codex `delivery_agent` and
  `review_agent` entry on fresh ordinary tasks (distinct names, excluding
  `source_ref`, workflow tasks, retained-agent tasks, and standalone mode) with
  reviewed 422 diagnostics preserved, and `ArtifactRenderer` defers Blob object-URL
  revocation for managed downloads. Combined deterministic integration coverage in
  [`tests/integration/test_routes/test_node_g_combined.py`](../tests/integration/test_routes/test_node_g_combined.py)
  exercises the real in-process server ASGI app, Desktop Catalogue adapter,
  `ServerSession` custody, pinned `LocalBinding`, connected `mcp-bridge`
  `artifact.upload` -> `tracker.taskResults` -> Desktop Catalogue SHA-256 download,
  foreign-user and cross-project zero-mutation denials across all five surfaces,
  reconnect-without-replay, and `localRuntime.reconcile` receipt/repair-count
  retention.
- **Explicitly gated live E2E suite.**
  [`tests/integration/test_node_g_live_flow.py`](../tests/integration/test_node_g_live_flow.py)
  follows the `STACKOS_TEST_POSTGRES_ENV_FILE` skip gate so default `pytest` and
  sandboxed runs skip cleanly without Docker, Supabase, or network access. When
  executed on a host against an explicitly prepared disposable local Supabase
  fixture (`STACKOS_TEST_POSTGRES_ENV_FILE=/private/tmp/stackos-dev-a/server.env .venv/bin/python -m pytest tests/integration/test_node_g_live_flow.py -q -n0`),
  it writes `STACKOS_NATIVE_MCP_CONFIG_REF` inside a private `0600` `runtime.env`,
  isolates Codex under a temporary `CODEX_HOME/config.toml` + clean
  `mcp_config_ref` TOML (copying only read-only auth credentials and asserting
  `~/.codex` and `~/.gemini` remain untouched), starts and claims a separate
  single-step `run_plan` granting `["artifact.upload"]` with top-level `run_id` on
  `toolbox.call`, and verifies real Supabase Auth + PG17 + `stackos connect` + real
  Codex delivery and independent Codex review + connected `artifact.upload` +
  Desktop Catalogue SHA-256 download + reconnect/reconcile without replay +
  foreign-user zero-mutation denials + session-switch cleanup + full teardown.
- **Honest boundaries.** Keep source live-fixture proof and isolated desktop
  payload proof distinct:
  - Executing [`tests/integration/test_node_g_live_flow.py`](../tests/integration/test_node_g_live_flow.py)
    against a disposable local Supabase fixture proves the source-tree
    `stackos serve` server and runtime processes, HTTP Desktop Catalogue,
    `stackos connect`, real Codex delivery and independent Codex review,
    connected `mcp-bridge` `artifact.upload`, SHA-256 download,
    reconnect/reconcile, foreign-user denials, and session-switch cleanup; it
    does **not** build, launch, or verify a `.app` bundle.
  - Independently building and verifying an isolated unsigned
    `desktop/dist/mac-arm64/StackOS.app` payload with `STACKOS_ENV_FILE` proves
    only that isolated unsigned development bundle against a disposable local
    fixture.
  - Neither check replaces `/Applications/StackOS.app`, proves a
    signed/notarized installed upgrade, mutates launchd or host registrations
    (`~/.codex`, `~/.gemini`), merges the `server` branch into `main`, or
    executes hosted deployment (`workflow-798`).

### Node J-activation coverage and proof boundaries

Node J-activation adapts project-scoped plugin activation and catalog reads for
server mode through the existing repository, dispatcher, permission, and API
owners without adding duplicate registries or speculative UI toggles:

- **Verified-owner activation and `config_json` fence.** Direct verified project
  owners call `plugin.enable` and `plugin.disable` through
  `POST /api/v1/operations/{plugin.enable,plugin.disable}/call` from server
  browser REST or CLI `ServerSession` (`stackos ops call plugin.{enable,disable,list}`).
  Any `config_json` key on verified-user `plugin.enable` fails closed with
  canonical `403` / `-32007` at both [`stackos/api/operations.py`](../stackos/api/operations.py)
  and [`stackos/mcp/permissions.py`](../stackos/mcp/permissions.py); existing
  `config_json` is preserved across verified-user enable/disable, while
  standalone daemon-admin retains `config_json` authority. MCP `/mcp`, run
  tokens (with anti-oracle/anti-leak ordering before `authorize_project_refs`),
  local-runtime credentials, missing `project_id`, and legacy
  `/api/v1/projects/{id}/plugins/{slug}/{enable,disable}` routes fail closed
  with zero database mutation.
- **Direct opt-out disable vs strict opt-in `finance`.** Disabling a
  default-enabled plugin (such as `utils`) directly on a fresh project persists
  an explicit disabled `project_plugins` row (`enabled=False`, `enabled_at=None`,
  `disabled_at=<utc>`), immediately governing downstream `AuthRepository` and
  `ActionRepository` checks. Disabling un-enabled strict opt-in `finance`
  continues to return `409 ConflictError` (`-32008`) without creating a row.
  Concurrent first-time `enable()` and opt-out `disable()` converge cleanly
  across `IntegrityError` races without clobbering a concurrent winner's
  `config_json`.
- **Project-scoped catalog REST reads and UI consumers.** Exact `_CATALOG_READ`
  `GET`/`HEAD` routes (`/api/v1/plugins`, `/api/v1/plugins/{slug}`,
  `/api/v1/catalog`, `/api/v1/catalog/{slug}`, `/api/v1/capabilities`,
  `/api/v1/providers`, `/api/v1/actions`, `/api/v1/actions/{key}`) enforce a
  single owned `project_id`, serialize built-in manifest sync via
  `_builtin_sync_lock` + PostgreSQL `pg_advisory_xact_lock`, and feed existing
  `/projects/{id}/plugins` consumers (`PluginsView.vue`, `stores/plugins.ts`,
  `useProjectNavigation.ts`) while preserving `ui/src/read-only-ui.spec.ts`.
  Default compact `plugin.list` retains `enabled_for_project`.
- **Explicit `FinanceView.vue` and roadmap boundaries.**
  - `FinanceView.vue` (`/projects/{id}/finance`) short-circuits in server mode
    before calling unadapted `finance.status` (Node K) and shows an informational
    callout with zero `403` requests; operators enable or disable the `finance`
    plugin from `/projects/{id}/plugins` (`PluginsView.vue`), while the in-view
    `FinanceView.vue` workspace console awaits Node K.
  - `J-patterns` (`pattern.*`), Node I (remaining setup/catalog mutations),
    Node K (`finance.*` server operations), Desktop Catalogue plugin activation
    controls (`CatalogueRoot.vue` omits plugin toggles), installed app replacement,
    and hosted deployment (`workflow-798`) remain separate slices.
- **Layered proof.** Deterministic server, repository, permission, downstream
  seam, and CLI `ServerSession` coverage lives in
  [`tests/integration/test_routes/test_private_plugin_activation.py`](../tests/integration/test_routes/test_private_plugin_activation.py)
  and [`tests/unit/test_client_server_routing.py`](../tests/unit/test_client_server_routing.py).
  Explicitly gated live PostgreSQL 17 / Supabase + subprocess `stackos serve`
  E2E coverage lives in
  [`tests/integration/test_j_activation_live_postgres.py`](../tests/integration/test_j_activation_live_postgres.py)
  (skipped cleanly when `STACKOS_TEST_POSTGRES_ENV_FILE` is unset; executed on
  host against a disposable local Supabase fixture during `verify-delivery`).

### Phase S4 server UI alignment

Phase S4 aligns the server-mode browser UI (`auth.mode === 'server'`) with the
Desktop Catalogue adapter and removes remaining clickable `403` traps without
widening backend allowlists:

- **Shared connected-computer Work and Automations.** Browser
  `auth.mode === 'server'` and Desktop `catalogueMode` share
  [`useConnectedComputers`](../ui/src/composables/useConnectedComputers.ts)
  (`localRuntime.list` with explicit computer selection, no silent default,
  scope fencing, and 401/403/404 authority-loss retirement), connected Work
  controls (`allowsInlineDeliveryAgents`, `useServerWorkControls`,
  `TrackerConnectedDeliverySection`, and confirmed `tracker.rejectTask` for
  stopping active ordinary connected delivery without caller `actor` in both
  browser server mode and Desktop Catalogue `ServerSession`), and Automations
  connected-computer selection in
  [`ScheduleEditor.vue`](../ui/src/views/project-detail/ScheduleEditor.vue).
- **Server-mode project creation and plugin activation controls.**
  [`ProjectCreateDialog.vue`](../ui/src/components/ProjectCreateDialog.vue)
  creates server-hosted projects via
  [`stores/projects.ts`](../ui/src/stores/projects.ts) (`project.create`) from
  both server Overview (`HomeView.vue`) and `ProjectSwitcher.vue`. On
  `/projects/:id/plugins`, [`PluginsView.vue`](../ui/src/views/PluginsView.vue)
  and [`PluginDirectoryCard.vue`](../ui/src/views/plugins/PluginDirectoryCard.vue)
  expose server-mode enable/disable controls via
  [`stores/plugins.ts`](../ui/src/stores/plugins.ts) (`plugin.enable` /
  `plugin.disable` without `config_json`, preserving read-only standalone
  behavior in `ui/src/read-only-ui.spec.ts` and keeping `CatalogueRoot.vue`
  free of plugin toggles).
- **Coherent zero-`403` gating of unadapted standalone surfaces.** Server mode
  gates out unadapted standalone widgets and tabs before they can emit `403`:
  `HomeView.vue` hides `DeliveryCapacityControl`, `ActiveTaskList`,
  `HomeSystemStatusCard`, and `AgentActivitySection` (`useAgentStats`);
  `HomeConsoleView.vue` disables `useProjectSetup` (`projectSetup.get`),
  `ActiveTaskList`, `DeliveryCapacityControl`, and `ProjectSetupLaunchDialog`;
  `ConnectionsView.vue` restricts sections to `Services` and `Computers` (no
  `communication.*` or `ingressEndpoint.*` reads) with server-custody copy;
  `ProjectSwitcher.vue` hides rename/move/delete (`project.update/delete/reorder`);
  `nav.ts` / `App.vue` hide the `Agents` nav item and add a mobile Overview link;
  and `FinanceView.vue` short-circuits `loadStatus()` in server mode to show an
  informational callout immediately without issuing a `403` `finance.status` call
  (retaining its `403` catch fallback as defense-in-depth).
