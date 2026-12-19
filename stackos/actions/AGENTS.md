# Action Connector Agent Notes

Follow the [repository instructions](../../AGENTS.md). For provider transport
changes, also check the [integration rules](../integrations/AGENTS.md).

Action connectors are StackOS' provider execution adapters. They must stay
decision-free.

## Expectations

- Read [`../../docs/action-executor.md`](../../docs/action-executor.md),
  [`../../docs/operations.md`](../../docs/operations.md), and the relevant
  provider contract notes in
  [`../../docs/integration-contracts/`](../../docs/integration-contracts/)
  before adding executable network behavior.
- Check the [connector registry](./__init__.py) first. Keep one native
  provider connector per file. Package-backed actions share the
  [package bridge](./package_bridge.py). Keep their transport in the package.
- Validate the exact provider/action input contract before any network call.
- Resolve credentials only through `ActionConnectorRequest.credential`.
- Never return, log, or store secret payload values in agent-visible output.
- Use safe refs from credential config for account, tenant, workspace, manager,
  or field mapping selection.
- Reject provider/documentation-invalid parameter combinations instead of
  translating them silently.
- If a provider operation is async submit-only, expose it only when a matching
  status/read action and output artifact contract exist. Otherwise keep the
  action manifest deferred.
- Add official documentation links in module comments for every provider action
  family that sends network requests.
- Do not make a connector agent-callable by itself. It becomes executable only
  through a plugin action manifest, operation/action visibility, run-plan
  grants, and tests.

## Large Provider Modules

When one provider grows beyond a cohesive connector file, keep its registered
connector class and established imports in the provider's public module. Split
only decision-free supporting responsibilities, using provider-prefixed sibling
modules with explicit ownership:

- bundled assets and live-catalog projection;
- pure action/schema and validation builders;
- generated inventory persistence and retirement lifecycle;
- payload serialization and response parsing.

Do not introduce a generic provider framework merely to reduce line count, and
do not move HTTP execution, credential resolution, or provider decisions into
the helpers. Partition integration tests by the same provider behaviors (for
example catalog, inventory, and execution), with a non-collected support module
for shared fixtures. Preserve public imports and any intentional monkeypatch
surface through the provider module, and verify the old import paths in focused
tests.

## Test Checklist

Use the provider fixtures under [integration tests](../../tests/integration/test_integrations/)
and the [entrypoint parity cases](../../docs/integration-testing.md#entrypoint-parity).
Exercise both direct `action.run` and granted `action.execute` where supported.

- Validation rejects missing required fields and invalid provider enums/limits.
- Execution sends the documented method, URL, headers, query params, and body.
- Secret values are absent from action output and audit JSON.
- Credential status and run-plan grants are enforced through the repository
  path, not bypassed inside a connector.
- Budget behavior is honest: use actual provider costs/headers where available,
  or disable StackOS budget enforcement until unit mapping exists.
- Operation visibility and CLI/MCP/REST examples match the registered operation
  spec, not a hand-written duplicate contract.
