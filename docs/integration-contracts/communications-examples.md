# Communication and agent request examples

These scenarios illustrate the [provider contract](communications.md) and
[operation policies](communications-operations.md). Use the
[resource model](communications-resources.md) to interpret records. The
traces illustrate expected behavior and do not establish live delivery.

## Agent Flow Examples

### Direct Local Agent Chat

The [local operation](../../stackos/operations/communications.py) stores
messages and can create work. See the [finance view](../../ui/src/views/FinanceView.vue)
for a caller. The complete chat UI and runner sequence below is a design example.

```text
User opens local StackOS agent chat
-> localAgentChat.createMessage creates or reuses communication-thread
-> user message is stored as communication-message
-> operation creates generic agent_request when requested
-> agent runner claims the request
-> agent reads thread/context, creates run plans or calls actions as needed
-> agent writes response communication-message with content blocks, artifacts,
   and optional communication-interaction records for buttons/controls
-> UI renders text, images, files, and buttons
-> button click stores a communication-interaction event
-> StackOS creates another generic agent_request for the agent runner
```

Rules:

- StackOS stores the conversation and interactions; the agent runner owns model
  invocation and decisions.
- Direct chat buttons use the same opaque interaction model as Telegram
  callbacks. The button payload is a handle to stored context, not the decision.
- Direct chat can render richer UI than Telegram, but outbound content should
  still normalize into provider-neutral message blocks and artifacts so other
  transports can reuse it.
- A local chat runner may be bundled later, but it must still use the same
  action registry and run-plan grants as any external agent.
- `localAgentChat.createMessage` is the current executable local-chat ingress
  path across REST, CLI `ops call`, and MCP. It stores resources and creates
  agent work only; it does not invoke a model.
- Agent responses in local chat use the same operation with
  `direction=outbound`, the same `thread_key`, a new `message_key`, and
  `create_request=false`. This stores an outbound `communication-message` and
  does not create another `agent_request`.

### Telegram DM Trigger

```text
User sends a DM to a bot or user Account
-> managed TDLib session receives updateNewMessage
-> normalizer supplies canonical profile/surface/message refs to shared policy
-> shared visibility selects that DM surface and updateNewMessage
-> StackOS stores allowed communication-message
-> allowlist and trigger policy create agent_request
-> agentRequest.list shows unread request
-> agent calls agentRequest.prepareRunPlan with a chosen template or run plan
-> agent executes needed actions
-> agent replies with communication.reply
-> agent completes request
```

### Telegram Group Mention

```text
Message appears in a visible group
-> TDLib update normalizes the native chat/message identity
-> shared visibility selects that group surface and updateNewMessage
-> user_ref passes static allowlist
-> StackOS stores message and source chat metadata
-> agent_request includes group/thread/message refs
-> agent prepares or claims request and decides if action is needed
```

The connector must not decide that a group message is actionable unless the
configured trigger and user allowlist say it should become a request. The target
chat is context, not the approval boundary. Even then, the agent decides the
workflow.

### Telegram Inline Button Flow

```text
Agent sends message with inline keyboard
-> bot-only `communication.send`/reply resolves the Telegram provider action
-> StackOS stores outbound communication-message and interaction refs
-> user presses button
-> managed TDLib session receives the native callback update
-> StackOS stores communication-event and marks interaction clicked
-> explicit `telegram.callback.answer` may clear Telegram client loading state
-> allowlist creates agent_request with event/interaction refs
-> agent prepares or claims request and decides follow-up
-> agent may answer callback, edit buttons, send typed media/text, or run other tools
```

Callback data is a routing hint, not trusted workflow logic. If the click should
mean "approve budget" or "generate variants", the agent must verify the linked
project/run/resource context before acting.

### Telegram Image Reply

```text
Agent generates or selects image artifact
-> typed `telegram.message.send` file value resolves the approved artifact or URL
-> Telegram TDLib returns native message facts
-> StackOS records outbound communication-message with provider_message_ref
```

The action result may include safe native file and message refs, but never a
native database path or secret.

### Simulated End-To-End Flows

These traces are local/mockable flows for policy and storage behavior. They
describe what StackOS records; they do not imply daemon-side model execution.
Each retained Telegram trace assumes the profile selected both the cited chat
surface and TDLib update type. With either selector missing, shared policy stores
no inbound record and creates no request.

Allowed DM:

```text
1. A managed TDLib session receives a private-message update for project A /
   communication profile support.
2. Profile support resolves `provider_facets.telegram.credential_ref` server-side.
3. visibility_policy selects the chat/update, access_policy allows the user and trigger_policy allows DM.
4. StackOS stores communication-event and communication-message.
5. StackOS creates one agent_request with profile_key, chat_ref, and source_message_ref.
```

Allowed group mention with history context:

```text
1. A managed TDLib session receives a group message that mentions @support_bot.
2. profile support can observe the group and allows the user plus mention trigger.
3. StackOS stores the new message and selects bounded stored history by context_policy.
4. StackOS creates one agent_request with group/thread refs and context hints.
5. The agent claims the request and decides whether the history changes the response.
```

Observed non-trigger:

```text
1. A managed TDLib session receives a visible group message without mention, command, or reply-to-bot.
2. visibility_policy permits storing non-trigger messages.
3. StackOS stores the message with observed policy status.
4. StackOS creates no agent_request.
```

No-store non-trigger:

```text
1. A managed TDLib session receives a visible group message without a configured trigger.
2. visibility_policy.store_non_trigger_messages is false.
3. StackOS writes no communication records for the update.
4. StackOS creates no agent_request.
```

Unauthorized user:

```text
1. A managed TDLib session receives a trigger from a visible chat but a disallowed user.
2. StackOS verifies the communication profile/Account binding before applying user policy.
3. StackOS may store the event/message as invoker_blocked context.
4. StackOS creates no agent_request.
```

Outbound reply tied to `source_agent_request_id`:

```text
1. Agent claims agent_request 42 from communication profile support and chat telegram-chat:100.
2. Agent calls communication.reply with request_id 42 and message content.
3. StackOS resolves support's Telegram facet `credential_ref` and verifies request/chat/thread origin when response_policy requires it.
4. Telegram TDLib delivery executes through the daemon action executor with daemon-held credentials.
5. StackOS records the outbound communication-message and action-call audit.
```

Proactive target send:

```text
1. Agent calls communication.send with an explicit target such as telegram-operator-dm.
2. StackOS verifies the target send_policy, actor profile, surface, and credential.
3. Provider action executes without requiring source_agent_request_id, because this is not a same-origin reply.
4. StackOS records the outbound communication-message and action-call audit.
```

Paced subscriber broadcast:

```text
1. Agent calls communication.sendBatch for an authorized Telegram recipient-list target.
2. StackOS checks the allowed actor profile and target policy, then freezes at
   most 1,000 syntactically valid telegram-user:<id> or
   telegram-chat:<native-id> refs without provider reachability checks.
3. The durable executor accepts the job and returns its receipt before sending.
4. Bounded concurrent workers submit eligible items under shared Account and
   destination pacing; each item's Telegram result is recorded independently.
5. The agent polls the durable receipt to observe queued, running, or terminal
   status and its safe individual outcomes, then chooses how to maintain its
   distribution list or whether to resume a paused job.
```

Authorized callback:

```text
1. Agent sends message telegram-message:100:501 with callback_data ixn_123 and
   allowed_user_refs.
2. StackOS stores a communication-interaction keyed by support /
   telegram-message:100:501 / ixn_123.
3. The managed TDLib session receives callback ixn_123 from the allowed user/chat.
4. StackOS resolves the stored interaction by communication profile, provider message ref,
   and callback token, then marks it clicked.
5. StackOS creates one agent_request with event_ref and interaction_ref; the
   agent can read the interaction's source_agent_request_id.
```

Unauthorized callback:

```text
1. The managed TDLib session receives callback ixn_123 from a disallowed user or chat.
2. StackOS verifies the profile/Account binding and resolves the interaction.
3. Interaction access policy blocks the click.
4. StackOS stores the event as callback_blocked when policy permits storage.
5. StackOS creates no agent_request.
```

Multiple bots in one project:

```text
1. Project A has profiles support and ops with distinct credential_ref values.
2. Each profile binds explicitly to one attached Account.
3. A managed session validates its Account generation before normalization.
4. Provider ids, interactions, and requests are scoped by profile key.
5. A support update cannot use ops credentials or wake the ops profile.
```

### SMTP Outbound Notification

```text
Agent completes a run plan
-> agent chooses a named email target and calls communication.send
-> StackOS resolves the SMTP provider action and credential
-> connector sends message
-> StackOS records accepted/rejected status in action_calls
```

No delivery/read claim should be made from SMTP acceptance alone.

### HubSpot One-to-One Transactional Email

```text
Agent chooses one named HubSpot contact target
-> communication.send validates target allowlists and transactional/legal policy
-> StackOS verifies the connection's add-on confirmation and exact OAuth scopes
-> connector resolves the safe contact and transactional-template refs internally
-> connector sends one template with a shared StackOS/HubSpot idempotency key
-> StackOS stores provider-safe async status, message/event refs, and action audit
```

The call uses `content.template_ref` and optional scalar
`content.template_data`. It does not accept raw recipient email, raw HubSpot
IDs, arbitrary text/HTML overrides, contact-property updates, or a recipient
list. `pending`/`processing` means provider acceptance only; it is not a
delivery/read claim. The provider-specific action remains an explicit
lower-level escape hatch, and bulk marketing send remains unavailable.

### IMAP Inbox Sweep

```text
Agent starts inbox-review run plan
-> a granted action.execute calls imap.messages.search with bounded mailbox/query
-> agent fetches selected messages by UID
-> StackOS stores selected mailbox/message/cursor resources from connector output
-> agent creates or prepares generic agent_requests for messages needing action
-> agent may mark selected messages seen after approval/grant
```

### Agent Request To Run Plan Handoff

```text
Trusted ingress or granted workflow creates agent_request
-> agent reads sanitized request/context
-> agent calls agentRequest.prepareRunPlan with explicit run_plan_json or template_key
-> StackOS atomically claims the request, creates the run plan, and links both
-> agent starts/claims run-plan steps through runPlan.* and uses granted actions
-> agent completes the original request with claim_token after work is done
```

`agentRequest.prepareRunPlan` is a mechanical queue-to-plan handoff. It does not
classify intent, choose a template, start a model, start the run plan, execute
provider actions, or send a response. The caller supplies the plan/template
choice and action refs.
