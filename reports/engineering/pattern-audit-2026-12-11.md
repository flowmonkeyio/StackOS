# Engineering pattern audit · 11 December 2026

The [native bundle](../../stackos/db/bundled_patterns.json) is the only source for the shipped articles. This report records the reasoning and the examples inspected for version `2026-12-11-engineering-foundation-3`. No product code in the reference applications was changed.

## Scope and disposition

The comparison used the engineering handoff and project guides, the Revtrix working tree based on `a6dbac7e` and the StackOS working tree based on `e8785edf`. Both checkouts had local changes. Source observations below describe the inspected files. Paths in each column are relative to that checkout. In the Revtrix column, `API` means `apps/admin-api/src` and `E2E` means `apps/admin-api-e2e/src`.

The eight original engineering keys now resolve to replacements under their original bundled IDs. The separate delivery analysis entry keeps its identity and approval semantics. Five additional entries cover production boundaries and six separate testing topics that previously lacked their own examples or search paths. The last six are new since the 14-entry draft. No key was renamed or retired. Removing a shipped row would leave the old installation's copy in place. Updating the trusted ID lets startup replace the unedited version while respecting edits, deletion markers and existing user keys.

## Replacements and retained method

| Existing key | Revtrix evidence | StackOS evidence | Change and reason |
| --- | --- | --- | --- |
| `bounded-logging-and-explicit-context` | `API/common/interceptors/admin-request.interceptor.ts` resolves delegation before seeding facts. Handler names and forwarded failure text can drift or disclose details. | `stackos/api/errors.py`, `stackos/logging.py` and `tests/integration/test_routes/test_request_id.py` cover inbound IDs and the actual log sink. | Separate verified identity, delegated scope, attempt, trace and event. A repeated client correlation value cannot prove a unique attempt. Check the serialized outcome and keep audit independent. |
| `canonical-capability-and-persistence-owners` | `admit_public_offer_share_batch` in `supabase/migrations/20261116190000_add_partner_public_sharing_primitives.sql` locks two mutable inputs. | `stackos/operations/dispatcher.py` and `stackos/repositories/patterns.py` separate admission from conditional persistence. | Recheck every input that can invalidate a decision at the write. A version on one row leaves a parent change unprotected. Verify replay through each caller. |
| `shared-contracts-and-local-types` | `API/features/deals/deal.dto.ts` and `deal.dto.spec.ts` distinguish input and output types and reject mixed representations. | `scripts/write-openapi.py` and `tests/unit/test_ui_api_contract.py` check generated operation shapes and routes. | Check input and output separately, including wire values and forbidden fields. Type compatibility alone cannot catch serialization leaks. |
| `linked-agent-ownership-guides` | `AGENTS.md` and `API/features/offers/AGENTS.md` route by responsibility, including plain-path references. | `AGENTS.md` and `stackos/repositories/AGENTS.md` link owners and focused regressions. | Separate host precedence, ancestor scope and conditional peer impact. Verify navigation from both ends. An inline Markdown checker cannot validate a different routing syntax. |
| `semantic-tokens-and-neutral-components` | `apps/admin/app/components/fx/useFxFieldContext.ts` and `FxFieldSelect.mounted.spec.ts` exercise field association. | `ui/src/components/ui/UiFormField.vue` computes the help ID even when an error suppresses the help node. `UiInput.vue` consumes this value. | Require every described ID to resolve through help, error and recovery. This is a source-level UI finding left outside the catalog change. |
| `truthful-loading-with-content-continuity` | `apps/admin/app/composables/useListPage.ts`, its spec and `apps/admin/app/utils/latest-request-lifecycle.ts` cover request invalidation and filter changes. | `ui/src/lib/sourcePager.ts` and `ui/src/stores/librarySources.spec.ts` exercise overlapping pages, retained rows and independent retries. | Separate URL, draft and accepted state. Scope success, failure and cleanup to the current request. Test a late error after a scope change and retry only the failed source. |
| `typed-builders-and-composable-test-fixtures` | `libs/test-utils/src/lib/base-test-helper.ts` clears tracking state. `E2E/utils/helpers/runtime-data-cleanup.helpers.ts` distinguishes omitted scope from an empty set. | `tests/helpers/prepared_app.py` and `tests/unit/test_sqlite_schema_fixture.py` exercise isolated snapshots, commits and DDL. | Separate values, case resources and probes. Verify removal or explicit transfer of ownership. Prove a live peer survives cleanup and a second database remains isolated. |
| `layered-proof-and-independent-oracles` | `E2E/edge-worker/edge-sync-cascade.e2e-spec.ts` compares source and projected observations. Requests that themselves generate effects need separate accounting. | `tests/integration/test_mcp/test_mcp_bridge_agent_path.py` compares source, persistent rows and public adapters. Its CLI transport is substituted. | Make the regression fail at the intended assertion. State the exercised layer and retained state across recovery. Move browser mechanics and polling algorithms to their specific entries. |
| `self-improving-automated-delivery` | `docs/evidence/notification-state-lock-exhaustion-2026-09-16.md` separates a documented failure from a later restart of uncertain cause. | `tests/integration/test_repositories/test_task_delivery.py` distinguishes accepted candidate evidence from assignment-specific history. | Illustrate comparable cohorts, unknown causes and overlap-safe time accounting. No changes to workflow selection, permissions, steps or presets. |

## Additional production boundaries

| New key | Revtrix evidence | StackOS evidence | Decision |
| --- | --- | --- | --- |
| `module-boundaries-and-file-budgets` | `API/features/offers/offer-duplicate-orchestrator.service.ts` settles selected sections and attempts ordered cleanup. | `stackos/repositories/AGENTS.md` and `stackos/repositories/patterns.py` identify the store and public entry. | Describe import direction, measurable review budgets and extraction under a stable API. Distinguish a transaction from compensation that can itself fail. |
| `bounded-data-access-and-batching` | `libs/db/src/lib/postgres-session.service.ts` drains in-flight work. `supabase/migrations/20260916170000_bound_communication_state_materializer_lock.sql` checks the lease again after waiting. | `PatternRepository.list` in `stackos/repositories/patterns.py` returns summaries while filters can still search full bodies. | Bound pool occupancy, checkout, active work, lock growth, parent keys and child rows independently. A small response or single statement can hide expensive work. |
| `durable-effects-and-projection-recovery` | `API/features/edge-sync/d1-dirty-intent-publisher-worker.service.ts` and `libs/comms/src/lib/d1/d1-statement-builder.ts` separate publication and destination version checks. | `stackos/actions/durable_dispatcher.py` rechecks claims after preparation. | Use occurrence and destination identities, recheck before dispatch and fence late acknowledgements and old projection writes. A lease alone cannot suppress duplicate remote effects. |
| `configuration-and-compatible-migrations` | `deploy/scripts/operations/rehearse-prod-migrations-local.sh` captures a baseline including privileges. | `stackos/db/migrate.py` and `tests/integration/test_repositories/test_pattern_bundles.py` cover schema repair before reads. | Rehearse the actual prior schema, ledger, roles and readers. Check the target before and under the apply lock. A new database with imported data skips the migration. |
| `provider-adapters-and-published-dependencies` | `API/features/account-postbacks/account-postbacks.service.ts` handles a changed destination and provider-specific fields. | `stackos/actions/stripe.py` and `tests/integration/test_repositories/test_stripe_actions.py` model local failure after possible acceptance. | Exercise source and installed releases. Inspect the loaded module after dispatch. Prove the second page persisted after interruption and distinguish uncertain mutations from retriable reads. |

## Six new testing entries

| New key | Revtrix evidence | StackOS evidence | Defect the test should expose |
| --- | --- | --- | --- |
| `shared-behavioral-contract-tests` | `E2E/utils/shared-tests/account-scoping.shared-tests.ts` expects an empty list for the other account. `pagination.shared-tests.ts` checks page metadata. | `tests/helpers/plugin_catalog.py` supplies shared assertions to the MCP and HTTP consumers. | An always-empty peer or repeated page can pass a weak assertion. Seed both actors and compare the exact ordered results through each binding. |
| `browser-actions-and-observable-outcomes` | `apps/admin-e2e/src/flows/partner-public-sharing.spec.ts` holds a submission through pending and conflict. | `ui/playwright/e2e/agent-defaults.spec.ts` separates save, readback and switching scopes from an injected failure. | A success banner can hide a duplicate save. Check starts, focus, recovery and independent persistence through a real consumer. |
| `test-layout-and-runner-lifecycle` | `scripts/run-admin-api-e2e.mjs` translates exact selectors to path patterns. `libs/db/jest.integration.config.cts` has a distinct collection target. | `tests/helpers/prepared_app.py` and `tests/integration/test_repositories/test_catalog_fixture.py` distinguish prepared databases and cold bootstrap. | A preview can succeed while a target is missed or broadened. Test collection, execution, static checks, nonzero exit and ownership of prepared services separately. |
| `deterministic-time-and-async-tests` | `E2E/utils/helpers/edge.helpers.ts` can return early on an unhealthy sample without resetting its counter. `apps/edge-worker/test/handlers/tracking-queue.test.ts` uses deferred responses. | `tests/helpers/integration_clock.py` and `tests/unit/test_integration_clock.py` isolate clock substitutions. | Reset a streak on every miss. Bound individual reads and the whole wait. Test a serial batch separately from concurrent invocations. |
| `test-doubles-and-captured-effects` | `apps/edge-worker/test/handlers/tracking-queue.test.ts` controls individual delivery results. | `stackos/actions/mock_provider.py` and `tests/integration/test_routes/test_cli_mock_provider.py` run a simulated provider through the local app. | A call count cannot prove acceptance. Script a lost reply after acceptance and check scoped receipts, content and redelivery. |
| `performance-and-load-testing` | `docs/evidence/admin-table-page-size-performance-2026-08-14.md` records a historical 500-row request clamped internally to 100. | `tests/integration/test_routes/test_timeline_stream_performance.py` holds reads, exercises cancellation and compares two history sizes. | Check exact rows before comparing elapsed time. Force saturation, then check independent progress, cancellations, drain and lease release. |

## Verification boundaries

The package owns each definition through `stackos.engineering.<key>`. All 20 passed the same structural, related-key, rendering and adapter readback checks. The executable examples exercise specific claims. Pseudocode remains illustrative. Existing projects still decide which recommendations to adopt.

| Check | Result |
| --- | --- |
| Catalog, upgrade, recovery, package layouts, operations and preset compatibility | 62 passed |
| MCP pattern selection including a fresh project, route changes and CLI/HTTP parity | 13 passed |
| StackOS request logging, clock isolation, scoped database fixtures, mock provider and stream workload | 39 passed |
| UI API schema and two dispatcher and connector failure regressions | 8 passed |
| StackOS app and catalog UI, plus library paging and request validity | 14 and 16 passed |
| Browser fixture and offline diagram rendering from the installed wheel | 2 passed |
| Revtrix service-free runner selection | 4 passed |

The focused rerun commands below exercise the catalog, query routes, packaging and UI. The larger groups above also included adjacent regression tests for the implementations used as examples.

```sh
TPF_LLM_TOOL=codex tpf .venv/bin/pytest -q -n 3 \
  tests/integration/test_repositories/test_engineering_patterns.py \
  tests/integration/test_repositories/test_pattern_bundles.py \
  tests/integration/test_repositories/test_patterns.py \
  tests/integration/test_patterns_setup_merge_migration.py \
  tests/integration/test_install_scripts/test_pipx_wheel_layout.py
TPF_LLM_TOOL=codex tpf .venv/bin/pytest -q -n 0 tests/integration/test_mcp/test_mcp_bridge_agent_path.py -k pattern
cd ui
TPF_LLM_TOOL=codex tpf node_modules/.bin/vitest run src/views/PatternsView.spec.ts src/App.spec.ts
TPF_LLM_TOOL=codex tpf node_modules/.bin/vitest run src/stores/librarySources.spec.ts src/lib/stackos/projectRequestGate.spec.ts
```

- The native package includes the same bytes as the reviewed source. The installed wheel started against disposable databases with fresh state and three prior assets containing 9, 13 and 14 entries. The nine-entry asset matches the original Git blob. For every prior asset, clean upgrade, customized content, deletion markers, a colliding user key, retained workflow extension and a second startup were checked. A customized installation with one deleted entry had 19 visible records as expected.
- The StackOS bridge test created a new project, searched by term and tag, read the returned guide and exercised its checker on a disposable module move. Repository tests resolve related keys, execute trusted examples and check scoped SQL statements. The CLI parity test replaces the network transport. It runs the real CLI command and application.
- The extracted TypeScript compiled in strict mode. The contract and JavaScript state examples ran in Node. Chromium exercised the packaged HTML fixture and rendered 20 Mermaid diagrams. Separate disposable defects demonstrated that the browser control and shared-reader assertions catch duplicate starts and an empty peer.
- Four service-free Revtrix runner contract checks ran. No Revtrix application stack, live provider, managed broker, production load, release or fresh-agent evaluation was run. Historical incident and performance data were inspected as evidence only. The running daemon still exposed the prior nine entries during this audit. No catalog overrides were written.
