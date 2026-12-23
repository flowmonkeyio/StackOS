# StackOS 3.0.8 for Mac

## What changed

The [release tag](https://github.com/flowmonkeyio/StackOS/tree/v3.0.8) ships Engineering Tracked Delivery `0.8.14`, Delivery Orchestrator `0.8.46` and Review Agent `0.6.36`. Projects already using those versions can now match the packaged guidance. SEO Content Refresh stays at `0.2.1` and uses the updated shared reviewer. StackOS checks for changes to the workflow and its presets. The update list still shows only the workflow version.

Setup and task delivery support Claude 5.6 model pins and native aliases. The repository also includes the [Project Notes design and examples](../../design/2026-12-18-project-notes/README.md).

## Source and checks

The signed release was built from clean commit [`92a8ca3a`](https://github.com/flowmonkeyio/StackOS/commit/92a8ca3a969a0966ac3e2c7cda421b8a03554584). All 50 changed files and 93 bundled UI assets matched the local candidate that passed `make -j4 signoff` and `make desktop-doctor`. All 56 Chromium tests passed. All 289 Electron dependency files matched signed 3.0.7.

## Distribution checks

For build `20261223T182611Z`, Apple accepted the app and DMG. The standalone app, DMG, mounted app and ZIP copy passed signature, Gatekeeper and stapled ticket checks. The three app copies matched across 7,644 files and links. The candidate satisfied the 3.0.7 signing requirement. Both blockmaps reproduced exactly.

In isolated homes, the signed CLI passed fresh installation, repair, health, dashboard asset and installation Doctor checks. Strict Doctor returned 9 before Chromium provisioning and 0 afterward.

A separate disposable 3.0.7 installation prepared an upgrade against the release ZIP. The signed CLI extracted from that ZIP served 3.0.8, passed installation Doctor and completed the same upgrade. The database retained its identity and authentication file metadata stayed unchanged. The fixture had no queued tasks.

## Publication and recovery

The [release receipt](./receipt.json) records the checksums and publication sequence. Six staged files matched over HTTPS while the stable installer and feed still served 3.0.7. We switched the installer, checked its hash and the unchanged feed, then switched the feed. All six public files matched the build. The four versioned 3.0.7 files remained available at their recorded sizes.

A disposable Electron client reporting 3.0.7 verified the ZIP from both the local and public feeds and reached **Install update and restart**. A missing feed disabled download and left the disposable state files unchanged. The test stopped before native installation and relaunch. The unsigned local 3.0.8 app stayed in place.

To withdraw the update, verify the saved feed and installer against the [3.0.7 receipt](../stackos-3.0.7/receipt.json). Restore the previous feed first and the stable installer second. Check each over HTTPS. Macs already upgraded require separate recovery.
