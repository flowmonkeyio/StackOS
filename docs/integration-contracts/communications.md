# Communications Integration Contract

This is the provider contract for the communications plugin. Executable
surfaces include the generic agent request queue, Telegram bot and user
messaging through TDLib, Slack Web API actions with signed HTTP ingress,
SMTP send and IMAP mailbox and message actions. Each Telegram Account uses
one managed native session for outbound actions and updates. IMAP supports
bounded staged export and transfer-ID-only cleanup for finance, which owns
the original evidence. Slack Socket Mode remains deferred pending a daemon
runner contract.

Start with the [provider capabilities](#provider-reality),
[authentication](#auth-contracts), [actions](#action-contracts) or
[ingress modes](#trigger-and-ingestion-modes). The
[IMAP evidence handoff](#external-evidence-handoff) defines the boundary with
finance. For shared behavior, choose the relevant part of this contract.

- [Communication operations](communications-operations.md) covers surface
  intent, data sharing, named targets, delivery and the core agent request queue.
- [Resources and status](communications-resources.md) describes stored fields,
  cursor semantics and the distinction between delivery, processing and attention.
- [Agent flow examples](communications-examples.md) traces local chat, Telegram,
  email and the queue-to-plan handoff.

Use the [verification requirements](#test-and-verification-requirements) and
[signoff criteria](#signoff-criteria) for changes. A sub-agent review signed off the plan with
minor implementation notes on 2026-05-23. Current release evidence is separate.

## Source Documents

Official provider and protocol references:

- Telegram TDLib: https://core.telegram.org/tdlib
- TDLib authorization: https://core.telegram.org/tdlib/docs/td__api_8h.html
- TDLib chat-list reads: https://core.telegram.org/tdlib/docs/classtd_1_1td__api_1_1get_chats.html
- TDLib chat-list loading: https://core.telegram.org/tdlib/docs/classtd_1_1td__api_1_1load_chats.html
- TDLib chat history: https://core.telegram.org/tdlib/docs/classtd_1_1td__api_1_1get_chat_history.html
- Telegram dialog list (user-only): https://core.telegram.org/method/messages.getDialogs
- Telegram history (user-only): https://core.telegram.org/method/messages.getHistory
- ngrok agent API: https://ngrok.com/docs/agent/api/
- Slack Events API: https://docs.slack.dev/apis/events-api/
- Slack Socket Mode: https://docs.slack.dev/apis/events-api/using-socket-mode/
- Slack request verification: https://docs.slack.dev/authentication/verifying-requests-from-slack/
- Slack message events: https://docs.slack.dev/reference/events/message/
- Slack `chat.postMessage`: https://docs.slack.dev/reference/methods/chat.postMessage/
- Slack Conversations API: https://docs.slack.dev/tools/python-slack-sdk/legacy/conversations/
- SMTP: https://www.rfc-editor.org/rfc/rfc5321.html
- SMTP AUTH: https://www.rfc-editor.org/rfc/rfc4954
- IMAP4rev2: https://www.rfc-editor.org/rfc/rfc9051.html
- Python IMAP client errors and read-only mailbox selection: https://docs.python.org/3/library/imaplib.html
- Python certificate verification errors: https://docs.python.org/3/library/ssl.html#ssl.SSLCertVerificationError
- Python DNS errors: https://docs.python.org/3/library/socket.html#socket.gaierror

StackOS references this contract must stay aligned with:

- [Architecture](../architecture.md)
- [Action Executor](../action-executor.md)
- [Auth Providers](../auth-providers.md)
- [Operations](../operations.md)
- [Plugins](../plugins.md)
- [Project Memory](../project-memory.md)
- [Resources And Artifacts](../resources-and-artifacts.md)
- [Workflow Templates](../workflow-templates.md)
- [Connector Quality Gate](connector-quality.md)

## Architecture Decision

Communications is an input, output, and trigger layer for agents. It is not an
agent brain inside StackOS.

There are two related but separate planes:

- **Agent execution plane**: MCP, CLI, and REST entrypoints let an agent or
  script call StackOS operations/actions, create run plans, read context, and
  persist results.
- **Agent communication plane**: Telegram, Slack, email and local chat
  operations can store messages or interactions. Eligible ingress creates
  generic requests for an agent runner. A dedicated chat UI or CLI could use
  the same [local chat operations](communications-examples.md#direct-local-agent-chat).

Telegram is only one communication transport. It must not become the product's
agent-chat model. A direct local "talk to the agent like this chat" experience
uses the same `communication-thread`, `communication-message`,
`communication-interaction`, and `agent_requests` contracts as Telegram, with a
local/web provider adapter instead of Telegram TDLib calls.

The aligned runtime shape is:

```text
Local chat / Telegram / SMTP / IMAP / future communication providers
-> plugin provider/action manifest
-> communication.send/reply for normal delivery, or action.run/action.execute
   for explicit provider escape hatches
-> daemon-side credential resolution
-> one provider connector call
-> normalized safe output and action-call audit
-> communication resources and optional agent_request records
-> agent prepares or claims request and links a chosen run plan
-> agent executes granted actions
-> StackOS records audit, resources, learnings, and decisions
```

StackOS may store communication records, cursors, claim state, safe provider
metadata, and static trigger configuration. StackOS must not interpret intent,
choose business actions, decide whether SEO/media/GTM work is needed, or run a
model invisibly inside the daemon.

## One-Brain Ingress Model

Telegram, Slack, email, local chat, and future communication plugins must share
one processing model after provider authentication/verification:

1. The provider adapter verifies the transport where applicable, or receives an
   update from its authenticated native session, and normalizes the payload into
   provider-neutral fields such as `profile_ref`,
   `surface_ref`, `user_ref`, `thread_ref`, `message_ref`, `text`,
   `interaction_ref`, and `event_type`.
2. The shared communication processor applies the profile's visibility,
   trigger, and user access policy.
3. The same processor stores communication resources and creates at most one
   `agent_request` when the normalized trigger is from an allowlisted user.
4. Provider-specific code may parse fields and map capabilities; it must not
   invent separate business rules for when an Account should answer.

The approval boundary is the invoker user, not the channel. A bot may observe any
reachable channel/DM/group when visibility allows it. If an allowlisted user tags
or DMs the bot, an agent request may be created; if any other user does the same,
the event is ignored for activation. Approval to invoke an agent grants no
outbound permission. Check the
[origin, target and route policies](communications-operations.md#origin-invoker-and-response-binding)
before replying or forwarding.

### Current Implementation Boundaries

Slack HTTP adapters and the Telegram TDLib update adapter call
`stackos/communications/processor.py` for policy evaluation, resource writes,
stable request dedupe, click-state patches, and `agent_request` creation.
Provider adapters verify and normalize; they do not independently decide when
an agent should answer.

Not every recording path uses that processor: outbound connectors and IMAP
still record communication resources, and local chat creates requests through
`stackos/operations/communications.py`. Ingress route derivation remains
provider-aware in `stackos/operations/communication_platform/ingress.py`.
These are current ownership boundaries, not an additional prerequisite for
using the implemented actions. New providers must reuse shared policy and
resource contracts without duplicating business decisions.

## Product Boundary

StackOS owns:

- Provider catalog entries for Telegram TDLib, Slack Web API, SMTP, and IMAP.
- Typed auth setup methods and daemon-held credential storage.
- Static action contracts and connector execution.
- Generic communication resources and artifacts.
- A generic `agent_requests` queue for claimable inbound work.
- Safe status, audit, cursor, and history records.
- REST, CLI, and MCP exposure through the operation registry where the callable
  is generic StackOS infrastructure.

Agents own:

- Deciding what an inbound message means.
- Deciding whether a message should become SEO, media buying, GTM, support,
  operations, or custom work.
- Creating workflow templates or run plans.
- Selecting granted actions.
- Writing outbound replies.
- Recording learnings, decisions, observations, and outcomes.

Provider connectors own:

- Provider-specific validation.
- One documented provider operation per action.
- Credential use through `ActionConnectorRequest.credential`.
- Provider error normalization.
- Redaction of tokens, passwords, request URLs that contain secrets, and raw
  credential payloads.

Connectors do not own:

- Prompting.
- Intent classification.
- Workflow branching.
- Business policy.
- Hidden model invocation.
- Cross-provider orchestration.

## Provider Reality

### Telegram TDLib

Telegram is one provider (`telegram`) with two Account kinds: bot and user. A
project attaches an Account explicitly, and each `communication-profile` binds
to exactly one attached Account through its safe `credential_ref`. There is no
provider-wide credential lookup, token handoff, legacy HTTP request, webhook, or
long-polling fallback.

Each Account owns one daemon-managed TDLib session. The session authenticates,
reconnects, sends, and receives native updates for that Account. Its native
chat and message identifiers remain provider identifiers; the adapter normalizes
them to the generic communication graph and passes them to the shared processor.
The adapter does not decide whether a message should create work or receive a
reply. Shared profile policy owns visibility, trigger matching, allowed
invokers, storage, deduplication, and agent-request creation.

TDLib requires one daemon-held Telegram application `api_id` and `api_hash`
pair, configured once and reused by bot and user Accounts. It is not a
per-Account field or an agent-visible credential.
If the pair is wrong, the local operator detaches and revokes all Telegram
Accounts; final Account revocation clears the shared pair and a new setup can
store a corrected one. Revoking fewer than all Accounts does not alter it.
Bot Accounts also require a daemon-held bot token, which Account creation
authenticates once before saving the native authorization and closing TDLib.
User Accounts complete the native authorization challenge through Account setup;
both kinds remain disconnected until an agent explicitly connects them for
operations. No user phone, code,
password, session database, or other credential material is returned to an
agent. An optional Account-local proxy may be configured as SOCKS5, HTTP, or
MTProto with host and port, plus the authentication fields that its type
requires. Proxy fields remain encrypted/redacted and a proxy failure never
falls back to a direct connection.

The profile owns project behavior: identity and guidance, access, visibility,
trigger, context, response, send, handoff, and approval policies. A native
session routes an update only to enabled profiles attached to its Account's
project. A profile does not configure a public endpoint, an update allowlist,
or a webhook owner.

TDLib receives DMs, groups, supergroups, channels, message edits/deletes,
callbacks, membership/chat facts, and file facts as native updates. StackOS
stores only the profile-authorized, normalized facts. It does not promise
arbitrary historical access; `communicationContext.query` reads stored StackOS
records, while live peer/message lookup and paginated navigation remain explicit
Telegram actions.
Telegram `read` and `unread` remain StackOS-local attention states.

#### Live Telegram navigation and storage

An agent explicitly calls `account.session.connect` for an attached Account
before live work and `account.session.disconnect` when the operator wants to
close it. Live Telegram actions require that connected TDLib session and an
enabled project `communication-profile` bound to the same Account. Disconnected
or mismatched setup returns repair guidance; a read does not silently create a
new connection or change the Account's desired connection state.

`telegram.chat.list` lets the agent navigate a user Account's available chats in
bounded pages, including channels it can access. Select the `main` or `archive`
chat list, request at most 50 chats, and pass `next_cursor` back as `cursor` for
the next page. This cursor slices TDLib's current ordered list; chat reordering
between calls can shift page boundaries. The action scans at most 5,000 loaded
chats per list and reports `scan_limit_reached` separately from `end_reached`.
Use the returned `surface_ref` (or one returned by `telegram.chat.resolve`) for
later reads; do not guess a chat ID from its name or username. Keep the sign of
native IDs in `telegram-chat:<id>` refs: private chats are commonly positive,
while groups and channels are negative. A chat summary reports
`history_supported: false` for a secret chat or bot Account; history reads reject it.
`telegram.message.history` reads at most 50 messages from one selected user Account
`surface_ref`. It defaults to 160-character previews;
set `include_content: true` to return selected text up to 8,192 characters.
Pass `next_before_message_id` back as `before_message_id` for the next older page.
If an unusually short native response cannot establish whether older messages
exist after at most two bounded probes, `pagination_inconclusive` and
`next_action` explain the unresolved page. `next_before_message_id` is null in
that case. The agent stops this scan and may retry later; it must not loop on
the same cursor.
`telegram.chat.resolve`, `telegram.chat.inspect`, `telegram.chat.sender.list`, and
`telegram.message.get` handle selected peer, rights, available sender identities,
and message facts. All six are live navigation
reads. History is newest first, and a short TDLib response may precede more
history. `getChats` returns a beginning-of-list snapshot; its cursor slices the
loaded list.

Bot Accounts cannot use `telegram.chat.list` or `telegram.message.history`.
Telegram's underlying [dialog list](https://core.telegram.org/method/messages.getDialogs)
and [history](https://core.telegram.org/method/messages.getHistory) methods are
user-only, and the connector rejects those two actions before a provider call
with repair guidance. A bot can select new messages from its retained updates,
resolve a known chat, inspect it, and fetch a known message by ID.

These live reads do not backfill `communication-message`,
`communication-channel`, or `agent_request` records. Each requested page goes
through the explicit action response and audit path; the agent chooses
whether selected facts warrant a separate authorized write. The daemon-held
TDLib session still uses its native encrypted Account database for authorization
and local chat/message caching, which is distinct from StackOS communication
resources.

The six navigation reads default to transient output. Call them directly
through `action.run`, or through granted foreground `action.execute` in an
active run-plan step, with `response_mode: "raw"`. An explicit
`output_policy_json: {"mode": "transient"}` has the same effect. The bounded
redacted result appears only in that immediate response. The
`actionCall` audit retains safe receipt shape/count instead of the page body;
the call cannot be replayed, so omit `intent_id` and `idempotency_key` for a
direct call and do not provide an explicit workflow idempotency key. A granted
workflow read retains its run/plan/step audit linkage without a replay key.
This foreground mode defaults to a 64 KiB response ceiling and can be explicitly
raised to 256 KiB through `output_policy_json.max_inline_bytes`. Reduce `limit`
or leave `include_content` false if a full-text page exceeds that bound. Other
output modes require an explicit override and follow the normal file/inline
action-output policy. `identity.get` returns safe Account metadata; file
downloads remain separate artifact actions. Transient output does not disable
TDLib's native Account cache.

For a navigation-first profile, use
`visibility_policy.surface_mode: allowlist` with empty
`visibility_policy.allowed_surface_refs` and
`visibility_policy.allowed_update_types` lists. Telegram applies this
allowlist/no-update-type behavior when those fields are omitted, so a newly
bound bot or user Account retains no inbox history by default.
The agent can inspect the live chat list, then select both the
`telegram-chat:<id>` refs and TDLib update types (for example,
`updateNewMessage`) worth following through
`communicationProfile.upsert`. The shared communication processor retains
subsequent inbound updates only when both selectors match; it does not backfill
earlier messages. Empty selectors grant no blanket inbox retention for either
bot or user Accounts. The separate trigger and access policies still decide
whether a stored message creates agent work. Profile visibility is the one
retention-policy owner; the Telegram adapter only normalizes update types and
surface refs, without a separate storage decision or follow registry. Native
updates without a chat surface, such as `updateUser` or `updateFile`, cannot
match a selected-chat allowlist; retaining them requires an explicit broader
`surface_mode: all` and an update-type selection. That mode also admits selected
chat updates from all chats unless `dm_mode`, `group_mode`, and `channel_mode`
narrow those chat scopes.

Outbound content uses the typed schemas of `telegram.message.send` and
`telegram.album.send`. They cover text and the supported native media/content
forms, with daemon-held artifact/file resolution. `telegram.message.forward`,
`telegram.message.edit`, `telegram.message.delete`, `telegram.message.react`,
`telegram.poll.stop`, and `telegram.file.download` are explicit provider
actions. A profile/Account/surface mismatch rejects before a provider call.

Buttons are bot-only. A bot send can include URL buttons or opaque callback
data. Callback data is untrusted, has the provider size limit, and must not
contain secrets, prompts, or business decisions. StackOS records the meaningful
state as a `communication-interaction`; a later native callback can create work
only through shared policy. User-Account sends that request buttons or callback
answers reject with repair context; they never silently drop the feature.

`telegram.message.broadcast` and `communication.sendBatch` are durable,
paced fan-out paths. `communication.sendBatch` accepts a bounded inline list
of at most 1,000 recipient refs only when the selected target has
`send_policy.destination_mode: recipient-list` and permits the actor profile.
The accepted call freezes its own recipient snapshot—there is no campaign,
staging, or recipient-management subsystem. Recipient refs are
`telegram-user:<id>` or `telegram-chat:<native-id>`; a raw numeric ID is not a
recipient ref. Acceptance validates the syntax and target policy, then queues
each recipient without asking Telegram whether it is reachable. Resolution and
send happen within that recipient's leased delivery item. Telegram's result is
recorded for that item, including inaccessible peers, so one bad recipient does
not reject the list. The agent uses those results to decide whether to change
its own distribution list. Agents submit another explicit job when a larger
audience needs chunking. The durable executor uses bounded asynchronous sends,
Account and destination pacing, and queued/running/terminal receipts for
polling. A pending Telegram send is not reported as delivered until TDLib
returns a final success update.

The current free-bot pace is one submission slot per 0.047619 seconds per
Account (about 21 per second) and one per 1.43 seconds per private chat, shared
across jobs attached to that Account. Negative group/channel chat refs use a
4.29-second destination interval. This targets roughly 70% of Telegram's
[published Bot API guidance](https://core.telegram.org/bots/faq#broadcasting-to-users)
of about 30 bulk messages per second, one per second per chat, and 20 per
minute per group. TDLib's dialog-ID ranges let StackOS distinguish a private
user chat from a negative group/channel ref without a provider preflight. Both
destination intervals allow a broadcast with one send to each distinct chat to
use the Account-wide pace.
User Accounts use a conservative one-second Account interval because Telegram
does not publish an equivalent universal user-account send rate. These are
per-message reservation floors, not guarantees of TDLib/MTProto acceptance.
An album reserves one unit per media item, and a forward reserves one unit per
message ID before its one TDLib request runs. A proven no-effect FloodWait or
slow-mode rejection defers the affected item with its delay. A terminal TDLib
failed-send update retains the item as failed and extends the shared Account or
destination admission for the reported delay, without automatically resending.
`PEER_FLOOD` records the recipient failure and visibly pauses the affected job
for agent inspection and an explicit resume or cancel decision. The pause stops
new claims; up to the bounded in-flight window may already have been submitted
and still receive independent final receipts.

Telegram configuration and output are safe by default: Account/setup reads
return opaque credential refs, account kind, safe identity/status, and redacted
proxy facts. Native session database paths, secrets, authorization challenges,
and transport internals never appear in public output.

### Slack Provider Contract

Slack must use the same communication graph, but its provider contract is richer
than Telegram:

- Events can arrive through HTTP Events API or Socket Mode. Current StackOS
  support implements signed HTTP ingress; Socket Mode is deferred until a
  long-running daemon runner owns reconnect and ACK state. HTTP ingress must
  verify Slack's signing secret using the raw body, request timestamp,
  `X-Slack-Signature`, replay-window checks, and constant-time comparison.
- Socket Mode requires an app-level token, `apps.connections.open`,
  reconnect/refresh behavior, and acknowledgement by `envelope_id`.
- Slack event ingestion must acknowledge quickly and idempotently store events.
  Retry headers and duplicate event ids must not create duplicate agent work.
- `app_mention` is not a substitute for all messages. DMs require `message.im`;
  public channels, private channels, MPIMs, and DMs have separate event/scopes.
- `chat.postMessage` posts to public channels, private channels, MPIMs, or DMs
  only when the token/scopes and membership permit it. Threads use `thread_ts`.
- `reactions.add` adds a native Slack emoji reaction to a specific message by
  channel and timestamp. It requires `reactions:write` and stores reaction state
  as a `communication-interaction` record.
- `chat.delete` deletes a Slack message by channel and timestamp. With bot
  tokens, Slack only permits deleting messages posted by that bot.
- `conversations.open`, `conversations.info`, `conversations.list`, and
  `conversations.members` are provider actions for resolving Slack DMs,
  surfaces, and memberships. They must record safe surface/membership state
  and never expose bot/user tokens.
- Block Kit actions and buttons map to `communication-interaction` records.
  Action payloads are untrusted routing hints until the agent reads the stored
  interaction and source context.

Slack-specific support lands as explicit actions and ingress routes. Normal
agent sends should use `communication.send`/`communication.reply`; those
operations resolve to Slack provider actions internally and execute with a
daemon-resolved credential. Direct `action.run`/`action.execute` is reserved for
provider-specific Slack operations such as discovery or custom payloads.

### SMTP

SMTP sends mail. It can report that the SMTP server accepted or rejected a
message for relay. It does not prove delivery, inbox placement, open, read,
click, reply, or bounce unless additional systems provide those events.

SMTP AUTH can use username/password or app-password style credentials. OAuth or
XOAUTH2 remains deferred until the relevant mail provider contracts, scopes,
auth methods, and safe auth tests are implemented on top of the shared OAuth
core.

### IMAP

IMAP owns mailbox read/search/fetch and message flags such as `\Seen`. Read and
unread for email should be represented through IMAP flags plus StackOS local
attention state.

IMAP sync must use stable UIDs and UIDVALIDITY, not volatile sequence numbers.
Cursor resources should store enough provider metadata to detect mailbox
rebuilds and avoid duplicate ingestion.

#### External evidence handoff

An IMAP message can be untrusted source evidence for a workflow whose
authoritative records live outside StackOS. In that case, mailbox search is
discovery, not acknowledgement; `communications.imap.message.export` retrieves
one selected UID with read-only `BODY.PEEK[]`; and `\Seen` is a separately
granted provider action only after the host has atomically persisted and
verified the original in the selected external backend. The generic search
cursor's `last_observed_uid` remains observation-only state, not finance
progress or receipt acknowledgement.

The connector stages bounded raw MIME and extracted attachments beneath its
existing daemon-owned `ActionConnectorRequest.asset_dir`, returning only an
allowlisted manifest with a project-contained `staging_uri`, opaque transfer id,
safe source identity, canonical staged paths, hashes, byte counts, and media
types. The URI is not a daemon path or a `host_handoff` object; the trusted host
maps it through its own local filesystem runtime and reads only the exact
manifest files. It is a host-filesystem-only locator, not an HTTP URL: the
normalized `imap-transfers` generated-assets subtree always returns HTTP 404,
including to a bearer-authenticated request, and resolved-target checks prevent
a symlink or other public-looking alias from exposing it. Staging is a temporary
transport copy—not a communication resource, artifact, finance record, StackOS
filesystem integration, or storage service. Raw MIME, attachment bytes,
headers, bodies, addresses, and attachment filenames must not enter action
output, durable resources, artifacts, or action-audit fields. The host agent
owns validated evidence writes and a separately granted transfer-id-only
connector cleanup action removes the temporary directory after acknowledgement.
The full implementation contract, including the 10 MiB raw-message limit, 20
attachment/8 MiB-per-attachment/10 MiB-total limits, 200 MIME parts, 20 MIME
levels, identity, deduplication, recovery, no-ack cases, and the current search
cursor's observation-only meaning, is
[`plugins/finance/references/imap-host-handoff-contract.md`](../../plugins/finance/references/imap-host-handoff-contract.md).

The generic IMAP actions retain plaintext compatibility for non-finance
mailboxes. A finance workflow must instead preflight a successfully verified
SSL or STARTTLS credential, use the TLS-only evidence export, and pass the
observed UIDVALIDITY back to the separately granted acknowledgement action.
It must never treat a plaintext search/mark result as receipt-intake progress.

## First-Party Plugin

The implemented communications plugin is
[`plugins/communications/plugin.yaml`](../../plugins/communications/plugin.yaml).

Capabilities:

- `messaging`: send and receive chat-style messages.
- `email-send`: send email through SMTP or future provider APIs.
- `email-inbox`: inspect and update mailbox messages.
- `agent-triggering`: expose inbound provider events as claimable agent work.

Providers:

- `local-agent-chat`
- `telegram`
- `slack-bot`
- `smtp`
- `imap`

`local-agent-chat` is the provider-neutral local conversation surface for a
user who wants to talk directly to an agent through StackOS. Telegram is a
remote transport adapter, not the only agent conversation channel.

`telegram` is executable for a bot or user Account's managed TDLib identity,
peer inspection, typed direct/media sends, bounded durable broadcasts, message
mutation, bot callbacks, native file download, and normalized native updates.

The plugin may later add Discord, WhatsApp Business, Twilio, Gmail API,
Microsoft Graph mail, or project-local communication connectors, but those
providers need their own contract review before execution.

`slack-bot` is executable for Web API identity, message send, native message
reaction add, message delete, conversation discovery, membership sync, and
signed HTTP Events API/Interactivity ingress. Live conversation history reads
and external file uploads are also executable explicit actions. Socket Mode,
thread-reply expansion, file downloads, reaction remove, and administration
remain deferred. Stored Slack reads come through StackOS communication records;
`communications.slack-bot.conversation.history` reads one live conversation page.

## Auth Contracts

Agents receive `provider_key`, `credential_ref`, Account display name,
`auth_method_key`, connection status, safe account metadata, scopes/permissions,
and safe diagnostics. They never receive tokens, passwords, refresh tokens,
authorization headers, webhook secrets, or raw credential payloads.

### Telegram TDLib Auth

Provider key: `telegram`

Auth methods: `tdlib-bot-token` and `tdlib-user-session`.

Telegram credentials are global reusable Accounts attached explicitly to the
project and referenced by `communication-profile.provider_facets.telegram`.
Actions name the profile, surface, target, or recipient—not a raw credential.
The daemon resolves and validates profile/Account binding before starting a
native TDLib operation.

Both Account kinds reuse one encrypted daemon-held application `api_id` and
`api_hash` pair configured on first Telegram Account setup. A bot Account
holds its own daemon-held `bot_token` and verifies it once during Account
creation; a failed first attempt leaves local setup retryable. A user Account
completes its native authorization transaction during Account setup. Both
retain authorization in daemon-managed native state and close their setup
session. Safe Account output contains Account kind, safe identity,
connection status, and opaque `credential_ref`.

Optional per-Account proxy setup accepts `proxy_enabled`, `proxy_type`
(`socks5`, `http`, or `mtproto`), `proxy_host`, `proxy_port`, and the
type-appropriate secret authentication fields (`proxy_username`,
`proxy_password`, or `proxy_secret`). It redacts secret proxy fields on every
read. Updating, removing, testing, or reconnecting a proxy is Account-local and
cannot cause direct-connect fallback.

Bot behavior and user behavior—identity, guidance, access, visible surface
constraints, trigger patterns, context windows, response policy, and send
policy—belong to `communication-profile`, never to Account credentials.

Credential tests verify managed runtime readiness and native authorization
state, then return safe identity/diagnostics. They never return application
hashes, bot tokens, user phone/code/password, authorization state payloads,
proxy secrets, native database paths, or transport transcripts.

### Slack Bot Auth

Provider key: `slack-bot`

Auth method: `bot-token`

Slack credentials are global reusable Accounts bound from
`communication-profile.provider_facets.slack-bot.credential_ref`. The Account
must be explicitly attached to the communication profile's project. Agents and
action payloads name the communication profile, surface, channel, user, thread,
or target refs; they never receive Slack tokens or signing secrets.

Slack owns one Events API request URL per app Account. StackOS therefore permits
one inbound-enabled communication profile to own ingress for a given Slack
Account. Profiles default to inbound enabled for backward compatibility. Set
`provider_facets.slack-bot.ingress_enabled: false` for an outbound-only profile
in another attached project; it remains valid for sends but is omitted from
ingress route discovery and webhook sync.

Safe profile/account metadata may include:

- `team_id`
- `app_id`
- `bot_user_id`
- Account display name and opaque `credential_ref`

Current setup fields:

- `bot_token`
- `signing_secret`

`app_token` is reserved for future Socket Mode support and is not part of the
current connection setup form.

Credential tests:

- `account.test` verifies the bot token, returns safe team/user/bot metadata, and
  syncs that metadata onto the credential account record.
- Do not include bearer tokens, signing secrets, `response_url`, `trigger_id`,
  or raw Slack payload secrets in diagnostics or resources.

Profile behavior fields such as identity, agent guidance, access policy,
trigger rules, context windows, response policy, send policy, and handoff policy
belong to `communication-profile` records. The credential only stores Slack app
credential material and safe account metadata.

### SMTP Auth

Provider key: `smtp`

Auth method: `smtp-password`

Safe config fields:

- `host`
- `port`
- `tls_mode`: `starttls`, `ssl`, or `none`
- `username`
- `from_email`
- `from_name`
- `reply_to`
- `timeout_s`

Secret fields:

- `password`

Credential tests:

- Connect and authenticate without sending a message.
- Return safe server capability and TLS/auth status where available.
- Do not return passwords, raw auth exchanges, or full server transcripts.

Deferred auth methods:

- OAuth/XOAUTH2 until the relevant mail provider contract, scope mapping, auth
  method, and safe auth test are implemented.

### IMAP Auth

Provider key: `imap`

Auth method: `imap-password`

Safe config fields:

- `host`
- `port`
- `tls_mode`: `ssl`, `starttls`, or `none`
- `username`
- `default_mailbox`
- `tls_ca_pem`: optional public CA certificate bundle (PEM, maximum 64 KiB),
  stored on the Account and used by both the Account probe and IMAP actions
- `mailbox_refs`
- `search_limit`

Secret fields:

- `password`

Credential tests:

- Connect, authenticate, select the default mailbox, and return safe mailbox
  capability/status metadata.
- Do not return raw mailbox transcripts or message bodies.
- Failures return the existing normalized Account-test summary, next action,
  retryability, and finite `metadata.stage` / `metadata.reason_code` fields.
  Connection refusal, DNS, timeout/network, certificate verification, TLS
  negotiation, rejected login, unavailable default mailbox, and protocol failures
  stay distinguishable without exposing exception text. A rejected login does
  not prove a wrong password; an unavailable mailbox does not distinguish a
  missing mailbox from denied access. Failed probes remain saved diagnostics,
  not Account revocation. Probes select read-only and use LOGOUT, never CLOSE,
  message fetches, or flag changes.

For a private CA or temporary local GreenMail fixture, save the reviewed public
CA certificates in the Account's optional `tls_ca_pem` field. StackOS accepts
certificate-only PEM bundles, validates CA constraints, and rejects private keys,
malformed certificates, non-CA certificates, and other content before saving.
The bundle adds trust only to that Account's IMAP connections; default roots,
certificate validity checks, and hostname verification remain enabled. Omitted
values preserve saved trust on edit; explicitly clearing the field removes the
additional trust. Invalid edits leave the saved Account unchanged. Invalid
stored trust configuration returns `tls_configuration_error` at the TLS stage.

Account trust lives in the existing local database and survives daemon restart
and app replacement without a temporary CA-file path or `SSL_CERT_FILE` setting.
The live server, approved listener ports, and certificate lifetime still belong
to the operator's fixture setup. A saved CA does not extend its validity period.
Rerun the read-only Account test before receipt work after a server or certificate
change. Never disable verification or install global trust as a workaround.

Deferred auth methods:

- OAuth/XOAUTH2 until the relevant mail provider contract, scope mapping, auth
  method, and safe auth test exist.

## Action Contracts

Provider operations must be plugin actions executed through `action.run` for one
explicit direct call or `action.execute` inside a granted run-plan step. Normal
agent messaging goes through `communication.send`/`communication.reply`, which
resolve and audit one provider action internally. Do not add provider-specific
MCP tools such as `telegram.sendMessage` or
`smtp.sendEmail`.

### Telegram Actions

Action connector: `stackos/actions/telegram.py`. StackOS manages Account
authorization, TDLib installation, session generations, admission and receipt
persistence in `stackos/integrations/telegram_tdlib/`. The connector package's
`connectors/telegram/` directory owns native protocol requests and the TDLib
binding, using a caller-supplied authorized session.

Action refs:

- `communications.telegram.identity.get`
- `communications.telegram.chat.resolve`
- `communications.telegram.chat.inspect`
- `communications.telegram.chat.list`
- `communications.telegram.message.get`
- `communications.telegram.message.history`
- `communications.telegram.message.send`
- `communications.telegram.message.broadcast`
- `communications.telegram.album.send`
- `communications.telegram.message.forward`
- `communications.telegram.message.edit`
- `communications.telegram.message.delete`
- `communications.telegram.message.react`
- `communications.telegram.poll.stop`
- `communications.telegram.callback.answer`
- `communications.telegram.file.download`

Every action takes an explicit project `profile_ref`; chat/message actions also
take the canonical surface/message identifiers required by their schema. The
connector resolves the attached daemon-held Account, validates the profile and
target grant, and reports Telegram's peer or send failure for each attempted
delivery. It returns
safe native result refs and durable receipt/status facts, never native database
paths, secrets, raw authorization states, or transport payloads.

`telegram.message.send` carries one typed Telegram content value plus optional
delivery options. Its schema defines the supported text, media, file, poll, and
other native content forms. `telegram.album.send` accepts the schema-defined
album forms. File values refer to an approved artifact, a public URL, or the
Account-qualified native reference returned by Telegram reads and downloads:
`telegram-file:<credential_ref>:<positive TDLib file id>`. Raw TDLib file IDs
and remote IDs are not send inputs. The connector rejects a qualified native
file from another Account before a provider effect.
Numeric TDLib file IDs are scoped to the current native Account session; they
are not permanent content identifiers. After reconnecting, refresh a selected
file reference through `telegram.message.get` or `telegram.message.history`
before downloading or sending it. Message read results and retained photo
attachments exclude Telegram's embedded `i`/`j` preview sizes, which are not
downloadable files. A reported size of zero alone does not exclude a file.
`telegram.file.download` runs in the background and publishes a generated
artifact only after TDLib confirms completion. If TDLib does not answer before
the request timeout, `actionCall.get` reports `retryable_timeout`, the same
Account-qualified `file_ref`, and `next_action` for a safe retry; the timeout
does not establish that the file is permanently unavailable.

A sealed durable job pins
each referenced artifact until every dependent item has a definite success,
failure, or cancellation receipt; an unknown native outcome remains pinned
until reconciliation resolves it. The pin seals the artifact URI and SHA-256
of the generated file. A selected retry or queued provider effect rechecks that
same active artifact and digest before it can proceed, so archive, URI changes,
or replacement bytes require a newly submitted delivery.

`telegram.message.broadcast` is provider-specific asynchronous fan-out. The
normal `communication.sendBatch` operation supplies the same capability through
a target's policy/grant boundary. Both freeze syntactically valid recipient
refs, use the shared durable executor, and report queued/running/terminal status
with safe individual outcomes. The provider decides whether a recipient can
actually receive the message. Neither accepts a bare numeric Telegram ID or
issues an unpaced all-at-once send.

`telegram.chat.list` and `telegram.message.history` are read-only live TDLib
navigation actions for user Accounts, each scoped to an explicit project profile and attached
Account. They return bounded pages and continuation facts without importing
those pages into StackOS communication resources. `telegram.message.history`
preserves the Account's Telegram access boundary and returns messages in
descending message-id order. `telegram.chat.list` supplies `next_cursor` for
Main/Archive list continuation; its offset reflects the current TDLib ordering,
so concurrent chat activity may cause a repeated or skipped entry across pages.
`telegram.message.history` supplies `next_before_message_id` for older messages;
a short page is not by itself proof that history is exhausted. An inconclusive
empty page sets `pagination_inconclusive` with `next_action` after bounded
native probes. These actions
require an explicitly connected Account; a profile
visibility allowlist governs future inbound retention, not which already
accessible chats an agent can navigate live. Stored history remains available
separately through `communicationContext.query`.

For channel posts, `telegram.chat.inspect` reads the connected Account's own
channel status and `can_post_messages` right from TDLib. It also returns the
Account's boolean administrator rights and effective per-content send permissions.
A channel owner or an
administrator with that right may post to the channel. A subscriber or an
administrator without the posting right may not. The destination chat and the
sender identity are separate facts: `telegram.chat.sender.list` returns the
currently selected sender and the sender refs TDLib permits for that destination.
To send as a channel into a different chat, use an available
`telegram-chat:<channel-id>` as `sender_ref` on the Telegram send, album, or
forward action. Broadcasts validate that sender for each recipient. The sender
choice is selected immediately before the send under the Account's durable
delivery lease, and the returned message sender is checked before success is
reported. If more than one sender is available, the agent must choose one
explicitly; StackOS does not reuse an earlier sender selection implicitly.
For the normal `communication.send` path, a named target can carry the selected
`sender_ref` in its action input defaults. A TDLib sender choice is specific to
the destination chat and may change when Telegram rights or Premium status
change; inspect it again before a later campaign.

`telegram.callback.answer` is valid only for bot Accounts and a stored callback
query. `telegram.message.send` rejects button/callback payloads for user
Accounts. `telegram.message.edit`, `telegram.message.delete`,
`telegram.message.react`, and `telegram.poll.stop` enforce the Account's
actual peer/message rights; capability or provider denial is a structured,
non-degrading result. `telegram.chat.inspect` provides the explicit rights
check needed before a channel send. None of these actions registers a webhook,
calls a legacy HTTP endpoint, or starts a polling loop.

### Slack Actions

Connector package: `stackos/actions/slack_bot/`

Action refs:

- `communications.slack-bot.identity.get`
- `communications.slack-bot.message.send`
- `communications.slack-bot.file.upload`
- `communications.slack-bot.reaction.add`
- `communications.slack-bot.message.delete`
- `communications.slack-bot.conversation.open`
- `communications.slack-bot.conversation.info`
- `communications.slack-bot.conversation.list`
- `communications.slack-bot.conversation.members`
- `communications.slack-bot.conversation.history`

Executable in the current Slack connector:

- `identity.get` through Slack Web API `auth.test`
- `message.send` through Slack `chat.postMessage`
- `file.upload` through Slack `files.getUploadURLExternal` and
  `files.completeUploadExternal`
- `reaction.add` through Slack `reactions.add`
- `message.delete` through Slack `chat.delete`
- `conversation.open` through Slack `conversations.open`
- `conversation.info` through Slack `conversations.info`
- `conversation.list` through Slack `conversations.list`
- `conversation.members` through Slack `conversations.members`
- `conversation.history` through Slack `conversations.history`

Validation rules:

- `message.send` requires `channel_ref` or `surface_ref` plus `text` or
  `blocks` and an explicit `profile_ref` to bind outbound message, channel, and
  interaction state to a project communication profile; the connector
  resolves that profile server-side and rejects the call unless
  `provider_facets.slack-bot.credential_ref` matches the daemon-resolved
  attached Account. There is no Account-name or provider-wide fallback profile.
- Slack Block Kit button values are opaque routing tokens only. They must not
  contain credentials, bearer strings, prompts, secrets, or business decisions.
- `message.send` stores outbound `communication-message` records and stores
  outbound button `communication-interaction` records scoped by communication
  profile, message ref, block id, action id, and value.
- `file.upload` requires one or more generated asset `artifact_ref` values. It
  uploads bytes through Slack's external upload flow, completes the upload with
  `initial_comment`, channel, and optional `thread_ts`, stores one outbound
  file-upload `communication-message`, and can delete transient generated
  artifacts after successful upload. Text plus files must be one Slack file
  upload completion, not a separate text message plus file messages.
- `reaction.add` requires a `message_ref` and Slack emoji `name`; optional
  `channel_ref`/`surface_ref` may override the channel resolved from
  `message_ref` when a safe profile ref map is used. It stores a
  `communication-interaction` record scoped by profile, message ref, and
  reaction name.
- `message.delete` requires `message_ref`; optional `channel_ref`/`surface_ref`
  may override the channel resolved from `message_ref`. It marks the matching
  stored `communication-message` as deleted when StackOS has the record.
- `conversation.open`, `conversation.info`, and `conversation.list` store safe
  communication-profile-scoped `communication-channel` metadata.
  `conversation.members` stores safe communication-profile-scoped
  `communication-membership` refs.
- List/member operations expose bounded limits and Slack cursors in safe output
  metadata. They do not fetch live history.
- Provider errors redact Slack token-shaped strings and authorization material.

#### Reading complete selected Slack content

`conversation.history` requires the selected project profile and channel/surface.
Default results retain message refs and 500-character `text_preview` values.
Each message reports `text_preview_truncated`. Set the strict boolean
`include_content: true` only when the task needs full selected content; the
response then includes untruncated `text`, `blocks`, `attachments`, and selected
`files` descriptors. The option controls local output, not a Slack query field.
Read these fields from the normal action response file; raw mode cannot recover
content omitted by a preview-only call.

File descriptors use `file_ref` and selected metadata, not private download URLs,
thumbnail URLs or file bytes. Rich Slack file references are similarly mapped;
URL-only Slack file objects report `url_omitted`. Secret-bearing URLs and known
credential values remain sanitized. This read does not grant forwarding rights.

`content_included` reports the selected output mode, not archive completeness.
Inspect `has_more` and `next_cursor`, and continue with the same profile/channel
and time bounds. Preserve optional provider `is_limited` as reported; an absent
flag is not proof of complete retention or access. `reply_count` describes thread
presence, not fetched replies. This endpoint does not fetch full thread replies
or content beyond the Account's access/retention scope. Slack's rate limits and
effective page caps vary by app class; honor returned cursors and `Retry-After`.
Official contracts: [history](https://docs.slack.dev/reference/methods/conversations.history/),
[file objects](https://docs.slack.dev/reference/objects/file-object/),
[thread replies](https://docs.slack.dev/reference/methods/conversations.replies/).

Deferred until separate tests/contracts:

- Socket Mode listener and `apps.connections.open` runtime.
- Thread reply reads, file downloads, reaction remove, user/profile lookup,
  channel administration, and message update.
- Automatic response URL usage. Slack `response_url` is transient sensitive
  material and is not persisted by ingress.

### SMTP Actions

Connector file: `stackos/actions/smtp.py`

Action refs:

- `communications.smtp.email.send`

Validation rules:

- Require explicit recipients.
- Require subject and either `text` or `html` body content.
- Require from identity from safe credential config or explicit allowed
  `from_ref`.
- Enforce max recipient count in schema.
- Return accepted/rejected recipient counts and safe SMTP status metadata.
- Do not claim delivery/read/open state.
- Persist an outbound `communication-message` resource for the accepted/rejected
  submission record only.

### IMAP Actions

Connector file: `stackos/actions/imap.py`

Action refs:

- `communications.imap.mailbox.list`
- `communications.imap.messages.search`
- `communications.imap.message.fetch`
- `communications.imap.message.export`
- `communications.imap.message.export.cleanup`
- `communications.imap.message.mark_seen`
- `communications.imap.message.mark_unseen`

Validation rules:

- Use mailbox refs and UIDs.
- Reject sequence-number-only operations.
- Bound search limit and fetch body size.
- Let agents request only selected fields for metadata fetches. Evidence export
  uses a separate bounded, read-only `BODY.PEEK[]` transfer with RFC822.SIZE
  preflight; it is never artifact or resource storage.
- Evidence export and cleanup are write-risk actions because they create/delete
  connector staging, even though export does not mutate the provider mailbox.
- Mark-seen and mark-unseen are write actions and need approval/grant coverage;
  finance acknowledgement supplies the selected mailbox's expected UIDVALIDITY.
  A tagged STORE success alone is not acknowledgement: read back the exact UID
  and intended flags, or return an outcome-unknown recovery error without
  recording success. Generic body fetch also requires one exact UID-bound
  literal; unsolicited or ambiguous literals must never replace that message.
  Cleanup uses LOGOUT directly, never CLOSE or EXPUNGE, so unrelated messages
  already flagged deleted are preserved (RFC 9051 sections 6.4.1 and 6.4.9).
- Persist mailbox cursor/channel/message/event resources from connector output
  without exposing IMAP passwords. Search cursor state is observation-only
  (`last_observed_uid`), never acknowledgement.

#### IMAP result coverage and continuation

`messages.search` returns `matched_count` before applying the caller's `limit`,
`has_more`, and `next_after_uid` (null at the end). Counts describe the current
remaining search, not a frozen mailbox snapshot. To continue, keep the Account,
mailbox and criteria unchanged, pass `next_after_uid` as `after_uid`, and pass
the observed `uidvalidity` as `expected_uidvalidity`. A changed/missing epoch
stops continuation before search. `after_uid` is exclusive; it is not a message
acknowledgement. Matching UIDs are ordered and filtered to the requested bounds:
RFC 9051 defines `UID n:*` to include the last UID even when `n` exceeds it, so
that provider behavior must not create repeated final pages. Mailbox mutation
can change later results; neither `has_more: false` nor a cursor proves receipt
processing or immutable coverage.

`message.fetch` uses a nonzero bounded `max_body_bytes` MIME-prefix read and
always returns `content_completeness`:

- `scope: parsed_fields_from_mime_prefix` distinguishes selected parsed fields
  from the complete original message and attachment evidence.
- `fetched_bytes`, `parsed_bytes`, and `max_body_bytes` report the byte boundary;
  top-level `size_bytes` is the provider's RFC822.SIZE observation.
- `raw_message_complete` and `raw_message_truncated` compare that observation
  with the available MIME bytes. Unknown size remains null, not a complete claim.
- `truncated_fields` names selected previews/bodies clipped locally;
  `mime_parse_defects` reports parser defects.
- `full_content_action_ref` points to `communications.imap.message.export` for
  complete original MIME and bounded attachment evidence under its own grant.

A fully fetched MIME literal does not mean every MIME part is represented in
`body_text`. For receipt intake, continue using the existing export/store/verify/
acknowledge method, not preview text as financial evidence. See
[RFC 9051 FETCH](https://www.rfc-editor.org/rfc/rfc9051.html#section-6.4.5) and
[UID semantics](https://www.rfc-editor.org/rfc/rfc9051.html#section-6.4.9).

## Trigger And Ingestion Modes

### Normal Telegram Listener: Managed TDLib Session

There is no public Telegram ingress route. After an attached bot or user
Account completes native TDLib authorization and an agent explicitly connects
its session, TDLib receives native updates and passes them to the single
Telegram update normalizer. The
normalizer validates the Account generation/profile attachment, creates stable
provider refs, and invokes the shared communication processor.

Flow:

1. Operator creates or selects a reusable bot or user Telegram Account, enters
   application credentials, completes its applicable native authorization, and
   attaches the Account to the project.
2. Operator configures an enabled `communication-profile` with the Account's
   safe `provider_facets.telegram.credential_ref`, identity/guidance, and
   access, visibility, trigger, context, response, and send policies. The
   visibility policy selects exact surface refs and native update types before
   any inbound update can be retained.
3. The managed session receives a TDLib update and rejects a stale session
   generation or detached Account before processing it.
4. The normalizer maps native chat/message/callback/member/file facts to
   canonical provider/profile/surface refs and supplies the normalized event to
   `stackos/communications/processor.py`.
5. Shared policy decides whether it can store the event and whether it creates
   or replays one idempotent `agent_request`. Edits, deletes, membership facts,
   and file facts never create work by themselves.
6. The processor stores allowed resources and safe policy context. It does not
   call a model, select a workflow, infer business intent, or send an automatic
   reply.

The session reconnects under its Account owner. It does not fall back to Bot
API, webhook delivery, polling, a second client session, a direct connection
after proxy failure, or a provider-wide credential. Native update inputs and
callback data are untrusted; callbacks wake work only when their stored
interaction and shared policy permit it.

### Normal Slack Listener: Signed HTTP Ingress

Current Slack HTTP ingress endpoint:

```text
POST /api/v1/ingress/slack/{project_id}/{profile_key}
Headers:
  X-Slack-Request-Timestamp: <unix seconds>
  X-Slack-Signature: v0=<hmac>
```

This endpoint is bearer-token whitelisted because Slack cannot send the daemon
bearer token. It resolves a project-scoped `communication-profile`, requires
that its `provider_facets.slack-bot.credential_ref` Account is attached to the
same project, verifies Slack's raw-body HMAC signature against the encrypted
Slack signing secret, and then applies static profile policy. Invalid profile,
Account attachment, timestamp, or signature failures all return the same
invalid-signature class of response.

Flow:

1. Operator creates or selects a reusable `slack-bot` Account with `bot_token`
   and `signing_secret`, then attaches it to the project.
2. Operator or setup agent calls `communicationProfile.upsert` to create a
   project-scoped communication profile with Slack identity, safe bot refs,
   access policy, trigger policy, context policy, response policy, send policy,
   and `provider_facets.slack-bot.credential_ref`.
3. Operator configures both Slack app URLs to the profile-specific ingress URL:
   Event Subscriptions for message/mention events and Interactivity & Shortcuts
   for Block Kit button clicks.
4. Slack sends Events API JSON or Interactivity form payloads.
5. The listener verifies timestamp freshness, raw-body signature, and profile
   credential binding before parsing intent-relevant fields.
6. URL verification returns the challenge without storing resources.
7. The listener applies surface visibility policy first, then trigger policy,
   then invoker access policy. Blocked surfaces can write nothing; allowed
   observed messages can become context without creating work.
8. The listener upserts `communication-event`, `communication-message`, and
   `communication-interaction` records by communication-profile-scoped provider
   ids.
9. Block action clicks create agent requests only when the click matches a
   stored outbound `communication-interaction`, unless the profile explicitly
   allows unknown interactions for a setup/debug case.
10. The listener creates or replays one idempotent generic `agent_requests` row
    only when trigger policy matches and invoker access policy allows it.
11. The listener copies safe identity, agent guidance, context policy, response
    policy, matched command guidance, surface refs, and invoker refs into
    request metadata for the operating agent.
12. The listener does not call Slack, does not call a model, does not use
    `response_url`, and does not infer business intent.

Rules:

- Slack signing verification must use the raw request body and constant-time
  compare with a five-minute replay window.
- Retry headers and duplicate event ids must not create duplicate agent work.
- Interactivity payloads must be acknowledged quickly by returning from ingress;
  provider follow-up work stays in explicit agent actions.
- `response_url` and `trigger_id` are transient sensitive values and must not be
  persisted.
- Slack HTTP ingress is the current normal listener. Socket Mode remains
  deferred until a daemon runner owns app-token connection lifecycle.

### Static Scheduled Ingestion Runner

Scheduled ingestion remains useful for providers such as IMAP, or for future
static maintenance jobs that run inside audited StackOS run plans. Telegram's
managed TDLib session is its normal listener; a scheduled job must not imitate
an update listener. Any explicit Telegram provider call from a runner is
granted, bounded, and audited; it cannot infer intent beyond
communication-profile policy, and agents still claim requests and decide what
to do.

## UI Surface

The [Connections view](../../ui/src/views/ConnectionsView.vue) is an entry
point for current setup. The following design requirements describe the
intended object-driven UI. Verify each surface before relying on its availability.

- Plugin catalog shows `communications` with provider setup status.
- Connections page renders typed Telegram, Slack, SMTP, IMAP, and HubSpot auth
  methods through provider manifests.
- Connections page renders generic communication profiles, surfaces, named
  targets, and ingress readiness so operators can inspect whether agents have
  the right identity, intent, audience, and destination setup.
- Keep communication channels, threads, messages, events, interactions and
  cursors inspectable by schema. Follow the [Library contract](../ui-page-layout-map.md#route-and-wrapper-ownership)
  for current human access. Preserve cross-provider request inspection and
  action audit as requirements. The [router](../../ui/src/router.spec.ts)
  excludes standalone Resources, Agent Requests and Action Calls pages.
  For the callable path see [requests and communication](../operations-communications.md).

Do not build bespoke workflow screens such as "Telegram Command Runner" or
"Email Assistant" in the first pass. If a specialized operator screen is needed
later, it must still render the same resources and queue records.

## Security And Privacy

- Agents never receive secrets.
- Telegram application hashes, bot tokens, user authorization inputs/session
  state, proxy credentials, and TDLib database paths must never be returned to
  agents or stored in audit metadata.
- Telegram callback data is untrusted input and must not contain secrets.
- Slack bearer tokens, signing secrets, `response_url`, and `trigger_id` must
  never be returned to agents or persisted in resources/audit metadata.
- Slack HTTP ingress must verify raw-body HMAC signatures and reject stale
  timestamps before storing payload-derived records.
- Public HTTP ingress exposure is opt-in only for the providers that use it.
  Telegram's authenticated TDLib session remains daemon-owned and has no public
  ingress route.
- SMTP and IMAP passwords stay in encrypted credential payloads.
- OAuth/XOAUTH2 stays deferred until mail-provider contracts, scope mappings,
  auth methods, and safe diagnostics are real.
- Allowlist Telegram numeric user/chat ids through safe refs; do not trust
  mutable usernames as the only authorization boundary.
- Message bodies can include PII, customer data, confidential plans, or access
  instructions. Read selected content through sanitized action response files
  or the [transient Telegram navigation output](#live-telegram-navigation-and-storage).
  Do not create artifacts just to read it. Original IMAP evidence follows the
  [external evidence handoff](#external-evidence-handoff).
- Provider raw events should be redacted before persistence.
- Outbound actions should be approval-gated when they can send external
  messages on behalf of a business.
- Inbound triggers should not bypass run-plan grants.

## Test And Verification Requirements

Before a communications action is marked executable:

- Manifest validation covers providers, auth methods, resources, and actions.
- Auth split tests prove safe fields and secret fields are stored separately.
- Auth status/test responses expose no secret payloads.
- Action validation rejects malformed inputs and provider-invalid mode
  combinations.
- Connector tests use mocked providers for success, validation failures, auth
  failures, rate/temporary failures, and provider error bodies.
- Redaction tests prove Telegram credential/session/proxy/runtime fields and
  Slack token/transient callback fields are never persisted or returned.
- Run-plan grant tests prove `action.execute` is required for workflow provider calls.
- REST/CLI/MCP parity tests cover generic `agentRequest.*` operations.
- Queue-to-plan tests cover `agentRequest.prepareRunPlan` idempotent replay,
  rollback on invalid plans, and run-plan metadata linkage.
- Resource tests cover idempotent upsert by `external_id`/provider ref.
- Ingress tests cover Telegram native update dedupe/generation/profile binding
  and IMAP UID/UIDVALIDITY behavior.
- Telegram live-read tests cover explicit connection and profile binding,
  bounded chat/history continuation (including short TDLib pages), action audit,
  and no automatic communication-resource import from returned pages.
- Shared visibility tests cover the intersection of selected Telegram surface refs
  and update types, empty-selection no-retention defaults, and consistent bot
  and user Account behavior.
- Interaction tests cover bot-only Telegram button/callback validation,
  user-Account rejection, Slack Block Kit button validation, callback/action
  normalization, and idempotency.
- Durable-delivery tests cover recipient-list grants, recipient-ref validation,
  snapshot sealing, pacing, recovery, and receipt polling.
- UI smoke tests show provider connections, plugin catalog, resources, agent
  requests, and action calls render with generic components.
- Docs update this file, [README](README.md), [Connector Quality Gate](connector-quality.md),
  [Action Executor](../action-executor.md) connector list when executable, and
  provider setup docs if auth UX changes.

## Current Limitations And Non-Goals

- Running an LLM/model from inside the StackOS daemon.
- Provider-specific MCP tools.
- Provider-specific decisions about whether an Account should answer.
- SMTP delivery/read/open tracking.
- Telegram read receipts.
- OAuth/XOAUTH2 for custom SMTP/IMAP.
- Telegram server-side delivery/read confirmation beyond returned native send
  facts. A completed durable receipt records execution outcomes, not audience
  attention.
- Live Telegram credential proof. Current automated coverage exercises native
  contracts, managed-runtime verification, mocked service behavior, and package
  staging; it does not prove a real bot or user Account can authenticate or
  reach Telegram from an operator environment.
- Specialized workflow UI for each communication use case.
- Automatic bulk history synchronization; bounded live Telegram navigation is
  an explicit read, not a StackOS history import.
- Slack Socket Mode, Slack file downloads, and Slack admin actions.
- Slack thread-reply reads and reaction removal; `conversation.history` reads
  one selected page, not an entire thread or archive.
- Automatic background callback acknowledgement jobs.

## Signoff Criteria

The communications surface is release-ready when:

- Normal delivery guidance points agents to `communication.send` and
  `communication.reply`; `action.run` and `action.execute` remain explicit
  provider escape hatches or workflow-granted actions.
- Ingress stores provider-normalized state and agent requests without invoking
  a model.
- Provider credentials, native user-session state, proxy secrets, and managed
  runtime paths remain daemon-side.
- Mock/local tests cover actions, native updates, resource writes, idempotency,
  durable receipts/pacing, and redaction before real provider credentials are
  required.
- Provider limitations are documented clearly enough that agents do not infer
  fake read, delivery, or approval semantics.
