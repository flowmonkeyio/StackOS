---
id: stackos-agentic-app-flows
status: proposed
type: design
domain: engineering
applies_to:
  - stackos/api/
  - stackos/auth_providers/
  - stackos/actions/linear.py
  - plugins/linear/plugin.yaml
  - plugins/engineering/
tags: [ingress, oauth, linear, headless, escalation]
---

# Generalized Agentic App Ingress & Multi-Agent Escalation Plan (Linear First)

## Intent

- **What this capability is:** A provider-agnostic **Agentic App Ingress & Orchestration** layer for StackOS that lets external work-management and collaboration apps (starting with **Linear** as adapter #1, and extensible to GitHub Issues, Jira, Slack, Asana, and future apps) treat StackOS agents as native, assignable participants.
- **Problem being solved:** `stackos headless` currently relies on polling a static queue state/label (`watch`) or manual CLI invocation (`deliver`) under a single project credential, and immediately parks for a human whenever the builder hits ambiguity. Operators cannot assign, re-assign, `@mention`, or trigger specific agents directly from their app UI via webhooks, nor can blocked agents consult specialist roles before interrupting a human.
- **Architectural boundary:** Keep orchestration 100% app-agnostic in StackOS core (agent identities, inbound event normalization, project/user routing, lease preemption, worktree preservation, per-ticket session continuity, and role escalation) while isolating vendor-specific OAuth, payloads, and webhook signatures inside provider plugins and connectors - reusing StackOS's existing encrypted auth store, FastAPI ingress router, worktree jail, and native CLI session machinery instead of building parallel infrastructure.

## Target State

- **First-class app agent identities:** Multiple StackOS agent identities (keyed by model like `claude`, `codex`, `gemini` or by role like `builder`, `architect`, `product`, `reviewer`) register as native app actors in the external app (e.g., Linear `actor=app` OAuth users), bootstrapped via a single CLI command with automatic token refresh.
- **Webhook-driven assignment, re-assignment & status triggers:**
  - Delegating/assigning a ticket or moving it out of the backlog into an actionable status fires a signed webhook, resolves the target repository via **External Project + optional User override** in `repos.yaml` (with Linear Teams suppressed for routing), and starts a fenced headless run.
  - Re-assigning, unassigning, or stopping an agent in the app preempts the active repository lease and terminates running child process groups cleanly so the new assignee can start without lease conflicts.
  - `@mentioning` or replying on the ticket routes follow-up instructions directly into that ticket's active or resumable run.
- **Autonomous multi-agent escalation flow (reference lifecycle):**
  1. **Build:** Assigning a backlog ticket to the `claude` builder agent triggers execution in an isolated ticket worktree and moves the ticket to `In Progress`.
  2. **Specialist consultation (`architect` / `product`):** When blocked on design or product scope, the builder escalates and re-delegates the ticket to the `architect` or `product` agent (keeping human ticket ownership intact), receives structured guidance, and resumes building - bounded by a per-ticket hop cap (`max_escalations`, default `3`) to prevent agent ping-pong loops.
  3. **Independent verification (`reviewer`):** Once the candidate passes the repository's proof gate, StackOS hands off to an independent `reviewer` agent in a separate read-only session. Review findings loop back to the builder; a passing review pushes the branch, opens/updates the Draft PR, links the PR URL back to the app session, and moves the ticket to `In Review`.
  4. **Human escalation (last resort & merge gate):** StackOS escalates to the human owner only when specialist agents cannot resolve a blocker, the escalation hop cap is reached, a target repo mapping is missing, or the verified PR is ready for human merge.
- **Per-ticket session scope:** Native CLI sessions (`thread_id`) are scoped **per ticket and per role** (never shared across tickets). When execution returns to a role that already worked on the ticket (such as `claude` resuming after `architect` guidance or a human comment), StackOS resumes that ticket-role's CLI thread; across role switches, StackOS passes a structured Handoff Packet (ticket spec, current diff, blocker question, and escalation history).

## 0. Worktree Bootstrap & Hard Guardrails

### Base Branch & Worktree Creation
`stackos/headless/`, `plugins/engineering/scripts/bounded_slice.py`, and `plugins/engineering/workflows/bounded-slice.yaml` live on `codex/linear-run-slice-1` (ahead of `origin/main` while PR #36 is on merge hold). Create the execution worktree from `codex/linear-run-slice-1`, **not** `origin/main`:

```bash
git worktree add -b feat/agentic-app-flows /private/tmp/stackos-agentic-app-flows codex/linear-run-slice-1
cd /private/tmp/stackos-agentic-app-flows
```

### Mandatory Engineering & Hygiene Rules
1. **Public-Repo Hygiene (Hard Gate):** `flowmonkeyio/StackOS` is public. Every committed code file, doc, fixture, and test must contain **zero** private consumer project names, Linear team keys, GitHub handles, or local usernames. Use generic fixtures (`acme-web`, `acme-api`, `ENG-101`, `alice@example.com`).
2. **Core stays provider-agnostic:** Core ingress, target resolution, lease preemption, session continuity, and role-escalation state machines must speak provider-neutral contracts (`AppAgentIdentity`, `NormalizedAgentEvent`, `AgentFlowPolicy`). Linear-specific OAuth params, webhook verification, and GraphQL mutations live strictly in the Linear adapter/connector and plugin manifest.
3. **Reuse existing StackOS subsystems - do not reinvent:**
   - **Auth & Token Storage:** Reuse `Credential`, AES-GCM `IntegrationCredential`, `OAuthState`, `CredentialAccount`, `CredentialRefreshEvent`, and `AuthRepository` (`stackos/db/model_auth.py`, `stackos/auth_providers/repository/oauth.py`, `stackos/api/auth_providers.py`). Do **not** create a separate plaintext or git-ignored JSON token store.
   - **Daemon HTTP & Middleware:** Mount persistent webhook routes on the existing FastAPI daemon (`stackos/server.py`, `stackos/api/__init__.py`) following `stackos/api/slack_ingress.py` and `stackos/api/hubspot_ingress.py`. Reserve the ephemeral high-port HTTP server strictly for the one-shot CLI OAuth/tunnel bootstrap command when the daemon is not serving the public tunnel directly.
   - **Pinned `stackos-connectors==0.2.10` Boundary:** Do **not** bump or fork `stackos-connectors`. Notice two verified facts in `0.2.10`:
     - `LinearIntegration.test_credentials()` already sets `provider_account_id = str(organization_id)` and stores `viewer_id` / `viewer_name` in `CredentialAccount.metadata_json`.
     - `graphql/issues/update.graphql` already accepts `$input: IssueUpdateInput!`, so `delegateId` works on the existing `issues.update` GraphQL asset; new Agent API documents (`agentActivityCreate`, `agentSessionUpdate`, `agentSessionCreateOnIssue`, `agentSession` hydration) are not bundled in `0.2.10` and must execute as StackOS-bundled fixed GraphQL documents through `LinearIntegration.call(...)` inside `stackos/actions/linear.py`.

## 1. File Reuse vs. Adjust vs. Add Inventory

| Action | Path | Responsibility |
| :--- | :--- | :--- |
| **Reuse (unchanged)** | `stackos/db/model_auth.py` | Encrypted `IntegrationCredential`, `Credential`, `CredentialAccount`, `OAuthState`, `CredentialRefreshEvent` |
| **Reuse (unchanged)** | `stackos/repositories/provider_refs.py` | `ProviderObjectReferenceRepository` (`provider-object:*` scoped by `(project_id, provider_key, organization_id)`) |
| **Reuse (unchanged)** | `stackos/host_mcp/adapters/*` | Native CLI invocation & session resumption (`--resume`, `codex exec resume`, `--conversation`) |
| **Adjust** | `stackos/auth_providers/repository/oauth.py` | Support provider app-actor OAuth options (`actor=app`, `app:assignable`, `app:mentionable`) and verify `viewer.id` is an app actor while binding `provider_account_id = organization.id` |
| **Adjust** | `stackos/server.py` & `stackos/api/__init__.py` | Add `/api/v1/ingress/agents` to `_PUBLIC_INGRESS_PREFIXES` in `HostHeaderMiddleware` (preventing `HTTP 421`) and register `agent_ingress_router` |
| **Adjust** | `stackos/actions/linear.py` & `plugins/linear/plugin.yaml` | Add `delegate_ref` (`delegateId`) to `issues.{create,update,list,get}` and add fixed GraphQL actions: `agent_sessions.get`, `agent_sessions.create_on_issue`, `agent_sessions.update`, `agent_activities.create` |
| **Adjust** | `plugins/engineering/scripts/bounded_slice.py` | Extend `RepoSpec` backwards-compatibly with provider-neutral `bindings` (`project` + optional `user` overrides; zero team coupling) |
| **Adjust** | `plugins/engineering/workflows/bounded-slice.yaml` | Add optional `architect_agent` / `product_agent` role bindings, `max_escalations` input (default `3`), and `delegate` / `activity` / `session_link` action contracts |
| **Adjust** | `stackos/headless/lease.py` | Add ticket-keyed lease lookup and `preempt(scope, ticket_ref, reason)` to stop active `ChildGuard` process groups cleanly on reassignment or stop signal |
| **Adjust** | `stackos/headless/jail.py` | Add `preserve_existing: bool = False` on `Jail.create()` for in-progress role handoffs/resumes, and allow fast-forward branch updates on `Jail.publish()` when updating an existing ticket PR |
| **Adjust** | `stackos/headless/tracker.py` | Support explicit per-agent `credential_ref`, nullable `delegate` updates, semantic agent activities (`thought`, `action`, `elicitation`, `response`, `error`), and external PR link registration |
| **Adjust** | `stackos/headless/runner.py` | Per-ticket `(role, host_key) -> thread_id` persistence & `resume_thread_id` wiring, structured cross-role Handoff Packet, and `builder -> architect/product -> reviewer -> human` escalation loop with hop cap |
| **Adjust** | `stackos/cli/app.py` | Register `stackos agent-ingress` CLI command group |
| **Add** | `stackos/api/agent_ingress.py` | FastAPI `POST /api/v1/ingress/agents/{provider}/{agent_key}` webhook receiver (raw-body HMAC, replay window, dedupe, self-echo filter, `<5s` `200 OK` ACK, `<10s` async `thought` dispatch) |
| **Add** | `stackos/headless/ingress.py` | Provider-neutral `NormalizedAgentEvent`, `AppAgentIdentity` resolver, Project+User target resolver, and Linear webhook/hydration adapter |
| **Add** | `stackos/cli/agent_ingress_commands.py` | `stackos agent-ingress auth <provider> <agent_key> [--port] [--ngrok] [--ngrok-domain]` ephemeral high-port (`49152-65535`) OAuth bootstrap + managed `ngrok` discovery |
| **Add** | `tests/test_agent_app_ingress.py` | Fast offline deterministic unit & integration test suite covering all protocol, routing, security, and adversarial edge cases |

## 2. Generalized Contracts (Provider-Neutral Core)

### 2.1 `AppAgentIdentity`
Stored as standard StackOS `Credential` rows (`provider_key="linear"`, `display_name_key=f"agent:{agent_key}"`) with non-secret routing metadata in `Credential.config_json` and secrets (`client_secret`, `webhook_secret`, `access_token`, `refresh_token`) encrypted inside `IntegrationCredential`:

```json
{
  "agent_kind": "app_actor",
  "agent_key": "claude",
  "role": "delivery_agent",
  "host_key": "claude-code",
  "model": "claude-sonnet-4-6",
  "app_actor_id": "lin-app-user-uuid",
  "organization_id": "lin-org-uuid",
  "webhook_enabled": true
}
```

Multiple `agent_key` identities can coexist in one workspace (e.g., `claude` $\rightarrow$ `delivery_agent`, `architect` $\rightarrow$ `architect_agent`, `product` $\rightarrow$ `product_agent`, `reviewer` $\rightarrow$ `review_agent`). Because `CredentialAccount.provider_account_id` is set to `organization_id` (not `app_actor_id`), `provider-object:*` safe refs resolve identically across all agents in the workspace.

### 2.2 `NormalizedAgentEvent`
Every provider webhook adapter normalizes raw payloads into one immutable core event:

- `provider_key`: `"linear"` (extensible to `"github"`, `"jira"`, `"asana"`)
- `agent_key`: target configured agent identity key
- `delivery_id`: provider delivery GUID (`Linear-Delivery`)
- `dedupe_key`: `(provider_key, external_session_id or external_ticket_id, event_kind, activity_id or updated_at)`
- `event_kind`: `"session_created" | "session_prompted" | "assigned" | "reassigned" | "unassigned" | "status_changed" | "stop_requested"`
- `external_ticket_id`, `external_ticket_key`, `external_ticket_url`
- `external_project`: `ExternalProjectRef(id, slug, name) | None` (no team fields!)
- `external_session_id`: `str | None`
- `trigger_actor`: `ExternalActor(id, email, name, is_app_actor)`
- `human_owner`: `ExternalActor(id, email, name) | None`
- `prompt_body`: `str | None`

### 2.3 Target Resolution (`repos.yaml`, Teams Suppressed)
Extend `RepoSpec` in `plugins/engineering/scripts/bounded_slice.py` while keeping existing `repos.yaml` files 100% valid:

```yaml
repos:
  acme-web:
    path: ~/code/acme-web
    projectId: 17
    gateCommand: [make, verify]
    bindings:
      - provider: linear
        projectSlug: acme-web-slug      # matches project_id, project_slug, or normalized project_name
        users:
          - userEmail: alice@example.com
            pathOverride: ~/code/acme-web-alice
            roleOverrides:
              delivery_agent: {host_key: claude-code, model: claude-opus-4-7}
```

**Resolution Precedence & Adversarial Safeguards:**
1. **Human Principal Extraction:** Resolve the human user from the first non-bot actor in:
   `(trigger_actor if not is_registered_app_actor, session_human_creator if not is_registered_app_actor, issue.assignee if not is_registered_app_actor)`.
   *Why:* When `claude` escalates by delegating to `architect`, `agentSession.creator` on the new session is `claude` (an app actor). Filtering out registered `app_actor_id`s preserves the human user's override.
2. **Precedence Order:**
   1. `(provider, project, human_user)` override
   2. `(provider, project)` match
   3. Explicit `(provider, human_user, defaultTarget: true)` fallback (only when opted in)
   4. **Unmapped $\rightarrow$ Elicit, Never Guess:** Emit an `elicitation` activity (or Decision Card comment) naming the ticket key, observed project slug/name, and required `repos.yaml` `bindings` entry. Never acquire a lease.
3. **Strict Team Suppression Boundary:** Never read `issue.team` in webhook filtering, queue selection, or `repos.yaml` target matching. Two projects inside the same Linear team resolve cleanly to different repositories. `issue.team_ref` remains strictly internal to `Tracker.move()` / `Tracker.set_label()` only because Linear's GraphQL schema scopes `WorkflowState` and `IssueLabel` IDs per team.

## 3. Phase-by-Phase Implementation Details

### Phase 1: Ephemeral High-Port + `ngrok` CLI & `actor=app` OAuth Bootstrap
**Files:** `stackos/cli/agent_ingress_commands.py`, `stackos/auth_providers/repository/oauth.py`

1. **CLI Command:**
   `stackos agent-ingress auth <provider> <agent_key> --role <role> [--host-key ...] [--model ...] [--port 0] [--ngrok] [--ngrok-domain <domain>] [--attach-project <id>]`
   - Reads `client_id`, `client_secret`, and `webhook_secret` from env var names passed via `--client-id-env`, `--client-secret-env`, `--webhook-secret-env` (never CLI literals in process args).
   - Binds a local stdlib/uvicorn listener to a free random port in `49152-65535` (or explicit `--port`).
   - When `--ngrok` is set, spawns `ngrok http <port> [--domain <domain>]` in a managed process group, polls `http://127.0.0.1:4040/api/tunnels` (with `User-Agent` and 10s timeout) to discover the active `https://` public URL, and registers `SIGINT`/`SIGTERM` cleanup to terminate the `ngrok` child group reliably.
   - If `--ngrok` is used without `--ngrok-domain`, prints a clear warning that ephemeral free `ngrok` URLs work for one-shot OAuth exchange, while persistent webhook delivery requires `--ngrok-domain` (or a stable HTTPS tunnel pointed at the StackOS daemon port `5180`).
2. **Printed Setup Block & CSRF `state`:**
   - Prints exact **Redirect URI**: `https://<public-host>/oauth/<provider>/<agent_key>/callback` (supported by the ephemeral bootstrap listener, and mirrored on the daemon at `/api/v1/auth/oauth/callback`).
   - Prints exact **Webhook URL**: `https://<daemon-public-host>/api/v1/ingress/agents/<provider>/<agent_key>`.
   - Mints a 32-byte `OAuthState` digest in SQLite and prints the Linear `actor=app` install URL:
     `https://linear.app/oauth/authorize?client_id=...&redirect_uri=...&response_type=code&scope=read,write,app:assignable,app:mentionable&actor=app&state=...`
3. **Callback Exchange, App-Actor Verification & Refresh Rotation:**
   - Validates `state` via `AuthRepository.consume_oauth_state()`, exchanges `code` via `POST https://api.linear.app/oauth/token` (`application/x-www-form-urlencoded`), and probes `viewer { id name isMe organization { id name } }`.
   - Stores tokens encrypted in `IntegrationCredential` (`access_token`, `refresh_token`, `client_id`, `client_secret`, `webhook_secret`), sets `Credential.expires_at`, sets `CredentialAccount.provider_account_id = organization.id`, and stores `app_actor_id = viewer.id` in `Credential.config_json` + `CredentialAccount.metadata_json`.
   - Automatic renewal: `AuthRepository.resolve_for_execution()` already handles pre-expiry/401 `grant_type=refresh_token` refresh and CAS persistence of rotated refresh tokens; verify `actor=app` credentials flow through the exact same CAS refresh path.

### Phase 2: Linear Plugin Actions & `delegateId` Support
**Files:** `stackos/actions/linear.py`, `plugins/linear/plugin.yaml`, `plugins/engineering/workflows/bounded-slice.yaml`

1. **`delegate` vs. `assignee` Separation:**
   - Add `"delegate_ref": ("delegateId", "user")` to `_ISSUE_PATCH_REFS` and `"delegate": "user"` to `_FIELD_OBJECT_TYPES` in `stackos/actions/linear.py`.
   - Add nullable `delegate_ref` to `issues.create`, `issues.update`, and filterable `delegate_ref` to `issues.list` / `issues.search` in `plugins/linear/plugin.yaml`.
   - **Invariant:** Agent assignment and agent-to-agent escalation mutate **only `delegateId`** (`delegate_ref`). `issue.assignee` stays untouched so the human retains ticket ownership. Escalating back to the human clears `delegate_ref: None` (or leaves the active `AgentSession` in `awaitingInput` via `elicitation`).
2. **StackOS-Bundled Fixed GraphQL Documents (via `LinearIntegration.call`):**
   Add four curated actions in `stackos/actions/linear.py` + `plugins/linear/plugin.yaml` with local fixed `.graphql` templates (avoiding `stackos_connectors.read_linear_graphql_asset` wheel lookup):
   - `linear.agent_sessions.get`: hydrates `agentSession { id state externalUrls creator { id name email app } issue { id identifier title description url project { id slugId name } assignee { id name email app } delegate { id name email app } state { id name type } team { id } } }`.
   - `linear.agent_sessions.create_on_issue`: `agentSessionCreateOnIssue(input: { issueId })` so backlog/status-triggered tickets without an existing session open a native Linear Agent Session.
   - `linear.agent_activities.create`: `agentActivityCreate(input: { agentSessionId, content })` supporting `type` in `{"thought", "action", "elicitation", "response", "error"}`.
   - `linear.agent_sessions.update`: `agentSessionUpdate(id, input: { addedExternalUrls })` to attach opened/updated PR URLs to Linear Workbench.

### Phase 3: Webhook Receiver, 10s Responsiveness SLA & Echo Suppression
**Files:** `stackos/api/agent_ingress.py`, `stackos/server.py`, `stackos/api/__init__.py`, `stackos/headless/ingress.py`

1. **Middleware & Route Wiring:**
   - Add `"/api/v1/ingress/agents"` to `_PUBLIC_INGRESS_PREFIXES` in `stackos/server.py` so tunnel `Host:` headers never fail with `HTTP 421`.
   - Expose `POST /api/v1/ingress/agents/{provider}/{agent_key}`.
2. **Verification & Fast `<5s` ACK:**
   - Resolve `AppAgentIdentity` globally by `(provider, agent_key)` (no `project_id` required in the webhook URL).
   - Read raw request bytes (capped at `1 MiB`), compute HMAC-SHA256 with `webhook_secret`, verify `Linear-Signature` via `hmac.compare_digest`, and reject if `abs(now_ms - payload["webhookTimestamp"]) > 60_000` with `HTTP 401`.
   - Deduplicate atomically against `(provider, Linear-Delivery)` and `(provider, agentSession.id, action, agentActivity.id)` in SQLite (`IdempotencyKey` / ingress receipt table).
   - **Self-Actor Echo Filter:** Query all registered `app_actor_id`s for the workspace. Ignore `Issue` / `Comment` data-change webhooks whose `actor.id` is one of StackOS's own `app_actor_id`s, while still honoring `AgentSessionEvent` (`action == "created"` / `"prompted"`) targeted explicitly to `{agent_key}` by Linear when another agent delegates to `{agent_key}`.
   - Enqueue background task on the daemon executor and immediately return `HTTP 200` with exact JSON `{"ok": true}`.
3. **Under-10s `thought` SLA:**
   - At the very start of the background task for `AgentSessionEvent` (`action == "created"`), immediately invoke `agentActivityCreate` using `{agent_key}`'s token with:
     `{"type": "thought", "body": "StackOS resolving project target (<role> / <model>)..."}`
     **before** running full GraphQL hydration, `repos.yaml` matching, `git fetch`, or waiting on `SliceLease`.
4. **Status-Change & Assignment Triggers (`Issue` Webhooks):**
   - Support Linear `Issue` webhooks in addition to `AgentSessionEvent`:
     - Ticket transitions from `Backlog` $\rightarrow$ `queue_state` (`Todo`) while `delegate` (or configured default role) matches `{agent_key}` $\rightarrow$ call `agentSessionCreateOnIssue` (or reuse active session) and dispatch.
     - `updatedFrom.delegateId` changed away from `{agent_key}` (unassigned or reassigned) $\rightarrow$ emit `unassigned`/`reassigned` to preempt `{agent_key}`'s active lease immediately.
     - Stop signal in `AgentSessionEvent` (`action == "prompted"` with stop signal metadata/directive) $\rightarrow$ preempt active lease and emit `response` confirming stop.

### Phase 4: Lease Preemption, Worktree Preservation, Session Continuity & Multi-Agent Escalation
**Files:** `stackos/headless/lease.py`, `stackos/headless/jail.py`, `stackos/headless/runner.py`, `stackos/headless/tracker.py`

1. **Ticket-Scoped Lease Preemption (`lease.py`):**
   - Record `ticketRef` and `agentKey` in `_Lease`.
   - Add `SliceLeases.preempt(scope: Path, ticket_ref: str, reason: str) -> bool`: signals the active in-process `SliceLease` (or kills recorded `children` process groups via `os.killpg` if cross-process), waits boundedly (`<= 5s`) for process-group exit, and releases the lease so the newly delegated agent (`architect`, `product`, or `reviewer`) does not hit `SliceLeaseConflictError`.
2. **Worktree & Branch Continuity (`jail.py`):**
   - Update `Jail.create(*, preserve_existing: bool = False)`: when `preserve_existing=True` and `.worktrees/<ISSUE>` already exists on `stackos/<ISSUE>` descending from `base_sha`, keep the working tree and commits intact (re-verifying `verify_protected()` against baseline) instead of resetting `stackos/<ISSUE>` back to `base_sha`.
   - Update `Delivery._prepare()` and `Jail.publish()`: if `stackos/<ISSUE>` is already published on `remote` **and** this run is a continuation (`prompted` follow-up or post-escalation resume) whose prior published SHA equals `remote`'s ref, allow fast-forward push (`--force-with-lease=refs/heads/stackos/<ISSUE>:<prior_remote_sha>`) instead of raising `JailViolation("branch is already published")`.
3. **Per-Ticket, Per-Role Session Continuity (`runner.py`):**
   - Persist `.stackos/runs/<ISSUE>/sessions.json` (via `LockedJson`) mapping:
     - `external_sessions`: `{external_session_id: {"agent_key": ..., "role": ...}}`
     - `role_threads`: `{f"{role}:{host_key}": {"thread_id": ..., "model": ..., "updated_at": ...}}`
     - `escalation_history`: `[{"hop": 1, "from_role": ..., "to_role": ..., "reason": ..., "question": ..., "answer": ...}]`
   - When `Delivery._agent()` runs `(role, host_key)` and a matching `thread_id` exists in `role_threads` with unchanged `(host_key, model)`, pass `resume_thread_id=saved_thread_id` into `hosts.run_agent(...)`.
   - When `prompted` arrives on `agentSession.id`, pass `agentActivity.body` (wrapped in untrusted `<user_prompt>` data tags after verifying the sender is in `owner_principal_refs` or a workspace member) directly into the resumed `(role, host_key)` session.
   - Across role transitions (`delivery_agent` $\rightarrow$ `architect_agent`, etc.), never cross-resume another role's `thread_id`; pass a structured **Handoff Packet** containing the ticket spec, current `git diff --stat` + changed files against `base_sha`, the escalating agent's exact question, and prior `escalation_history`.
4. **Target Escalation State Machine & Ping-Pong Guard (`runner.py`):**
   - Extend builder output schema:
     ```python
     BUILD_SCHEMA = reviews.closed_object(
         status={**reviews.TEXT, "enum": ["ready", "blocked"]},
         summary=reviews.TEXT,
         question=reviews.TEXT,
         escalate_to={**reviews.TEXT, "enum": ["none", "architect", "product", "human"]},
     )
     ```
   - Add specialist consultation schema (`ARCHITECT_PRODUCT_SCHEMA`: `status` in `["resolved", "needs_human"]`, `guidance`, `question`).
   - **Flow transitions for one ticket:**
     1. **Backlog / Todo $\rightarrow$ Builder (`claude`):** Moves ticket to `working_state` (`In Progress`), emits `thought`/`action` milestones, runs build in `.worktrees/<ISSUE>`.
     2. **Builder returns `blocked`:**
        - Check `len(escalation_history) < max_escalations` (default `3`) and verify target role (`architect_agent` or `product_agent`) is configured and was not just consulted on the identical diff SHA (cycle guard).
        - If specialist consultation is eligible: emit `action` activity (`"Escalating to <role>..."`), update Linear `delegateId` to that specialist's `app_actor_id` (if distinct app identity is configured) or run the specialist role in-place (read-only sandbox), append its `guidance` to `escalation_history`, restore `delegateId` to builder, and resume builder's `thread_id` with `preserve_existing=True`.
        - If `escalate_to == "human"`, specialist returns `needs_human`, or `len(escalation_history) >= max_escalations`: clear `delegateId` (or keep session `awaitingInput`), add `owner_label`, and emit `elicitation` with the concrete question.
     3. **Builder returns `ready`:**
        - StackOS commits candidate tree in `Jail` and runs `plan.gate` (`_prove`). On gate failure, loops back to builder (within `max_iterations`).
        - On gate pass, transitions to independent `review_agent` (distinct `(host_key, thread_id)`, read-only sandbox; optionally updates `delegateId` to `reviewer` app identity while reviewing).
        - On review `BLOCK`: feeds structured findings back into builder's `thread_id` (within `max_iterations`).
        - On review `PASS`: pushes branch, opens/updates draft PR, calls `agentSessionUpdate(addedExternalUrls=[pr_url])`, moves ticket to `review_state` (`In Review`), clears `delegateId` so human owner reviews/merges, and emits final `response` activity with commit + proof + PR link.

## 4. Offline Deterministic Test Plan (`tests/test_agent_app_ingress.py`)

All tests must run 100% offline (`pytest -q tests/test_agent_app_ingress.py`) using `fastapi.testclient.TestClient` / `httpx.MockTransport` and local tmp Git repos - zero live network, Linear, or `ngrok` calls:

1. **Ephemeral High-Port & Managed `ngrok` Lifecycle:** Verifies random port binding in `49152-65535`, mocked `127.0.0.1:4040/api/tunnels` HTTPS URL discovery, printed Redirect/Webhook/Install URLs (`actor=app`, `app:assignable`, `app:mentionable`), and clean `ngrok` child termination on `SIGINT`/`SIGTERM`.
2. **Webhook Security & `HostHeaderMiddleware`:** Verifies raw-body `Linear-Signature` HMAC-SHA256 validation, `401` on tampered bytes/signature, `401` on `webhookTimestamp` drift `> 60s`, and confirms tunnel `Host: <sub.ngrok.app>` succeeds on `/api/v1/ingress/agents/linear/claude` (no `421`) while still blocking non-ingress daemon routes with `421`.
3. **Fast `200 OK`, Deduplication & Self-Echo Suppression:** Verifies exact `{"ok": true}` `200` response, deduplication on `Linear-Delivery` and `(agentSession.id, action, agentActivity.id)`, and dropping of `Issue` webhooks authored by registered StackOS `app_actor_id`s.
4. **OAuth `actor=app` Exchange, Shared Workspace `provider-object:*` Refs & Refresh Rotation:** Verifies mocked `code` exchange + `viewer` probe stores `organization.id` as `provider_account_id` and `viewer.id` as `app_actor_id`, proves a `provider-object:*` ref minted by `claude` resolves under `architect` and `reviewer`, and verifies `refresh_token` rotation on `401`/expiry.
5. **Project + User Target Resolution & Team Suppression:**
   - `(project, user)` override beats `project`, which beats explicit `user` default.
   - Two different Linear projects inside the **exact same Linear team** resolve to two different local Git repositories.
   - Bot-delegated session (`agentSession.creator` is `claude`'s `app_actor_id`) still resolves the human `issue.assignee` override.
   - Missing or unmapped project emits Linear `elicitation` naming the required `repos.yaml` mapping and starts **zero** leases.
6. **End-to-End Escalation, Worktree Preservation, Session Resume & PR Linking:**
   - `created` emits `<10s` initial `thought` immediately, runs `claude` builder (writes partial files, returns `blocked` with `escalate_to="architect"`).
   - Escalates via `delegateId` (leaving human `assigneeId` untouched!) to `architect`, receives architectural guidance, hands back to `claude` **preserving `.worktrees/<ISSUE>`** and passing `resume_thread_id`.
   - `claude` finishes $\rightarrow$ gate passes $\rightarrow$ independent `reviewer` passes $\rightarrow$ branch pushed, PR URL registered via `agentSessionUpdate(addedExternalUrls=[...])`, final `response` emitted.
   - Follow-up `prompted` event on the same `agentSession.id` resumes `claude`'s `thread_id`, fast-forwards the existing branch without `JailViolation`, and posts updated `response`.
   - Ping-pong loop (`builder <-> architect` exceeding `max_escalations=3`) halts and emits human `elicitation` while clearing `delegateId`.
   - Mid-run reassignment / stop signal preempts active `SliceLease` and terminates child process group cleanly.

## 5. Execution & Verification Sequence for the Worktree Agent

Execute in three clean, reviewable commits inside `/private/tmp/stackos-agentic-app-flows`:

1. **Commit 1 - Auth, Linear Actions & `repos.yaml` Generalized Bindings:**
   - Implement `actor=app` OAuth support, `delegate_ref` + Linear Agent Session/Activity actions (`stackos/actions/linear.py`, `plugins/linear/plugin.yaml`), and `repos.yaml` `bindings` (`plugins/engineering/scripts/bounded_slice.py`).
2. **Commit 2 - Generalized Agent Webhook Ingress & CLI `ngrok` Bootstrap:**
   - Implement `stackos/headless/ingress.py`, `stackos/api/agent_ingress.py`, `HostHeaderMiddleware` ingress prefix update (`stackos/server.py`), and `stackos/cli/agent_ingress_commands.py`.
3. **Commit 3 - Headless Lease Preemption, Session/Worktree Continuity, Escalation Loop & Offline Tests:**
   - Update `stackos/headless/{lease,jail,tracker,runner}.py`, `plugins/engineering/workflows/bounded-slice.yaml`, `docs/unattended-delivery.md` (canonical in-place update), and `tests/test_agent_app_ingress.py`.

### Required Proof Commands Before Signoff
```bash
uv run --frozen pytest -q tests/test_agent_app_ingress.py
uv run --frozen pytest -q -k "headless or linear or ingress or auth_provider"
uv run --frozen ruff check stackos plugins tests
uv run --frozen mypy stackos
```
