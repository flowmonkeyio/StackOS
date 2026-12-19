# Communication operations and agent requests

Use the [setup and delivery operations](#communication-platform-operations)
to configure identities, decide which fields may move between surfaces and
dispatch an approved message. The [agent request queue](#core-agent-request-queue)
tracks work separately. See the [resource model](communications-resources.md)
for stored fields, the [provider contract](communications.md) for transport
limits and the [flow examples](communications-examples.md) for complete scenarios.

## Provider-Neutral Communication Graph

Communication must be modeled as a graph that can span Telegram, Slack, local
chat, SMTP/IMAP email, and future transports. Telegram behavior lives as a
`telegram` facet inside generic `communication-profile` records; it is not a
separate communications model.

Canonical graph:

```text
communication-profile
-> provider facets / Account credential refs
-> communication-channel surfaces
-> communication-membership permission state
-> communication-thread / communication-message / communication-event
-> communication-target / communication-route
-> agent_request
-> explicit provider action
```

The graph is configuration and state, not workflow logic. A profile can say
"support agent may send to internal-support target"; the agent still decides
whether sending is the right next action. A target can resolve to
`communications.slack-bot.message.send` or
`communications.telegram.message.send`, but the normal agent-facing send
path is `communication.send` or `communication.reply`. Provider actions remain
the lower-level escape hatch when an agent intentionally needs a
provider-specific payload.

Policies are split so one concept does not silently authorize another:

- `access_policy`: which users may invoke/respond. The normal bot stance is
  broad visibility with a narrow user allowlist.
- `visibility_policy`: which surfaces may be observed and what can be stored
  without creating work. Telegram also requires selected native update types;
  both its surface and update-type selectors default to no retention.
- `trigger_policy`: DM, mention, command, email criteria, reaction, button, or
  provider event shapes that create agent requests.
- `context_policy`: what stored history can be retrieved and which fields are
  safe.
- `response_policy`: same-origin reply constraints. It applies when the agent
  is replying to an inbound request, not to proactive sends that target an
  explicit `communication-target`.
- `send_policy`: the [target policy](../../stackos/communications/target_policy.py)
  rejects disabled or denied targets, denied invokers and policies with
  `requires_approval: true`.
  All configured nonempty allowlists must match. Without an allowlist the
  check denies delivery unless the target explicitly uses `mode: denylist`.
- `handoff_policy`: allowed movement from one surface to another.
- `approval_policy`: whether target use requires human or run-plan approval.

Default trigger stance is deny for unknown users, not for every visible channel.
Read/context operations are bounded and field-selected. Live provider history
fetches are not part of `communicationContext.query`; they must be separate
provider actions with scopes, pagination, rate-limit handling, and audit.
Practically, agents can read communication state that StackOS sent, ingested, or
stored. They cannot ask `communicationContext.query` to fetch Slack messages
that were posted while ingress was disabled, before the bot was configured, or
outside StackOS visibility. Telegram chat lists and history are separate live
TDLib actions against a connected Account. Telegram's own access and history
rules still determine which chats and messages that Account can read.

### Setup Secret Boundary

Communication setup operations store durable, agent-readable state. They reject
secret-like fields in `provider_facets`, `driver_config`,
`action_input_defaults`, and setup `metadata_json`; use auth profiles and opaque
`credential_ref` values for credentials instead. Resource redaction remains a
defense-in-depth output guard, not the normal setup path for secrets.

## Surface Intent And Data Scope

Communication surfaces are the main safety boundary for cross-platform work.
A Slack channel, Telegram group, email mailbox, customer DM, or local chat
thread must carry enough static context for an agent to understand where it is
acting before it reads history, forwards content, or sends a reply.

`communicationSurface.upsert` stores this provider-neutral setup on the
`communication-channel` resource:

- `audience`: `internal`, `customer`, `partner`, `vendor`, `public`, `mixed`,
  or `unknown`. This is a context label for agents and operators, not a hidden
  authorization engine.
- `intent`: durable purpose for the surface, for example
  `customer-support`, `roadmap-planning`, `customer-onboarding`, or
  `incident-review`, with a short summary of what belongs there.
- `agent_guidance`: per-surface instructions such as "customer-visible",
  "internal coordination only", escalation rules, voice overrides, or topics
  that should not be shared.
- `data_scope`: classification and sharing guidance, for example
  `internal`, `customer-confidential`, `public`, allowed target refs,
  restricted topics, and whether approval is expected before moving data to
  another surface.
- `external_context`: safe cross-system metadata such as customer safe refs,
  CRM account ids, support ticket ids, account owner refs, and public contact
  email addresses. It must not contain secrets, private tokens, or raw provider
  credentials.

This metadata deliberately does not decide the workflow. It gives the operating
agent the context needed to decide whether to use a workflow, ask for approval,
retrieve bounded history, resolve a named target, or refuse a risky handoff.

### Surface Vs Channel Terminology

Use `surface_ref` as the policy and routing identifier. It is the stable ref an
agent should pass to `communicationContext.query`, `communicationTarget.resolve`
as `source_surface_ref`, `communicationMembership.*`, `communicationRoute.*`,
and reusable templates.

`channel_ref` is retained as the stored resource's compatibility alias and may
match `surface_ref` for current records. New docs, tests, targets, routes, and
agent guidance should prefer `surface_ref`. Provider-native ids such as Slack
channel ids, Telegram chat ids, email addresses, and mailbox paths belong in
safe refs, provenance, or provider metadata after redaction; they should not be
the reusable workflow contract.

### Data Sharing And Field Policy

`data_scope` tells the agent what kind of information the surface can contain.
`communicationRoute.field_policy` tells the agent what can move between
surfaces when a handoff is configured. Both are static guidance and both should
be conservative for customer or mixed-audience surfaces.

Recommended `field_policy` keys:

- `allowed_fields`: fields safe to move automatically, for example
  `body_preview`, `summary`, `message_ref`, `sender_ref`, or `ticket_ref`.
- `redact_fields`: fields that must not be copied to the target, for example
  raw bodies, artifacts, attachments, secrets, pricing, or unrelated customer
  identifiers.
- `requires_approval_fields`: fields that require approval before sharing,
  often `raw_body_artifact_ref`, generated files, attachments, and internal
  notes.
- `customer_visible_summary`: whether the route expects a rewritten
  customer-safe summary instead of a direct quote or transcript.
- `approval_reason`: short human-readable reason shown to the agent/operator.

Example:

```json
{
  "route_ref": "communication-route:customer-acme-to-internal-support",
  "source_surface_refs": ["telegram-chat:-100123"],
  "target_refs": ["communication-target:internal-support"],
  "field_policy": {
    "allowed_fields": ["message_ref", "sender_ref", "body_preview", "ticket_ref"],
    "redact_fields": ["raw_body_artifact_ref", "attachments", "other_customer_refs"],
    "requires_approval_fields": ["generated_report_artifact_ref"],
    "customer_visible_summary": false
  }
}
```

### Audience-Aware Routing Examples

- Customer Telegram group -> internal Slack support: the customer surface has
  `audience: customer`, customer safe refs, and customer-confidential
  `data_scope`. The internal Slack target is resolved by name. The agent sends a
  summary or allowed fields internally, not a raw transcript unless the route
  permits it.
- Internal Slack -> customer email: the source surface is internal, the target
  is a customer-visible email or customer chat target, and the route should
  require a customer-safe summary plus approval for attachments or raw evidence.
- Internal roadmap channel -> operator DM: both surfaces are internal, but
  `allowed_invoker_refs` still determines who can ask the bot to send the DM.
- Mixed channel -> any customer target: treat as high risk. Use route policy,
  field redaction, and approval before moving details out of the mixed surface.

### Origin, Invoker, And Response Binding

Provider visibility is not authority to answer. Store these refs when an
inbound event creates work:

- `source_surface_ref`: where the request came from.
- `invoker_ref`: who asked, for example `slack-user:U111` or
  `telegram-user:7151482796`.
- `source_agent_request_id`: the request that caused an outbound reply or
  callback acknowledgement.
- `thread_ref` and provider message refs when same-thread replies are expected.

Same-origin replies should use the source surface/thread defaults from the
stored request. Cross-surface replies or proactive sends should use a named
target through `communication.send`; same-origin answers should use
`communication.reply`. A target may allow broad reachable destinations, but it
must never bypass the invoker allowlist or route/data-scope guidance.

### Named Target Resolution Flow

Targets are project vocabulary for destinations an agent can safely reason
about. Use names such as `internal-support`, `customer-acme-support`,
`ops-alerts`, `roadmap`, or `operator-dm` instead of raw provider ids in
workflow guidance.

The normal agent send flow is one high-level operation:

1. Check source surface intent/data-scope and any route field policy.
2. Call `communication.send` with `to`, optional `from`, content, and source
   context. Use `communication.reply` with `request_id` for same-origin replies.
3. Let StackOS resolve actor/profile, target, provider action, daemon-held
   credential, policy, capabilities, idempotency, and action audit.
4. If StackOS rejects, inspect `error.failed_paths`, `error.resolved`, and
   `error.repair`. Do not retry unchanged or silently degrade semantics.

`communicationTarget.resolve` is still useful for planning, debugging, or
provider-specific escape hatches. It does not send. It evaluates target policy
with the same target/default actor profile that `communication.send` would use
when `from` is omitted and returns `policy_profile_ref`. Pass `profile_ref`
when debugging a specific actor profile.

Example surfaces:

```json
{
  "surface_ref": "slack-channel:C0B5W8YPAKT",
  "provider_key": "slack-bot",
  "kind": "slack-channel",
  "display_name": "roadmap",
  "audience": "internal",
  "intent": {
    "category": "roadmap-planning",
    "summary": "Internal roadmap and architecture coordination."
  },
  "data_scope": {
    "classification": "internal",
    "restricted_topics": ["secrets", "raw customer exports"]
  }
}
```

```json
{
  "surface_ref": "telegram-chat:-100123",
  "provider_key": "telegram",
  "kind": "telegram-supergroup",
  "display_name": "Acme support",
  "audience": "customer",
  "intent": {
    "category": "customer-support",
    "summary": "Customer-facing support group for Acme."
  },
  "agent_guidance": {
    "default_instructions": "Assume replies are customer-visible.",
    "restricted_topics": ["other customers", "internal financials"]
  },
  "data_scope": {
    "classification": "customer-confidential",
    "requires_approval_for_targets": ["communication-target:public-announcement"]
  },
  "external_context": {
    "customer": {
      "safe_ref": "customer:acme",
      "crm_account_id": "crm-account-123",
      "primary_email": "ops@acme.example"
    }
  }
}
```

## Communication Platform Operations

The [setup and read registry](../../stackos/operations/communication_platform/)
and [delivery registry](../../stackos/operations/communication_delivery/)
expose these operations through MCP, REST and CLI.

- `communicationProfile.upsert/get/list`: provider-neutral communication
  identity and policy setup.
- `communicationSurface.upsert/list`: safe surface metadata, stored on the
  `communication-channel` resource for current repo alignment.
- `communicationContact.upsert/list`: safe cross-provider person, customer,
  team, bot, or organization refs.
- `communicationMembership.upsert/list`: membership, role, permission, and
  scope state for profiles/contacts/bots inside surfaces.
- `communicationTarget.upsert/list/resolve`: named destination aliases that
  resolve to one explicit provider action ref plus safe defaults.
- `communicationRoute.upsert/list`: static handoff policy between source
  surfaces and named targets, including field/data-sharing guidance.
- `communicationContext.query`: bounded stored-history lookup for agents.
- `communication.send`: normal provider-neutral outbound delivery to one fixed
  named target. Media-bearing Slack sends resolve to `slack-bot.file.upload`;
  Telegram sends resolve to `telegram.message.send` or
  `telegram.album.send` according to the typed content schema.
- `communication.sendBatch`: queues durable, paced delivery to an explicit
  inline Telegram recipient list for one target whose
  `send_policy.destination_mode` is `recipient-list`. It accepts 1–1,000
  `telegram-user:<known-id>` or `telegram-chat:<native-id>` refs. Acceptance
  validates syntax and policy and freezes the supplied list without looking
  up peers. The [Telegram connector](../../stackos/actions/telegram.py)
  resolves each recipient during leased delivery. Inspect individual
  `actionCall.items` outcomes using the durable action receipt. Campaigns,
  artifacts and subscriber-list management are outside this operation.
- `communication.reply`: normal provider-neutral reply to the origin of a
  stored agent request.

Setup/read operations do not execute provider APIs. `communication.send`,
`communication.sendBatch`, and `communication.reply` execute through the same
daemon-side action executor and audit ledger; agents do not receive secrets or
raw credentials. A batch is accepted before its asynchronous per-recipient
work runs, then exposes queued/running/terminal receipt state and individual
safe outcomes through the normal action lifecycle. `communicationTarget.resolve` returns `allowed`,
`denial_reason`, `action_ref`, `surface_ref`, and `action_input_defaults` for
planning/debugging. `communicationContext.query` returns stored StackOS
communication-message records only. Live Slack history, Telegram updates, IMAP
fetches, or Gmail/Graph reads must be explicit provider actions with their own
scopes, pagination, rate limits, and audit records.

High-level communication operations reject by default. Unsupported controls,
attachments, private delivery, threading, notification flags, or provider
action variants return a structured error with `effect: none`,
`same_input_will_fail`, failed JSON paths, safe resolved route details, and
repair options. This is intentional: agents are the users, and an unexpected
mechanical degradation can leak data or create the wrong visible message.

## Core Agent Request Queue

The core [`AgentRequest` model](../../stackos/db/model_runtime.py) stores
`agent_requests` with a unique `(project_id, request_key)`
[constraint](../../stackos/db/migrations/versions/0014_stackos_agent_requests.py).
Other sources such as filesystem watchers, scheduled jobs, CI events and
project-local tools could also use this provider-neutral queue.

The queue exists because agents need a clean way to ask "what needs my
attention?" without each provider inventing a different polling model.

### Stored request fields

- `id`
- `project_id`
- `request_key`
- `title`
- `body_preview`
- `source_provider`
- `source_kind`
- `source_resource_key`
- `source_resource_record_id`
- `source_message_ref`
- `priority`
- `status`
- `attention_status`
- `claimed_by`
- `claim_token_hash`
- `claimed_at`
- `claim_expires_at`
- `run_plan_id`
- `completed_at`
- `ignored_at`
- `metadata_json`
- `created_at`
- `updated_at`

See [processing status](communications-resources.md#processing-status) and
[attention status](communications-resources.md#attention-status) for the two
independent state fields.

### Queue operations and authority

Queue operations are generic StackOS operations, registered once and exposed
through REST, CLI, and MCP where appropriate:

- `agentRequest.list`
- `agentRequest.get`
- `agentRequest.create`
- `agentRequest.claim`
- `agentRequest.prepareRunPlan`
- `agentRequest.release`
- `agentRequest.linkRunPlan`
- `agentRequest.complete`
- `agentRequest.ignore`

The [operation specs](../../stackos/operations/agent_requests.py) define
inputs and grants. The [repository](../../stackos/repositories/agent_requests.py)
checks transitions and ownership. Setup requests stay with `projectSetup`.

- `list` and `get` are read-only project operations.
- `create` requires a granted run-plan step. Trusted daemon ingestion and
  [local chat](communications-examples.md#direct-local-agent-chat) have their
  own creation paths. There is no unrestricted direct `agentRequest.create`.
- `claim` and `prepareRunPlan` require `claimed_by` and `idempotency_key`.
  A lease is 1–86,400 seconds. The defaults are 600 and 86,400 seconds,
  respectively. Keep the returned `claim_token` in active execution only.
  [Preparing a plan](communications-examples.md#agent-request-to-run-plan-handoff)
  atomically claims and links the caller's choice of plan or template.
- `release` returns an ordinary claim to the queue. `linkRunPlan` attaches a
  same-project plan. `complete` records `resolved` or `failed`. All three
  require the active claim token. A run token cannot replace it.
- `ignore` requires `ignored_by`. A new item needs no claim token. A claimed
  item needs its active token.
- Admitted native execution prevents reclaim, release and ignore. Once
  retained evidence shows the execution finished, linking or completing can
  use the original token even after lease expiry. Resolution requires a
  successful, uncancelled exit with a result and thread identity.
- None of these operations may call Telegram, SMTP, IMAP, or any provider API.
- None of these operations may expose secrets.

For regression coverage, see the [queue tests](../../tests/integration/test_repositories/test_agent_requests.py)
and [Telegram delivery tests](../../tests/integration/test_repositories/test_telegram_actions.py).
