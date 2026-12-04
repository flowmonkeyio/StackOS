# StackOS 2.1.50 release verification

Status: Published and independently verified over the ordinary HTTPS release URLs.
Build source: `61f146e6f80f9179e6693115ae7be83935aa7ce1`.
Complete tree: `f0317f1284507eb3e2275288e5a8833b6b77598f`.
Build: `20261204T070511Z`, built at `2026-12-04T07:05:11Z`. Published annotated tag: `v2.1.50`, peeled to the exact build source. The containing Git commit adds only this release evidence; its exact acceptance and push readback are recorded separately in workflow 960.

## Included source and original audit

Included sources are stale native-account recovery (`e8785edf`), task 947 evidence-only recovery (`c83fedf`), shared preset continuity and corrections (`31e0425`), GA grant verification (`ff152133`), Account readiness and repair (`9151c9cd`), and published connector 0.2.10 (`92a9eae9`). Commit `c83fedf` is a later exact capture independently admitted in run 960, not the original task 947 delivery commit. The connector preserves its published baseline, including QuickBooks revocation, and the accepted GA and full-Analytics permission behavior. The committed preparation receipt at `892e19f4` records the source map.

The original cross-project audit preserves its 48-task cohort, 676 tickets, 99 canonical stop transitions across 37 tasks, 11 tasks without canonical stops, and one separate cancellation. Its 833 retained receipts and 193 unsuccessful receipts remain historical evidence. The 99 transitions are not 99 independent defects.

Shared-method applicability covers 69 events through stronger guidance, 15 through preserved recovery (including six now associated with corrected COH-01), 11 through other runtime or project owners, and four intentional stops. These counts do not measure repaired incidents or prevented future stops. COH-01's conflicting workflow instruction, EX-01's interpretation error and INT-01's unintended native discovery in a test fixture were corrected and independently verified. The four-case recovery interpretation passed after one preserved correction. The receipt retains all eight original priority dispositions and ownership limits.

All eight named server tips remain excluded, including workflow 957 lineage regardless of tracker completion. Individual-project adoption and replacement of frozen native sessions remain separate.

## Verification

| Gate | Observed result |
| --- | --- |
| Exact source and dependency | Independent approval; complete tree retained through `73af`, `f0e98323` and merged `61f146e6`. Four host version owners agree on 2.1.50; connector 0.2.10 comes from PyPI. |
| Connector release | Full 2,167-test suite and package gates passed. Actual CI/PyPI artifacts, 460 package files and 74 fresh installed-package regressions were independently verified. Remote `v0.2.10` points to `92a9eae9`. |
| Full host signoff | `make -j1 signoff` exited 0 in 1,040.3 seconds: 9,455 Python tests passed, four declared rejection-control tests skipped, and 1,902 UI tests passed across 179 files. Ruff, formatting of 1,142 files, mypy over 463 files and the production build passed. No unhandled errors were observed; generated UI remained unchanged. |
| Stitched business flows | Five tests passed against installed registry connector 0.2.10: readiness and permissions, rotation and recovery, eligible Accounts, foreign-project denials, MCP grants and audit, and full-Analytics reporting. Local adapters, database, response files and audit records were real; Google HTTP was simulated. |
| Desktop prerequisites | Frozen dependency setup and the complete desktop doctor passed. The existing private API-key route passed live Apple validation. Strict dry-run passed on the final source with pinned signing and the production HTTPS update URL. |
| Canonical signed and notarized build | Exit 0 in 2,516.79 seconds; source remained clean. App submission `2cd8e535-b69a-41b6-91ec-f6e1e4899033` and DMG submission `793693f1-ae50-46c1-85a6-55a59e464755` were accepted. Canonical packaged CLI and browser-launcher checks passed; the DMG was stapled before metadata refresh and alias creation. |
| Independent artifacts | 75 checks and 34 commands passed. App, extracted ZIP and read-only DMG match across 22,416 entries; each includes 723 matching host/UI/plugin files, 11 desktop ASAR files and 463 connector payload/metadata files. Signature, Gatekeeper, staples, isolated runtime and feed checks passed. Two scratch verifier setup failures were corrected and retained; no product or artifact change was needed. |
| Staged publication | All six full ordinary HTTPS downloads matched accepted hashes and sizes: 1,680,070,220 bytes. Upload action 16526 completed six files with no skips or errors. |
| Promotion and final channel | Installer promotion 16527 preceded feed promotion 16528. All six final ordinary HTTPS downloads again matched the same accepted bytes; the normal feed advertises 2.1.50. Four prior versioned 2.1.49 files remain available for rollback. |
| Tag and preservation | Remote annotated tag `v2.1.50` peels to `61f146e6`; GitHub release is public. All 15 post-publication preservation checks passed: original HEAD/index/18 dirty files unchanged, installed 2.1.49 build `20261201T211324Z` unchanged, daemon PID/start unchanged, all eight server tips excluded. |

The full host gate and business proof ran on `73af`. Later merges preserved its entire tree, allowing evidence reuse without duplicate tests. Historical failures, skips and warnings remain recorded; no pass is inferred from an unrelated prior suite.

## Boundary

Publication does not install, replace, restart or launch the currently running application. No installed updater/relaunch, live Google consent/property or GUI acceptance is claimed. Previous versioned artifacts and the prior full feed/installer baseline remain available for rollback.

The machine-readable [receipt](receipt.json) records task/source inclusion, original audit coverage, connector hashes, final build/artifact identities, Apple submissions, action IDs and independent approvals.

Published release: [StackOS 2.1.50](https://github.com/flowmonkeyio/StackOS/releases/tag/v2.1.50). Connector release: [0.2.10](https://github.com/flowmonkeyio/StackOSConnectors/releases/tag/v0.2.10).
