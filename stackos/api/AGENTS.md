# API Agent Notes

Read with the [root guide](../../AGENTS.md),
[operations ownership notes](../operations/AGENTS.md),
[repository ownership notes](../repositories/AGENTS.md),
[server placement map](../../docs/server-placement.md), and
[security contract](../../docs/security.md).

## Responsibility & Ownership Map

`stackos/api/` is the FastAPI HTTP adapter over StackOS operations, repositories,
authentication, file streaming, and webhook ingress:

- [`operations.py`](operations.py) exposes `/api/v1/operations`, forwarding REST
  and CLI operation calls into `OperationDispatcher` without duplicating policy
  or grant checks.
- [`auth.py`](auth.py) owns standalone UI-token bootstrap and server user-auth
  session routes (`/api/v1/auth/*`) with concrete Pydantic response schemas.
- [`auth_providers.py`](auth_providers.py) owns provider account, OAuth callback,
  and project-connection REST routes over `AuthProviderRepository`.
- [`deps.py`](deps.py) and [`project_access.py`](project_access.py) bind per-request
  `ExecutionContext`, `Settings`, `OperationRegistry`, and verified project scope.
- [`files.py`](files.py) owns authenticated project file upload and safe file
  download streaming via `stackos.artifacts.files`.
- [`projects.py`](projects.py), [`plugins.py`](plugins.py),
  [`resources.py`](resources.py), [`runs.py`](runs.py),
  [`run_plans.py`](run_plans.py), [`workflow_templates.py`](workflow_templates.py),
  [`actions.py`](actions.py), [`context.py`](context.py),
  [`desktop.py`](desktop.py), [`health.py`](health.py), and [`meta.py`](meta.py)
  are thin REST read/stream routes over repositories and operations.
- [`slack_ingress.py`](slack_ingress.py) and [`hubspot_ingress.py`](hubspot_ingress.py)
  verify provider signatures and forward normalized ingress into shared
  communication policy.
- [`envelopes.py`](envelopes.py), [`errors.py`](errors.py),
  [`filtering.py`](filtering.py), and [`pagination.py`](pagination.py) own shared
  wire envelopes, error mapping, and cursor pagination contracts.

## Invariants & Non-Goals

- Routes are thin transport adapters: never add route-only business logic, ORM
  queries, or parallel authorization rules that bypass `OperationDispatcher` or
  `project_access.py`.
- Every JSON route must expose concrete Pydantic `response_model` schemas so
  `scripts/write-openapi.py` and `ui/src/api.ts` stay authoritative.
- Never return raw secrets, session cookies, CSRF tokens from other users, or
  unsanitized exception messages in HTTP responses or structured logs.
- Server-mode routes must fail closed without a verified `ExecutionContext` and
  enforce CSRF + `Origin` validation on mutating browser requests.

## Focused Verification

- [`tests/unit/test_auth_route.py`](../../tests/unit/test_auth_route.py)
- [`tests/unit/test_phase_s3_types_and_openapi.py`](../../tests/unit/test_phase_s3_types_and_openapi.py)
- [`tests/integration/test_routes/test_operations_routes.py`](../../tests/integration/test_routes/test_operations_routes.py)
- [`tests/integration/test_routes/test_project_privacy.py`](../../tests/integration/test_routes/test_project_privacy.py)
- [`tests/integration/test_routes/test_private_file_upload.py`](../../tests/integration/test_routes/test_private_file_upload.py)
