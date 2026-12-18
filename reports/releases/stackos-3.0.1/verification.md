# StackOS 3.0.1 for Mac

[StackOS 3.0.1](https://github.com/flowmonkeyio/StackOS/releases/tag/v3.0.1) is available for Apple silicon Macs running macOS 14 or later. The [signed disk image](https://stackos.flowmonkey.io/StackOS/stackos-3.0.1-mac-arm64.dmg), [update feed](https://stackos.flowmonkey.io/StackOS/latest-mac.yml) and [release receipt](receipt.json) identify the release. Published on December 18, 2026 UTC.

## Source and independent review

Plan 1225 supplied managed Chromium session health, CLI permission diagnostics and startup guidance. Plan 1227 supplied read-only previews, dependency and workflow checks, clearer recovery instructions, proposed tool grants and missing-source diagnostics. During review, a workflow attachment case failed. Commit `df66d8be` corrected it and passed re-review.

Plan 1228, run 1212, used an isolated checkout. The release coordinator verified all seven source commits through `30172dc1`. The four release version fields were the only changes in `0635ab43eb424e075e5d88f3c06ebd5d24f9b96f`, the commit behind the annotated tag `v3.0.1`. An independent reviewer approved the version update and the signed files before upload. Uncommitted work and unrelated branches were excluded.

## Verification

- `make -j1 signoff` passed with 9,982 Python tests, four conditional Trackbooth skips, 2,482 UI tests across 196 files, and successful lint, format, type and production build checks. All 93 console assets reproduced exactly. Desktop Doctor and all 42 Chromium scenarios passed.
- The strict Apple preflight, configuration dry run and signed build used the repository release wrapper. Apple accepted the app and disk image for build `20261218T002013Z`. The built app, ZIP app, mounted app and disk image passed Developer ID signature, Gatekeeper and stapled-ticket checks. Each app matched 744 StackOS files and 11 desktop source files. The two blockmaps reproduced exactly.
- With the packaged CLI, three single-ticket previews left the tracker revision and ticket set unchanged. A missing prerequisite was reported. The subsequent explicit create retained its valid prerequisite. A separate packaged Chromium test preserved two tabs across a disposable daemon restart and recovered the test profile after closing and reopening it.
- The 3.0.0 installer contained the same update controller and updater modules. An isolated Electron test reporting version 3.0.0 used the packaged console to download the exact 3.0.1 ZIP through both loopback and the public feed. A missing feed produced a readable error with no changes to the disposable database, authentication file or encryption seed. Both test runs logged the same Electron sandbox warning seen during the 3.0.0 release. Each reached the install prompt with the correct ZIP checksum.

## Publication and recovery

Directory check 19527 found no collisions. Upload 19528 staged the six files. Full HTTPS reads verified the staged files and the unchanged 3.0.0 feed and installer. Action 19529 promoted the installer. Its download matched the signed disk image while the feed still offered 3.0.0. Action 19530 then promoted the feed. All six final downloads matched their SHA-256 values, and the four versioned 3.0.0 URLs returned HTTP 200 with the original sizes.

The running local application was left in place. The update test stopped at the install prompt. Installation over the running app, relaunch and post-upgrade checks require a separately authorized window.

To withdraw the update under release authority, verify the saved 3.0.0 feed and installer against the [3.0.0 receipt](../stackos-3.0.0/receipt.json). Restore the previous feed and stable installer, then verify both public hashes. This stops new offers. Machines that already upgraded require separate recovery.
