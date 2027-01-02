# StackOS Documentation Index

Start with the [product contract](./product-direction.md#product-contract) and
[repository rules](../AGENTS.md). Use the [task map](#read-this-when) to find
the applicable technical owner. Check the implementation, tests and nearest
instructions before editing. For live delivery state use the [tracker](./task-tracker.md).
The [roadmap](./product-direction.md#sequencing) describes intent. A release
receipt proves only the version and checks it names.

## Where to document a change

A note operation change starts with the [operation contract](./operations.md#project-notes)
and [storage rules](../stackos/repositories/AGENTS.md). Check the
[adapter tests](../tests/integration/test_mcp/test_mcp_notes.py) and the
[user guide](./project-notes.md) when behavior changes.

Keep the rule at its existing owner and update the route with the change.
Use a descriptive filename, a short summary and standard relative Markdown
links. Keep a decision's identity, amendments and supersession history
together. When retiring a route, move unique decisions and unresolved proof
obligations to their owner, then update links, host instructions, tests and
generators directly. Check relative paths, fragments, assets and casing.
Label proposals
and historical material so a search result cannot be mistaken for current
guidance. Use [project Notes](./project-notes.md#choose-the-right-record)
for broader context, and cite the repository revision when it matters.

For a maintained guide that governs specific code, the optional opening
YAML block records a stable `id`, `status`, `type`, `domain` and verified
repository-relative `applies_to` paths. Add `tags` only when they improve
retrieval. Choose `guide`, `design`, `decision`, `requirement`, `contract`
or `evidence` for the type. Keep host, publication and template formats intact.
See the
[operations guide](./operations.md). Search the path and its parent
directories, then check the actual scope and status. A matching path is a
discovery hint. It cannot supersede the contract.

For example, to find the contract for note storage and check repository
navigation, run these commands from the checkout.

```bash
rg -F 'stackos/repositories/notes.py' docs
uv run pytest tests/unit/test_documentation_routes.py -q
```

Use `active`, `proposed`, `superseded` or `historical` for status. If an
original decision needs to stay, keep its ID and identify its replacement
with `superseded_by`.
The successor lists the old ID in `supersedes`. These fields describe an
approved change. Keep the actual decision and amendment history with it.

## Read This When

| Work | Primary Docs |
| --- | --- |
| Updating dependencies, native runtimes or the browser | [Dependency map and version constraints](./dependencies.md), [Browser sessions and installation](./browser-automation.md) |
| Understanding what StackOS is or evaluating a proposed product change | [`product-direction.md`](./product-direction.md), [`architecture.md`](./architecture.md), [`agent-operating-model.md`](./agent-operating-model.md) |
| Helping a person take the first steps after installing StackOS | [Public getting-started guide](https://stackos.flowmonkey.io/getting-started); use [`setup.md`](./setup.md) only for the technical install and repair contract |
| Installing, starting, repairing, or lifecycle-smoke testing StackOS | [`setup.md`](./setup.md), [`upgrade.md`](./upgrade.md), [`lifecycle-smoke-verification.md`](./lifecycle-smoke-verification.md), [`security.md`](./security.md) |
| Backing up local state, managed project Finance files and additional external folders, or verifying recovery | [`backups.md`](./backups.md), [`security.md`](./security.md), [`upgrade.md`](./upgrade.md) |
| Adding, repairing, or explaining ChatGPT, Codex, Claude, Antigravity, Grok, or Hermes host connections | [`setup.md`](./setup.md), [`upgrade.md`](./upgrade.md), [`lifecycle-smoke-verification.md`](./lifecycle-smoke-verification.md) |
| Investigating a stuck host launch, bridge failure, uncertain outcome, or unavailable backend trace | [`bridge-failure-diagnostics.md`](./bridge-failure-diagnostics.md), [`Internal Diagnostics workflow`](../plugins/support/workflows/internal-diagnostics.yaml), [`run-plans.md`](./run-plans.md) |
| Building the macOS desktop app or installer | [`desktop-distribution.md`](./desktop-distribution.md), [`setup.md`](./setup.md), [`upgrade.md`](./upgrade.md), [`security.md`](./security.md), [`release-signoff.md`](./release-signoff.md) |
| Moving an approved checkout | [Local identity and host registrations](./setup.md#moving-a-checkout) |
| Auditing agent-facing flows | [Operating model](./agent-operating-model.md), [release checks by flow](./release-signoff.md#agent-flow-matrix) |
| Setting up generic agents or workflow roles | [`agent-presets.md`](./agent-presets.md), [`agent-operating-model.md`](./agent-operating-model.md), [`workflow-templates.md`](./workflow-templates.md), [`task-tracker.md`](./task-tracker.md) |
| Sharing approved project guidance across agents, workflows, or resumed work | [Canonical project guidance consumption](./agent-operating-model.md#canonical-project-guidance-consumption), [`agent-presets.md`](./agent-presets.md), [Project extensions](./workflow-templates.md#built-in-and-project-templates) |
| Registering an operation, shaping compact results or checking MCP, REST and CLI parity | [Registration](./extending.md#add-a-callable-operation), [operations](./operations.md), [registry tests](../tests/unit/test_operations_registry.py), [entrypoint parity](./integration-testing.md#entrypoint-parity) |
| Adding an action | [Action executor](./action-executor.md), [action contract](./extending.md#add-an-action) |
| Passing a tenant/customer secret in an action payload | [`action-executor.md`](./action-executor.md), [`security.md`](./security.md) |
| Adding or using browser automation | [`browser-automation.md`](./browser-automation.md), [`operations.md`](./operations.md), [`setup.md`](./setup.md), [`security.md`](./security.md) |
| Reading a complete task or ticket inventory with `tracker.get` | [Page controls and completeness](./tracker-inventory.md#bounded-agent-inventory-and-exact-detail), [pagination and revision tests](../tests/integration/test_repositories/test_tracker_bounded_reads.py) |
| Task ownership, dependencies or automated delivery | [Tracker](./task-tracker.md), [run plans](./run-plans.md), [delivery results and repair limits](./tracker-delivery-results.md) |
| Unattended tracker intake and draft pull requests | [Unattended delivery](./unattended-delivery.md) |
| Running StackOS and unattended multi-model delivery on a remote Linux VPS | [Remote Linux VPS deployment and trial findings](./remote-linux-vps/ubuntu-24-04-headless-vps.md), [Unattended delivery](./unattended-delivery.md) |
| Board, Graph and desktop task alerts | [Views](./tracker-board.md), [write operations](./operations-tracker.md), [status and notifications](./tracker-status.md) |
| Interpreting work time, agent statistics or token usage | [Receipts and metrics](./tracker-usage.md) |
| Project setup, schedules or agent requests | [Setup operations](./operations-setup.md), [folders and schedules](./operations-schedules.md), [requests and communication](./operations-communications.md) |
| Designing bounded session supervision | [`session-supervision-spec.md`](./session-supervision-spec.md) |
| Designing feedback, resolution and verified learning | [`feedback-resolution-spec.md`](./feedback-resolution-spec.md) |
| Choosing OAuth versus a static key/token, or adding providers, auth methods, or credentials | [`auth-providers.md`](./auth-providers.md), [`oauth-provider-setup.md`](./oauth-provider-setup.md), [`security.md`](./security.md), [`integration-contracts/AGENTS.md`](./integration-contracts/AGENTS.md) |
| Adding or changing communications, chat, email, targets, or memberships | [`integration-contracts/communications.md`](./integration-contracts/communications.md), [`operations.md`](./operations.md), [`resources-and-artifacts.md`](./resources-and-artifacts.md) |
| Adding or changing plugins | [`plugins.md`](./plugins.md), [`extending.md`](./extending.md), [`workflow-templates.md`](./workflow-templates.md) |
| Building or changing workflow packages or templates | [`workflow-templates.md`](./workflow-templates.md), [`plugins.md`](./plugins.md), [`run-plans.md`](./run-plans.md), [`agent-presets.md`](./agent-presets.md), [`project-memory.md`](./project-memory.md) |
| Minimal agency/client-project setup and standalone or agency finance | [`agency package`](../plugins/agency/README.md), [`finance package`](../plugins/finance/README.md), [`agent-presets.md`](./agent-presets.md) |
| Manage expenses/income, originals, corrections, reports or reviewed agent analysis | [Finance console](../plugins/finance/README.md#manage-finance-in-the-local-console), [invoice reporting and verification](finance-reporting-readiness.md), [project Finance file contract](../plugins/finance/references/local-workspace-contract.md#local-management-console), [actual host/result handoff](../plugins/finance/references/workflow-handoffs.md#management-review-request-and-result) |
| Changing resources or artifacts | [`resources-and-artifacts.md`](./resources-and-artifacts.md), [`project-memory.md`](./project-memory.md) |
| Reporting a failure or reading feedback from another local project | [Project Inbox](./project-inbox.md) |
| Writing, linking, exporting or recovering local project notes | [Project notes](./project-notes.md), [Backups](./backups.md) |
| Choosing navigation or adding a Settings page | [Route and wrapper ownership](./ui-page-layout-map.md#route-and-wrapper-ownership), [router](../ui/src/router.ts), [route tests](../ui/src/router.spec.ts) |
| Changing UI | [UI instructions](../ui/AGENTS.md), [design direction](./ui-redesign-direction.md), [design system](./ui-design-system.md), [component inventory](./ui-component-inventory.md), [page layout](./ui-page-layout-map.md) |
| Verifying changes across adapters and the desktop | [Integration tests](./integration-testing.md#select-proof-for-a-stackos-change), [internal diagnostics](./internal-diagnostics.md) |
| Connecting an account or maintaining the callback relay | [Account and Connection setup](./api-keys.md), [callback relay](../workers/oauth-callback-relay/README.md) |
| Editing plugin packages | [Plugin rules](../plugins/AGENTS.md), [communications](../plugins/communications/README.md), [Linear](../plugins/linear/README.md), [SEO](../plugins/seo/README.md) |
| Maintaining the StackOS host plugin | [Package](../plugins/stackos/README.md), [operating skill](../plugins/stackos/skills/stackos/SKILL.md) |
| Working on the public site | [Website](../website/README.md) |
| Diagnosing slow desktop or local API loads | [`performance.md`](./performance.md), [`setup.md`](./setup.md) |
| Reviewing provider contracts | [`integration-contracts/`](./integration-contracts/) |
| Selecting or integrating image/video generation providers | [`integration-contracts/media-generation.md`](./integration-contracts/media-generation.md), [`action-executor.md`](./action-executor.md) |
| Before-commit or release validation | [`release-signoff.md`](./release-signoff.md), [`lifecycle-smoke-verification.md`](./lifecycle-smoke-verification.md) |

## Scope and verification

The [consistency proposal](./ui-consistency-spec.md) records open design
questions. Use the [current layout map](./ui-page-layout-map.md) for routes.
For historical comparisons, open the relevant dated record in
[reports](../reports/) or [audits](../audits/) by subject and revision.
Keep archived evidence out of live instructions.

The [getting-started guide](https://stackos.flowmonkey.io/getting-started)
owns public onboarding. The desktop links to it and agents fetch the same
material through `guide.gettingStarted`. Keep the technical setup contract
separate.

Run `git diff --check` and the documentation test above. Check commands
and examples against their source. Use the
[verification matrix](./integration-testing.md#select-proof-for-a-stackos-change)
and [signoff rules](./release-signoff.md) for affected runtime and agent
contracts. Store detailed audit receipts outside the maintained guide tree.
