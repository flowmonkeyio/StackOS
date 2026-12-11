# Auth Providers Agent Notes

Read with the [root guide](../../AGENTS.md),
[auth providers contract](../../docs/auth-providers.md),
[OAuth provider setup](../../docs/oauth-provider-setup.md),
[security contract](../../docs/security.md), and
[repository ownership notes](../repositories/AGENTS.md).

## Responsibility & Ownership Map

`stackos/auth_providers/` owns the one-brain provider credential, OAuth,
verification, and project-attachment lifecycle:

- [`repository/repository.py`](repository/repository.py) composes
  `AuthProviderRepository` as the single persistence and crypto boundary for
  provider accounts and project connections.
- [`repository/providers.py`](repository/providers.py) and
  [`repository/schema.py`](repository/schema.py) normalize manifest-declared
  auth methods, field definitions, and safe output DTOs (`AccountOut`,
  `AuthProviderOut`, `AuthStatusOut`).
- [`repository/credentials.py`](repository/credentials.py) owns encrypted
  credential storage, editing, rotation, and revocation.
- [`repository/oauth.py`](repository/oauth.py) owns OAuth start/callback state,
  token exchange, refresh locking, and stale-attempt invalidation.
- [`repository/resolution.py`](repository/resolution.py) resolves daemon-held
  credentials inside the daemon process for `action.run` / `action.execute`.
- [`repository/access.py`](repository/access.py) enforces owner/project access
  boundaries for attaching, detaching, and listing accounts.
- [`repository/status.py`](repository/status.py), [`repository/testing.py`](repository/testing.py),
  and [`repository/events.py`](repository/events.py) own readiness summaries,
  credential verification probes, and safe audit events.
- [`repository/telegram.py`](repository/telegram.py) and
  [`repository/telegram_application.py`](repository/telegram_application.py) own
  Telegram TDLib account authorization and app credential coordination.

## Invariants & Non-Goals

- Provider secrets stay encrypted at rest and daemon-held in memory. Never return
  raw tokens, API keys, refresh tokens, or passwords in REST/MCP outputs,
  diagnostic messages, or logs; expose only opaque `credential_ref` values,
  status, scopes, and safe diagnostics.
- Manifests declare auth methods and evidence facts; this package owns lifecycle
  and readiness; connectors apply saved transport only.
- Do not create provider `Connection` rows for authorized tenant/customer action
  payload strings — those belong in `secret.set` (`$secret_ref`).

## Focused Verification

- [`tests/unit/test_account_crypto.py`](../../tests/unit/test_account_crypto.py)
- [`tests/unit/test_auth_catalog_normalization.py`](../../tests/unit/test_auth_catalog_normalization.py)
- [`tests/integration/test_repositories/test_auth_providers.py`](../../tests/integration/test_repositories/test_auth_providers.py)
- [`tests/integration/test_repositories/test_account_ownership.py`](../../tests/integration/test_repositories/test_account_ownership.py)
- [`tests/integration/test_routes/test_auth_provider_routes.py`](../../tests/integration/test_routes/test_auth_provider_routes.py)
- [`tests/integration/test_routes/test_private_accounts.py`](../../tests/integration/test_routes/test_private_accounts.py)
