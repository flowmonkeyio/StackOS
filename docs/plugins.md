---
id: stackos-plugin-catalog
type: guide
domain: plugins
status: active
applies_to:
  - stackos/plugins/manifest.py
  - stackos/repositories/plugins.py
  - plugins/
tags: [manifests, enablement]
---

# Plugins

Plugins are StackOS domain packages. They contribute capabilities, providers,
resources, actions, workflow templates and optional navigation. Start with
the [manifest](#manifest) for package definitions, [enablement](#project-enablement)
for project access and [tests](#tests) for verification.

Read the canonical
[`Product Contract`](./product-direction.md#product-contract) before adding a
plugin or moving behavior between plugin and core. Domain method belongs here;
only reusable, domain-agnostic product primitives belong in core.

## Project enablement

The project Plugins page is a catalog for inspecting plugins and their services,
not an activation step. Ordinary plugins are enabled by default unless explicitly
disabled. Their badges show effective **Enabled** or **Disabled** state; this does
not imply connected credentials or granted agent tools. Account setup remains in
Accounts and Connections. Explicit plugin administration remains available through
the existing plugin operations. Disabled plugins stay in the catalog, while
their services and actions are unavailable to the project. An empty service
list on a disabled plugin says nothing about its service requirements. Prior
run records remain available for historical inspection.

Finance is always reachable from the project menu. Before enablement, its landing
page explains the project-local storage and offers **Enable Finance** through the
existing local-admin plugin operation. The catalog links to that same destination
and shows **Setup required** for unconfigured Finance. Setup is an explicit click,
never a side effect of catalog browsing or navigation. Failures stay visible and
may be retried; switching projects cannot apply a delayed result to the new project.

Finance requires explicit enablement. Enabling or re-enabling Finance does not
create or reset financial records. Opening Finance resolves its managed store,
or adopts a uniquely mapped legacy store through the existing custody-checked
migration. That process retains original files and refuses ambiguous/revoked
legacy mappings. Before opening Finance after an upgrade, verify that historical
host-owned files have their valid legacy access mapping; do not delete a mapping
or manually create an empty master to clear a recovery error. Unmapped files
outside managed storage are not automatically discovered or imported.

For an unmapped historical Finance directory, follow the
[dedicated recovery procedure](#recovering-an-unmapped-historical-finance-directory)
before initializing any store. The [local command](../stackos/cli/finance_recovery_commands.py)
and [recovery tests](../tests/integration/test_routes/test_finance_recovery.py)
define the preview and apply boundary.

## Manifest

For file-based packages, start at `plugins/<slug>/plugin.yaml`. The
[manifest loader](../stackos/plugins/manifest.py) combines these with
the Python definitions for `core` and `utils` in
`get_builtin_plugin_manifest_snapshot`. Check the effective catalog
after changing an editable manifest. Changes to code-defined and bundled
wheel manifests require a process or package restart.

For a complete example, follow [Media Buying](../plugins/media-buying/plugin.yaml)
from the Meta Ads provider to `meta.campaign.create`. Inspect its exact input
and output schemas, scope requirements and connector configuration together.
Use the [extension guide](./extending.md#add-a-plugin) for new packages.

## Built-In Plugins

These keys identify packages. Check project enablement, [action availability](./action-executor.md#availability)
and permission for the exact call separately.

- `core`: project memory, learnings, experiments, decisions, and shared context.
- `communications`: Telegram bot and user accounts, Slack bot, SMTP, IMAP, communication
  resources, and generic agent request triggers.
- `engineering`: tracked delivery workflow, SDLC agent presets, and engineering
  decision/evidence records.
- `agency`: minimal agency and client-project context setup, using declarative
  resources and the shared workflow orchestrator; no nested project runtime.
- `finance`: independently usable external-record finance workflows, Stripe
  transport and QuickBooks Online reads. Engagement attribution is optional
  and independent of agency setup.
- `branding`: governed, evidence-grounded authority content production,
  canonical-first distribution, and outcome capture.
- `gtm`: go-to-market and RevOps provider contracts, resources, and templates.
- `marketing`: campaign production workflow, brand profile and campaign brief
  records, signoff evidence, and creative production agent presets.
- `media-buying`: paid media provider contracts, resources, and templates.
- `publishing`: CMS publishing providers, post actions, and publication records.
- `seo`: SEO content/search resources, providers, actions, and templates.
- `support`: customer issue investigation and delivery handoff workflows.
- [`shopify`](./integration-contracts/shopify.md) for the curated Admin API surface.
- [`linear`](./integration-contracts/linear.md) for issue work with fixed GraphQL documents.
- [`cfobooth`](./auth-providers.md#rotation-repair-and-revocation) for scoped organization catalog sync and generated actions.
- `trackbooth`: Trackbooth Agent API action bridge for permission-filtered
  catalog discovery and explicit operation execution.
- `utils`: reusable utility actions such as image generation and edits, web
  retrieval and provider-specific video generation. The generic video action
  remains deferred. See the [media contracts](./integration-contracts/media-generation.md).

## Actions

Actions describe what can be called. Execution stays in daemon-side code so
auth, rate limits, retries, budget checks, and output normalization are enforced
outside the agent prompt.

An action should include:

- stable key
- provider
- capability
- risk level
- input schema
- output schema
- static config such as a local tool reference or vendor operation key

Actions should not decide strategy. For example, `meta.campaign.create` creates
the campaign structure the agent passes in for Meta; it does not decide which
campaign should exist.

Providers declare `auth_methods` for local-admin setup. Each method lists the
fields the UI should render, marks secret fields, and declares how the daemon
serializes the encrypted payload (`raw`, `json`, or `none`). Safe fields such
as site URLs, account refs, API versions, or SMTP host/port values are stored
as credential config; secret fields such as API keys, passwords, client
secrets, refresh tokens, and bearer tokens stay only in the encrypted backing
payload.

The provider and method `auth_type` values describe the actual protocol, not
the fact that setup happens to contain a secret string. OAuth application
credentials are OAuth, WordPress username/application-password pairs are
`application-password`, and client-credentials providers are
`oauth-client-credentials`; do not classify these as `api-key`. A provider may
offer several honest methods, such as interactive OAuth plus a manual token or
an API-token alternative.

Set `interactive: true` only on an auth method backed by a daemon OAuth
contract. The shared auth core then owns state, the fixed callback, code
exchange, renewal, scope records, concurrency, and sanitized failures. The
contract supplies trusted endpoints, client-auth style, scopes, PKCE mode, and
the few provider-specific hooks actually required. Provider connectors receive
an already-resolved credential and must not acquire or refresh tokens.

Actions that depend on OAuth grants declare exact `config.required_scopes`.
Those scopes are enforced by the shared credential resolver before the
connector runs. Provider-level consent scopes describe what StackOS asks the
operator to authorize; action-level required scopes keep each callable action
honest about the subset it needs.

Providers also declare `config.setup` as the single self-service source for
agents and setup UIs. Include the credential label, setup note, official
registration/console/credential/billing/docs URLs when known, fallback URL/reason
when exact pages are account-gated, `url_confidence` (`verified` or
`directional`), and `verified_at`. Do not repeat this provider setup guidance
inside every action.

Custom internal tools can use the generic HTTP/Webhook connector by declaring a
static action config:

```yaml
config:
  schema_version: stackos.action.v1
  connector: http
  operation: request
  requires_credential: true
  http:
    method: POST
    url: https://internal.example/actions/create-campaign
    auth:
      type: bearer
    request_mode: json
    response_mode: json
```

The URL and auth mode are static plugin configuration. The agent supplies only
the action input JSON allowed by the action schema, and the daemon injects the
credential inside the connector process.

If a first-party provider connector is not implemented yet, mark the action with
an explicit `execution_mode` and `deferred_reason` instead of omitting intent.
The action remains available through catalog/setup inspection and
`include_unavailable_integrations=true` for planning, templating, auth setup,
and resource design, while normal action discovery hides it until execution is
actually available.

## Resources

Resources are plugin-owned durable records. Use them for objects that agents
need to query, update, or link across runs: campaigns, content pieces,
creatives, leads, experiments, generated assets, and so on.

The core UI should render resources generically by plugin and key.

A plugin does not have to define a resource merely because it has a workflow.
When an operator-selected external backend is the authoritative owner of a
domain record, the plugin should declare that boundary in its workflows and
reference contract instead of duplicating the record in StackOS. In that shape,
workflow/tracker/resource/artifact results carry only safe external references,
status, and proof; host-file access remains a host capability rather than a
StackOS filesystem connector. The finance plugin's `local-json` backend is
the current example: `finance.json` owns financial records and mutable setup,
`FINANCE.md` is guidance/navigation, and CSV is import/export rather than another
master. Original attachments remain evidence. The generic action audit can still retain its normal
sanitized connector envelope as non-authoritative transport evidence.

## Workflow Templates

Domain pages declare their supported sections in `ui.page.sections`, using
`workflows`, `saved`, and `files`. The generic page retains declared sections
when empty and omits undeclared sections. It uses the effective workflow loader
and shared resource/artifact readers; a declaration does not create records,
workflow templates, readiness, or execution controls. `ui.page.description` is
optional operator-facing page copy. The sidebar includes enabled plugins with at
least one supported page section, plus Finance's existing console. `ui.nav`
section labels or links alone do not create a domain destination. Integration-only
packages (Trackbooth, CFOBooth, Shopify and Linear) and Publishing contribute no redundant
page; their providers, actions, credentials and setup remain available through
Plugins and Connections. Existing saved information and files remain in Library,
without migration. A direct plugin URL without a page links to setup and scoped
Library tabs rather than advertising an empty page. Library links retain the exact
project, plugin, source type and tab. Navigation contributions use `to` and
`plugin_slug` query parameters, including Agency and Support.

Plugins can ship workflow templates under `plugins/<slug>/workflows/`. These
templates should define reusable setup and context requirements, not one-off run
state. Agents create concrete run plans from them.

A workflow package can also ship generic agent presets under
`plugins/<slug>/agent-presets/`, main-agent skill presets under
`plugins/<slug>/skill-presets/`, external-backend reference contracts, and a
host-owned workspace template. Those files define method and guidance; they do
not create a plugin-specific core table, filesystem integration, scheduler, or
custom UI. When an action has external impact, the workflow must name its exact
action ref, active-step grant, recovery path, and approval boundary rather than
putting that business decision in the connector.

## Tests

Start with [manifest validation](../tests/unit/test_plugin_manifest.py),
[catalog and project behavior](../tests/integration/test_repositories/test_plugins.py)
and [MCP discovery](../tests/integration/test_mcp/test_mcp_plugins.py).
Follow the [provider review checklist](./integration-contracts/AGENTS.md#signoff-checklist)
for a connector change. Cover the following boundaries.

- manifest validation
- built-in catalog sync
- provider/action/resource indexing
- project enable/disable behavior
- workflow template loading
- generic UI rendering for plugin nav and resources

## Recovering an unmapped historical Finance directory

The local operator command `stackos finance-recover` is for a historical ledger
that has no legacy access mapping and has never been initialized in managed
storage. It is not an agent permission workaround and is not exposed through
MCP or REST. It does not enable Finance, change grants, or fabricate a mapping.

First obtain an inert preview:

```bash
stackos finance-recover --project-id PROJECT_ID --source /absolute/workspace/finance
```

Review the permanent project ID, workspace binding, source root identity, master
hash and revision, all record counts, verified attachments, and destination.
The source must be a dedicated directory below a uniquely most-specific workspace
bound to that project. Generic ancestor bindings do not override a nearer binding;
equal-root conflicts and another project's binding nested inside the source block
recovery. Every original must pass custody checks. Symlinks, ambiguous
bindings, existing target stores and any legacy mappings block this recovery.

After reviewing the preview, stop StackOS (including its desktop app) and apply
using the exact `confirmation_sha256` returned by the preview:

```bash
stackos stop
stackos finance-recover --project-id PROJECT_ID --source /absolute/workspace/finance \
  --apply --confirmation-sha256 REVIEWED_PREVIEW_SHA256
stackos start
```

The command refuses apply while the daemon port is active. It pins the source
under its existing writer lock, validates and copies the complete tree into
private managed storage, checks bytes/counts again, and atomically publishes
standard project custody metadata. Original files and their permissions are
unchanged. New copies use private permissions. No financial record is rewritten
and no empty ledger is initialized. Recovery provenance remains in project
storage metadata. Preview opens the database read-only; apply briefly reserves
the project admission fence in a rolled-back database transaction, preventing
project cleanup from racing publication. It does not persist database changes.

An exact repeat verifies and returns the already-applied result without replacing
anything. A stopped publication with saved custody metadata can be resumed with the same command;
changed sources, altered copies or another target's metadata block retry. Never
delete a publication marker to bypass a blocked recovery. An interruption before
custody metadata is saved leaves a marker-only state and requires operator repair;
both normal Finance startup and this command fail closed rather than initialize
an empty ledger. The source and staged copy remain available for inspection.
Keep the preview and
originals until the installed Finance view is verified. After successful recovery,
open Finance from the project menu, enable it there, and verify the original record counts.
