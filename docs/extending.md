# Extending StackOS

Add new behavior through plugins, workflow templates, providers, actions, and
generic UI renderers. Core changes should be reserved for primitives that every
domain can use.

Start with the canonical
[`Product Contract`](./product-direction.md#product-contract), then inspect the
existing owner and consumers before designing a new extension. A new
abstraction requires a demonstrated gap; an isolated workflow request is not
by itself evidence that core needs a new primitive.

## Add A Plugin

Create a plugin manifest under `plugins/<slug>/plugin.yaml` with:

- `slug`, `name`, `version`, `description`
- capabilities
- providers
- resources
- actions
- optional UI navigation
- optional workflow templates under `plugins/<slug>/workflows/`

Plugin slugs and resource keys should be stable. A plugin can represent a
domain such as engineering, SEO, media buying, GTM, analytics, or utilities.

## Add A Provider

A provider describes an external or local system. For a package-backed
connector, start from its native catalog entry. This minimal fragment shows
how [manifest expansion](../stackos/plugins/manifest.py) locates the catalog.
Use the [Media Buying manifest](../plugins/media-buying/plugin.yaml) for the
complete Meta Ads field order, local permission verification and method
overlays.

```yaml
providers:
  - key: meta-ads
    name: Meta Ads
    auth_catalog_ref: meta-ads
    auth_type: oauth
    description: Media-buying account and campaign operations.
```

Native provider implementation belongs in the separate `stackos-connectors`
package, grouped under `connectors/<provider>/`. Keep action mappings, native
schemas, fixed request assets, provider reference Markdown and icons in that
directory. Its catalog declares names, descriptions, setup and resolved auth
schemas for consumers, including agents.

The package owns provider transport, protocol validation, explicit named
requests, safe credential probes and provider error/receipt facts. The caller
can supply transport clients, rate buckets, output directories and authorized
native sessions. StackOS owns budgets, admission policy, credential lifecycle,
safe refs, artifacts, usage recording and audit. Add a host action adapter only
for that host behavior; use the shared package bridge for native data calls.

OAuth lifecycle does not belong in the connector. Add the provider's trusted
protocol data to the central OAuth contract and set `interactive: true` only
when start, fixed callback, exchange, and renewal are implemented. The core
owns state, callback safety, encrypted token storage, refresh/client-credentials
acquisition, concurrency, and action scope enforcement. Add dedicated provider
code only for a real protocol variant, not to duplicate the generic flow.

Keep auth classification semantic. An OAuth client id/secret pair is not an API
key; a username plus application password is not an API key; and a provider
with OAuth plus an API-token alternative should declare both methods rather
than collapsing them into one label.

Agents should pass provider/account references, not secrets.

If an action schema needs a sensitive string that belongs to the target tenant
or request rather than provider authentication, keep it as a normal string
field. Agents store the value with `secret.set` and pass the exact
`{"$secret_ref":"secret_..."}` marker at that field. Do not model secondary
provider credentials or add provider-specific vault plumbing. The shared action
runtime projects the marker for validation, materializes it at dispatch, and
redacts exact resolved values from controlled outputs. Connectors must not log
or deliberately echo materialized input.

Provider setup metadata is required for every provider, including local,
custom, and placeholder providers. The resolved manifest exposes it in
`config.setup`. For a catalog reference keep native setup in the connector
package and add only authorized local or callback fields in the host overlay.
Avoid duplicating setup prose across actions or workflow docs.
Agents use this one object to answer "where do I connect this in StackOS?",
"where do I register?", "where do I get the API key?", and "what official docs
or fallback URL should I open?"

Required setup fields:

- `credential_label`
- `setup_note`
- `verified_at`
- at least one official URL such as `homepage_url`, `signup_url`,
  `console_url`, `credential_url`, `billing_url`, `docs_url`, or `fallback_url`
  when the provider is external
- `fallback_reason` when the exact API-key, billing, or registration URL is
  not public or provider/account specific
- `url_confidence` entries with `verified` or `directional` for non-obvious
  deep links

## Add An Action

CFOBooth is a native catalog composition: `cfobooth.catalog.sync` performs one
complete export, validates all descriptors in the companion package, and projects
its declarations into the shared generated-action inventory. Public
`cfobooth.api.*` refs are stable operation-ID hashes; discover their names and
schemas through the standard action catalog. Execution uses the stored native
descriptor through `PackageActionConnector`, with no catalog fetch per call.
Full synchronization retires missing entries while `operation_ids` or `limit`
preserves unseen entries. Catalog hashes and local manifest hashes are separate,
so an unchanged export can repair a changed local projection.

Inventory scope includes project, credential ref, normalized configured URL,
verified user, organization and key ID. Replacement or disconnect retires the
old scope, and late catalogs cannot restore it. Provider context cannot supply
URL/header/scope overrides; current server authority still applies on every
request. Local protocol fixtures qualify host composition; final integration
must separately verify the actual CFOBooth emitted catalog and issued keys.

For a manifest-defined action, match the [provider contract](../plugins/media-buying/plugin.yaml)
and validate the nested input as well as the outer shape.

```yaml
actions:
  - key: meta.campaign.create
    name: Create Meta Campaign
    provider: meta-ads
    capability: campaign-management
    risk_level: write
    input_schema:
      type: object
      additionalProperties: false
      required: [account_ref, campaign]
      properties:
        account_ref: { type: string }
        campaign:
          type: object
          additionalProperties: true
          required: [name, objective, special_ad_categories]
          properties:
            name: { type: string }
            objective: { type: string }
            status: { type: string }
            special_ad_categories: { type: array, items: { type: string } }
    output_schema:
      type: object
    config:
      schema_version: stackos.action.v1
      connector: meta-ads
      operation: campaign.create
      requires_credential: true
      required_scopes: [ads_management]
```

The action validates shape and executes the requested operation. The agent
decides campaign intent, structure, budget strategy, and variants before calling
the action. For OAuth-backed actions, `required_scopes` is checked by the shared
credential resolver before the connector is called.

For a GraphQL provider, do not expose a raw query action. Use the Linear plugin
as the fixed-document reference:

- pin a dated introspection snapshot and its checksum;
- define an exhaustive allowed/excluded root policy;
- store one reviewed document per action in the connector package's provider
  `assets/graphql/` directory;
- make public input schemas strict and construct provider filters/inputs in the
  connector;
- keep one native action/document/root table that host manifest config must
  match but cannot override; enforce StackOS scopes in the host;
- validate all variables, arguments, enums, and projections against the pinned
  schema and reject deprecated selections;
- convert reusable provider ids into account-bound opaque refs;
- disable automatic mutation retries and preserve ambiguous outcomes;
- update the provider contract ledger, connector matrix, UI presentation, MCP
  visibility/grant tests, and run-plan audit tests in the same change.

Runtime introspection, caller-selected roots, caller-selected field sets, raw
provider ids, and provider-specific direct MCP tools are outside this pattern.

For user-owned HTTP/Webhook tools, use the generic daemon connector instead of
adding core code:

```yaml
config:
  schema_version: stackos.action.v1
  connector: http
  operation: request
  requires_credential: true
  http:
    method: POST
    url: https://internal.example/tools/campaigns
    auth: { type: bearer }
    request_mode: json
    response_mode: json
```

The endpoint remains static configuration. The action's `input_schema` defines
the explicit input body the agent may pass, and the daemon injects the provider
credential.

## Add A Resource

Resources define durable plugin-owned records:

```yaml
resources:
  - key: campaign
    name: Campaign
    description: External or local campaign metadata.
    schema:
      type: object
      additionalProperties: true
```

Prefer generic resource rendering unless the domain truly needs a specialized
editor.

## Add A Workflow Template

Add a workflow under `plugins/<slug>/workflows/` with a unique template key.
This planning example reads project runs and proposes a plan. It grants
no provider actions. For the shipping workflow, use the
[campaign launch template](../plugins/media-buying/workflows/campaign-launch.yaml)
and review its [context limitation](./workflow-templates.md#context-requirements).

```yaml
schema_version: stackos.workflow-template.v1
key: media-buying.example-launch-plan
name: Example Launch Plan
version: 0.1.0
domain: media-buying
inputs:
  - key: goal
    type: string
    required: true
context_requirements:
  - id: recent_project_runs
    source: runs
    fields: [kind, status, last_step, ended_at]
    max_items: 10
steps:
  - id: inspect-context
    title: Inspect Context
    context_refs: [recent_project_runs]
    instructions:
      - Review the campaign goal and flag recent failed runs for investigation.
  - id: propose-plan
    title: Propose Launch Plan
    depends_on: [inspect-context]
    instructions:
      - Propose channels, structure, budget, assets, and required approvals.
      - Record the proposal and any blocked work in the launch summary.
    output_refs: [launch_summary]
outputs:
  - key: launch_summary
    type: object
```

Templates define reusable constraints. In a template that executes actions,
declare the exact action refs, grants and required approvals. The agent must
validate each concrete action, observe [run-plan grants](./run-plans.md#grants)
and approvals, and record completed actions and any blocked work.

## Add A Callable Operation

Define an [OperationSpec](../stackos/operations/spec.py) and register it once
through [`build_operation_registry`](../stackos/operations/registry.py).
Adapters expose only the enabled MCP, REST, CLI and UI catalog surfaces.
Check [response modes](./operations.md#response-modes) against the
[response shaper](../stackos/operations/responses.py). Compact results must
retain the IDs, refs, counts, warnings, grant hints and safe next actions needed
by the caller. Keep repair details on errors. Verify [registry visibility](../tests/unit/test_operations_registry.py)
and [entrypoint parity](./integration-testing.md#entrypoint-parity).

An operation change should define or update:

- input/output models
- handler and repository invariant
- mutating/read-only classification
- surface policy for MCP, REST, CLI, and UI docs
- grant policy and no-secret behavior
- examples and agent-facing guidance
- tests for visibility, grants, validation, and audit
- generated UI API types when REST/resource routes change
- documentation
- the packaged `stackos:stackos` skill only when the global agent entrypoint
  changes. Keep that skill short and pointer-based, then reinstall the managed
  mirrors with `stackos install --skills-only` or `make install-skills-codex`
  / `make install-skills-claude`.

Direct MCP tools are only for generic StackOS primitives. Provider/vendor
operations should be plugin actions executed through `action.run` for one
explicit direct action or `action.execute` inside a granted run-plan step. If a
provider needs a new callable operation, add the provider manifest entry, action
manifest, connector, grant tests, integration-contract docs, and operation
visibility together.

## Add UI

Start with generic renderers:

- plugin catalog row
- resource table/detail
- artifact preview
- workflow template detail
- run-plan step renderer
- action call history

Specialized UI is acceptable only when the generic renderer cannot support the
workflow without harming operator accuracy or speed.

## Add Tests

Minimum useful coverage:

- manifest validation
- provider/auth no-secret behavior
- action validation and execution wrapper
- workflow template parsing
- run-plan creation and step recording
- MCP direct/hidden surface expectations
- UI rendering for plugin/resource/template/run-plan objects
