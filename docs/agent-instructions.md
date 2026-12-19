# Scoped instructions for StackOS agents

These rules extend the [root instructions](../AGENTS.md). Read the sections
that apply before acting. File and command paths are relative to the repository
root unless specified otherwise.

## Communications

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
  Direct sends support simple non-workflow requests. In a workflow, check the
  active step grant for the exact operation. [Send and reply](./operations-communications.md#sending-and-replying)
  use different scopes. `communication.send` requires explicit `targets` and
  `communication.reply` requires origin `sources`.
  [Batch delivery](./operations-communications.md#batch-delivery-and-history)
  requires its own `communication.sendBatch` grant with `targets`.
  For a workflow that declares a provider action, verify its exact action ref
  in both the step and the [`action.execute` grant](./run-plans.md#grants).
  Pass `run_id` beside `arguments` in `toolbox.call`. The bridge supplies the token.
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

## Workspace and Project Selection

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

## Workflow Setup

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
  [workflow setup lifecycle](./workflow-templates.md#agent-workflow-setup-lifecycle).
  `workflowExtension.upsert` preserves omitted fields by default; use
  `clear_fields_json` with merge for field-level clearing, or
  `update_mode="replace"` only for reviewed full rewrites.

## Response Modes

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
