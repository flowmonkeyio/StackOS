# Agent interaction baseline, 26 May 2026

Historical regression evidence from the surface available on that date.
The exercise simulated 30 paths. The operation names, timing observations
and failure descriptions below apply only to that comparison. Use the
[current flow matrix](../../docs/release-signoff.md#agent-flow-matrix)
for signoff and the [operating model](../../docs/agent-operating-model.md)
for instructions.

Compare resolution with send when an actor is omitted, dry-run audit writes
and latency, rejected field guidance, local reply routing, readiness versus
execution and recovery after grant denial. Recheck each on the candidate
before drawing conclusions. The original evaluation observed a Slack actor
mismatch and a local dry run taking about 35 seconds.

## External Criteria

The audit criteria came from current public guidance:

- MCP client guidance recommends progressive discovery: search/catalog first,
  inspect full schemas only for selected tools, then execute. It also recommends
  multiple detail levels, grouping tools by server/source, caching definitions,
  and avoiding large intermediate result payloads in the model context.
  Source: [MCP Client Best Practices](https://modelcontextprotocol.io/docs/develop/clients/client-best-practices).
- MCP tool definitions should provide a unique name, human-readable
  description, JSON input schema, optional output schema, and annotations.
  Output schemas matter because they let hosts generate precise return types
  instead of treating results as unstructured values.
  Source: [MCP Tools specification](https://modelcontextprotocol.io/specification/draft/server/tools).
- MCP security guidance emphasizes per-client consent, no token passthrough,
  SSRF protection, secure sessions, sandboxing local servers, and least
  privilege.
  Source: [MCP Security Best Practices](https://modelcontextprotocol.io/docs/tutorials/security/security_best_practices).
- Anthropic's tool-design guidance recommends clear and distinct tool purposes,
  namespacing, high-signal responses, semantic identifiers, verbosity controls,
  pagination/filtering/truncation, actionable errors, and tool descriptions
  written like onboarding material for a new teammate.
  Source: [Writing effective tools for AI agents](https://www.anthropic.com/engineering/writing-tools-for-agents).
- Anthropic's agent architecture guidance recommends the simplest sufficient
  pattern, composable workflows for predictable paths, agents for dynamic tool
  use, and well-documented tool interfaces.
  Source: [Building effective agents](https://www.anthropic.com/engineering/building-effective-agents).
- OpenAI function-calling guidance frames tool use as an explicit multi-step
  loop: make tools available, receive calls, execute application-side code,
  return tool outputs, and continue. It recommends strict schema adherence for
  reliable tool arguments.
  Source: [OpenAI Function Calling](https://developers.openai.com/api/docs/guides/function-calling).
- OpenAI evaluation guidance recommends task-specific evals, early and
  continuous evaluation, logging, tool-selection and argument-precision checks,
  and trace grading for end-to-end agent decisions and tool calls.
  Sources: [Evaluation best practices](https://developers.openai.com/api/docs/guides/evaluation-best-practices),
  [Trace grading](https://developers.openai.com/api/docs/guides/trace-grading).

## Surface Map

| Job | Primary agent surface | Expected inputs | Expected outputs | Current clarity |
| --- | --- | --- | --- | --- |
| Start in a repo | `workspace.startSession`, `workspace.resolve` | cwd/repo hints injected by bridge | `project_id`, binding, connect status | Good |
| Connect repo | `toolbox.call(workspace.connect)` | repo name/root/framework metadata | daemon-owned binding | Good, admin authority could be clearer |
| Discover capabilities | `toolbox.call(plugin.list/catalog.list/provider.list/capability.list)`, `toolbox.describe(tool_names=[...])` | optional plugin/provider filters or exact tool names | plugins, providers, requested hidden/setup tools | Good inventory, but broad catalog calls should be skill/workflow-directed |
| Resolve auth target | `toolbox.call(toolProfile.resolve/connection.list/account.test)` | provider key, optional profile/ref | safe credential ref, status, missing items, next action | Strong |
| Inspect action | `toolbox.call(action.describe)` | action ref or plugin/action key | manifest, availability, schema | Standard good, compact loses important schema shape |
| Validate action | `toolbox.call(action.validate)` | action input, credential ref when needed | validation issues and estimated cost | Good, but some duplicate issues |
| Run direct action | `toolbox.call(action.run)` | explicit input, confirmation for non-read writes | action call audit and redacted result | Good guardrail, repair could be more self-contained |
| Template discovery | `toolbox.call(workflowTemplate.list/describe/validate)` | fully qualified template key | template spec and contracts | Good after key pattern is known |
| Run-plan authoring | `toolbox.call(runPlan.validate/create/start)` | template key or explicit plan JSON | plan, run token, tracker mirror | Structural validation is not enough execution readiness |
| Step execution | `toolbox.describe(run_id)`, `toolbox.call`, `action.execute` | run id, active step, grant-qualified arguments | step/action result and audit | Most confusing path today |
| Durable data | `toolbox.call(resource.* / artifact.* / context.* / learning.* / experiment.* / decision.*)` | filters or granted writes | bounded sanitized data | Reads clear, write examples sparse |
| Tracker work | `tracker.*` | task/ticket keys, patches, dry-run lists | compact work state and revisions | Strong |
| Agent requests | `agentRequest.*` | request id, claim token, idempotency key | claim, linked run plan, terminal status | Good lifecycle, schemas over-broad in spots |
| Local chat | `localAgentChat.createMessage` | thread/message keys, direction, request flag | stored message, optional request | Inbound clear, outbound reply path unclear |
| Communications | `communication.send`, `communication.reply`, `communicationTarget.*`, `communicationContext.query` | named target/origin, content, context | resolved send/reply, stored history | Strong concept, some mismatched repair semantics |
| Ingress | `ingressEndpoint.*` | endpoint config/sync options | routes and provider setup status | Useful, dry-run wording is misleading |
| CLI/REST | `stackos ops *`, `/api/v1/operations/*` | operation key and JSON payload | rich OperationSpec docs and call results | Good, richer than MCP |
| UI | `/projects/:id/tasks`, resources, runs, connections | browser navigation | human inspection | Useful for human signoff, not primary agent path |

## Simulated Flows

The table below combines live MCP/CLI/browser probes, code and documentation
inspection, and focused subagent audits. Live probes were kept read-only or
dry-run unless the operation itself is designed to update safe project metadata.

| # | Flow | Simulated path | Result | Agent feedback |
| --- | --- | --- | --- | --- |
| 1 | Repo workspace resolution | `workspace.resolve(response_mode=standard)` | Bound to `project_id=1`; no connect needed | Good first call. |
| 2 | Session/tool discovery | `toolbox.describe(tool_names=[...])` | Direct tools, requested setup tools, and active-step grants returned without dumping the whole catalog | Useful when exact tools are requested; skills/workflows should point agents to the right tool names. |
| 3 | Legal states | `meta.enums` | State transitions returned compactly | Good for lifecycle-aware agents. |
| 4 | Plugin/provider inventory | `plugin.list`, `provider.list`, `capability.list` | Broad catalog visible | Useful but high volume. Prefer job-based catalog search. |
| 5 | Auth status | `connection.list` | Slack and Telegram connected; most others missing | Good overview. |
| 6 | Ready profile resolution | `toolProfile.resolve(slack-bot)` | Safe credential ref and account metadata returned | Strong pattern, no secrets leaked. |
| 7 | Missing provider resolution | `toolProfile.resolve(openai-images)` | `ready=false`, `missing=["credential"]`, next action points to connections page | Excellent repair UX. |
| 8 | Compact action describe | `action.describe(communications.slack-bot.message.send, compact)` | Availability ready, but `required` empty and nested `anyOf`/`oneOf` dropped | Compact mode hides required alternatives. |
| 9 | Standard action describe | same with `response_mode=standard` | Full schema includes `anyOf`, `oneOf`, nested limits | Good, but the compact result should tell agents to inspect standard mode. |
| 10 | Action validation success | `action.validate` with Slack credential, surface, text | Valid | Good. |
| 11 | Action validation errors | Slack validate without credential, target, or content | Clear credential, destination, and content errors | Good repair text, but agents may prefer `toolProfile.resolve` first. |
| 12 | Cost action validation | `utils.image.generate` with missing OpenAI credential | Invalid with credential and budget issues | Good availability, but validation issues duplicate required prompt in one case. |
| 13 | Optional credential action | `utils.web.read` describe/validate | Ready with optional missing credential and valid input | Good model for unauthenticated reads. |
| 14 | Template discovery | `workflowTemplate.list/describe` for communications | Full spec returned only with fully qualified key | Accept short key when `plugin_slug` is supplied or return a suggestion. |
| 15 | Template plan validation | `runPlan.validate(template_key=communications.outbound-notification)` | Valid plan returned | Structural validation is good but does not prove executable grants exist. |
| 16 | Template validation inputs | `runPlan.validate(..., inputs_json=...)` | Validation rejected extra `inputs_json` | `runPlan.create` accepts inputs but validate does not. That is confusing. |
| 17 | Workflow execution path | Subagent/code audit of `runPlan.start -> toolbox.call claim -> action.execute -> record` | Path exists | Agent docs should center the bridge path, not raw direct calls. |
| 18 | Resource and artifact state | `resource.query`, `artifact.query`, docs/tests for writes | Bounded reads available; writes are grant-gated | Good. Need more write examples through granted steps. |
| 19 | Tracker status and graph | `tracker.status`, `tracker.get(include_graph=true)` | Compact counts and graph projection returned | Strong agent UX. |
| 20 | Tracker bulk ticket draft | `tracker.createTicket(tickets_json, dry_run=true)` | Validated two draft tickets without writing | Good. Dependency preview could be richer for dry-run-only keys. |
| 21 | Tracker atomic bulk patch | `tracker.updateTicket(updates_json, dry_run=true)` | Validated per-ticket changed fields | Strong and aligned with the user's requested flow. |
| 22 | Tracker patch schema discovery | attempted `completion_evidence`, then corrected to `completion_evidence_json` | First patch rejected unsupported field | Error is useful, but allowed patch fields should be discoverable. |
| 23 | Tracker UI | Browser opened `/projects/1/tasks?task=agent-experience-operational-audit` | Task dropdown, filters, graph, details modal visible | Good human signoff surface. Agents should still use MCP. |
| 24 | Communication target planning | `communicationTarget.list/resolve`, then `communication.send` dry-run | Resolver denied `slack-roadmap`; send dry-run succeeded | Align actor resolution or explain the difference. |
| 25 | Communication dry-run latency | `communication.send(to=slack-roadmap, dry_run=true)` | Validated and created dry-run audit row, but took about 35 seconds | Too slow for local agent loops. Avoid unnecessary provider calls. |
| 26 | Stored communication history | `communicationContext.query(provider_key=slack-bot)` and field-error probe | Stored messages returned; live provider history boundary is explicit | Good boundary. Unsupported fields error should list allowed fields. |
| 27 | Surface safety metadata | `communicationSurface.list(provider_key=slack-bot)` | Many surfaces have `audience=unknown`, empty intent/guidance/data scope | Risky for agent decisions in mixed/customer spaces. |
| 28 | Ingress setup and sync | `ingressEndpoint.status/routes/sync(dry_run_provider_webhooks=true)` | Slack manual update required; Telegram is excluded because its Account-owned TDLib session receives native updates | Useful, but dry-run wording should state metadata writes. |
| 29 | CLI/REST operation docs | `stackos ops describe communication.send`, sandbox probe | Rich purpose/prerequisites/examples; sandbox needed escalation | CLI/REST docs are stronger than MCP; MCP should mirror this guidance. |
| 30 | Queue, chat, and signoff flows | Subagent audit of `agentRequest.*`, local chat, and release docs | Claim-token lifecycle and signoff exist; local chat reply path unclear | Require idempotency in schema, document outbound local-chat reply, add flow-to-test matrix. |

## Self-Test Notes From Agent Use

- The tracker made this audit easier once tickets existed. Bulk creation and
  dry-run review are useful agent primitives.
- The tracker also revealed that field naming needs better patch schema
  discoverability. I first tried `completion_evidence`, got a useful rejection,
  and then corrected to `completion_evidence_json`.
- The most confusing area as an agent was workflow execution, not tracker. The
  mental load is: template refs, run plan refs, active step refs, grant snapshot
  refs, executable action refs, run ids, and run tokens.
- The second most confusing area was communications target planning. The normal
  send path worked, but the read-only resolver disagreed about permission.
- Compact responses are helpful until they omit the exact schema feature that
  explains how to call the tool.
- Dry-run operations need stronger semantics. An agent will assume "dry-run"
  means no external effect and ideally no durable write, unless the response
  states otherwise.
