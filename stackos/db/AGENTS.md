# Database Agent Notes

Read with the [root guide](../../AGENTS.md),
[repository ownership notes](../repositories/AGENTS.md),
[architecture](../../docs/architecture.md), and
[server placement map](../../docs/server-placement.md).

## Responsibility & Ownership Map

`stackos/db/` owns SQLModel table schemas, engine construction, dialect helpers,
and Alembic migrations for both standalone SQLite (WAL) and server PostgreSQL:

- [`connection.py`](connection.py) owns `make_engine`, `make_settings_engine`,
  `database_url`, SQLite WAL/FK PRAGMA hooks, and `stamp_server_engine` (which
  stamps every server engine/session so unbound sessions fail closed).
- [`migrate.py`](migrate.py) and [`migrations/`](migrations/) own Alembic schema
  upgrades across SQLite and PostgreSQL.
- [`models.py`](models.py) re-exports all SQLModel tables partitioned by domain:
  [`model_core.py`](model_core.py), [`model_auth.py`](model_auth.py),
  [`model_browser.py`](model_browser.py), [`model_context.py`](model_context.py),
  [`model_durable_actions.py`](model_durable_actions.py),
  [`model_execution_contexts.py`](model_execution_contexts.py),
  [`model_patterns.py`](model_patterns.py), [`model_provider_refs.py`](model_provider_refs.py),
  [`model_resources.py`](model_resources.py), [`model_runtime.py`](model_runtime.py),
  [`model_secrets.py`](model_secrets.py), [`model_tracker.py`](model_tracker.py),
  [`model_workflows.py`](model_workflows.py), [`model_base.py`](model_base.py),
  and [`model_enums.py`](model_enums.py).
- [`json_expressions.py`](json_expressions.py) owns cross-dialect (SQLite /
  PostgreSQL) JSON query expression builders.
- [`bundled_patterns.json`](bundled_patterns.json) ships package-owned pattern
  recommendations loaded at startup.

## Invariants & Non-Goals

- `stackos/db/` defines durable schema and connection primitives only — keep
  business queries, authorization, and transaction orchestration in
  `stackos/repositories/`.
- Every schema change and JSON query helper must work cleanly on both SQLite
  and PostgreSQL; never rely on SQLite-only SQL in shared code without a
  dialect-aware helper.
- Deleted project IDs must never be reused (preserved by migration
  `0033_project_id_nonreuse`).
- Server engines must always be stamped with `environment_id` via
  `stamp_server_engine`; runtime processes (`process_role == "runtime"`) have no
  application database.

## Focused Verification

- [`tests/unit/test_models.py`](../../tests/unit/test_models.py)
- [`tests/unit/test_database_json.py`](../../tests/unit/test_database_json.py)
- [`tests/unit/test_sqlite_schema_fixture.py`](../../tests/unit/test_sqlite_schema_fixture.py)
- [`tests/integration/test_routes/test_phase_f3_policy_repos_and_pg_scale.py`](../../tests/integration/test_routes/test_phase_f3_policy_repos_and_pg_scale.py)
