# Operations Agent Notes

Read with the [root guide](../../AGENTS.md),
[operations contract](../../docs/operations.md),
[server placement map](../../docs/server-placement.md),
[`ExecutionContext`](../execution_context.py), and
[repository ownership notes](../repositories/AGENTS.md).

## Ownership Map

- [`registry.py`](registry.py) and [`spec.py`](spec.py) own protocol-neutral
  operation declarations (`OperationSpec`), schemas, surface policies, and grant
  policies.
- [`dispatcher.py`](dispatcher.py) owns input validation, server principal and
  project admission (`authorize_operation`), run/step grant checks, dispatcher
  idempotency, response shaping, and the single terminal `operation.dispatch`
  structured log event (`outcome`: `ok | replayed | denied | failed | aborted`).
- [`responses.py`](responses.py) owns compact/raw/ack response shaping after
  canonical raw idempotency storage.
- Adapters in [`../api/operations.py`](../api/operations.py) and
  [`../mcp/dispatcher.py`](../mcp/dispatcher.py) map transport envelopes into
  `OperationDispatcher` and never bypass its ownership or grant checks.

## Invariants

- Register callable behavior once as an `OperationSpec`; never add parallel
  route-only or MCP-only policy paths.
- Carry verified authority through [`ExecutionContext`](../execution_context.py)
  and [`../repositories/project_access.py`](../repositories/project_access.py).
  `system_worker` maintenance contexts are refused by `OperationDispatcher` and
  `authorize_operation`.
- Unhandled handler exceptions must never leak raw `str(exc)` into
  `RepositoryError.data`; surface `{"operation": name, "error_type": type(exc).__name__}`
  and record bounded `error_type` diagnostics server-side.
- Keep logs bounded and secret-free: never log request arguments, credentials,
  cookies, CSRF tokens, or raw exception strings.

## Focused Verification

- [`tests/unit/test_execution_context_and_logging.py`](../../tests/unit/test_execution_context_and_logging.py)
- [`tests/integration/test_routes/test_project_privacy.py`](../../tests/integration/test_routes/test_project_privacy.py)
- [`tests/integration/test_routes/test_private_plugin_activation.py`](../../tests/integration/test_routes/test_private_plugin_activation.py)
- [`tests/integration/test_mcp/test_mcp_ownership.py`](../../tests/integration/test_mcp/test_mcp_ownership.py)

Review affected REST, MCP, CLI, and catalogue callers when changing an
operation schema, grant policy, or dispatcher outcome.
