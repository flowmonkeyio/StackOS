# StackOS 3.0.2 for Mac

## Source and changes

The [technical receipt](receipt.json) records the [Apple silicon release](https://github.com/flowmonkeyio/StackOS/releases/tag/v3.0.2) built from `0f369200b0c945b769bcf7e78f6fd43231f124c0`.

On Macs restored from a backup, registration can refresh stale ownership records for unchanged Antigravity and Grok skills. It checks the original path, file list and bundled contents before updating a record. Custom files stay in place.

An agent can resume interrupted work with uncommitted changes. StackOS still checks the workspace, session and authorization. A compatible running daemon can carry a held task into a later upgrade after confirming the previous worker has stopped.

When a linked Codex file is available, switching delivery or review to another app copies its name and instructions into editable fields. Saving unlinks the file. You can import the latest text again later. Home keeps failed and blocked tasks visible. A failed workflow can be aborted with confirmation while retaining the failure record.

Home offers account removal for Codex, Claude Code and Grok. Signing out of the native app is optional. Hover over the clock beside a cached quota to see when the reading was taken. Task notices identify the project, and the Mac title bar follows the desktop theme.

## Verification

- The final `make -j1 signoff` completed successfully.
- The Python suite recorded 10,116 passes and 4 skips.
- Chromium recorded 47 passing browser tests.
- Both blockmaps reproduced exactly. The feed matched the ZIP and DMG sizes and SHA-512 checksums.
- Build `20261218T234059Z` passed signature, Gatekeeper and stapled ticket checks for the built app, the disk image and both packaged app copies. All three copies matched 744 StackOS files and 11 desktop files.
- A missing feed returned HTTP 404 and disabled download. The disposable state files stayed unchanged.
- An isolated Electron test reporting version 3.0.1 downloaded the exact 3.0.2 ZIP from the loopback feed and stopped at the install prompt.

## Installation and update checks

The local installation ran the unsigned 3.0.2 build `20261218T230632Z` before publication. Its dashboard loaded, the daemon returned HTTP 200, and Doctor passed. The operator's existing data and authentication state were preserved.

The public build passed a separate fresh install and repair with isolated data. macOS verified the new app against the signing requirement in the 3.0.1 installer. The updater checks stopped before installation, so they did not exercise a signed update and relaunch.

## Publication and recovery

The 3.0.1 installer and feed backups matched the prior receipt. All four versioned downloads returned HTTP 200 with the recorded sizes.

Full HTTPS reads matched the four versioned files and both temporary uploads. The stable installer and feed still matched 3.0.1.

The stable installer then matched the 3.0.2 disk image while the feed still offered 3.0.1.

All six final HTTPS downloads matched the 3.0.2 hashes. All four versioned 3.0.1 URLs returned HTTP 200 with their original sizes.

An isolated Electron test reporting version 3.0.1 downloaded the exact 3.0.2 ZIP from the public feed and stopped at the install prompt.

Before withdrawing an update, verify the saved installer and feed against the [3.0.1 receipt](../stackos-3.0.1/receipt.json). Restore the previous feed first, then the stable installer. Verify both public hashes. Macs already upgraded need separate recovery.
