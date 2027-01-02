---
id: stackos-agentic-app-flows
status: proposed
type: design
domain: engineering
applies_to:
  - stackos/api/
  - stackos/auth.py
  - stackos/server.py
  - stackos/auth_providers/
  - stackos/actions/
  - stackos/task_delivery.py
  - plugins/linear/plugin.yaml
  - plugins/engineering/
tags: [ingress, connectors, oauth, linear, tailscale, headless, escalation]
---

# Generalized Agentic App Ingress & Connector-Driven Multi-Agent Escalation Plan

## Intent

- **What this capability is:** A connector-driven **Agentic App Ingress, Exposure, and Multi-Agent Orchestration** layer for StackOS that lets external work-management and collaboration platforms (starting with **Linear** as work-management connector #1 and **Tailscale** / **ngrok** as ingress-exposure connectors, extensible to GitHub Apps, Jira, Slack, Asana, and Cloudflare Tunnel) treat StackOS agents as native, assignable participants.
- **Problem being solved:** `stackos headless` currently relies on polling a static queue state and label (`watch`) or manual CLI invocation (`deliver`) under a single tracker credential, and parks for a human whenever a step blocks. Operators cannot delegate, re-assign, `@mention`, or stop specific agents in real time via signed webhooks, expose only the webhook/OAuth ingress paths through a StackOS connector such as Tailscale Funnel, or let a blocked builder consult specialist roles (`architecture`, `requirements-flow-definer`) before interrupting a human owner.
- **Architectural boundary (Zero Hardcoding in Core):**
  1. **Everything external is a Plugin + Connector:** Public tunnel/exposure management (`tailscale`, `ngrok`, or static reverse proxy), OAuth app-actor protocol extensions, webhook signature verification, and outbound session/activity mutations live strictly in StackOS plugins (`plugins/*/plugin.yaml`), `ActionConnector` implementations ([`action-executor.md`](./action-executor.md)), and adapter registries ([`auth-providers.md`](./auth-providers.md)). Core CLI, FastAPI routers, `stackos/headless/`, and `stackos/task_delivery.py` contain zero hardcoded vendor CLI flags (no `--ngrok`), zero hardcoded localhost tunnel ports (no `127.0.0.1:4040`), zero hardcoded vendor OAuth endpoints, and zero `if provider_key == "linear"` orchestration branches.
  2. **Single-engine execution (`engineering.tracked-delivery`):** All planning, readiness review, child-ticket implementation, independent exact-commit review, quota-reset continuation, and process retirement run through daemon-owned `stackos/task_delivery.py` ([`task-tracker.md`](./task-tracker.md)) with `stackos/headless/` owning worktree jail isolation (`Jail`), external tracker synchronization, and Draft PR publication. Do not introduce a second agent loop, parallel JSON session store, or legacy `bounded-slice.yaml` workflow.

## Target State

- **Connector-driven public ingress exposure (`capability: ingress-exposure`):** Operators expose StackOS's public ingress paths (`/api/v1/ingress/agents` and, when interactive OAuth callback reachability is needed, `/api/v1/auth/oauth/callback`) through any installed `ingress-exposure` connector (for example `tailscale` via path-scoped Tailscale Funnel or `ngrok` via `NgrokActionConnector`) or an external TLS reverse proxy, while `/`, `/api/v1/operations/*`, `/api/v1/auth/ui-token`, and `/mcp` remain loopback/tailnet-private ([`security.md`](./security.md)).
- **First-class app agent identities:** Multiple StackOS agent identities (keyed by model such as `claude`, `codex`, `gemini` or by SDLC role such as `architect`, `product`, `reviewer`) install as native app actors in the external platform (e.g., Linear `actor=app` OAuth actors) inside StackOS's encrypted `Credential` + `IntegrationCredential` store with automatic CAS refresh-token rotation and shared workspace `provider-object:*` references.
- **Webhook-driven delegation, re-delegation, prompt continuation, and preemption:**
  - Delegating a ticket or moving a delegated ticket out of backlog into `queueState` fires a signed webhook, emits an immediate `<10s` acknowledgment activity, resolves the target repository via **External Project + optional Human User override** in `repos.yaml` (with Linear Teams suppressed for routing), and starts or resumes `engineering.tracked-delivery`.
  - Unassigning, re-delegating, or sending a stop signal preempts both the daemon's active `task_delivery` invocation (`control_delivery` / `abort_run_plan` retiring `ManagedProcessControl` process groups under `managed_launch_lock`) and any active `SliceLease` command guard so the new delegate or human takes over cleanly without lease or worktree collisions.
  - Re-delegating an unstarted (`not-started`) child slice or paused quota-limited task to another configured builder identity (e.g., switching from `claude` to `codex`) rebinds the pending ticket role assignment while preserving completed prerequisite commits and receipts.
- **Bounded specialist consultation & strict human authority boundary:**
  1. **Delivery & readiness:** `engineering.tracked-delivery` runs through `task_delivery.py` in `.worktrees/<ISSUE>` with per-ticket, per-phase native CLI session continuity (`automatic_delivery.sessions`).
  2. **Specialist consultation (`architecture` / `requirements-flow-definer`):** When `delivery_agent` returns `status="blocked"` requesting technical architecture or product-flow clarification within the current contract, the controller dispatches a bounded read-only consultation to the configured specialist agent identity (updating external `delegate_ref` to that specialist's app actor during consultation and restoring `delegate_ref` afterward), capped by `max_escalations` (default `3`) and a `(role, head_sha, question_digest)` cycle guard.
  3. **Human authority boundary (non-waivable by agents):** Specialist `app_actor_id` identities may clarify code architecture, impact, and requirement consistency within the frozen effective contract, but **cannot** waive required acceptance criteria, approve scope exclusions, authorize external/destructive permissions, or merge pull requests. Only verified human principals in `ownerPrincipalRefs` hold waiver, scope-reduction, and merge authority.
  4. **Independent verification & Draft PR publication:** Every executable child ticket and final delivery passes independent read-only `review_agent` verification and the repository's committed `gateCommand`, publishes/fast-forwards `stackos/<ISSUE>`, opens or updates the Draft PR, links the PR URL to the external agent session, clears `delegate_ref` for human merge review, and moves the external issue to `reviewState`.

## 0. Worktree Bootstrap & Architectural Guardrails

### Base Branch & Worktree Creation
`stackos/headless/`, `plugins/engineering/scripts/bounded_slice.py`, `plugins/engineering/scripts/tracker_actions.yaml`, and the `ea8519c5` / `35d58699` `task_delivery.py` quota-continuation and Linux/preflight hardenings live on `codex/linear-run-slice-1` (PR #36). Create the implementation worktree from `codex/linear-run-slice-1`, **not** `origin/main`:

```bash
git worktree add -b feat/agentic-app-flows /private/tmp/stackos-agentic-app-flows codex/linear-run-slice-1
cd /private/tmp/stackos-agentic-app-flows
```

### Mandatory Engineering, Connector & Hygiene Rules
1. **Public-Repo Hygiene (Hard Gate):** `flowmonkeyio/StackOS` is public. Every committed code file, doc, fixture, and test must contain **zero** private project names, Linear team keys, personal GitHub handles, local usernames, or private tailnet hostnames/IPs. Use generic fixtures (`acme-web`, `acme-api`, `ENG-101`, `alice@example.com`, `stackos-node.tailnet-example.ts.net`).
2. **Zero Hardcoding in StackOS Core:**
   - Do **not** add `--ngrok`, `127.0.0.1:4040`, `tailscale funnel`, vendor OAuth endpoints, or `Linear-Signature` checks into core CLI, `stackos/server.py`, `stackos/task_delivery.py`, or `stackos/headless/runner.py`.
   - Tunnel/funnel exposure must go through `ActionConnector` plugins implementing `capability: ingress-exposure`.
   - OAuth app-actor parameters must go through `OAuthContractAdapterRegistry` in `stackos/auth_providers/`.
   - Webhook verification and payload normalization must go through `AgentIngressAdapterRegistry`.
   - Outbound external session/activity/delegate mutations must go through declarative `action_contracts` in `plugins/engineering/scripts/tracker_actions.yaml`.
3. **Pinned `stackos-connectors==0.2.10` Compatibility (Verified Constraints):**
   - Do **not** bump, fork, or monkey-patch `stackos-connectors==0.2.10`. Account for four verified facts in `0.2.10`:
     1. `ProviderManifest._canonical_auth_catalog` (`stackos/plugins/manifest.py`) expands `auth_methods`, `scopes`, and `auth_protocol` from `stackos_connectors` whenever `auth_catalog_ref: linear` is present, allowing host overlays to append `fields`, `field_order`, and `permission_verification.enforcement` on existing catalog methods (`oauth2_authorization_code`, `personal_api_key`) while forbidding replacement of `auth_protocol` or addition of new `auth_methods` keys on that catalog ref.
     2. `stackos_connectors/connectors/linear/catalog.json` hardcodes `"authorization_params": [["actor", "user"]]` and `"scopes": ["read", "write"]` with `"pkce_mode": "required"`. Passing `actor=app` and `app:assignable,app:mentionable` therefore requires a host-side `OAuthContractAdapter` registered for `linear` when `config_json["actor_mode"] == "app"`, deriving an `OAuthProviderContract` (keeping `pkce_mode="required"`) without altering `provider_key="linear"` or `auth_method_key="oauth2_authorization_code"`.
     3. `ProviderObjectReferenceRepository` (`stackos/repositories/provider_refs.py`) scopes `provider-object:*` safe refs by `(project_id, credential.provider_key, provider_account_id)`. Keeping `credential.provider_key == "linear"` and `CredentialAccount.provider_account_id == str(organization_id)` guarantees every `provider-object:*` ref resolves across human credentials and all app-actor credentials (`claude`, `codex`, `architect`, `product`, `reviewer`) in the same Linear organization.
     4. `PackageActionConnector("linear").execute_native(...)` (`stackos/actions/package_bridge.py`) validates inputs against `0.2.10`'s `catalog.json` (`additionalProperties: false`, which lacks `delegateId` on `IssueCreateInput` / `IssueUpdateInput` and lacks `delegate` in `issues.list` / `issues.search` filters, and whose bundled `.graphql` files do not select `delegate`). Therefore, `LinearActionConnector` (`stackos/actions/linear.py`) must execute both new `agent_sessions.*` / `agent_activities.*` actions **and** `delegate_ref`-aware `issues.*` documents using StackOS-bundled fixed `.graphql` files under `plugins/linear/graphql/` directly via `LinearIntegration.call(...)` (preserving `LINEAR_MAX_REQUEST_BYTES`, `LINEAR_MAX_RESPONSE_BYTES`, QPS bucket limiting, `write` zero-retry semantics, and `_safe_output` ref projection).
4. **Dual Middleware Alignment & Outbound Sanitization:**
   - Any public webhook prefix added to `_PUBLIC_INGRESS_PREFIXES` in `stackos/server.py` (`HostHeaderMiddleware`) **must** also be added to `WHITELIST_PREFIXES` in `stackos/auth.py` (`BearerTokenMiddleware`) with an explicit threat-model note, otherwise FastAPI rejects external webhooks with `HTTP 401 missing bearer token`.
   - Every outbound activity string (`thought`, `action`, `elicitation`, `response`, `error`) and Decision Card sent to an external provider must pass through `runner.clean()` secret redaction plus workspace path scrubbing (stripping absolute host paths and `.worktrees/<ISSUE>` prefixes to repo-relative paths).

## 1. File Reuse vs. Adjust vs. Add Inventory

| Action | Path | Responsibility |
| :--- | :--- | :--- |
| **Reuse (unchanged)** | `stackos/db/model_auth.py` | Encrypted `IntegrationCredential`, `Credential`, `CredentialAccount`, `CredentialScope`, `OAuthState`, `CredentialRefreshEvent` |
| **Reuse (unchanged)** | `stackos/repositories/provider_refs.py` | `ProviderObjectReferenceRepository` (`provider-object:*` scoped by `(project_id, "linear", organization_id)`) |
| **Reuse (unchanged)** | `stackos/host_mcp/adapters/*` | Native CLI invocation, `quota_reset_at` stream extraction, and session resumption (`--resume`, `codex exec resume`, `--conversation`) |
| **Adjust** | `stackos/auth.py` & `stackos/server.py` | Add `/api/v1/ingress/agents` to both `WHITELIST_PREFIXES` (`BearerTokenMiddleware`) and `_PUBLIC_INGRESS_PREFIXES` (`HostHeaderMiddleware`), plus dynamic `oauth_callback_host` validation when an `ingress-exposure` connector is active |
| **Adjust** | `stackos/auth_providers/repository/{oauth,resolution,testing}.py` | Delegate OAuth contract lookup, consent URL building, token exchange/refresh, scope satisfaction, and app-actor identity verification through `OAuthContractAdapterRegistry` (falling back to `stackos_connectors.auth`) |
| **Adjust** | `plugins/linear/plugin.yaml` & `stackos/actions/linear.py` | Overlay `actor_mode` (`user` / `app`) and `webhook_secret` fields on `oauth2_authorization_code`; add local fixed `.graphql` transport via `LinearIntegration.call` for `delegate_ref`-enabled `issues.*` and `agent_sessions.{get,create_on_issue,update}` + `agent_activities.create` |
| **Adjust** | `stackos/actions/__init__.py` | Register `tailscale` (`TailscaleActionConnector`) and `ngrok` (`NgrokActionConnector`) in `_CLASS_CONNECTOR_SPECS` / `_CONNECTOR_EXPORTS` |
| **Adjust** | `plugins/engineering/scripts/tracker_actions.yaml` & `bounded_slice.py` | Add declarative `hydrate_session`, `open_session`, `emit_activity`, `link_external_url`, and `set_delegate` `action_contracts`; extend `RepoSpec` backwards-compatibly with provider-neutral `bindings` (`project` + optional `users` overrides) and `specialistAgents` / `maxEscalations` |
| **Adjust** | `stackos/repositories/tracker/mutations.py` | Authorize `plan-tickets` step grants to apply `TrackerDeliveryScopeExclusion` (`status="skipped"` with `metadata_json.delivery_scope`) on owner-waived `not-started` child tickets without requiring manual `take_over` |
| **Adjust** | `stackos/task_delivery.py` | Emit structured lifecycle hooks for external agent activities (including `quota_reset_at` cooldown status), support bounded read-only specialist consultation on `agent_blocked` before parking, and support human re-delegation of `not-started` tickets across configured builder roles |
| **Adjust** | `stackos/headless/{lease,jail,tracker,runner}.py` | Coordinate `SliceLeases.preempt(...)` with daemon `control_delivery` / `abort_run_plan`; allow fast-forward Draft PR branch updates on resumed runs; wire per-agent `credential_ref` execution and path-scrubbed outbound activities |
| **Adjust** | `stackos/cli/app.py` | Register `stackos agent-ingress` CLI command group |
| **Add** | `plugins/tailscale/plugin.yaml` & `stackos/actions/tailscale.py` | First-class Tailscale plugin and `TailscaleActionConnector` implementing `ingress-exposure` (`tailscale.ingress.{status,expose,revoke}`) using path-scoped Tailscale Funnel |
| **Add** | `plugins/ngrok/plugin.yaml` & `stackos/actions/ngrok.py` | Optional ngrok plugin and `NgrokActionConnector` implementing the identical `ingress-exposure` capability (`ngrok.ingress.{status,expose,revoke}`) without CLI hardcoding |
| **Add** | `plugins/linear/graphql/*.graphql` | StackOS-bundled fixed GraphQL documents for `agent_sessions`, `agent_activities`, `viewer_agent_identity`, and `delegate`-aware issue queries/mutations |
| **Add** | `stackos/auth_providers/oauth_adapters.py` | Provider-neutral `OAuthContractAdapter` protocol + `OAuthContractAdapterRegistry` + Linear `actor=app` adapter |
| **Add** | `stackos/ingress/agents.py` & `stackos/ingress/linear_agents.py` | Provider-neutral `NormalizedAgentEvent`, `AppAgentIdentity` resolver, `AgentIngressAdapterRegistry`, Project+User target resolver, and `LinearAgentIngressAdapter` |
| **Add** | `stackos/api/agent_ingress.py` | FastAPI `POST /api/v1/ingress/agents/{provider}/{agent_key}` webhook endpoint (raw-body signature check via `AgentIngressAdapter`, replay window, SQLite dedupe, self-echo suppression, `<5s` `200 OK` ACK) |
| **Add** | `stackos/cli/agent_ingress_commands.py` | Connector-driven `stackos agent-ingress {expose,revoke,status,auth}` CLI commands using `--exposure-connector <provider>` or `--public-base-url` |
| **Add** | `tests/test_agent_app_ingress.py` | Offline deterministic unit and integration test suite covering connectors, auth, security, routing, preemption, quota/re-delegation, and specialist escalation |

## 2. Generalized Connector & Orchestration Contracts

### 2.1 Public Ingress Exposure Capability (`capability: ingress-exposure`)
Instead of hardcoding tunnel CLIs in StackOS core, any exposure plugin contributes a provider implementing `capability: ingress-exposure` with three curated `ActionConnector` actions:

- **`<provider>.ingress.status`** (`risk_level: read`): Inspects local tunnel/daemon availability, TLS hostname, and active path mappings.
- **`<provider>.ingress.expose`** (`risk_level: write`):
  - Input schema: `{"local_port": 5180, "paths": ["/api/v1/ingress/agents"], "include_oauth_callback": false}` where `paths` is strictly validated against StackOS's allowlisted public ingress prefixes (`/api/v1/ingress/agents`, `/api/v1/ingress/slack`, `/api/v1/ingress/hubspot`, and `/api/v1/auth/oauth/callback` only when `include_oauth_callback=true`). Attempting to expose `/`, `/api/v1/operations`, `/api/v1/auth/ui-token`, or `/mcp` fails `ActionConnector.validate()` immediately.
  - Output schema: `{"public_base_url": "<verified-tls-origin>", "exposed_paths": ["/api/v1/ingress/agents"], "path_scoped": true}`.
  - **`TailscaleActionConnector` (`stackos/actions/tailscale.py`)**: Executes `tailscale status --json` (via `ManagedProcessControl` without a shell) to verify tailnet DNS/Funnel capability, then configures path-scoped Funnel (`tailscale funnel --bg --set-path=<path> 127.0.0.1:<local_port>`) for each allowlisted path only. The StackOS Web UI (`/`), REST operations (`/api/v1/operations/*`), and MCP (`/mcp`) are never mounted on Funnel and remain reachable solely over private `tailscale0` / `127.0.0.1`.
  - **`NgrokActionConnector` (`stackos/actions/ngrok.py`)**: Manages a background `ngrok` tunnel session or inspects a configured `ngrok` agent API endpoint from Account config (never hardcoded in core CLI), warning when `path_scoped` is `false` that `HostHeaderMiddleware` + `BearerTokenMiddleware` enforce path isolation at the daemon boundary.
- **`<provider>.ingress.revoke`** (`risk_level: write`): Tears down the exposed path rules (`tailscale funnel --set-path=<path> off` or stopping the managed tunnel session).

### 2.2 `AppAgentIdentity` & `OAuthContractAdapterRegistry`
App agent identities are stored as standard StackOS `Credential` rows (`provider_key="linear"`, `auth_method_key="oauth2_authorization_code"`, `display_name=f"agent:{agent_key}"`) with non-secret routing metadata in `Credential.config_json` and all secrets (`client_id`, `client_secret`, `webhook_secret`, `access_token`, `refresh_token`) encrypted inside `IntegrationCredential`:

```json
{
  "auth_method_key": "oauth2_authorization_code",
  "actor_mode": "app",
  "agent_key": "claude",
  "role": "delivery_agent",
  "host_key": "claude-code",
  "model": "claude-sonnet-4-6",
  "app_actor_id": "00000000-0000-4000-8000-000000000101",
  "organization_id": "00000000-0000-4000-8000-000000000999",
  "scope_status": "known",
  "webhook_enabled": true
}
```

- **Host `OAuthContractAdapter` protocol (`stackos/auth_providers/oauth_adapters.py`):**
  - `plugins/linear/plugin.yaml` overlays optional `actor_mode` (`user` default, `app` for installable workspace agents), `agent_key`, `role`, and secret `webhook_secret` fields onto `oauth2_authorization_code` (100% compliant with `ProviderManifest._canonical_auth_catalog`).
  - When `actor_mode == "app"`, `LinearOAuthContractAdapter` derives the `OAuthProviderContract` from `connector_auth.get_auth_contract("linear", method="oauth2_authorization_code")` via `dataclasses.replace`, setting `authorization_params=(("actor", "app"),)` and `scopes=("read", "write", "app:assignable", "app:mentionable")` while keeping `pkce_mode="required"` (S256 PKCE), the catalog token endpoint, and `scope_separator=","`.
  - After authorization-code exchange, `account.test` runs `plugins/linear/graphql/viewer_agent_identity.graphql` (`viewer { id name app organization { id name } }`), rejects the setup if `actor_mode == "app"` and `viewer.app` is not `true`, persists `CredentialAccount.provider_account_id = str(organization.id)` so `provider-object:*` safe refs are shared workspace-wide, and records `app_actor_id = str(viewer.id)`.

### 2.3 `NormalizedAgentEvent` & `AgentIngressAdapterRegistry`
Each work-management plugin registers an `AgentIngressAdapter` (`verify_and_parse(headers, raw_body, resolved_credential) -> list[NormalizedAgentEvent]`) so `stackos/api/agent_ingress.py` contains zero vendor payload parsing:

- `provider_key`: `"linear"` (extensible to `"github"`, `"jira"`, `"slack-bot"`, `"asana"`)
- `agent_key`: target configured agent identity key
- `delivery_id`: provider delivery GUID (e.g., `Linear-Delivery`)
- `dedupe_key`: `(provider_key, agent_key, external_session_id or external_ticket_id, event_kind, activity_id or delivery_id)`
- `event_kind`: `"session_created" | "session_prompted" | "delegated" | "redelegated" | "undelegated" | "status_changed" | "stop_requested"`
- `external_ticket_id`, `external_ticket_key`, `external_ticket_url`
- `external_project`: `ExternalProjectRef(id, slug, name) | None` (zero team fields)
- `external_session_id`: `str | None`
- `trigger_actor`: `ExternalActor(id, email, name, is_app_actor)`
- `human_owner`: `ExternalActor(id, email, name) | None`
- `prompt_body`: `str | None`

### 2.4 Target Resolution (`repos.yaml`, Teams Suppressed)
Extend `RepoSpec` in `plugins/engineering/scripts/bounded_slice.py` backwards-compatibly so existing `repos.yaml` files remain 100% valid:

```yaml
repos:
  acme-web:
    path: ~/code/acme-web
    projectId: 17
    gateCommand: [make, verify]
    maxEscalations: 3
    bindings:
      - provider: linear
        projectSlug: acme-web-slug      # matches project id, slugId, or normalized project name
        users:
          - userEmail: alice@example.com
            pathOverride: ~/code/acme-web-alice
            roleOverrides:
              delivery_agent: {host_key: claude-code, model: claude-opus-4-7}
```

**Resolution Precedence & Safeguards:**
1. **Human Principal Extraction:** Resolve the human user from the first non-app actor in `(trigger_actor, session_creator, issue_assignee)` after excluding every `actor` where `actor.is_app_actor` is `true` or `actor.id` matches any registered StackOS `app_actor_id`. When `claude` consults `architect`, `agentSession.creator` is `claude`; filtering out `app_actor_id` preserves `alice@example.com`'s user binding.
2. **Deterministic Precedence:**
   1. `(provider, project, human_user)` override
   2. `(provider, project)` match
   3. Explicit `(provider, human_user, defaultTarget: true)` fallback (only when opted in; ambiguous multi-default configs fail `repos.yaml` validation at load time)
   4. **Unmapped -> Elicit, Never Guess:** Emit a sanitized `elicitation` activity naming the ticket key, observed project slug/name, and required `repos.yaml` `bindings` snippet without acquiring a `SliceLease` or creating a `RunPlan`.
3. **Strict Team Suppression Boundary:** Never inspect `issue.team` in webhook filtering, queue admission, or `repos.yaml` target matching. Two projects inside the same Linear team route cleanly to distinct repositories. `issue.team_ref` remains strictly internal to `Tracker.move()` / `Tracker.set_label()` because Linear's GraphQL schema scopes `WorkflowState` and `IssueLabel` IDs per team.

## 3. Phase-by-Phase Implementation Details

### Phase 1: Exposure Connectors (`tailscale`, `ngrok`), `actor=app` OAuth Adapter & CLI Bootstrap
**Files:** `plugins/tailscale/plugin.yaml`, `stackos/actions/tailscale.py`, `plugins/ngrok/plugin.yaml`, `stackos/actions/ngrok.py`, `stackos/actions/__init__.py`, `stackos/auth_providers/oauth_adapters.py`, `stackos/auth_providers/repository/{oauth,resolution,testing}.py`, `stackos/cli/agent_ingress_commands.py`

1. **Exposure Connector Commands (Zero Vendor Flags in CLI):**
   - `stackos agent-ingress expose --connector <provider> [--include-oauth-callback]`
   - `stackos agent-ingress status [--connector <provider>]`
   - `stackos agent-ingress revoke --connector <provider>`
   - Dispatches `<provider>.ingress.{expose,status,revoke}` through `ActionConnectorRegistry`, updating runtime allowed `oauth_callback_host` from the connector's verified `public_base_url` when `include_oauth_callback=true` (or reading `--public-base-url` when an external reverse proxy such as Caddy/Cloudflare fronts `127.0.0.1:5180`).
2. **App-Actor OAuth Bootstrap Command:**
   - `stackos agent-ingress auth <provider> <agent_key> --role <role> [--host-key ...] [--model ...] [--client-id-env ...] [--client-secret-env ...] [--webhook-secret-env ...] [--exposure-connector <provider> | --public-base-url <origin>] [--attach-project <id>]`
   - Reads secrets exclusively from named environment variables or stdin prompts (never raw secret literals in argv).
   - Creates/updates the global `Credential` + encrypted `IntegrationCredential` (`actor_mode="app"`, `agent_key`, `role`), starts an `OAuthState` S256 PKCE transaction via `AuthRepository.start()`, and prints:
     - Exact **OAuth Callback URI**: `<public-base-url>/api/v1/auth/oauth/callback`
     - Exact **Agent Webhook URL**: `<public-base-url>/api/v1/ingress/agents/<provider>/<agent_key>`
     - Provider **Install / Authorize URL** produced by `OAuthContractAdapter` (for Linear: `actor=app`, `scope=read,write,app:assignable,app:mentionable`, `code_challenge_method=S256`).
   - Waits for the daemon's `/api/v1/auth/oauth/callback` completion (and automatically revokes temporary `/api/v1/auth/oauth/callback` funnel exposure if `--exposure-connector` opened it solely for bootstrap, leaving only `/api/v1/ingress/agents` exposed), runs `AuthRepository.test()` to verify `viewer.app == true` and record `organization_id` + `app_actor_id`, and confirms CAS refresh readiness.

### Phase 2: StackOS-Bundled Linear GraphQL Actions & Declarative `tracker_actions.yaml` Contracts
**Files:** `plugins/linear/plugin.yaml`, `plugins/linear/graphql/*.graphql`, `stackos/actions/linear.py`, `plugins/engineering/scripts/tracker_actions.yaml`, `stackos/headless/tracker.py`

1. **Direct Fixed-Document Transport in `LinearActionConnector` (`stackos/actions/linear.py`):**
   - Extend `LinearActionSpec` with `local_document: str | None = None`. Whenever `spec.local_document` is set or `delegate_ref` is supplied on `issues.{get,list,search,create,update}`, load the fixed `.graphql` file from `plugins/linear/graphql/` (and wheel `_assets/plugins/linear/graphql/`) and execute via `LinearIntegration.call(...)` with `get_bucket(project_id=request.project_id, kind="linear", qps=LinearIntegration.default_qps)`, bypassing `0.2.10`'s closed `IssueUpdateInput` / `IssueCreateInput` schema while passing responses through `_safe_output(..., refs=refs)`.
   - Add `"delegate_ref": ("delegateId", "user")` to `_ISSUE_PATCH_REFS`, `"delegate": "user"` to `_FIELD_OBJECT_TYPES`, and `delegate_ref` filtering to `_filter_for_action`.
   - **Ownership Invariant:** Agent delegation and specialist handoffs mutate **only `delegate_ref`** (`delegateId`). `assignee_ref` (`assigneeId`) is never modified by StackOS so human ticket ownership remains intact.
2. **Curated Agent Session & Activity Actions (`plugins/linear/plugin.yaml`):**
   - `linear.agent_sessions.get` (`agent_session_ref` or raw ingress session ID resolved into a `linear.agent-session` safe ref): hydrates `agentSession` state, `externalUrls`, `creator { id name email app }`, and `issue { id identifier title description url project { id slugId name } assignee { id name email app } delegate { id name email app } state { id name type } labels { nodes { id name } } team { id } }`.
   - `linear.agent_sessions.create_on_issue`: `agentSessionCreateOnIssue(input: { issueId })` for status/delegation webhooks that arrive without an existing session.
   - `linear.agent_activities.create`: `agentActivityCreate(input: { agentSessionId, content })` supporting `thought`, `action`, `elicitation`, `response`, and `error`.
   - `linear.agent_sessions.update`: `agentSessionUpdate(id, input: { addedExternalUrls })` to attach Draft PR URLs.
3. **Declarative Engineering Tracker Contracts (`plugins/engineering/scripts/tracker_actions.yaml`):**
   - Add provider-neutral contract keys `hydrate_session`, `open_session`, `emit_activity`, `link_external_url`, and `set_delegate` mapped via `tracker_map` so `stackos/headless/tracker.py` executes every external session/activity/delegate operation without referencing `linear.*` action names in Python code.

### Phase 3: Signed Webhook Ingress, Dual Middleware Wiring, `<10s` Thought SLA & Echo Suppression
**Files:** `stackos/auth.py`, `stackos/server.py`, `stackos/api/__init__.py`, `stackos/api/agent_ingress.py`, `stackos/ingress/agents.py`, `stackos/ingress/linear_agents.py`

1. **Dual Middleware & Router Wiring:**
   - Add `"/api/v1/ingress/agents"` to `_PUBLIC_INGRESS_PREFIXES` in `stackos/server.py` (`HostHeaderMiddleware`, preventing `HTTP 421` on tunnel `Host:` headers) **and** to `WHITELIST_PREFIXES` in `stackos/auth.py` (`BearerTokenMiddleware`, preventing `HTTP 401 missing bearer token`, with a threat-model comment matching `slack` and `hubspot`).
   - Mount `POST /api/v1/ingress/agents/{provider}/{agent_key}` in `stackos/api/__init__.py`.
2. **Signature Verification, Replay Guard, Dedupe & Fast `<5s` ACK:**
   - Look up the connected global `Credential` for `(provider, agent_key)` (`actor_mode == "app"`, `webhook_enabled == true`) and decrypt its `webhook_secret` via `AuthRepository` (`local_admin=True`).
   - Enforce a `1 MiB` streaming body limit (checking both `Content-Length` and chunked stream byte count before buffering), delegate constant-time HMAC signature verification and replay-window validation (`abs(now_ms - webhookTimestamp) <= 60_000` for Linear) to `AgentIngressAdapterRegistry.get(provider)`, and return `HTTP 401` on any signature or timestamp failure.
   - Persist atomic deduplication receipts in SQLite keyed by `(provider, delivery_id)` and semantic `dedupe_key` so webhook retries are idempotent no-ops.
   - **Self-Actor Echo Suppression:** Ignore `Issue` and `Comment` data-change events whose `trigger_actor.id` belongs to the set of registered StackOS `app_actor_id`s in that workspace, while **allowing** `AgentSessionEvent` (`session_created` / `session_prompted`) explicitly targeted to `{agent_key}` when another StackOS role delegates a consultation to `{agent_key}`.
   - Schedule background dispatch on the daemon executor and immediately return `HTTP 200` `{"ok": true}`.
3. **Under-10s Initial `thought` SLA & Event Routing:**
   - For `session_created`, the background worker's very first network call emits a sanitized `thought` activity (`"Resolving project target (<role>)..."`) under `{agent_key}`'s credential **before** full issue hydration, `repos.yaml` lookup, or `git fetch`.
   - For `Issue` webhooks:
     - Transition into `queueState` (`Todo`) while `delegate` matches `{agent_key}` opens/reuses an agent session via `open_session` and starts tracked delivery.
     - `delegate` changed away from `{agent_key}` (`undelegated` / `redelegated`) or an `AgentSessionEvent` `stop_requested` directive immediately triggers daemon preemption for that ticket.

### Phase 4: Single-Engine `task_delivery.py` Integration, Preemption, Quota/Re-Delegation & Specialist Escalation
**Files:** `stackos/task_delivery.py`, `stackos/repositories/tracker/mutations.py`, `stackos/headless/{lease,jail,runner,tracker}.py`

1. **Coordinated Preemption (`task_delivery.py` + `lease.py`):**
   - Record `ticket_ref`, `run_plan_id`, `task_key`, and `agent_key` in `SliceLeases` metadata (`stackos/headless/lease.py`).
   - On `stop_requested`, `undelegated`, or `redelegated`, invoke daemon `control_delivery(..., action="pause", reason=...)` (or `abort_run_plan` on terminal cancellation) to atomically fence dispatch and retire active native CLI `ActiveInvocation` / `ManagedProcessControl` process groups under `managed_launch_lock`, and call `SliceLeases.preempt(scope, ticket_ref, reason)` to terminate any in-flight `bootstrap` / `gate` / `draft` command group within `<= 5s`.
2. **Worktree Preservation & Fast-Forward PR Updates (`jail.py`, `runner.py`):**
   - Keep `.worktrees/<ISSUE>` on `stackos/<ISSUE>` across `session_prompted` follow-ups, specialist consultations, and owner-reply resumptions (verifying `jail.verify_protected()` against the pinned control-plane baseline).
   - Update `Delivery._prepare()` and `Jail.publish()` (`stackos/headless/jail.py`) so a resumed run whose previously published commit matches the remote branch tip pushes a verified fast-forward descendant (`--force-with-lease=refs/heads/stackos/<ISSUE>:<prior_published_sha>`) and updates the existing Draft PR instead of failing with `JailViolation("The issue branch already exists on the remote")`.
3. **`plan-tickets` Scope-Exclusion Grant Alignment (`mutations.py`):**
   - Update `stackos/repositories/tracker/mutations.py` so an active `plan-tickets` workflow step grant may record `TrackerDeliveryScopeExclusion` (`status="skipped"` with `metadata_json.delivery_scope`) on `not-started` child tickets when reconciling owner-approved scope waivers, avoiding manual `take_over` deadlocks while still forbidding arbitrary child completion or deletion.
4. **Subscription Quota Cooldown & Mid-Plan Builder Re-Delegation (`task_delivery.py`):**
   - Build directly on `ea8519c5`'s native `AgentRunResult.quota_reset_at` (Unix epoch seconds extracted strictly from structured host protocol events, never from untrusted agent prose):
     - Extend native protocol reset-deadline extraction to Codex and Antigravity host adapters alongside Claude Code.
     - When `_queue_quota_continuation()` schedules a `:quota` wakeup timer (`<= 6h`), emit a sanitized external `thought` / status activity stating the exact UTC reset timestamp so operators see why the ticket is paused without marking it failed.
     - If a human operator re-delegates the external issue (or an unstarted child slice) to a different configured builder identity (e.g., `claude` -> `codex`) while the task is paused, stopped, or waiting on a `:quota` timer on a clean baseline (`HEAD == base_commit_sha`, no dirty `owned_work`), cancel the pending `:quota` timer, update `agent_assignments[ticket_key]` for `not-started` / clean-baseline tickets to the newly delegated builder role, preserve all completed prerequisite tickets and commits, and drain delivery immediately.
5. **Bounded Specialist Consultation & Human Waiver Authority (`task_delivery.py`, `runner.py`):**
   - Map configured specialist `AppAgentIdentity` rows onto `engineering.tracked-delivery` roles (`architecture` for technical/design blockers, `requirements-flow-definer` for product/flow questions, `delivery-reviewer` for `review_agent`).
   - When `delivery_agent` returns `status="blocked"` with structured `outputs` requesting `consult_role` in `{"architecture", "requirements-flow-definer"}`:
     - Verify `hop_count < max_escalations` (default `3`), verify `consult_role` has a configured agent binding, and verify `(consult_role, current_head_sha, question_sha256)` has not already been consulted (cycle guard).
     - Enforce the **Human Authority Filter**: if the blocker requests a scope waiver, `not_applicable` criterion disposition, write-budget increase, or external permission grant, bypass specialist consultation and escalate directly to the human owner.
     - Otherwise, run the specialist role in a read-only sandbox (`effective_agent_sandbox(..., "read-only")`) with a structured **Handoff Packet** (issue brief, frozen effective contract summary, `git diff --stat` against `base_commit_sha`, escalating question, and prior consultation receipts), updating external `delegate_ref` to the specialist's `app_actor_id` while running and restoring `delegate_ref` to the builder afterward.
     - If the specialist returns `status="success"` with `guidance`, append the consultation receipt to ticket `context_json["specialist_consultations"]`, unblock the ticket, and resume `delivery_agent`'s retained `thread_id` in `automatic_delivery.sessions["delivery"]`.
     - If the specialist returns `blocked` / `needs_human` or `hop_count >= max_escalations`, clear `delegate_ref` (or leave the session awaiting human input), apply `ownerLabel`, and emit a path-scrubbed, secret-redacted `elicitation` activity.
   - When human `session_prompted` input arrives on an active or parked session:
     - Verify the prompting actor against `ownerPrincipalRefs` before granting waiver, scope-exclusion, or unblock authority (prompts from non-owner workspace members when `ownerPrincipalRefs` is non-empty are rejected with a safe `error` activity explaining that owner authorization is required), wrap the body as untrusted operator input in `metadata_json["owner_replies"]`, and resume `task_delivery`.

## 4. Offline Deterministic Test Plan (`tests/test_agent_app_ingress.py`)

All tests must execute 100% offline (`uv run --frozen pytest -q tests/test_agent_app_ingress.py`) using `fastapi.testclient.TestClient`, `httpx.MockTransport`, mocked `ManagedProcessControl` subprocesses, and temporary local Git repositories - zero live network, Tailscale, ngrok, or Linear calls:

1. **Connector-Driven Ingress Exposure (`TailscaleActionConnector` & `NgrokActionConnector`):**
   - Verifies `tailscale.ingress.expose` allows `/api/v1/ingress/agents` (and `/api/v1/auth/oauth/callback` only when `include_oauth_callback=true`), invokes path-scoped `tailscale funnel` argv without a shell, and **rejects** `/`, `/api/v1/operations`, `/api/v1/auth/ui-token`, and `/mcp` during `validate()`.
   - Verifies `ngrok.ingress.expose` and `tailscale.ingress.revoke` lifecycle and confirms zero vendor CLI flags exist on core `stackos agent-ingress` commands beyond `--connector` / `--exposure-connector`.
2. **Dual Middleware Security (`HostHeaderMiddleware` + `BearerTokenMiddleware`) & Body Limits:**
   - Verifies external tunnel `Host: stackos-node.tailnet-example.ts.net` **without** an `Authorization: Bearer` header succeeds on `POST /api/v1/ingress/agents/linear/claude` (neither `421` nor `401 missing bearer token`), while the same external `Host:` header is rejected with `421` on `/`, `/api/v1/auth/ui-token`, `/api/v1/operations/*`, and `/mcp`.
   - Verifies raw-body `Linear-Signature` HMAC-SHA256 validation, `401` on tampered bytes, `401` on `webhookTimestamp` drift `> 60s`, and `413` on chunked payloads exceeding `1 MiB`.
3. **Fast `<5s` ACK, SQLite Deduplication, Self-Echo Suppression & Outbound Path/Secret Redaction:**
   - Verifies `{"ok": true}` `200` ACK, duplicate `Linear-Delivery` suppression, dropping of `Issue` / `Comment` webhooks authored by registered StackOS `app_actor_id`s while honoring cross-agent `AgentSessionEvent` consultations, and confirms outbound `agent_activities` strip secrets (`ghp_...`, `lin_oauth_...`) and scrub `/private/tmp/.../.worktrees/ENG-101/` paths to repo-relative paths.
4. **Host `OAuthContractAdapter` (`actor=app` + PKCE), Shared `provider-object:*` Refs & CAS Refresh:**
   - Verifies `LinearOAuthContractAdapter` builds `actor=app` + `read,write,app:assignable,app:mentionable` + S256 PKCE URLs under pinned `stackos-connectors==0.2.10` without violating `ProviderManifest._canonical_auth_catalog`.
   - Verifies `viewer.app == true` enforcement, confirms `provider-object:*` refs minted by `claude` resolve under `codex`, `architect`, and `reviewer` via shared `(project_id, "linear", organization_id)`, and proves CAS `refresh_token` rotation.
5. **Direct Fixed-GraphQL `delegate_ref` & Session Actions + Project/User Routing (Teams Suppressed):**
   - Verifies `LinearActionConnector` executes `issues.update` with `delegate_ref` (`delegateId`, including `null` clear) and `agent_sessions.{get,create_on_issue,update}` + `agent_activities.create` via local `.graphql` assets without tripping `0.2.10`'s closed `IssueUpdateInput` validator.
   - Verifies `(project, user)` > `project` > explicit `defaultTarget` precedence, proves two projects in the **same Linear team** resolve to distinct Git repos, proves app-delegated sessions preserve human `assignee` overrides, and confirms unmapped projects emit `elicitation` with zero leases acquired.
6. **Single-Engine `task_delivery` Escalation, Quota Cooldown, Re-Delegation, Preemption & Fast-Forward PR Update:**
   - Verifies `<10s` initial `thought`, `plan-tickets` scope-exclusion (`TrackerDeliveryScopeExclusion`) without manual `take_over`, builder `blocked` -> read-only `architecture` consultation (preserving human `assignee` and builder `thread_id` in `automatic_delivery.sessions`), and rejection of agent-attempted scope waivers in favor of human `ownerPrincipalRefs` elicitation.
   - Verifies `max_escalations=3` ping-pong cap, non-owner `session_prompted` rejection when `ownerPrincipalRefs` is configured, native `quota_reset_at` cooldown activity + human re-delegation from `claude` to `codex` on a clean baseline, coordinated `control_delivery` + `SliceLeases.preempt` process-group retirement on stop/unassign, and fast-forward Draft PR branch update + `agentSessionUpdate(addedExternalUrls=[pr_url])`.

## 5. Execution & Verification Sequence for the Worktree Agent

Execute in four clean, reviewable commits inside `/private/tmp/stackos-agentic-app-flows`:

1. **Commit 1 - Exposure Connectors (`tailscale`, `ngrok`) & Host `OAuthContractAdapter` (`actor=app`):**
   - Add `plugins/tailscale/plugin.yaml`, `stackos/actions/tailscale.py`, `plugins/ngrok/plugin.yaml`, `stackos/actions/ngrok.py`, `stackos/auth_providers/oauth_adapters.py`, and wire `OAuthLifecycleMixin` / `CredentialResolutionMixin` / `CredentialTestingMixin` + `plugins/linear/plugin.yaml` `actor_mode` overlay.
2. **Commit 2 - StackOS-Bundled Linear Agent/Delegate GraphQL Actions & `repos.yaml` Bindings:**
   - Add `plugins/linear/graphql/*.graphql`, direct `LinearIntegration.call` local-document execution + `delegate_ref` in `stackos/actions/linear.py`, declarative `action_contracts` in `plugins/engineering/scripts/tracker_actions.yaml`, and `bindings` / `maxEscalations` in `plugins/engineering/scripts/bounded_slice.py`.
3. **Commit 3 - Generalized Agent Webhook Ingress, Dual Middleware & Connector-Driven CLI:**
   - Add `stackos/ingress/{agents,linear_agents}.py`, `stackos/api/agent_ingress.py`, update `stackos/auth.py` (`WHITELIST_PREFIXES`) + `stackos/server.py` (`_PUBLIC_INGRESS_PREFIXES`), and add `stackos/cli/agent_ingress_commands.py`.
4. **Commit 4 - `task_delivery` Specialist Consultation, Preemption, Quota Re-Delegation & Offline Tests:**
   - Update `stackos/repositories/tracker/mutations.py`, `stackos/task_delivery.py`, `stackos/headless/{lease,jail,tracker,runner}.py`, canonical `docs/unattended-delivery.md` in-place guidance, and `tests/test_agent_app_ingress.py`.

### Required Proof Commands Before Signoff
```bash
uv run --frozen pytest -q tests/test_agent_app_ingress.py
uv run --frozen pytest -q tests/unit/test_documentation_routes.py
uv run --frozen pytest -q -k "headless or linear or ingress or auth_provider or task_delivery"
uv run --frozen ruff check stackos plugins tests
uv run --frozen mypy stackos
```
