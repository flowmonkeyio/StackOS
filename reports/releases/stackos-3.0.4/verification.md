# StackOS 3.0.4 for Mac

## Source and changes

Annotated tag `v3.0.4` points to `4b99f3600fbe7b003db1ed95677cecb7a8236761`. The release combines main through `610abecf`, Notes and Inbox through `455f6314`, and Work delivery through `86c608df`. Independent review checked the combined operation catalog, permissions, generated API and UI. Uncommitted preset and orchestration edits stayed outside the build.

Since 3.0.2, Library has gained [project Notes](../../../docs/project-notes.md) and a [project Inbox](../../../docs/project-inbox.md). Work lets an operator or terminal agent [pause, take over and resume delivery](../../../docs/task-tracker.md#pause-take-over-and-resume). A terminal task decision prevents a late worker result from reopening the task. StackOS keeps the work directory reserved until it confirms the worker has stopped.

## Verification

The integrated signoff passed with 10,328 Python tests passing and four skipped. All 56 Chromium tests passed. An isolated task moved through paused, manual and queued states without duplicating the job.

The local installation ran build `20261220T192328Z`. Work, Notes and Inbox loaded in the browser. Doctor passed, the daemon owned by launchd served the expected assets, and the upgrade completed without held tasks. Project, credential and settings checks matched.

Apple accepted the public app and disk image for build `20261220T192935Z`. Developer ID, Gatekeeper and staple verification passed for the app, disk image and the app copies inside the DMG and ZIP. All three app copies matched across 7,632 files and links. Both blockmaps reproduced exactly. The installer alias matched the DMG. The previous 3.0.2 installer’s signing requirement accepted the new app.

The signed packaged CLI passed fresh installation and repair in an isolated home. Installation Doctor passed before Chromium provisioning. Strict Doctor initially returned 9 for the missing browser. After the packaged browser setup ran, both checks returned 0 on install and repair. The database and state files stayed in place. This test used its own daemon and port.

## Publication and recovery

The [release receipt](./receipt.json) records the file hashes, deployment actions and HTTPS checks. The four versioned files and two temporary uploads matched the release bytes while the stable installer and feed still matched 3.0.2. The installer switched first. A TLS handshake timed out when checking the previous feed. Both stable URLs passed on retry before the feed switched. All six final HTTPS downloads matched. The four previous versioned URLs remained available with their recorded sizes.

An isolated Electron client reporting 3.0.2 downloaded the exact 3.0.4 ZIP from both loopback and the public feed. A missing feed disabled download and left the test database and authentication files intact. The approved test ended at **Install update and restart**. It did not exercise a native update through relaunch.

To withdraw the offer, compare the saved feed and installer with the [3.0.2 receipt](../stackos-3.0.2/receipt.json). Restore the previous feed first, then the stable installer. Verify both hashes over HTTPS. Macs already upgraded require separate recovery.
