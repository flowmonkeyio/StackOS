# StackOS 3.0.7 for Mac

## Upgrade behavior

Desktop repairs existing StackOS host registrations before opening the workspace. New optional host connections can finish in the background after the workspace loads. During managed restart, Doctor loads its dependencies while the replacement daemon starts. The restart command verifies the new daemon’s identity and health before letting Doctor run its checks. The daemon dispatches pending work off the event loop and retains its recovery records.

## Source and tests

The [release tag](https://github.com/flowmonkeyio/StackOS/tree/v3.0.7) includes the [reviewed upgrade changes](https://github.com/flowmonkeyio/StackOS/commit/4b721e73dfc24366233bb6ac839060a1c5a8c9dc) on top of `20ed70f3`. Only four version fields changed in `c7440157`. The release used an isolated checkout. All 93 committed UI assets matched the production rebuild. Unrelated work in the primary checkout stayed outside the release.

The full signoff passed with 10,418 Python tests passing, four skipped, and 2,640 UI tests passing. Desktop Doctor and all 56 Chromium tests passed. Electron used its fallback dependency lookup. All 289 packaged dependency files matched the signed 3.0.6 app.

## Signed package

Apple accepted the app and DMG for build `20261222T071833Z`. Developer ID signature, Gatekeeper and stapled ticket checks passed for the DMG, standalone app, mounted app and ZIP copy. The app copies matched across 7,644 files and links. Both blockmaps reproduced exactly. The 3.0.6 signing requirement accepted 3.0.7.

In disposable homes, the signed packaged CLI passed fresh installation, repair, health, dashboard asset and installation Doctor checks. Strict Doctor returned 9 before Chromium provisioning and 0 afterward. Database identity and authentication file metadata were preserved.

## Publication and recovery

The [release receipt](./receipt.json) records the hashes and public checks. All six staged files matched over HTTPS while the stable installer and feed still served 3.0.6. The stable installer changed first. After confirming its hash and the unchanged 3.0.6 feed, we switched the feed. All six live files matched the build. The four versioned 3.0.6 files remained available at their recorded sizes.

A disposable Electron client reporting version 3.0.6 downloaded the verified ZIP from the local and public feeds and reached **Install update and restart**. A missing feed disabled download and preserved the disposable database and authentication files. These checks stopped before native installation and relaunch. The shared local test app remained in place during publication.

To withdraw the offer, verify the saved feed and installer against the [3.0.6 receipt](../stackos-3.0.6/receipt.json). Restore the previous feed first and the stable installer second, checking each over HTTPS. Machines already upgraded require separate recovery.

## Local installation after publication

On one Mac, we ran `prepare-upgrade --target-archive` against the verified release ZIP, manually replaced the unsigned 3.0.6 test app and opened signed build `20261222T071833Z`. The installed app passed signature, Gatekeeper and stapled ticket checks. The native updater’s installation step remains untested.

Preparation took 12.09 seconds while the old app was open. After launch, the daemon reported healthy at 8.01 seconds and Desktop saved setup at 10.00 seconds. The full interval from the start of preparation to saved setup was 22.38 seconds. We confirmed the workspace displayed 3.0.7 separately from the timing measurement.

The packaged daemon owned port 5180 under launchd. Both installation and strict Doctor passed. StackOS consumed all four checkpoints and their continuations settled without issues. The database retained its identity and authentication file metadata stayed unchanged.
