# Local Runtime Agent Notes

Read with the [root guide](../../AGENTS.md),
[operations contract](../../docs/operations.md),
[server placement map](../../docs/server-placement.md),
[`ExecutionContext`](../execution_context.py),
[operations ownership notes](../operations/AGENTS.md),
[repository ownership notes](../repositories/AGENTS.md), and
[task delivery ownership notes](../delivery/AGENTS.md).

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
- [`server_session.py`](server_session.py) owns `ServerSession`, `NativeSession`,
  `DownloadedFile`, catalogue argument validators, and controlled upstream error
  mapping (preserving `401`/`403`/`404`/`422`/`429` structured middleware codes
  such as `project_access_denied`, `owner_boundary_required`, `csrf_failed`,
  `origin_failed`, `runtime_scope_denied`, `password_reset_required`, and
  `ambiguous_identifier`, and sharing active-content download sanitization from
  [`../artifacts/files.py`](../artifacts/files.py)). [`../cli/server_session.py`](../cli/server_session.py)
  is a compatibility alias only so `local_runtime` never depends on `stackos.cli`.
- [`catalogue.py`](catalogue.py) owns the finite same-origin Desktop Catalogue
  adapter over [`server_session.py`](server_session.py).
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
  `local_runtime.worker.retired`, `local_runtime.worker.fenced`,
  `local_runtime.supervisor.fenced`, `local_runtime.invocation.started`,
  `local_runtime.invocation.completed`, `local_runtime.invocation.failed`,
  `local_runtime.connection.authorized`, `local_runtime.connection.revoked`,
  `local_runtime.connection.reconciled`, `local_runtime.exchange.offered`,
  `local_runtime.exchange.dispatched`, `local_runtime.exchange.reported`,
  `local_runtime.exchange.uncertain`) using safe identifiers and `error_type`
  only — never credentials, local secrets, or raw exception messages.
- Forward only validated, non-secret correlation headers (`X-Request-Id` /
  `X-Trace-Id`) upstream through `ServerSession`; never weaken catalogue
  response header scrubbing (`X-Content-Type-Options: nosniff`,
  `Content-Security-Policy: sandbox`, `Referrer-Policy: no-referrer`) or session
  fencing. Persist private local files (`client-session.json`, runtime PID
  metadata, tokens) atomically with mode `0600` via
  [`../security_files.py`](../security_files.py).

## Focused Verification

- [`tests/unit/test_execution_context_and_logging.py`](../../tests/unit/test_execution_context_and_logging.py)
- [`tests/unit/test_local_runtime_connection.py`](../../tests/unit/test_local_runtime_connection.py)
- [`tests/unit/test_local_runtime_source.py`](../../tests/unit/test_local_runtime_source.py)
- [`tests/unit/test_runtime_catalogue.py`](../../tests/unit/test_runtime_catalogue.py)
- [`tests/integration/test_routes/test_connected_delivery.py`](../../tests/integration/test_routes/test_connected_delivery.py)

Update affected server `localRuntime.*` operations, `ServerSession`, and
runtime tests together when changing transport headers or worker fencing.
