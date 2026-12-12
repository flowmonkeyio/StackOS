# StackOS 2.1.52 verification

The [Apple silicon release](https://github.com/flowmonkeyio/StackOS/releases/tag/v2.1.52) and the [updater feed](https://stackos.flowmonkey.io/StackOS/latest-mac.yml) point to 2.1.52. The [stable installer](https://stackos.flowmonkey.io/StackOS/stackos-latest-mac-arm64.dmg) matches the signed, notarized and stapled versioned DMG.

## Source and package

Engineering plan 1034 accepted commit `41035fb9`. The subsequent release request authorized publication. Plan 1038, run 1021, covered the desktop release. The annotated tag `v2.1.52` resolves to `d96455c44c667c24b705de0a2dcf58ba8859a092`. Only the four version fields in the Python package and lockfile, runtime and desktop metadata changed after engineering acceptance.

A clean checkout passed `make signoff`. Python reported 9,920 passes and four skips for pinned package rejection controls. Lint, type checks, UI tests, the production UI build and desktop checks passed. The release checkout's UI matched the signoff output.

The strict Apple preflight and configuration dry run passed. The repository release wrapper built `20261212T035431Z`. Apple accepted both submissions. All 16 checks across the built app, extracted ZIP app, mounted DMG app and DMG passed, including signature verification, Gatekeeper assessment and ticket validation. Independent review confirmed 736 source files per app, the feed's hashes and sizes, and both blockmaps. The [receipt](receipt.json) records submission IDs, source identities, action IDs and SHA-256 hashes.

## Publication and recovery

1. Directory check 17575 found no conflicting 2.1.52 names. The previous 2.1.51 feed and full installer were downloaded and matched the prior release.
2. Upload 17576 staged six files totaling 1,680,372,177 bytes. All six complete HTTPS downloads matched their approved hashes and the two stable names still served the previous bytes.
3. Action 17577 promoted only the installer. The public installer matched the new DMG and the public feed still advertised 2.1.51.
4. Action 17578 promoted the updater feed last. All six final HTTPS downloads matched. The four previous versioned downloads remained available.

If distribution must be withdrawn, verify the retained 2.1.51 bytes against the [prior receipt](../stackos-2.1.51/receipt.json) and restore the known-good feed and stable installer under release authority. Recheck both over HTTPS. This stops new 2.1.52 offers. Clients already updated need a separate recovery decision.

## Local installation

The operator reserved the restart window. Publication left the shared app, daemon and host integrations in place. The prior installed build had added Python bytecode and failed strict signature verification. Installation, relaunch, post-update health and preservation checks remain pending that window. No installed update or automatic continuation is claimed.
