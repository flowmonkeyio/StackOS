# Communication resources and status

Use these field examples to interpret stored records. The
[plugin manifest](../../plugins/communications/plugin.yaml) declares the
resource keys. For write inputs and routing rules, use the
[communication operations](communications-operations.md#communication-platform-operations).
The [provider contract](communications.md#action-contracts) covers connector results.

## Resource Model

Communication records should be plugin resources first. Avoid bespoke
provider-specific core tables unless a generic queue or lock invariant requires
one.

### `communication-profile`

Represents one project-scoped, provider-neutral agent/human-facing identity
and policy bundle.

Example fields:

- `profile_ref`
- `key`
- `enabled`
- `identity`
- `agent_guidance`
- `provider_facets`: safe provider refs such as Telegram `credential_ref` and
  Account kind, or Slack `credential_ref`/`bot_user_id`; never secret material
- `access_policy`
- `visibility_policy`
- `trigger_policy`
- `context_policy`
- `response_policy`
- `send_policy`
- `handoff_policy`
- `approval_policy`
- `metadata_json`

Telegram facets carry safe provider `refs` and explicit profile binding. See
[Telegram TDLib](communications.md#telegram-tdlib) for Account binding and policy semantics.

### `communication-contact`

Represents a project-local person, customer, team, bot, or organization identity
that can be linked to provider user/email refs.

Example fields:

- `contact_ref`
- `display_name`
- `kind`: `person`, `customer`, `team`, `bot`, `organization`
- `provider_refs`
- `safe_external_refs`
- `status`
- `metadata_json`

### `communication-target`

Represents a named destination alias that resolves to one explicit provider
action plus safe action defaults.

Example fields:

- `target_ref`
- `provider_key`
- `surface_ref`
- `profile_ref`
- `thread_ref`
- `action_ref`
- `action_input_defaults`
- `send_policy`
- `metadata_json`

Targets do not send messages. Agents normally pass the target key to
`communication.send`, which resolves the target, enforces policy/capabilities,
and executes one audited provider action. Agents use `communicationTarget.resolve`
only for planning/debugging or before an intentional provider-action escape
hatch.

`communicationTarget.resolve` returns provider-ready `action_input_defaults`
where StackOS can derive them safely. Slack targets include `surface_ref`,
optional `profile_ref`, and optional `thread_ref`. Telegram targets include the
canonical `surface_ref`, optional `thread_ref`, and an explicit `profile_ref`.
The high-level
delivery operation adds message body/media/callback details and
rejects if the resolved provider cannot represent them exactly.

`send_policy` may scope target use by `allowed_profile_refs`,
`allowed_invoker_refs`, `allowed_source_surface_refs`, and
`allowed_target_refs`. All supplied allowlists are enforced together. Use
`invoker_ref` on `communicationTarget.resolve` when the source request has a
human/bot actor, for example `telegram-user:7151482796` or `slack-user:U111`.
This keeps the important restriction on who is allowed to ask, while still
letting an approved user route messages to any explicitly configured target.

A Telegram fan-out target sets `send_policy.destination_mode: recipient-list`
and explicitly lists the acting profile in `send_policy.allowed_profile_refs`.
Omit a fixed `surface_ref` for this destination mode.
Use [`communication.sendBatch`](communications-operations.md#communication-platform-operations)
with a bounded explicit recipient list. The target must allow the
[broadcast action](communications.md#telegram-actions). Fixed targets use
`communication.send` and reject a recipient list.

### `communication-route`

Represents a static cross-surface policy. Example: Telegram customer issue group
may hand off to internal Slack support channel, but public client channels
require approval before posting.

Example fields:

- `route_ref`
- `source_surface_refs`
- `target_refs`
- `allowed_profile_refs`
- `requires_approval`
- `field_policy`
- `metadata_json`

### `communication-membership`

Represents membership, role, permissions, and availability state for a profile
or contact in a communication surface.

Example fields:

- `membership_ref`
- `surface_ref`
- `member_ref`
- `provider_key`
- `membership_kind`: `profile`, `contact`, `bot`, `user`, `external`
- `status`: `joined`, `invited`, `left`, `removed`, `unknown`
- `roles`
- `permissions`: `can_read`, `can_write`, `can_reply_thread`,
  `can_open_dm`, `can_upload_files`
- `scope_status`
- `last_verified_at`
- `metadata_json`

### `communication-channel`

Represents a durable inbound/outbound communication surface.

Example fields:

- `channel_ref`
- `surface_ref`
- `provider_key`
- `credential_ref`
- `kind`: `telegram-private`, `telegram-group`, `telegram-supergroup`,
  `telegram-channel`, `slack-channel`, `slack-private-channel`, `slack-dm`,
  `slack-mpim`, `smtp-identity`, `imap-mailbox`, `local-agent-chat`
- `display_name`
- `safe_external_ref`
- `send_enabled`
- `ingest_enabled`
- `audience`: `internal`, `customer`, `partner`, `vendor`, `public`, `mixed`,
  or `unknown`
- `intent`: purpose/category/summary that tells agents what belongs on the
  surface
- `agent_guidance`: per-surface instructions and share boundaries
- `data_scope`: classification, restricted topics, and handoff/share guidance
- `external_context`: safe CRM/customer/account/ticket/contact refs
- `metadata_json`

Provider object ids may be stored in provenance or safe refs after redaction,
but reusable templates should use
[`surface_ref`](communications-operations.md#surface-vs-channel-terminology).
Keep raw Telegram chat IDs and mailbox internals out of templates.

### `ingress-endpoint`

Stores the project-level public webhook endpoint used by provider ingress
routes. This is generic infrastructure, not a Telegram/Slack-specific resource.

Example fields:

- `key`
- `endpoint_ref`
- `driver`: `public-url` for deployed HTTPS, or `local-tunnel` for local tunnel
  discovery
- `enabled`
- `status`
- `public_base_url`
- `local_base_url`
- `driver_config`
- `last_refreshed_at`
- `last_synced_at`

Agents use `ingressEndpoint.routes` to inspect the exact HTTP provider routes
and `ingressEndpoint.sync` to write safe route metadata into HTTP provider
profiles.
Slack manual setup can be attested only for the exact current route URL through
the local-admin-only `ingressEndpoint.confirmManualUpdate`; changing the endpoint
invalidates the attestation automatically. Local-tunnel endpoints are considered
reachable only for a short interval after successful discovery, so a stale
ngrok URL cannot keep the project in a false-ready state or be synced back to a
provider. `communicationProfile.upsert` drops every daemon-owned route field,
including public URL/host policy, nested ingress refs, and
`manual_ingress_confirmation`; an agent cannot attest to a provider-console
change through normal profile setup. Telegram never uses this resource: its
native TDLib session owns the authenticated connection and update stream.
Telegram secrets never appear through this resource, and neither do Slack
signing or HTTP-ingress secret fields.

### `communication-thread`

Groups messages into a conversation.

Example fields:

- `thread_ref`
- `channel_ref`
- `provider_key`
- `subject`
- `participant_refs`
- `last_message_at`
- `status`
- `metadata`

For Telegram, a thread can represent a chat or forum topic. For email, it can
represent a message thread derived from provider headers or mailbox metadata.

### `communication-message`

Normalized inbound or outbound message record.

Example fields:

- `message_ref`
- `provider_key`
- `channel_ref`
- `thread_ref`
- `direction`: `inbound` or `outbound`
- `message_type`: `text`, `html`, `media`, `command`, `callback`, `system`
- `sender_ref`
- `recipient_refs`
- `subject`
- `body_preview`
- `body_artifact_ref`
- `raw_artifact_ref`
- `content_type`
- `attachments`
- `reply_markup`
- `interaction_refs`
- `transport_status`
- `processing_status`
- `attention_status`
- `provider_status`
- `provider_message_ref`
- `provider_update_ref`
- `received_at`
- `sent_at`
- `metadata`

Message bodies may contain private or commercially sensitive content. Default
to previews and selected fields. When full content is needed, follow the
[provider read rules](communications.md#security-and-privacy). Use artifacts
with retention policy metadata only for separately authorized storage of long
or raw bodies. Original IMAP evidence stays with the
[external owner](communications.md#external-evidence-handoff).

### `communication-interaction`

Represents interactive controls attached to an outbound message and their local
lifecycle. This keeps Telegram `callback_data` short and lets agents query the
state behind a button without putting state into the provider payload.

Example fields:

- `interaction_ref`
- `provider_key`
- `channel_ref`
- `thread_ref`
- `message_ref`
- `interaction_type`: `outbound_inline_button`, `inline_callback`,
  `reply-keyboard`, `force-reply`
- `button_key`
- `callback_data`
- `state_ref`
- `status`: `active`, `clicked`, `acknowledged`, `expired`, `ignored`
- `created_by_run_plan_id`
- `expires_at`
- `metadata`

Interaction records are static state. They do not decide what happens after a
button click.

### `communication-event`

Represents provider events that are not simply message bodies.

Examples:

- Telegram edited message.
- Telegram channel post.
- Telegram callback query.
- IMAP flag change.
- SMTP rejection.
- Future bounce/webhook event.

Example fields:

- `event_ref`
- `provider_key`
- `channel_ref`
- `message_ref`
- `interaction_ref`
- `event_type`
- `event_status`
- `provider_event_ref`
- `occurred_at`
- `metadata`

### `communication-cursor`

The [IMAP connector](../../stackos/actions/imap.py) stores a search observation
under `imap-cursor:<mailbox_name>`. It records `provider_key`, `mailbox_ref`,
`mailbox_name`, `uidvalidity`, `last_observed_uid` (maximum UID on the page or
zero), `last_search_count`, `matched_count`, `has_more` and `next_after_uid`.
Use the [continuation rules](communications.md#imap-result-coverage-and-continuation).
The observed UID never acknowledges a message. Telegram receives
[native TDLib updates](communications.md#trigger-and-ingestion-modes).

Cursor records are static state. They do not decide what work should happen.

### `agent-request-source`

The manifest declares this resource for static allowlists and source metadata.
For inbound activation, follow the [shared processor](communications.md#one-brain-ingress-model).
The [queue](communications-operations.md#core-agent-request-queue) stores requests separately.

## Status Model

Do not collapse provider delivery, local processing, and attention state into a
single overloaded status.

### Transport Status

Provider or protocol-level state:

- `received`
- `stored`
- `send_submitted`
- `accepted`
- `rejected`
- `failed`
- `bounced`
- `unknown`

SMTP `accepted` means accepted by the SMTP server. It does not mean delivered or
read.

### Processing Status

The [queue enums](../../stackos/db/model_enums.py) distinguish processing from attention.

- `new`
- `claimed`
- `run-created`
- `run-started`
- `responded`
- `resolved`
- `ignored`
- `failed`

### Attention Status

Local attention state:

- `unread`
- `read`
- `archived`

For IMAP-backed email, `attention_status` can be derived from or synchronized
with `\Seen` when the user explicitly grants mark-seen/mark-unseen actions. For
Telegram, this is only StackOS-local state.

### Provider Status

Provider-specific structured metadata:

- [Telegram TDLib updates](../../stackos/integrations/telegram_tdlib/updates.py)
  carry `update_type` and normalized `event_type`, plus applicable surface,
  message, user and callback refs.
- IMAP UID, UIDVALIDITY, flags, mailbox, internal date, and safe headers.
- SMTP response code, enhanced status code where present, server id where safe,
  and accepted/rejected recipient counts.
