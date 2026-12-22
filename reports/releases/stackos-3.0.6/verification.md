# StackOS 3.0.6 for Mac

## Startup and recovery

Desktop delegates the daemon launch to a single restart during installation and repair. When a launch takes longer than the initial wait, Desktop can finish the upgrade after the daemon becomes healthy. A held upgrade still needs attention. On a warm open, the CLI checks the loaded program and process ID before reusing the service.

Startup now defers some imports until first use. In particular, the first MCP request initializes the session manager. The daemon owns that initialization so cancellation of the first request does not strand subsequent requests.

## What was measured

The signed ZIP for build `20261222T052113Z` was extracted to a new directory. Four isolated launchd jobs ran one at a time on separate ports with new homes and databases. Each measurement started before bootstrap and ended at the first HTTP 200 with a healthy database and running scheduler.

| Measurement on the release Mac | Seconds |
| --- | ---: |
| First launch | 3.326 |
| Three repeat launches | 2.547, 2.069, 2.247 |
| Repeat median | 2.247 |

The first launch exceeded the 3.0-second target by 0.326 seconds. These timings cover daemon readiness. They exclude Desktop rendering, update preparation and postflight. The test did not reproduce the original customer's machine or establish how macOS spent the time before pattern refresh.

## Source and verification

The [tagged source](https://github.com/flowmonkeyio/StackOS/tree/v3.0.6) includes the startup branch through `4e0ed769` and the independently reviewed follow-up changes at `7d2ff0c8`. Only the four version fields changed in `508b45cd`. The release used an isolated checkout and excluded unrelated local work. The earlier unsigned 3.0.5 test installation contained the startup changes before the version bump.

`make signoff`, `make desktop-doctor` and 56 Chromium tests passed. The build tool used its fallback dependency lookup. All 289 dependency files in the Electron archive matched 3.0.5. Apple accepted the app and DMG. Signature, Gatekeeper and stapled ticket checks passed on the standalone app, the disk image, the mounted app and the ZIP copy. The app copies matched across 7,644 files and links. Both blockmaps reproduced exactly. The 3.0.5 signing requirement accepted 3.0.6.

The packaged CLI passed fresh installation, repair, health, dashboard asset and installation Doctor checks in disposable homes. Strict Doctor returned 9 before Chromium provisioning and 0 afterward. The database identity and authentication file metadata were preserved.

## Publication and recovery

The [release receipt](./receipt.json) records the checksums and publication checks. The six staged files matched over HTTPS while the stable URLs still served 3.0.5. The installer switched first, followed by verification of the new installer and previous feed. The feed switched last. All six public files matched the build and the four previous versioned files remained available at their recorded sizes.

An isolated Electron client reporting 3.0.5 downloaded the verified 3.0.6 ZIP from both the loopback and public feeds. A missing feed disabled download and left the test state unchanged. Both update checks stopped at **Install update and restart**. Native installation and relaunch through the signed updater remain untested.

To withdraw the offer, verify the saved copies against the [3.0.5 receipt](../stackos-3.0.5/receipt.json). Restore the previous feed first and the stable installer second, checking both over HTTPS. Machines already upgraded require separate recovery.
