# Communications plugin instructions

Apply the [parent manifest rules](../AGENTS.md). This package owns transport,
resources and triggers. Agents decide intent, workflows and responses.
Start with the [provider contract](../../docs/integration-contracts/communications.md)
and [manifest](plugin.yaml). Follow [operations](../../docs/operations.md),
[actions](../../docs/action-executor.md), [auth](../../docs/auth-providers.md)
and [resource rules](../../docs/resources-and-artifacts.md) for the affected layer.

## Setup and delivery

- Use the [graph operations](../../docs/integration-contracts/communications-operations.md#communication-platform-operations)
  for profiles, surfaces, contacts, memberships, targets, routes and stored
  context. Configure with `communicationProfile.upsert`. Inspect with
  `communicationProfile.get` and `communicationProfile.list`.
  Never bypass setup with raw resource writes. Profiles own project identity,
  default guidance and structured command intents with guidance or config.
- Give each surface an audience, intent, agent guidance, data scope and safe
  external refs. Keep secrets out. These guide the agent. Require target and
  route policy before forwarding. New routes default to deny.
- Use `communication.send` for explicit named targets, `communication.reply`
  for the inbound origin and `communication.sendBatch` for approved Telegram
  recipient lists. Bind inbound replies to their request so the provider
  action carries `source_agent_request_id`. Same-origin permission cannot
  authorize proactive sends. `communicationTarget.resolve` is read-only.
  Check `policy_profile_ref` when debugging a default actor.
- `communicationContext.query` reads stored history only. For explicit
  provider actions use direct `action.run` or a granted `action.execute` step.
  See [reading provider content](README.md#reading-provider-content).
- Store local chat through [`localAgentChat.createMessage`](../../docs/integration-contracts/communications-examples.md#direct-local-agent-chat).
  Replies use `direction=outbound`, the same thread, a fresh message key and
  `create_request=false`. Never invoke a model or select a workflow here.

## Ingress and provider boundaries

- Adapters authenticate and normalize. The [shared processor](../../stackos/communications/processor.py)
  evaluates policy, stores records, applies click patches, deduplicates and
  creates requests. Visibility can permit observation. Activation requires a
  matching trigger and approved invoker. Never substitute a channel allowlist.
  Only trusted ingress or a granted step may create communication requests.
- Use `ingressEndpoint.configure`, `ingressEndpoint.refresh` and
  `ingressEndpoint.sync` for project HTTP ingress. Inspect with
  `ingressEndpoint.routes` and `ingressEndpoint.status`. Local tunnel settings belong under `driver_config`.
- Bind each Telegram profile to one explicitly attached global Account by
  `credential_ref`. Never fall back to another Account or shared token.
  Application, auth, proxy and native state stay with the Account. Its single
  managed TDLib session routes updates only to enabled project profiles.
  Keep native paths and transport state out of profile setup. No HTTP route.
  `read` and `unread` are local attention only.
- Slack signed HTTP ingress has one inbound-enabled profile owner per Account.
  Resolve supplied `profile_ref` server-side and reject a mismatch with
  `provider_facets.slack-bot.credential_ref`. Keep signing secrets, bearer
  tokens, `response_url` and `trigger_id` out of storage and agent output.
  Socket Mode awaits app-token lifecycle, reconnects and envelope ACKs.
- Store button state as [`communication-interaction`](../../docs/integration-contracts/communications-resources.md#communication-interaction)
  keyed by profile, provider message and Telegram callback token or Slack
  block ID, action ID and value. Use opaque non-secret values only. Telegram
  `callback_data` is 1–64 bytes. Exclude prompts, credentials and decisions.
  Treat clicks as untrusted until linked project, run, resource and interaction
  context is checked. Bot-only `telegram.callback.answer` clears a loading
  indicator. Claim completion only after the responsible agent or run finishes.
- SMTP acceptance establishes no delivery, inbox placement or engagement.
  IMAP uses UIDs and UIDVALIDITY. Preserve preview completeness and the
  [host-only evidence handoff](../finance/references/imap-host-handoff-contract.md).
  Mail OAuth/XOAUTH2 awaits provider refresh, scope diagnostics and safe auth tests.
- Default to previews or selected fields. For authorized full selected Slack
  history request `include_content=true` and inspect the sanitized response file.
  Avoid duplicate bodies or artifacts just to read results.

## Adding or changing a provider

1. Keep connectors in separate provider files. Update the manifest and
   integration contract together. Use typed auth, profile facets and the
   [shared resources](../../docs/integration-contracts/communications-resources.md).
   Link official provider docs in comments beside each provider call.
2. Expose sends, live reads, discovery and membership sync as explicit plugin
   actions with pagination, rate-limit handling and audit. Never add provider
   MCP tools. Keep templates generic and concrete payloads in run plans.
3. Before marking actions executable, use mocked connector and auth tests.
   Prove secrets stay out of auth status and tests, action calls, resources,
   artifacts and UI metadata. Follow the [verification routes](README.md#routing-and-verification).
