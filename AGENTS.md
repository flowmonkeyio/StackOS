# StackOS Agent Notes

StackOS is a project-scoped tool and plugin runtime. It stores configuration,
context, workflow templates, run plans, resources, artifacts, auth references,
and audit records. The agent decides what to do; StackOS persists the setup and
executes explicit tool calls.

## Product Contract First

Before designing or changing StackOS code, docs, workflows, presets, plugins,
operations, UI, setup, or agent guidance, read
[`docs/product-direction.md`](./docs/product-direction.md), especially its
Product Thesis, Product Contract, and Product Principles. It is the canonical
product-level direction and roadmap. Use the routed implementation docs below
for the affected layer, but do not invent a parallel product model from an
isolated request.

Before adding an abstraction, identify the current canonical owner, active
consumers, project-native alternatives, and the demonstrated gap. Core remains
generic; domain method belongs in plugins and workflows; project facts belong
in project extensions or resources; run-specific choices belong in the run.
Code enforces shared safety and integrity boundaries, not the editorial,
strategic, or operating judgment of each workflow.

## Read First

Use [`docs/README.md`](./docs/README.md) as the documentation router.
Keep implementation rules and decisions in the repository near their owners.
Use [project Notes](./docs/project-notes.md) for broader context and cite the
source path, section and revision there. For reusable guidance, read
`pattern.get(key="documentation-at-the-source")` when available.

Read applicable scoped instructions from root to leaf, including when
working across boundaries. Follow the guides for
[actions](./stackos/actions/AGENTS.md),
[integrations](./stackos/integrations/AGENTS.md),
[repositories](./stackos/repositories/AGENTS.md),
[plugins](./plugins/AGENTS.md) and their
[communications](./plugins/communications/AGENTS.md) and
[SEO](./plugins/seo/AGENTS.md) subtrees,
[provider contracts](./docs/integration-contracts/AGENTS.md) and
[UI](./ui/AGENTS.md).

| Work | Read |
| --- | --- |
| Understanding the product or evaluating a new product direction | [`docs/product-direction.md`](./docs/product-direction.md), [`docs/architecture.md`](./docs/architecture.md), [`docs/agent-operating-model.md`](./docs/agent-operating-model.md) |
| Setup, local start, autostart, or repair | [`docs/setup.md`](./docs/setup.md), [`docs/upgrade.md`](./docs/upgrade.md), [`docs/security.md`](./docs/security.md) |
| Architecture or execution model | [`docs/architecture.md`](./docs/architecture.md), [`docs/operations.md`](./docs/operations.md), [`docs/agent-operating-model.md`](./docs/agent-operating-model.md) |
| Engineering planning and delivery readiness | [Main planning guidance](./.codex/orchestrator/sdlc-delivery-orchestrator.md), [planning](./.codex/agents/sdlc-planning.toml), [test design](./.codex/agents/sdlc-test-designer.toml), [independent review](./.codex/agents/sdlc-delivery-reviewer.toml) |
| Callable operations or action execution | [`docs/operations.md`](./docs/operations.md), [`docs/action-executor.md`](./docs/action-executor.md), [`docs/extending.md`](./docs/extending.md) |
| Provider auth or credentials | [`docs/auth-providers.md`](./docs/auth-providers.md), [`docs/security.md`](./docs/security.md) |
| Plugins, resources, templates, runs, tasks, agent presets | [`docs/plugins.md`](./docs/plugins.md), [`docs/workflow-templates.md`](./docs/workflow-templates.md), [`docs/agent-presets.md`](./docs/agent-presets.md), [`docs/run-plans.md`](./docs/run-plans.md), [`docs/task-tracker.md`](./docs/task-tracker.md) |
| Provider contract reviews | [`docs/integration-contracts/AGENTS.md`](./docs/integration-contracts/AGENTS.md), [`docs/integration-contracts/`](./docs/integration-contracts/) |
| UI work | [`docs/ui-design-system.md`](./docs/ui-design-system.md), [`docs/ui-component-inventory.md`](./docs/ui-component-inventory.md) |
| Before-commit/release signoff | [`docs/release-signoff.md`](./docs/release-signoff.md) |

## Workflow Guidance Activation

When a request selects, sets up, resumes, or changes a StackOS workflow, the
main agent must activate the full guidance stack before execution:

1. Read the product contract, project rules, and relevant project-local docs.
2. Resolve the effective workflow template and project extension/resources.
3. Resolve the workflow's required main-agent skill preset and agent presets.
4. Load the project-local orchestrator adaptation and the applicable
   project-adapted specialist contracts.
5. Assemble the current run/step context and then apply the operator request.

Do this again after a long pause, handoff, resume, or context compaction. Do not
continue from conversational memory when the effective workflow and durable
state can be re-read. The main agent owns integration, cross-run or batch
coherence, feedback routing, and final claims; specialist outputs are bounded
evidence and recommendations.

Apply [canonical project guidance consumption](./docs/agent-operating-model.md#canonical-project-guidance-consumption)
at setup, dispatch, cross-workflow handoff, resume and before affected changes.
Use the same approved source refs and current revision/approval evidence, with
only the constraints relevant to each role. Host files contain resolution
guidance and source provenance, never copied project voice or facts. Material
branded copy requires its applicable current foundation and independent voice
review; missing brand does not block factual, technical or unrelated finance
work. Existing project/source owners and action authority remain unchanged.

For ordinary goals, inspect repository intent and current setup and select the
applicable configured workflow by its outcome and boundaries; do not require the
user to name a workflow. Harmless questions need no business run. A newly needed
catalog workflow uses the shared `workflowTemplate.authoringGuide.project_setup_method`
within current setup authority before execution. Both session and managed setup
consume that canonical prompt and completion contract. Adopt valid legacy setup,
compare previous/local/new sources on update, and preserve compatible local
choices and the full applicable source obligations. Material unresolved loss
prevents completion for the affected workflow; independent workflows can finish.

Project-local main-agent mappings:

- `engineering.tracked-delivery` ->
  [`.codex/orchestrator/sdlc-delivery-orchestrator.md`](./.codex/orchestrator/sdlc-delivery-orchestrator.md)
  Apply its [production investigation guidance](./.codex/orchestrator/sdlc-delivery-orchestrator.md#production-failure-reports)
  from the first report, including after closeout. Investigate our own
  contribution without waiting for a second request.
- `branding.brand-foundation-setup` and `branding.content-production` ->
  [`.codex/orchestrator/branding-content-orchestrator.md`](./.codex/orchestrator/branding-content-orchestrator.md)
- `agency.setup`, `agency.project-setup`, `seo.keyword-research`, `seo.content-refresh`, and `seo.website-analysis` ->
  [`.codex/orchestrator/workflow-orchestrator.md`](./.codex/orchestrator/workflow-orchestrator.md)
- `finance.receipt-intake`, `finance.bookkeeping-close`,
  `finance.payment-request`, `finance.payment-request-followups`,
  `finance.cashflow-management`, `finance.tax-estimates`, and `finance.management-review` ->
  [`.codex/orchestrator/finance-department-orchestrator.md`](./.codex/orchestrator/finance-department-orchestrator.md)

## Core Rules

- Deliver a simple, complete end-to-end flow first, connecting existing components
  through their canonical owners. Improve it afterward based on real needs and
  evidence. Required behavior, correctness, security and proportionate verification
  belong in that first delivery; optional breadth and speculative abstractions
  wait. Apply this direction during planning, architecture, delivery and review.
- The runtime layers are project -> workflow template -> run plan. Projects
  store durable state, templates define reusable setup, and run plans are
  concrete execution instances with scoped grants and audit history.
- Core stays domain-agnostic. Engineering, SEO, media buying, GTM, publishing,
  communications, and utilities belong in plugins through manifests, resources,
  actions, and templates.
- Agents decide strategy. StackOS stores, validates, resolves daemon-held auth,
  executes explicit calls, and records audit. Tools/connectors must not invent
  workflow logic or business decisions.
- In StackOS docs and tool contracts, an agent is the MCP/tool consumer. A host
  may separately provide repository filesystem tools, but StackOS workspace
  binding only scopes project operations and does not grant file access.
- Agents are the primary users of run-plan execution mechanics. Humans and
  scripts bootstrap, inspect, approve, and administer; they should not require
  bespoke workflow UIs for each plugin domain.
- Task tracking is project-scoped work state. Workflow run plans mirror into
  tasks/tickets automatically; manual agent work should use `tracker.*`
  operations. The tracker stores lifecycle, dependencies, provenance, and
  verification context; agents still decide the work.
- Agent presets are generic MCP/tool-consumer role contracts. They must be
  adapted to project rules, stack, references, tracker workflow, and signoff
  before use. Workflow templates may recommend host-side skills such as
  `stackos:stackos` so the main agent knows how to operate StackOS MCP,
  workflows, run plans, tasks, tickets, dependencies, and evidence.
- Project-local Codex SDLC agents live in `.codex/agents/*.toml` and are
  adapted from `plugins/engineering/agent-presets/sdlc.yaml`. Main-agent
  orchestration for `engineering.tracked-delivery` lives in
  `.codex/orchestrator/sdlc-delivery-orchestrator.md` and is adapted from the
  `stackos.sdlc.delivery-orchestrator` skill preset; it is guidance for the
  main agent, not a subagent role.
- Project-local branding agents are adapted from
  `plugins/branding/agent-presets/branding.yaml`; their main-agent guidance
  lives in `.codex/orchestrator/branding-content-orchestrator.md`. Project-local
  SEO agents are adapted from `plugins/seo/agent-presets/seo.yaml`; their
  main-agent guidance lives in `.codex/orchestrator/workflow-orchestrator.md`.
  Keep local versions and source-preset references synchronized.
- Provider credentials stay daemon-held. Agents receive safe provider/account
  refs, auth-method keys, status, scopes, diagnostics, and opaque
  `credential_ref` values; `action.run` and `action.execute` resolve provider
  credentials inside the daemon process. For an authorized tenant/customer
  string that belongs in action payload rather than provider authentication,
  call the MCP-only `secret.set` once and place only the exact
  `{"$secret_ref":"secret_..."}` marker at that string field. Do not create a
  Connection for payload data or reuse the raw value.
- Agents should use `toolProfile.resolve` when they need one provider/profile
  execution target. It returns a compact safe tuple and avoids broad auth/profile
  discovery calls when the provider intent is already known.
- Before changing or using communications or ingress, follow the
  [communications rules](./docs/agent-instructions.md#communications).
  Use provider-neutral delivery. Workflow sends require an active grant
  and explicit targets. Preserve privacy and fail closed on unsupported options.
- MCP is an adapter, not the core abstraction. Register callable behavior once
  as a StackOS operation, then expose it through allowed MCP, REST, CLI, and UI
  surfaces from that spec.
- Direct MCP tools are only for generic StackOS primitives. Provider/vendor
  operations must be plugin actions executed through `action.run` for one
  explicit direct action or `action.execute` inside a granted run-plan step,
  with manifest entries, connector tests, grants, and docs updated together.
- Workflow execution writes such as `resource.upsert`, `artifact.create`,
  `learning.create`, `experiment.*`, `decision.record`, and `action.execute`
  require a started run plan, one running step, and an explicit grant snapshot.
- Before starting a StackOS session, selecting or changing a project, or saving or
  using a recurring task, follow the
  [workspace and project rules](./docs/agent-instructions.md#workspace-and-project-selection).
  Respect bound scope. For global sessions declare `global_session=true` at
  startup and supply an explicit project ID on every scoped call. Never guess
  intent, invent a path or substitute a different project.
- The agent-facing MCP bridge exposes only `workspace.startSession`,
  `workspace.resolve`, browser lifecycle tools, `toolbox.describe`, and
  `toolbox.call` directly. Use the scoped toolbox for other operations. Reuse
  the current session and schemas. For unknown names use `operation.list`
  through `toolbox.call` with `mode="grouped"` and `response_mode="compact"`.
  Batch missing contracts as exact `tool_names` in `toolbox.describe`. Reserve
  `include_schemas=true` for refreshed diagnostics. For run grants pass outer
  `run_id`, including browser operations granted to the step via `toolbox.call`.
  Keep the operation's target IDs inside `arguments`.
- Before setting up or updating workflows, follow the
  [workflow setup rules](./docs/agent-instructions.md#workflow-setup).
  Setup uses `workflowTemplate.authoringGuide` and never authorizes business
  execution. Preserve compatible choices and follow the extension merge rules.
- Before choosing or implementing response modes, retries or idempotency,
  follow the [response rules](./docs/agent-instructions.md#response-modes).
  Prefer compact for setup and discovery where supported. Preserve structured
  errors and complete evidence of side effects.
- The UI should render generic StackOS objects: projects, plugins, workflow
  templates, run plans, resources, artifacts, auth status, action calls,
  context, learnings, experiments, decisions, and tracker tasks/tickets.

## Local Ports

- StackOS daemon and committed UI bundle: `http://127.0.0.1:5180/`
- Vue/Vite dev UI: `http://127.0.0.1:5173/`, proxying `/api` and `/mcp` to
  `http://127.0.0.1:5180`

Do not assume another live localhost port belongs to this project. For example,
`3030` is commonly used by other local apps and is not the StackOS UI.

## Install Lifecycle Rules

Before install, repair, upgrade, restart, uninstall, host registration or
desktop packaging work, read and apply the
[full lifecycle rules and signoff checks](./docs/agent-instructions.md#install-lifecycle-rules).
Preserve project data and daemon-held credentials. Exercise the entire
affected lifecycle, including failures and recovery.

## Change Checklist

When changing an execution or tool flow, update these together:

1. data model and repository invariant
2. operation spec, schemas, surface policy, examples, and agent guidance
   including response policy, compact fields, raw-only side effects, and ack
   safety
3. MCP/REST/CLI adapter visibility generated from the operation registry
4. permission grant and no-secret auth boundary
5. plugin manifest or workflow template metadata
6. generic UI rendering path
7. tests for direct visibility, grants, auth, and run-plan audit records
8. documentation that names the current StackOS model

Do not add support shims for removed flows. If a flow is replaced, delete the old
route, tool registration, docs, tests, and install asset in the same delivery.

## TPF Token Proxy Filter

Prefix shell commands with `TPF_LLM_TOOL=codex tpf` unless the command is one of:
`cd`, `echo`, `cat`, `head`, `tail`, `mkdir`, `rm`, `mv`, `cp`, `chmod`,
`pwd`, `export`, `source`, `set`, `unset`, `alias`, `read`, `printf`,
`test`, `true`, `false`, `which`, `touch`.

For piped commands, put the pipe in `TPF_PIPE`:

```bash
TPF_PIPE='head -20' TPF_LLM_TOOL=codex tpf git log --oneline
```

Do not wrap redirections, logical OR, background jobs, or subshells.

## Serena MCP

Serena is a repo-singleton Streamable HTTP MCP server on `127.0.0.1:9133`, reached through `.mcp/serena-mcp-wrapper.py` from `.codex/config.toml` and `.mcp.json`. The wrapper is stdio-facing for MCP clients, starts the repo's Serena HTTP process when a client connects, shares that process across local clients/subagents, and stops it after 3600 seconds with no active requests. Do not replace this with direct HTTP-only MCP config; Serena itself will not auto-start without the wrapper.

- Codex MCP name: `serena`
- Project selection: fixed to `/Users/sergeyrura/Bin/content-stack` by the wrapper env `SERENA_PROJECT`
- Lifecycle commands: `python3 .mcp/serena-mcp-wrapper.py --status`, `python3 .mcp/serena-mcp-wrapper.py --ensure`, `python3 .mcp/serena-mcp-wrapper.py --stop`

On a fresh agent session, the first Serena interaction should be `initial_instructions` once if the MCP client did not already surface it. This confirms the active project, context, modes, languages, and operational tool surface for the session.

Never call `activate_project`; there is no global active project to switch.

Serena is operational tooling only. Use it for code navigation, symbol lookup, references, diagnostics, and precise symbol edits; do not use it for project knowledge, notes, onboarding, task tracking, or management. `.serena/project.yml` activates `no-memories` and explicitly excludes Serena's memory/onboarding tools.

Use `get_symbols_overview`, `find_symbol`, and `find_referencing_symbols` for navigation instead of reading whole files. The first cross-reference query after startup may cold-start the language server.

## StackOS MCP

Use the project StackOS MCP server for StackOS operations when it is available
in the Codex tool list:

- Codex MCP name: `stackos`
- Registration command: `bash scripts/register-mcp-codex.sh --force`
- Bridge command: `.venv/bin/python -m stackos mcp-bridge`
- Daemon URL used by the bridge: `http://127.0.0.1:5180/mcp`

The bridge reads the daemon token from local state and must keep it out of
prompts, logs, and tool arguments. After registering or changing this MCP entry,
restart the Codex session so native `mcp__stackos__...` tools are mounted.
Do not use custom JSON-RPC scripts for normal StackOS agent operations once the
native MCP tools are available.
