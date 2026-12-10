# StackOS 2.1.51 verification

**Published.** Exact reviewed artifacts are available through the stable installer and updater feed. The [GitHub release v2.1.51](https://github.com/flowmonkeyio/StackOS/releases/tag/v2.1.51) records the release and links to the installer.

The operator decided **“Publish; preserve the stopped task.”** Constraint revision 2 supersedes only original R4 active-work continuation as a release blocker. Failed workflow-1005, its native session/history and recovery warning remain preserved. No requeue, reopen, maintenance replay or permission change was authorized or performed.

- Release owner: project 1, workflow-1006, run plan 1006/run 989. Publication run plan 1007/run 990 completed.
- Build source: `a52177fc79db0bff97e092bf97fced1d272ff0e7`; accepted base: `258c9a7c097c39300feec06137759dc4b6762cd6`.
- [PR 33](https://github.com/flowmonkeyio/StackOS/pull/33) merged as `c56a1f929c9c2a4b70ce740ca4f2daf522c01ac5`; both commits have tree `25199da87ca09c371e64ef420ada5424c59bfd7e`.
- Remote annotated tag `1784da5f119fbf617a80d1ad11fd405702f8e2b7` peels to the build source. GitHub release `RE_kwDOSZsW0s4cYsNe` was published at `2026-12-10T05:57:02Z`, neither draft nor prerelease.
- Excluded and preserved: primary checkout `e8785edf70c52dbcf3475d4420753ced10910fed` with 31 dirty paths, and server branch `b18ce44`. Private snapshot contents are not reproduced.

Independent version review approved four metadata substitutions. Full signoff exited 0: **9,736 Python passed, 4 skipped, 2,091 warnings; 1,906 UI passed across 179 files**. Skips are the maintained pinned-package rejection control at `test_trackbooth_schema_shapes.py:146`. Complete desktop checks and live Apple notary preflight exited 0.

Signed/notarized build exited 0: build ID `20261210T045249Z`, built at `2026-12-10T04:52:49Z`. Apple accepted app submission `7c929869-3beb-43f7-b8eb-3f0930eeb8ba` and DMG submission `7c94a907-7c55-44fc-8fcf-40a63a9f6dcb`. Independent review matched 726 source files in each staged/ZIP/DMG app and passed all 16 Apple checks through normal approved host access. Initial sandbox-limited failures remain retained.

Upload action 17407 completed 6/6 files (1,680,090,795 bytes); staged HTTPS verification passed. Installer promotion 17408 succeeded once and passed HTTPS verification with the feed still unchanged. Feed promotion 17409 succeeded at 05:53:27 UTC. Final HTTPS verification passed at `2026-12-10T05:56:17.987308+00:00`: all six public hashes matched and previous versioned artifacts remained HTTP 200. The initial installer-verification sandbox DNS/curl6 failure is retained; the unchanged verifier passed with approved network without repeating the provider action.

ZIP SHA256: `a408f59064742582875f8a96d13b546351813ecd71a08a540716aaef9577099b`. Versioned/latest DMG SHA256: `8aa797942b0aa190da43b8b57aa478a3d4f75352b822a1e7f2e16fce93e6f2dc`. The receipt contains all six artifact sizes/hashes.

Installed `/Applications/StackOS.app` matches the reviewed DMG/build and 726 source files; deep signature verification passed. Manual reopen changed PID 47487→65314 while retaining its prepared install key. Health reports 2.1.51, database OK and scheduler running; managed-upgrade doctor exited 0. Build-info SHA256: `68c30824b1a65aa6f223aa1f94d552bfaea52648e5d8855a2f49ec88377e7c3b`.

Strict initial/final preservation comparisons remain **failed** for two Telegram config-hash/update-time changes. Independent reconciliation proves captured auth references/identities, backing lifecycle rows, scopes, accounts, connections, seed/token, activation selections, primary checkout, 14 inactive tasks and 102 protected tickets unchanged. Both Telegram accounts retain stored connected state. Startup persistence explains timestamp churn; exact config-field deltas and encrypted credential bytes were not proved unchanged.

**Original R4 remains unmet.** Upgrade `upgrade-75644c097aae4c988acc12e5652cbaa5` installed the exact target and resumed the retained session, but workflow-1005/verify-delivery attempt 1 failed with missing Antigravity `structured_output` immediately after a native denial of an unsandboxed Docker listing. Named status is `continued`, `fenced=false`, **`recovery_required=true`**. Earlier false recovery status is superseded history; “settled” describes invocation lifetime, not successful business verification.

Main accepted amended installed release-scope proof; the operator directed publication with the stop preserved. The original controller retains future recovery ownership. Timing and unchanged inspected source paths support the permission/reporting explanation without excluding every runtime/environment cause.

The paired [receipt](./receipt.json) records exact observations, the scope amendment and SHA256 references to decisive local evidence. Local paths are retained audit references, not portable hosted proof. No failed historical observation is recast as a passed current continuation check.
