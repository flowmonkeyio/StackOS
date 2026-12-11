# StackOS Documentation Index

Use this index before editing StackOS. The goal is to make the right source
obvious without loading every document.

## Read This When

| Work | Primary Docs |
| --- | --- |
| Understanding what StackOS is or evaluating a proposed product change | [`product-direction.md`](./product-direction.md), [`architecture.md`](./architecture.md), [`agent-operating-model.md`](./agent-operating-model.md) |
| Helping a person take the first steps after installing StackOS | [Public getting-started guide](https://stackos.flowmonkey.io/getting-started); use [`setup.md`](./setup.md) only for the technical install and repair contract |
| Installing, starting, repairing, or lifecycle-smoke testing StackOS | [`setup.md`](./setup.md), [`upgrade.md`](./upgrade.md), [`lifecycle-smoke-verification.md`](./lifecycle-smoke-verification.md), [`security.md`](./security.md) |
| Backing up local state, managed project Finance files and additional external folders, or verifying recovery | [`backups.md`](./backups.md), [`security.md`](./security.md), [`upgrade.md`](./upgrade.md) |
| Adding, repairing, or explaining ChatGPT, Codex, Claude, Antigravity, Grok, or Hermes host connections | [`setup.md`](./setup.md), [`upgrade.md`](./upgrade.md), [`lifecycle-smoke-verification.md`](./lifecycle-smoke-verification.md) |
| Investigating a stuck host launch, bridge failure, uncertain outcome, or unavailable backend trace | [`bridge-failure-diagnostics.md`](./bridge-failure-diagnostics.md), [`Internal Diagnostics workflow`](../plugins/support/workflows/internal-diagnostics.yaml), [`run-plans.md`](./run-plans.md) |
| Building the macOS desktop app or installer | [`desktop-distribution.md`](./desktop-distribution.md), [`setup.md`](./setup.md), [`upgrade.md`](./upgrade.md), [`security.md`](./security.md), [`release-signoff.md`](./release-signoff.md) |
| Renaming this repository for release | [`repository-rename.md`](./repository-rename.md), [`setup.md`](./setup.md), [`upgrade.md`](./upgrade.md) |
| Understanding the product model | [`product-direction.md`](./product-direction.md), [`architecture.md`](./architecture.md), [`operations.md`](./operations.md), [`agent-operating-model.md`](./agent-operating-model.md) |
| Moving an explicitly selected installation to a server, or checking connected feature coverage | [`server-placement.md`](./server-placement.md), [`architecture.md`](./architecture.md), [`setup.md`](./setup.md), [`security.md`](./security.md) |
| Product roadmap priorities | [`product-direction.md`](./product-direction.md), [`architecture.md`](./architecture.md) |
| Auditing agent-facing flows and release clarity | [`agent-operating-model.md`](./agent-operating-model.md), [`workflow-templates.md`](./workflow-templates.md), [`operations.md`](./operations.md); use [`agent-experience-audit.md`](./agent-experience-audit.md) only as the May 2026 historical baseline |
| Setting up generic agents or workflow roles | [`agent-presets.md`](./agent-presets.md), [`agent-operating-model.md`](./agent-operating-model.md), [`workflow-templates.md`](./workflow-templates.md), [`task-tracker.md`](./task-tracker.md) |
| Sharing approved project guidance across agents, workflows, or resumed work | [Canonical project guidance consumption](./agent-operating-model.md#canonical-project-guidance-consumption), [`agent-presets.md`](./agent-presets.md), [Project extensions](./workflow-templates.md#built-in-and-project-templates) |
| Adding or changing callable behavior | [`operations.md`](./operations.md), [`action-executor.md`](./action-executor.md), [`extending.md`](./extending.md) |
| Passing a tenant/customer secret in an action payload | [`action-executor.md`](./action-executor.md), [`security.md`](./security.md) |
| Adding or using browser automation | [`browser-automation.md`](./browser-automation.md), [`operations.md`](./operations.md), [`setup.md`](./setup.md), [`security.md`](./security.md) |
| Adding or changing task/ticket tracking | [`task-tracker.md`](./task-tracker.md), [`run-plans.md`](./run-plans.md), [`operations.md`](./operations.md) |
| Designing bounded session supervision | [`session-supervision-spec.md`](./session-supervision-spec.md) |
| Designing feedback, resolution and verified learning | [`feedback-resolution-spec.md`](./feedback-resolution-spec.md) |
| Choosing OAuth versus a static key/token, or adding providers, auth methods, or credentials | [`auth-providers.md`](./auth-providers.md), [`oauth-provider-setup.md`](./oauth-provider-setup.md), [`security.md`](./security.md), [`integration-contracts/AGENTS.md`](./integration-contracts/AGENTS.md) |
| Adding or changing communications, chat, email, targets, or memberships | [`integration-contracts/communications.md`](./integration-contracts/communications.md), [`operations.md`](./operations.md), [`resources-and-artifacts.md`](./resources-and-artifacts.md) |
| Adding or changing plugins | [`plugins.md`](./plugins.md), [`extending.md`](./extending.md), [`workflow-templates.md`](./workflow-templates.md) |
| Building or changing workflow packages or templates | [`workflow-templates.md`](./workflow-templates.md), [`plugins.md`](./plugins.md), [`run-plans.md`](./run-plans.md), [`agent-presets.md`](./agent-presets.md), [`project-memory.md`](./project-memory.md) |
| Minimal agency/client-project setup and standalone or agency finance | [`agency package`](../plugins/agency/README.md), [`finance package`](../plugins/finance/README.md), [`agent-presets.md`](./agent-presets.md) |
| Manage expenses/income, originals, corrections, reports or reviewed agent analysis | [Finance console](../plugins/finance/README.md#manage-finance-in-the-local-console), [invoice reporting and verification](finance-reporting-readiness.md), [project Finance file contract](../plugins/finance/references/local-workspace-contract.md#local-management-console), [actual host/result handoff](../plugins/finance/references/workflow-handoffs.md#management-review-request-and-result) |
| Changing resources or artifacts | [`resources-and-artifacts.md`](./resources-and-artifacts.md), [`project-memory.md`](./project-memory.md) |
| Changing UI | [`ui-design-system.md`](./ui-design-system.md), [`ui-component-inventory.md`](./ui-component-inventory.md), [`ui-page-layout-map.md`](./ui-page-layout-map.md), [`ui-screen-redesign.md`](./ui-screen-redesign.md) |
| Diagnosing slow desktop or local API loads | [`performance.md`](./performance.md), [`setup.md`](./setup.md) |
| Reviewing provider contracts | [`integration-contracts/`](./integration-contracts/) |
| Selecting or integrating image/video generation providers | [`integration-contracts/media-generation.md`](./integration-contracts/media-generation.md), [`action-executor.md`](./action-executor.md) |
| Before-commit or release validation | [`release-signoff.md`](./release-signoff.md), [`lifecycle-smoke-verification.md`](./lifecycle-smoke-verification.md) |

## Package Ownership Guides (`AGENTS.md`)

Every subsystem package maintains a concise local `AGENTS.md` ownership guide linked from the [root guide](../AGENTS.md):

| Area | Ownership Guide |
| --- | --- |
| FastAPI HTTP routes & auth/ingress adapters | [`stackos/api/AGENTS.md`](../stackos/api/AGENTS.md) |
| Operations registry, access policy & dispatcher | [`stackos/operations/AGENTS.md`](../stackos/operations/AGENTS.md) |
| MCP server, permissions & stdio bridge | [`stackos/mcp/AGENTS.md`](../stackos/mcp/AGENTS.md) |
| Repositories & durable-state invariants | [`stackos/repositories/AGENTS.md`](../stackos/repositories/AGENTS.md) |
| SQLModel schemas, engines & migrations | [`stackos/db/AGENTS.md`](../stackos/db/AGENTS.md) |
| Managed files, uploads, downloads & redaction | [`stackos/artifacts/AGENTS.md`](../stackos/artifacts/AGENTS.md) |
| Provider auth, OAuth & encrypted credentials | [`stackos/auth_providers/AGENTS.md`](../stackos/auth_providers/AGENTS.md) |
| Plugin action connectors & executors | [`stackos/actions/AGENTS.md`](../stackos/actions/AGENTS.md) |
| Native runtime integrations (e.g. Telegram TDLib) | [`stackos/integrations/AGENTS.md`](../stackos/integrations/AGENTS.md) |
| Workflow templates, extensions & run-plan grants | [`stackos/workflows/AGENTS.md`](../stackos/workflows/AGENTS.md) |
| Task delivery, capacity, worktrees & upgrades | [`stackos/delivery/AGENTS.md`](../stackos/delivery/AGENTS.md) |
| Outbound local runtime & Desktop Catalogue | [`stackos/local_runtime/AGENTS.md`](../stackos/local_runtime/AGENTS.md) |
| External host MCP registration & native execution | [`stackos/host_mcp/AGENTS.md`](../stackos/host_mcp/AGENTS.md) |
| Typer CLI, daemon lifecycle & doctor | [`stackos/cli/AGENTS.md`](../stackos/cli/AGENTS.md) |
| Built-in plugins & domain packages | [`plugins/AGENTS.md`](../plugins/AGENTS.md), [`plugins/communications/AGENTS.md`](../plugins/communications/AGENTS.md), [`plugins/seo/AGENTS.md`](../plugins/seo/AGENTS.md) |
| Provider integration contracts | [`docs/integration-contracts/AGENTS.md`](./integration-contracts/AGENTS.md) |
| Vue console UI | [`ui/AGENTS.md`](../ui/AGENTS.md) |
| macOS Electron desktop shell & packaging | [`desktop/AGENTS.md`](../desktop/AGENTS.md) |

## Canonical Rules

- The Product Thesis, Product Contract, and Product Principles in
  [`product-direction.md`](./product-direction.md) are the canonical
  product-level direction. Read them before solution design; the other docs
  define the implementation contracts for their layers.
- StackOS stores project state, validates explicit inputs, resolves
  daemon-held credentials, executes configured calls, and records audit.
- Agents and operators make strategy decisions. In StackOS docs, an agent is
  the MCP/tool consumer; repository filesystem access is a separate host
  capability, not something StackOS grants. Tools and connectors stay
  decision-free.
- Register callable behavior once as an operation or plugin action contract;
  expose it through MCP, REST, CLI, and UI docs from that contract.
- The public [getting-started guide](https://stackos.flowmonkey.io/getting-started)
  is the user-facing source of truth after installation. The desktop app links
  to that page, and agents fetch its Markdown through `guide.gettingStarted`
  and send people back to the same page. Do not maintain a second onboarding
  walkthrough in desktop UI, skills, or technical docs.
- Direct MCP tools are only for generic StackOS primitives. Provider/vendor
  calls belong in plugin actions executed through `toolbox.call` for
  `action.run` on one explicit action, or through `action.execute` inside a
  granted run-plan step.
- Provider credentials stay daemon-held; agents receive only safe provider
  keys, account refs, auth status, scopes, diagnostics, and opaque
  `credential_ref` values. Authorized non-auth string payload values use the
  write-only MCP `secret.set` operation and exact `$secret_ref` action markers,
  never a second provider Connection.
- OAuth, API keys, private-app tokens, and other provider-declared auth methods
  use the one-brain lifecycle in [`auth-providers.md`](./auth-providers.md):
  manifests declare method/evidence facts, the auth repository owns encrypted
  lifecycle and readiness, and connectors apply only saved-method transport.
- Agents should resolve known provider targets with `toolProfile.resolve`
  before broad auth/profile discovery.
- Communications are provider-neutral state plus explicit provider actions. Use
  one-brain ingress, surface intent/data-scope metadata, allowlisted invokers,
  named targets, and route policy instead of provider-specific bot decisions.
- Task tracking is project-scoped work state for agents and human navigation.
  Workflow runs mirror into tasks/tickets automatically, and manual agent work
  uses `tracker.*` operations. The tracker stores state; agents decide the work.
- Project bootstrap is MCP-native. Agents start with `workspace.startSession`;
  when a reliable repo/directory identity exists, it creates or reuses one
  project for that workspace root and records the daemon-owned binding without
  writing repo files. Desktop/global hosts with no identity stay unbound until
  the agent explicitly chooses an existing `workspace_alias` or supplies
  business project metadata. `workspace.resolve` remains the read-only
  diagnostic path, and `project.*` discovery is available through
  `toolbox.call` for intentional setup. Confirmed permanent deletion uses the
  registered project operation with exact target/slug confirmation; bound agents
  retain injected-project scope and console catalog access remains explicit.
- Agent presets are generic role contracts for MCP/tool consumers. They must be
  adapted to project rules, stack, tracker workflow, references, and signoff
  before use. Workflow templates can recommend host-side skills such as
  `stackos:stackos` to teach StackOS MCP, workflows, run plans, tasks, tickets,
  dependencies, and evidence.
- Engineering, branding, marketing, SEO, media buying, GTM, publishing,
  communications, and utilities are plugins. Core StackOS remains
  domain-agnostic.

## Verification Commands

For changes that touch setup, actions, operation adapters, MCP, REST, CLI, UI
wiring, provider contracts, or agent-facing docs, use the canonical signoff:

```bash
make signoff
```

See [`release-signoff.md`](./release-signoff.md) for the agent-flow test matrix,
faster targeted slices, and setup smoke commands.

For documentation-only edits:

```bash
git diff --check
rg "StackOS" AGENTS.md README.md docs plugins -n
rg "stackos" docs README.md plugins/stackos -n
```

Run targeted tests when documentation changes command contracts, generated API
expectations, operation examples, or UI integration notes:

```bash
uv run pytest tests/unit/test_operations_registry.py tests/unit/test_cli_ops.py -q
pnpm --dir ui type-check
```

For macOS desktop packaging changes, run the lightweight scaffold check during
iteration:

```bash
make desktop-doctor
```

## Cleanup Rule

Do not keep temporary planning docs, migration audits, or old workflow notes in
the active docs set after their current state has been merged into canonical
docs. If historical context is needed, move only the durable facts into the
relevant canonical document.
