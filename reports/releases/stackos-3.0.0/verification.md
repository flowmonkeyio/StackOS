# StackOS 3.0.0 for Mac

The [stable GitHub release](https://github.com/flowmonkeyio/StackOS/releases/tag/v3.0.0), [Apple silicon installer](https://stackos.flowmonkey.io/StackOS/stackos-3.0.0-mac-arm64.dmg) and [updater feed](https://stackos.flowmonkey.io/StackOS/latest-mac.yml) went live on December 17, 2026 UTC. The [machine-readable receipt](receipt.json) records source, checksums, Apple submission IDs and publication checks. This release requires macOS 14 or later on Apple silicon.

## Source and signed build

Plans 1189 and 1208 supplied the console and desktop redesign. Plan 1214, run 1198, integrated those changes and the reviewed release correction. The annotated tag `v3.0.0` resolves to `c40be51aece96c6cf6f9ff1de3e4a27a8aad899d`. The release used a clean detached checkout. Uncommitted work, the paused website redesign and other branches were excluded.

- The first UI run caught a prohibited Vue watcher. The shared canvas lifecycle now suspends hidden work and redraws on reveal. A stale Chromium assertion expected a removed timezone label. The corrected test checks the timezone in the actual request and response and verifies that the label stays hidden. An extra reporter flag affected a Makefile test on an intermediate run. The three Makefile checks and the complete standard command passed after removing that flag.
- `make signoff` passed with 9,946 Python tests and four skips for pinned-package rejection controls. All 196 UI test files and all 42 Chromium scenarios passed. The production build reproduced all 93 console assets exactly. Desktop Doctor passed.
- The private release wrapper ran the strict live preflight, configuration dry run and `scripts/desktop-release.py build`. Build `20261217T075012Z` uses the public HTTPS feed. Apple accepted the app and DMG. The built app, ZIP app, mounted app and DMG passed signature verification, Developer ID assessment, Gatekeeper and stapled-ticket validation. The three app copies matched the approved 744 StackOS files and 11 Electron source files. The application floor is macOS 14 and the updater floor is Darwin 23.
- Independent review confirmed the six release hashes, feed sizes and SHA-512 values. Both blockmaps reproduced byte for byte. The packaged Chromium check installed the browser, reconnected to a restarted test daemon and reopened a saved profile.

## Delivery and recovery

1. Directory check 19523 found no name collisions. The saved 2.1.52 feed and installer matched their previous release hashes. Upload 19524 staged all six files. Full HTTPS reads verified the six files and both unchanged stable URLs.
2. Action 19525 switched the installer. The downloaded installer matched the approved DMG while the feed still advertised 2.1.52. Action 19526 then switched the feed.
3. All six final HTTPS downloads matched the reviewed files. The four versioned 2.1.52 URLs still returned HTTP 200 with their expected sizes. To withdraw new offers under release authority, verify the saved 2.1.52 files against the [previous receipt](../stackos-2.1.52/receipt.json), restore the previous feed and stable installer, and recheck public hashes. Users who already updated require separate recovery.

## Update test boundary

The 2.1.52 installer contained the same StackOS update controller and Electron updater modules as 3.0.0. An isolated Electron 45.7 test reported a 2.1.52 starting version and used the shipped console. It downloaded the exact 3.0.0 ZIP through both loopback and the public feed, reaching the install and restart prompt. A missing feed returned a readable error and left the disposable database, authentication file and seed unchanged.

Publication left the local 3.0.0 preview and shared daemon running. The tests stopped before installation. The [earlier signed update](../stackos-2.1.47/verification.md) covers only unchanged updater behavior. A signed in-place upgrade to 3.0.0 and the subsequent restart and Doctor check remain untested.
