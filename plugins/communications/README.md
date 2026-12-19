# Communications Plugin

Use this plugin for local chat, Telegram, Slack, SMTP, IMAP and
communication-driven agent requests. The
[provider contract](../../docs/integration-contracts/communications.md)
owns protocol, setup, output and limitations. The [manifest](plugin.yaml)
declares resources and action schemas. Check `action.list` and
`action.describe` for availability in the current project. Setup and stored
context reads are separate from provider delivery.

## Providers

- `local-agent-chat`: local StackOS conversation surface for direct human-to-agent
  messages, rich response blocks, and button/image/file interactions.
- `telegram`: reusable bot or user Accounts using one managed native TDLib
  session per Account. It supports identity and peer checks, text, media,
  album, forward, edit, delete, reaction, callback-answer, file-download, and
  durable direct or bounded broadcast sends. It also offers live, paginated
  chat-list and per-chat history reads for a connected user Account. Telegram does
  not use the retired HTTP connector, webhooks, or long polling.
- `slack-bot`: bot token and signing-secret auth for identity checks, text or
  Block Kit sends, conversation discovery, membership sync, and signed HTTP
  Events API/Interactivity ingress. Socket Mode is deferred.
- `smtp`: password/app-password SMTP send. SMTP acceptance is not delivery or
  read confirmation.
- `imap`: password/app-password mailbox listing, bounded UID search, selected
  field fetch, `Seen` flag lifecycle, and bounded staged-evidence export with
  transfer-id-only cleanup for the finance receipt route.

## Reading provider content

Stored context comes from `communicationContext.query`; live reads use provider
actions. Slack history defaults to previews and accepts `include_content: true`
for full selected content. IMAP search/fetch expose continuation and completeness
facts; original MIME and attachments use export. Follow the exact
[Slack](../../docs/integration-contracts/communications.md#reading-complete-selected-slack-content)
and [IMAP](../../docs/integration-contracts/communications.md#imap-result-coverage-and-continuation)
output contracts before treating a page or preview as complete.

For Telegram, connect the attached Account and select an enabled profile.
Use the [live navigation and retention rules](../../docs/integration-contracts/communications.md#live-telegram-navigation-and-storage)
for transient reads, pagination and future inbound selection. User Accounts
can page through `communications.telegram.chat.list` and
`communications.telegram.message.history`. Bots can inspect known peers and
messages. Live pages never backfill stored history.

Check the [Telegram action contract](../../docs/integration-contracts/communications.md#telegram-actions)
before posting as a channel, choosing `sender_ref`, reusing a native file
after reconnect or handling `retryable_timeout`. For explicit broadcasts,
inspect per-recipient results through `actionCall.items`. A `PEER_FLOOD`
pause requires review before an authorized `actionCall.resume` or
`actionCall.cancel`. See the [durable action lifecycle](../../stackos/operations/actions/specs.py).

## Setup And Workflow Entry Points

- Attach a reusable Account, then configure project identity and policies through
  `communicationProfile.*`. Credentials remain daemon-held; profiles bind safe
  Account refs and own project-specific behavior.
- If the shared Telegram application ID/hash needs correction, detach and revoke
  every Telegram Account. Revoking the final Account resets the application
  setting, so the next Account setup can accept a corrected pair.
- A project-attached agent explicitly controls a Telegram Account's shared TDLib
  connection with `account.session.connect` and `account.session.disconnect`.
  Connect records the durable desired-connected state, which permits daemon
  restart restoration; disconnect clears it. These calls do not attach an
  Account or begin a user sign-in challenge. A user Account that still needs
  sign-in returns safe repair guidance for the local Accounts authorization UI.
  Completing the one-time phone, code, password, or QR sign-in saves the user
  authorization but leaves TDLib disconnected; attach the Account and explicitly
  connect it when work needs it. Disconnect preserves that sign-in, so later
  connects normally do not need another challenge unless Telegram invalidates it.
  Telegram, API, token, and proxy edits require explicit disconnect, save, then
  connect; only a display-name edit is allowed while the Account is connected.
- Use `communicationSurface.*`, `communicationContact.*`, and
  `communicationMembership.*` for people and surfaces; `communicationTarget.*`
  and `communicationRoute.*` for destinations and sharing policy.
- Configure public ingress through `ingressEndpoint.*` for providers that use
  HTTP ingress; use `localAgentChat.createMessage` for local chat. A Telegram
  Account's managed TDLib session receives its native updates. Neither runs a
  model.
- Deliver normal messages through `communication.send`/`communication.reply`.
  Explicit provider actions remain available for provider-specific work and
  workflow-granted execution.

The [resource model](../../docs/integration-contracts/communications-resources.md#resource-model)
and [operation contracts](../../docs/integration-contracts/communications-operations.md#communication-platform-operations)
own field and setup details. The generic core
[agent-request queue](../../docs/integration-contracts/communications-operations.md#core-agent-request-queue)
owns claim/release/completion and caller-supplied run-plan handoff;
communications does not choose a workflow or execute the resulting plan.

Built-in [templates](workflows/) cover inbox review, rich Telegram replies,
callback follow-up, and outbound notifications. Concrete action payloads belong
in run plans.

For finance receipt intake, use the existing
[IMAP host handoff](../finance/references/imap-host-handoff-contract.md):
verified TLS, non-acknowledging export, host-only staging, external persistence
and reread, then separately granted acknowledgement and transfer cleanup.
Original evidence belongs to the external finance workspace, not communication
resources or action audit.

## Routing and verification

For a customer Telegram group handing off to internal Slack support or an
internal roadmap channel notifying an operator DM, follow the
[audience and routing examples](../../docs/integration-contracts/communications-operations.md#audience-aware-routing-examples).
A surface describes who is present and which data is safe to share. A target
names the destination. A route describes what may move between them. For
customer email forwarded to an internal investigation channel, require
approval before sharing raw attachments.

Trace an incoming message or click through the
[shared processor](../../stackos/communications/processor.py). Use the
[agent flow examples](../../docs/integration-contracts/communications-examples.md)
to compare allowed triggers, observation without activation, unauthorized
invokers and same-origin replies. Check the [policy tests](../../tests/integration/test_repositories/test_communication_policy.py),
[processor tests](../../tests/integration/test_repositories/test_communication_processor.py)
and [provider verification requirements](../../docs/integration-contracts/communications.md#test-and-verification-requirements).
