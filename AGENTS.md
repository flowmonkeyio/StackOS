# StackOS Agent Notes

StackOS is a project-scoped tool and plugin runtime. It stores configuration,
context, workflow templates, run plans, resources, artifacts, auth references,
and audit records. The agent decides what to do; StackOS persists the setup and
executes explicit tool calls.

## Product Contract First

Before designing or changing StackOS code, docs, workflows, presets, plugins,
operations, UI, setup, or agent guidance, read
[`docs/product-direction.md`](./docs/product-direction.md), especially its
Product Thesis, Product Contract, and Product Principles. It is the canonical
product-level direction and roadmap. Use the routed implementation docs below
for the affected layer, but do not invent a parallel product model from an
isolated request.

Before adding an abstraction, identify the current canonical owner, active
consumers, project-native alternatives, and the demonstrated gap. Core remains
generic; domain method belongs in plugins and workflows; project facts belong
in project extensions or resources; run-specific choices belong in the run.
Code enforces shared safety and integrity boundaries, not the editorial,
strategic, or operating judgment of each workflow.

## Read First

Use [`docs/README.md`](./docs/README.md) as the documentation router. For common
work, start here:

| Work | Read |
| --- | --- |
| Understanding the product or evaluating a new product direction | [`docs/product-direction.md`](./docs/product-direction.md), [`docs/architecture.md`](./docs/architecture.md), [`docs/agent-operating-model.md`](./docs/agent-operating-model.md) |
| Setup, local start, autostart, or repair | [`docs/setup.md`](./docs/setup.md), [`docs/upgrade.md`](./docs/upgrade.md), [`docs/security.md`](./docs/security.md), [`stackos/cli/AGENTS.md`](./stackos/cli/AGENTS.md), [`stackos/host_mcp/AGENTS.md`](./stackos/host_mcp/AGENTS.md) |
| Architecture or execution model | [`docs/architecture.md`](./docs/architecture.md), [`docs/operations.md`](./docs/operations.md), [`docs/agent-operating-model.md`](./docs/agent-operating-model.md) |
| Engineering planning and delivery readiness | [Main planning guidance](./.codex/orchestrator/sdlc-delivery-orchestrator.md), [planning](./.codex/agents/sdlc-planning.toml), [test design](./.codex/agents/sdlc-test-designer.toml), [independent review](./.codex/agents/sdlc-delivery-reviewer.toml) |
| Callable operations, HTTP/MCP adapters, or action execution | [`docs/operations.md`](./docs/operations.md), [`stackos/operations/AGENTS.md`](./stackos/operations/AGENTS.md), [`stackos/api/AGENTS.md`](./stackos/api/AGENTS.md), [`stackos/mcp/AGENTS.md`](./stackos/mcp/AGENTS.md), [`stackos/actions/AGENTS.md`](./stackos/actions/AGENTS.md), [`docs/action-executor.md`](./docs/action-executor.md), [`docs/extending.md`](./docs/extending.md) |
| Task delivery, capacity, worktrees, connected handoff, or managed upgrades | [`stackos/delivery/AGENTS.md`](./stackos/delivery/AGENTS.md), [`stackos/local_runtime/AGENTS.md`](./stackos/local_runtime/AGENTS.md), [`stackos/repositories/AGENTS.md`](./stackos/repositories/AGENTS.md) |
| Database schema, migrations, or managed files/artifacts | [`stackos/db/AGENTS.md`](./stackos/db/AGENTS.md), [`stackos/artifacts/AGENTS.md`](./stackos/artifacts/AGENTS.md), [`stackos/repositories/AGENTS.md`](./stackos/repositories/AGENTS.md) |
| Provider auth, credentials, or native integrations | [`docs/auth-providers.md`](./docs/auth-providers.md), [`docs/security.md`](./docs/security.md), [`stackos/auth_providers/AGENTS.md`](./stackos/auth_providers/AGENTS.md), [`stackos/integrations/AGENTS.md`](./stackos/integrations/AGENTS.md) |
| Plugins, resources, templates, runs, tasks, agent presets | [`docs/plugins.md`](./docs/plugins.md), [`docs/workflow-templates.md`](./docs/workflow-templates.md), [`docs/agent-presets.md`](./docs/agent-presets.md), [`docs/run-plans.md`](./docs/run-plans.md), [`docs/task-tracker.md`](./docs/task-tracker.md), [`stackos/workflows/AGENTS.md`](./stackos/workflows/AGENTS.md), [`plugins/AGENTS.md`](./plugins/AGENTS.md), [`plugins/communications/AGENTS.md`](./plugins/communications/AGENTS.md), [`plugins/seo/AGENTS.md`](./plugins/seo/AGENTS.md) |
| Provider contract reviews | [`docs/integration-contracts/AGENTS.md`](./docs/integration-contracts/AGENTS.md), [`docs/integration-contracts/`](./docs/integration-contracts/) |
| UI or desktop shell work | [`ui/AGENTS.md`](./ui/AGENTS.md), [`desktop/AGENTS.md`](./desktop/AGENTS.md), [`docs/ui-design-system.md`](./docs/ui-design-system.md), [`docs/ui-component-inventory.md`](./docs/ui-component-inventory.md) |
| Before-commit/release signoff | [`docs/release-signoff.md`](./docs/release-signoff.md) |

## Workflow Guidance Activation

When a request selects, sets up, resumes, or changes a StackOS workflow, the
main agent must activate the full guidance stack before execution:

1. Read the product contract, project rules, and relevant project-local docs.
2. Resolve the effective workflow template and project extension/resources.
3. Resolve the workflow's required main-agent skill preset and agent presets.
4. Load the project-local orchestrator adaptation and the applicable
   project-adapted specialist contracts.
5. Assemble the current run/step context and then apply the operator request.

Do this again after a long pause, handoff, resume, or context compaction. Do not
continue from conversational memory when the effective workflow and durable
state can be re-read. The main agent owns integration, cross-run or batch
coherence, feedback routing, and final claims; specialist outputs are bounded
evidence and recommendations.

Apply [canonical project guidance consumption](./docs/agent-operating-model.md#canonical-project-guidance-consumption)
at setup, dispatch, cross-workflow handoff, resume and before affected changes.
Use the same approved source refs and current revision/approval evidence, with
only the constraints relevant to each role. Host files contain resolution
guidance and source provenance, never copied project voice or facts. Material
branded copy requires its applicable current foundation and independent voice
review; missing brand does not block factual, technical or unrelated finance
work. Existing project/source owners and action authority remain unchanged.

For ordinary goals, inspect repository intent and current setup and select the
applicable configured workflow by its outcome and boundaries; do not require the
user to name a workflow. Harmless questions need no business run. A newly needed
catalog workflow uses the shared `workflowTemplate.authoringGuide.project_setup_method`
within current setup authority before execution. Both session and managed setup
consume that canonical prompt and completion contract. Adopt valid legacy setup,
compare previous/local/new sources on update, and preserve compatible local
choices and the full applicable source obligations. Material unresolved loss
prevents completion for the affected workflow; independent workflows can finish.

Project-local main-agent mappings:

- `engineering.tracked-delivery` ->
  [`.codex/orchestrator/sdlc-delivery-orchestrator.md`](./.codex/orchestrator/sdlc-delivery-orchestrator.md)
- `branding.brand-foundation-setup` and `branding.content-production` ->
  [`.codex/orchestrator/branding-content-orchestrator.md`](./.codex/orchestrator/branding-content-orchestrator.md)
- `agency.setup`, `agency.project-setup`, `seo.keyword-research`, `seo.content-refresh`, and `seo.website-analysis` ->
  [`.codex/orchestrator/workflow-orchestrator.md`](./.codex/orchestrator/workflow-orchestrator.md)
- `finance.receipt-intake`, `finance.bookkeeping-close`,
  `finance.payment-request`, `finance.payment-request-followups`,
  `finance.cashflow-management`, `finance.tax-estimates`, and `finance.management-review` ->
  [`.codex/orchestrator/finance-department-orchestrator.md`](./.codex/orchestrator/finance-department-orchestrator.md)

## Core Rules

- Deliver a simple, complete end-to-end flow first, connecting existing components
  through their canonical owners. Improve it afterward based on real needs and
  evidence. Required behavior, correctness, security and proportionate verification
  belong in that first delivery; optional breadth and speculative abstractions
  wait. Apply this direction during planning, architecture, delivery and review.
- The runtime layers are project -> workflow template -> run plan. Projects
  store durable state, templates define reusable setup, and run plans are
  concrete execution instances with scoped grants and audit history.
- Core stays domain-agnostic. Engineering, SEO, media buying, GTM, publishing,
  communications, and utilities belong in plugins through manifests, resources,
  actions, and templates.
- Agents decide strategy. StackOS stores, validates, resolves daemon-held auth,
  executes explicit calls, and records audit. Tools/connectors must not invent
  workflow logic or business decisions.
- In StackOS docs and tool contracts, an agent is the MCP/tool consumer. A host
  may separately provide repository filesystem tools, but StackOS workspace
  binding only scopes project operations and does not grant file access.
- Agents are the primary users of run-plan execution mechanics. Humans and
  scripts bootstrap, inspect, approve, and administer; they should not require
  bespoke workflow UIs for each plugin domain.
- Task tracking is project-scoped work state. Workflow run plans mirror into
  tasks/tickets automatically; manual agent work should use `tracker.*`
  operations. The tracker stores lifecycle, dependencies, provenance, and
  verification context; agents still decide the work.
- Agent presets are generic MCP/tool-consumer role contracts. They must be
  adapted to project rules, stack, references, tracker workflow, and signoff
  before use. Workflow templates may recommend host-side skills such as
  `stackos:stackos` so the main agent knows how to operate StackOS MCP,
  workflows, run plans, tasks, tickets, dependencies, and evidence.
- Project-local Codex SDLC agents live in `.codex/agents/*.toml` and are
  adapted from `plugins/engineering/agent-presets/sdlc.yaml`. Main-agent
  orchestration for `engineering.tracked-delivery` lives in
  `.codex/orchestrator/sdlc-delivery-orchestrator.md` and is adapted from the
  `stackos.sdlc.delivery-orchestrator` skill preset; it is guidance for the
  main agent, not a subagent role.
- Project-local branding agents are adapted from
  `plugins/branding/agent-presets/branding.yaml`; their main-agent guidance
  lives in `.codex/orchestrator/branding-content-orchestrator.md`. Project-local
  SEO agents are adapted from `plugins/seo/agent-presets/seo.yaml`; their
  main-agent guidance lives in `.codex/orchestrator/workflow-orchestrator.md`.
  Keep local versions and source-preset references synchronized.
- Provider credentials stay daemon-held. Agents receive safe provider/account
  refs, auth-method keys, status, scopes, diagnostics, and opaque
  `credential_ref` values; `action.run` and `action.execute` resolve provider
  credentials inside the daemon process. For an authorized tenant/customer
  string that belongs in action payload rather than provider authentication,
  call the MCP-only `secret.set` once and place only the exact
  `{"$secret_ref":"secret_..."}` marker at that string field. Do not create a
  Connection for payload data or reuse the raw value.
- Agents should use `toolProfile.resolve` when they need one provider/profile
  execution target. It returns a compact safe tuple and avoids broad auth/profile
  discovery calls when the provider intent is already known.
- Communications are provider-neutral state, provider-neutral delivery
  operations, and explicit provider actions.
  Use `communicationProfile.*`, `communicationSurface.*`,
  `communicationContact.*`, `communicationMembership.*`,
  `communicationTarget.*`, `communicationRoute.*`, and
  `communicationContext.query` for identities, surfaces, contacts, memberships,
  named destinations, handoff routes, and stored history.
  Use `ingressEndpoint.*` for project-level public webhook setup; local tunnel
  providers such as ngrok are configured only under `driver_config`, while
  production uses a deployed HTTPS `public_base_url`.
  Use `communication.send` and `communication.reply` as the normal agent-facing
  delivery path. Agents provide intent-level actor/destination/content/context;
  StackOS resolves the profile, target, provider action, credential, policy,
  capabilities, idempotency, and audit. `communicationTarget.resolve` is a
  read-only planning/debug helper and provider actions through `action.run` are
  lower-level escape hatches for explicitly provider-specific work.
  Direct sends support simple non-workflow requests. Workflow sends should pass
  the run token and require an active step grant for `communication.send` with
  explicit target refs.
  Unsupported rich features or delivery options reject with model-readable
  repair context and no side effect; StackOS must not silently degrade buttons,
  attachments, privacy, threading, or notification semantics.
- Communication ingress follows one-brain processing: provider adapters verify
  signatures/secrets and normalize payloads; shared communication policy owns
  visibility, trigger matching, allowlisted invokers, storage, and request
  creation. Do not add provider-specific decision logic for when a bot should
  answer.
- Communication surfaces must carry intent and safety context when used for
  real work: audience, purpose, agent guidance, data-scope/share boundaries, and
  safe external customer/account/ticket refs. Treat these fields as guidance for
  agents, not as hidden workflow logic or secret storage.
- MCP is an adapter, not the core abstraction. Register callable behavior once
  as a StackOS operation, then expose it through allowed MCP, REST, CLI, and UI
  surfaces from that spec.
- Direct MCP tools are only for generic StackOS primitives. Provider/vendor
  operations must be plugin actions executed through `action.run` for one
  explicit direct action or `action.execute` inside a granted run-plan step,
  with manifest entries, connector tests, grants, and docs updated together.
- Workflow execution writes such as `resource.upsert`, `artifact.create`,
  `learning.create`, `experiment.*`, `decision.record`, and `action.execute`
  require a started run plan, one running step, and an explicit grant snapshot.
- For a chosen working directory, `workspace.startSession` creates or reuses
  its daemon-owned project binding when reliable identity exists. The bridge
  then injects that `project_id` and refuses cross-project calls. An established
  directory or named-workspace binding cannot be switched by this session.
  `workspace.resolve` is read-only and never changes the session's scope.
- For a known global chat or recurring task, make the first successful startup
  `workspace.startSession(global_session=true, project_id=<chosen ID>)`.
  Omit `project_id` to discover projects first. Global startup creates no
  project or directory binding and ignores `auto_bootstrap`. Pass an explicit
  positive existing `project_id` on every global project-scoped call, including
  direct browser tools and `toolbox.describe` when requesting run context.
  For `toolbox.call`, put it inside `arguments`. Startup, resolve, connect, and
  bootstrap results never become a default project. There is no last-used
  project fallback.
- Workspace identity is directory-first, not Git-first. `--workspace-root` and
  `STACKOS_WORKSPACE_ROOT` express deliberate StackOS workspace selection and
  cannot be downgraded to global, including after a lookup failure.
  `CLAUDE_PROJECT_DIR` retains priority over process cwd, but both are ambient
  hints: neither proves that the user chose a folder. Existing valid bindings
  stay protected. For unbound ambient hints, initialize/tools-list only resolve
  read-only and leave startup pending. Known ChatGPT “Choose project / This
  computer” and Claude “Local / No folder” intent uses global startup; if intent
  is unknown, clarify before starting. Do not classify by runtime or path
  pattern. Git is optional enrichment; `/` is missing workspace context.
  An explicit project ID on non-global startup of an unbound directory is
  rejected before writes; declare global intent or establish the intended
  workspace binding first. Normal folder startup without an ID still works.
- Project identity is user/business-facing metadata. StackOS may derive it from
  explicit workspace metadata, git remote basename, or chosen folder basename
  only when the candidate is reliable. Generic or app-internal names such as
  `Resources`, `Contents`, `MacOS`, `StackOS.app`, or `Project` must cause setup
  to ask for `project_name`, `project_slug`, or a deliberate `workspace_alias`
  instead of creating a bad project. After global startup, use `project.list`
  to choose an existing project, `workspace.connect` with its explicit ID for
  intentional named setup, or `workspace.bootstrap` with explicit project
  metadata to create one. Use the returned ID explicitly on subsequent calls;
  setup does not move global session scope. A first startup with an existing
  `workspace_alias` instead establishes a protected named-workspace session.
  Caller-invented cwd/repo anchors are rejected. Later display-name fixes use the explicit
  local-admin `project.update` flow and must not move the workspace binding.
- Save recurring task project IDs only after confirming the intended project.
  After migration `0033_project_id_nonreuse`, deleted IDs are not allocated to
  replacement projects. Pre-migration numeric-only references require explicit
  reselection/confirmation; the migration cannot identify already reused IDs
  or reconstruct deleted history. A missing saved ID stops the task; never
  substitute a project by name or last use. Selection grants no filesystem or
  action authority.
- The agent-facing MCP bridge exposes only `workspace.startSession`,
  `workspace.resolve`, browser lifecycle tools, `toolbox.describe`, and
  `toolbox.call` directly. Project
  setup, workflows, run plans, tracker, auth, resources, communications, and
  actions are called through the scoped toolbox. Use `toolbox.describe` with
  exact `tool_names`; do not request broad schemas. If operation names are not
  clear, call `operation.list` through `toolbox.call` with `mode="grouped"` and
  `response_mode="compact"`, then describe only the exact operations needed.
- Project workflow setup follows `workflowTemplate.authoringGuide`, not tracker
  prose. Select its intent mode before mutation: setup does not authorize a new
  template, plugin change or execution. Follow its canonical three-phase
  protocol, materialization policy and completion contract rather than copying
  another checklist here. Infrastructure setup binds the workspace, resolves the
  effective workflow and adapted roles, checks readiness and uses structural plus
  strict read-only `runPlan.validate` for the configured business workflow.
  Managed Setup/Update tracks this work in its admitted `core.project-setup` run;
  existing-agent setup retains session-owned reporting. Neither launches the
  configured business workflow or creates its output. Prerequisite setup saves
  only applicable durable inputs through their declared owner. Operation uses concrete inputs, strict
  validation, active grants and approvals. Host files hold versioned execution
  guidance, not project state, prerequisites or secrets. See
  [workflow setup lifecycle](./docs/workflow-templates.md#agent-workflow-setup-lifecycle).
  `workflowExtension.upsert` preserves omitted fields by default; use
  `clear_fields_json` with merge for field-level clearing, or
  `update_mode="replace"` only for reviewed full rewrites.
- Agent-facing MCP setup/discovery responses are compact by default when the
  operation policy allows it. Use `response_mode=raw`,
  `response_mode=standard`, or `response_mode=verbose` only when full daemon
  payloads are needed. For direct write actions, pass `intent_id` when stable
  retry semantics matter; StackOS can derive a request-scoped idempotency key
  otherwise.
- Response shaping is an agent contract, not cosmetic truncation. New
  operations must declare whether `compact`, `raw`, and `ack` are allowed.
  `compact` must keep the ids, refs, counts, warnings, grant hints, and next
  safe-action fields an agent needs for the next tool call. `ack` is only for
  successful internal writes where a minimal response can still preserve retry
  safety. Errors, validation failures, grant denials, auth/setup diagnostics,
  and provider-side partial failures must always return structured repair
  context, regardless of requested response mode. External action operations
  such as `action.run` and `action.execute` support compact/raw response modes:
  MCP and REST default external provider output to response files, while CLI
  defaults to raw inline output unless an explicit output policy says otherwise.
  Provider side-effect operations such as `communication.send` and
  `communication.reply` remain raw-only until a provider-safe compact contract
  exists; never hide external message ids, file ids, provider request ids,
  idempotency status, partial success state, or retry guidance after a
  side-effect attempt. Idempotency rows must store canonical
  raw responses first, then shape the returned payload per request so a later
  raw replay can recover full details after an earlier compact or ack response.
- The UI should render generic StackOS objects: projects, plugins, workflow
  templates, run plans, resources, artifacts, auth status, action calls,
  context, learnings, experiments, decisions, and tracker tasks/tickets.

## Local Ports

- StackOS daemon and committed UI bundle: `http://127.0.0.1:5180/`
- Vue/Vite dev UI: `http://127.0.0.1:5173/`, proxying `/api` and `/mcp` to
  `http://127.0.0.1:5180`

Do not assume another live localhost port belongs to this project. For example,
`3030` is commonly used by other local apps and is not the StackOS UI.

## Install Lifecycle Rules

Install, repair, upgrade, restart, uninstall, and desktop packaging are one
product lifecycle. When changing any of them, do not stop at a unit test or a
fresh install happy path. Verify the lifecycle state machine end to end:

- install/repair writes or refreshes launchd state, starts the daemon, reaches
  `/api/v1/health`, and then runs doctor;
- restart handles loaded launchd jobs, missing launchd jobs, stale pid files,
  zombie/defunct daemon children, non-StackOS port blockers, and wedged live
  daemons without leaving launchd booted out;
- upgrade preserves `~/.local/share/stackos/stackos.db`, state, skills,
  plugins, MCP registrations, and existing auth references unless an explicit
  migration says otherwise;
- uninstall removes app/autostart/runtime wiring but preserves the project
  database by default;
- repair messages must be operator-readable and actionable. Do not surface raw
  JSON as the primary desktop failure experience.
- Host MCP registration is one lifecycle surface owned by
  `stackos.host_mcp`: Codex CLI, Claude Code, Claude Desktop, Antigravity, Grok, and Hermes
  should use the shared service/adapters, command matcher, CLI discovery, and
  result contract. Do not add host-specific install logic that bypasses this
  layer.
- Saved host MCP commands must run the local stdio `mcp-bridge`, include the
  host-specific `--runtime`, and preserve non-default StackOS host/port,
  data-dir, and state-dir context. Stale registrations that point at an old
  package/app path must be repaired rather than reported healthy.
- Desktop package replacement is part of upgrade. Same-version or same-payload
  app moves must still refresh launchd and host MCP registrations when the
  packaged command path changes.
- macOS desktop signing and notarization are optional for local packaging and
  required for public release evidence. Use `docs/desktop-distribution.md` as
  the source of truth for `CSC_*`, `APPLE_*`, `STACKOS_REQUIRE_SIGNING`,
  `STACKOS_REQUIRE_UPDATE_URL`, `STACKOS_ALLOW_UNSIGNED_RELEASE`, and
  `STACKOS_SKIP_NOTARIZATION`. Do not ask users to paste Apple certificates,
  `.p8` contents, app-specific passwords, or certificate passwords into chat;
  accept them only through local environment variables, keychain profiles, or CI
  secrets. This repository's established release route uses the existing App
  Store Connect API-key trio in private `.env.local`, with its Developer ID
  identity already in the keychain. Inspect the latest successful release
  receipt and existing configuration before requesting new credentials or a
  notarytool profile; a missing example profile is not a blocker for this route.
  Use the maintained wrapper to load only `APPLE_*`/`CSC_*` values privately and
  delegate to the package release commands. It selects API-key authentication,
  removes conflicting profile/Apple-ID and bypass flags, preserves explicit
  caller values, and never prints credentials. Public release builds must pin
  `CSC_NAME` (with `CSC_LINK` optional for import) and use a non-localhost HTTPS
  update URL:
  ```bash
  CSC_NAME="SERGEY RURA (TSHN26FR48)" STACKOS_UPDATE_URL="https://stackos.flowmonkey.io/StackOS/" .venv/bin/python scripts/desktop-release.py preflight
  CSC_NAME="SERGEY RURA (TSHN26FR48)" STACKOS_UPDATE_URL="https://stackos.flowmonkey.io/StackOS/" .venv/bin/python scripts/desktop-release.py build
  ```
  Add `STACKOS_PREFLIGHT_VALIDATE_NOTARY=1` to preflight for live Apple credential
  validation. Keychain-profile and Apple-ID routes remain explicit alternatives
  for other operators through the documented package commands; do not mix them
  into this repository's API-key wrapper.
- Optional agent hosts are advisory when absent or unsupported. They should not
  block install/repair unless StackOS owns an unsafe/stale entry that requires
  repair. Claude Desktop config writes require restarting Claude Desktop before
  that app can see the updated MCP server.

Before signing off desktop or install changes, run the focused daemon CLI tests,
the desktop doctor, a packaged install/repair smoke, and a manual app restart
from the installed `/Applications/StackOS.app`. If a lifecycle bug is found,
add a regression that recreates the broken state, not just the expected final
state.

## Change Checklist

When changing an execution or tool flow, update these together:

1. data model and repository invariant
2. operation spec, schemas, surface policy, examples, and agent guidance
   including response policy, compact fields, raw-only side effects, and ack
   safety
3. MCP/REST/CLI adapter visibility generated from the operation registry
4. permission grant and no-secret auth boundary
5. plugin manifest or workflow template metadata
6. generic UI rendering path
7. tests for direct visibility, grants, auth, and run-plan audit records
8. documentation that names the current StackOS model

Do not add support shims for removed flows. If a flow is replaced, delete the old
route, tool registration, docs, tests, and install asset in the same delivery.

## TPF Token Proxy Filter

Prefix shell commands with `TPF_LLM_TOOL=codex tpf` unless the command is one of:
`cd`, `echo`, `cat`, `head`, `tail`, `mkdir`, `rm`, `mv`, `cp`, `chmod`,
`pwd`, `export`, `source`, `set`, `unset`, `alias`, `read`, `printf`,
`test`, `true`, `false`, `which`, `touch`.

For piped commands, put the pipe in `TPF_PIPE`:

```bash
TPF_PIPE='head -20' TPF_LLM_TOOL=codex tpf git log --oneline
```

Do not wrap redirections, logical OR, background jobs, or subshells.

## Serena MCP

Serena is a repo-singleton Streamable HTTP MCP server on `127.0.0.1:9133`, reached through `.mcp/serena-mcp-wrapper.py` from `.codex/config.toml` and `.mcp.json`. The wrapper is stdio-facing for MCP clients, starts the repo's Serena HTTP process when a client connects, shares that process across local clients/subagents, and stops it after 3600 seconds with no active requests. Do not replace this with direct HTTP-only MCP config; Serena itself will not auto-start without the wrapper.

- Codex MCP name: `serena`
- Project selection: fixed to the repository root ([`.`](./)) by the wrapper env `SERENA_PROJECT`
- Lifecycle commands: `python3 .mcp/serena-mcp-wrapper.py --status`, `python3 .mcp/serena-mcp-wrapper.py --ensure`, `python3 .mcp/serena-mcp-wrapper.py --stop`

On a fresh agent session, the first Serena interaction should be `initial_instructions` once if the MCP client did not already surface it. This confirms the active project, context, modes, languages, and operational tool surface for the session.

Never call `activate_project`; there is no global active project to switch.

Serena is operational tooling only. Use it for code navigation, symbol lookup, references, diagnostics, and precise symbol edits; do not use it for project knowledge, notes, onboarding, task tracking, or management. `.serena/project.yml` activates `no-memories` and explicitly excludes Serena's memory/onboarding tools.

Use `get_symbols_overview`, `find_symbol`, and `find_referencing_symbols` for navigation instead of reading whole files. The first cross-reference query after startup may cold-start the language server.

## StackOS MCP

Use the project StackOS MCP server for StackOS operations when it is available
in the Codex tool list:

- Codex MCP name: `stackos`
- Registration command: `bash scripts/register-mcp-codex.sh --force`
- Bridge command: `.venv/bin/python -m stackos mcp-bridge`
- Daemon URL used by the bridge: `http://127.0.0.1:5180/mcp`

The bridge reads the daemon token from local state and must keep it out of
prompts, logs, and tool arguments. After registering or changing this MCP entry,
restart the Codex session so native `mcp__stackos__...` tools are mounted.
Do not use custom JSON-RPC scripts for normal StackOS agent operations once the
native MCP tools are available.
