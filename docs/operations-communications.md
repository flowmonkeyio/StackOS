---
id: stackos-operations-communications
status: active
type: guide
domain: operations
applies_to:
  - stackos/operations/agent_requests.py
  - stackos/operations/communications.py
tags: [communications, requests]
---

# Agent requests and communication operations

Use the [operation contract](./operations.md) for shared transport rules.
Verify [request ownership and replay](../tests/integration/test_mcp/test_mcp_agent_requests.py)
and [send and reply grants](../tests/integration/test_mcp/test_mcp_communications.py)
separately. See the [integration contract](./integration-contracts/communications.md)
for provider constraints.

## Request queue and native ownership

`agentRequest.*` keeps the same boundary everywhere:

1. `agentRequest.list` and `agentRequest.get` read sanitized queue state.
2. `agentRequest.claim` is a bootstrap work-queue mutation and requires
   `claimed_by` plus `idempotency_key`; the raw `claim_token` is returned only
   in the claim response or its idempotency replay.
3. `agentRequest.prepareRunPlan` is a bootstrap work-queue mutation that
   atomically claims a request, creates the caller-supplied run plan or
   template-backed run plan, links both records, and returns the claim token.
   It does not choose the plan, start execution, call a model, call providers,
   or send replies.
4. `agentRequest.release`, `agentRequest.linkRunPlan`, `agentRequest.complete`,
   and `agentRequest.ignore` require the active `claim_token`.
5. `agentRequest.create` is registered for REST/CLI/MCP parity, but it is not a
   bootstrap/system write. Normal callers need a `run_token` whose active
   run-plan step explicitly grants `agentRequest.create`.
6. Agent request operations never call Telegram, SMTP, IMAP, or any provider API.

Native request execution has an additional ownership fence: expired requests with
admitted `native_execution` evidence are excluded from claimable reads and cannot
be reclaimed, released, ignored or prepared by a replacement runner. Only the
native host service writes that metadata through `AgentRequestRepository`; callers
cannot supply it through request create/complete metadata. Completion uses the
original claim token and retained terminal evidence, including after lease expiry.
Resolving requires an actual successful native exit and identity, with no
cancellation. Crashed or interrupted work remains unresolved for explicit handling.
See [request-owned native execution](architecture.md#request-owned-native-execution)
for the internal lease, usage, liveness and final-persistence boundary.

## Local chat and destinations

`localAgentChat.createMessage` stores local human/agent chat messages as
communications resources and may create a generic `agent_request` for inbound
human messages. It does not run a model, choose a workflow, call a provider, or
send an external reply. Agent responses in the same local chat thread use the
same operation with `direction=outbound`, the same `thread_key`, a new
`message_key`, and `create_request=false`; the result is a stored
`communication-message`, not a new request.

`communicationProfile.*`, `communicationSurface.*`,
`communicationContact.*`, `communicationMembership.*`, `communicationTarget.*`,
and `communicationRoute.*` are setup/read
operations for provider-neutral communication state. They store identities,
surfaces, contacts, memberships, named destinations, and handoff routes.
Surfaces should carry `audience`, `intent`, `agent_guidance`, `data_scope`, and
`external_context` when a channel/DM/mailbox can contain customer or internal
operational context. These fields are static guidance for the operating agent:
they do not authorize a send, choose a workflow, or fetch live provider history.

## Sending and replying

`communication.send` and `communication.reply` are the normal delivery
operations for agents. The agent passes a named target or request id plus
message content; StackOS resolves actor/profile, target, provider action,
daemon-held credential, policy, capabilities, idempotency, and action audit.
If a requested rich feature cannot be delivered exactly, the operation rejects
with `effect: none`, failed JSON paths, supported capabilities, and repair
options. It does not silently convert buttons, attachments, private delivery,
threads, or notification behavior.
Template-backed providers use the same operation rather than a second messaging
API. Pass `content.template_ref` plus optional scalar `content.template_data`.
HubSpot accepts only that template form: the target resolves one opaque contact
ref, its policy must record transactional-purpose, recipient-eligibility,
legal-basis, and marketing-contact-state evidence, and the connection must have
the Transactional Email add-on explicitly confirmed. StackOS resolves the
contact's primary email inside the daemon, sends `contactProperties={}` so the
send cannot mutate the CRM contact, derives a fixed safe HubSpot `sendId` from
the same StackOS idempotency key, and returns provider status/event identifiers
only as safe refs. Raw text/HTML, attachments, controls, and bulk-recipient
approximation reject instead of changing semantics.
For media-bearing sends, text/caption and files stay in the provider's native
media message path: Slack resolves to file upload with `initial_comment`, and
Telegram resolves to file/photo upload or media group rather than sending an
extra text message first.
Simple one-off sends can run directly. Workflow sends can also run with a
`run_token`; in that case the active step must grant `communication.send` with
explicit `targets` such as `communication-target:ops-alerts`. Workflow replies
must grant `communication.reply` with explicit origin `sources` such as
`telegram`, `slack-bot`, or a source surface ref.

## Batch delivery and history

`communication.sendBatch` accepts an explicit list of up to 1,000
`telegram-user:` or `telegram-chat:` refs plus the same actor, target and content
intent as a normal send. Its target must declare
`send_policy.destination_mode=recipient-list`, explicitly allow the sending
profile, and authorize the broadcast action. Fixed channel targets cannot
authorize arbitrary DMs. A bare numeric ID is not a recipient ref. StackOS
validates ref syntax and target policy, deduplicates the list, and seals it with
the content into a durable ActionCall. It does not make per-recipient Telegram
reachability calls before accepting the job. Each leased item resolves its peer
and records Telegram's send result, including an inaccessible-peer failure.
Poll `actionCall.get` at the indicated interval. For durable receipts pass each
`actionCall.items` `next_cursor` back as `after_id`. The page count covers the
returned items, while `job.item_count` covers the sealed job. Use
`actionCall.pause/resume/cancel/retry` for lifecycle controls. Workflow calls require
a `communication.sendBatch` grant naming the exact target.

For durable sends, replies, and batches, `delivery.due_at` sets the earliest UTC
dispatch time and `delivery.expires_at` sets a deadline for new attempts.
`delivery.account_interval_seconds` and `delivery.destination_interval_seconds`
may slow the provider's minimum pacing. These values are sealed at acceptance;
reusing an `intent_id` with changed content, recipients, or timing rejects
instead of creating another delivery. Providers without durable support reject
these options before sending.

Resume and selected-item retry require explicit direct confirmation and an
intent summary, or the original active workflow step with its matching grant.
Retry accepts only items with a proven safe, no-effect outcome. Completed,
in-flight, partial, and unknown effects cannot be replayed. Cancellation and
expiry stop remaining pending or safely deferred work and preserve existing
receipts and in-flight effects.

`communicationTarget.resolve` remains a read-only planning/debug helper. It
returns an explicit provider action ref and safe defaults; it does not send.
It evaluates send policy with the same target/default profile selection that
`communication.send` uses when `from` is omitted, and returns
`policy_profile_ref` so agents can see which actor profile was checked. Pass
`profile_ref`, `source_surface_ref`, and `invoker_ref` when the source request
has them so target policy can evaluate a specific communication profile, source
surface, and approved human/bot actor. Provider actions through
`action.run`/`action.execute` are lower-level escape hatches for provider-specific
work, not the default agent path.

`communication.send` and `communication.reply` with `dry_run=true` validate the
provider payload and write a dry-run `action_calls` audit row, but do not call
the provider connector. The response `effects` field states whether the provider
connector was called or only validation/audit happened.
If the resolved action runs in the background, the response reports
`status=running` with `poll_operation=actionCall.get`, exact `poll_arguments`,
and `next_poll_after_ms`. Acceptance is not a delivery receipt. Workflow sends
and replies link their action call to the active plan and step; that step cannot
complete while its delivery is still running. A replay reports `replayed=true`
and returns the existing action result without starting another send.
`communicationContext.query` returns bounded stored communication-message
history only. It can return outbound messages StackOS sent, inbound messages or
interactions delivered through ingress, and state changes StackOS recorded.
It does not call Slack, Telegram, email, or future providers to recover history
that never reached StackOS. Live provider history fetches and backfills must be
explicit provider actions with provider scopes, pagination, rate-limit handling,
visibility checks, and audit.
Invalid `fields` requests return both the rejected `fields` and the
`allowed_fields` set so agents can repair the query without guessing.

## Webhook ingress

`ingressEndpoint.*` stores the project-level public webhook endpoint for
provider ingress. Configure stores the generic endpoint, refresh updates it
from explicit input or driver discovery, routes derives provider webhook URLs,
sync writes safe route metadata into communication profiles where applicable,
and status reports readiness. Slack and HubSpot app-level URLs remain explicit
manual provider updates. Telegram receives native TDLib updates and has no webhook route.
HubSpot routes are derived only for credentials with signed ingress explicitly
enabled. `ngrok` is only a local tunnel provider configured under
`driver_config`; production uses `driver=public-url` with a deployed HTTPS base
URL.
