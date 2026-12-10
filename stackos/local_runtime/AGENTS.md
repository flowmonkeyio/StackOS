# Local Runtime Agent Notes

Read with the [root guide](../../AGENTS.md),
[operations contract](../../docs/operations.md),
[server placement map](../../docs/server-placement.md),
[`ExecutionContext`](../execution_context.py),
[operations ownership notes](../operations/AGENTS.md), and
[repository ownership notes](../repositories/AGENTS.md).

## Ownership Map

- [`connection.py`](connection.py) owns `LocalConnectionStore` (`connection.json`
  binding custody), exact binding verification, and outbound `localRuntime.*`
  HTTP transport (`_call`, propagating active `request_id_var` as
  `X-Request-Id` / `X-Trace-Id`).
- [`worker.py`](worker.py) owns `OutboundWorker.exchange_once`: binding-pinned
  poll, native invocation handoff, stop-presence relay, and report delivery
  under a per-exchange `ExecutionContext.for_system(..., process_role="runtime",
  purpose="outbound_worker", surface="worker")` so runtime and server logs share
  one `trace_id`.
- [`service.py`](service.py) owns the local execution service FastAPI lifespan
  (`configure_logging`, availability forwarding, and `consume_invocations`
  worker supervision).
- [`catalogue.py`](catalogue.py) owns the finite same-origin Desktop Catalogue
  adapter over [`../cli/server_session.py`](../cli/server_session.py).
- [`exchange.py`](exchange.py), [`native.py`](native.py), [`source.py`](source.py),
  and [`browser.py`](browser.py) own server-side in-memory invocation handoff,
  native harness launch guards, source validation, and local browser bridging.

## Invariants

- The runtime process has no application database and no workflow scheduler;
  durable state stays on the selected server.
- Uncertainty and authorization/binding failures fence the worker without
  auto-restarting, killing an unconfirmed native process, or replaying a launch
  for the same `connection_id`.
- Emit bounded structured events (`local_runtime.started`,
  `local_runtime.stopped`, `local_runtime.worker.started`,
  `local_runtime.worker.fenced`, `local_runtime.supervisor.fenced`,
  `local_runtime.invocation.launched`, `local_runtime.invocation.reported`,
  `local_runtime.invocation.failed`) using safe identifiers and `error_type`
  only — never credentials, local secrets, or raw exception messages.
- Forward only validated, non-secret correlation headers (`X-Request-Id` /
  `X-Trace-Id`) upstream through `ServerSession`; never weaken catalogue
  response header scrubbing or session fencing.

## Focused Verification

- [`tests/unit/test_execution_context_and_logging.py`](../../tests/unit/test_execution_context_and_logging.py)
- [`tests/unit/test_local_runtime_connection.py`](../../tests/unit/test_local_runtime_connection.py)
- [`tests/unit/test_local_runtime_source.py`](../../tests/unit/test_local_runtime_source.py)
- [`tests/unit/test_runtime_catalogue.py`](../../tests/unit/test_runtime_catalogue.py)
- [`tests/integration/test_routes/test_connected_delivery.py`](../../tests/integration/test_routes/test_connected_delivery.py)

Update affected server `localRuntime.*` operations, `ServerSession`, and
runtime tests together when changing transport headers or worker fencing.
