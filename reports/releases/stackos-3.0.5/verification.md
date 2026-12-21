# StackOS 3.0.5 for Mac

## What changed

[PR #35](https://github.com/flowmonkeyio/StackOS/pull/35) addressed a reproducible 3.0.4 bug. A ticket could complete while blocked and lose its blocker. Preview and apply now reject that transition. Resolve the cause, clear the blocker in a separate update, then complete the ticket. Ordered batches check each change against the state produced by the preceding changes.

New tracked engineering plans require [current independent review evidence](../../../docs/task-tracker.md#review-and-ticket-completion) for executable children of Verify Delivery. Changing the candidate or review basis invalidates stale approval. The automatic runner supplies its own validated results. For terminal work, the main agent verifies reviewer independence and the candidate. StackOS checks that the submitted record agrees with the ticket and its declared basis. Existing plans keep their frozen policies.

## Source and local verification

Tag `v3.0.5` identifies `73cc8304217e6d8d130db047dccfb242c2218bea`. It includes main through `88624f12`, the original contribution through `e6cfff56`, the reviewed corrections through `f86d14ea` and the version update. Uncommitted preset and orchestration work stayed outside the build.

Integrated signoff passed with 10,363 Python tests passing, four skipped and 2,640 UI tests passing. All 56 Chromium tests passed. The unsigned local app ran build `20261221T023350Z`. Doctor and launchd ownership passed after installation and restart. The upgrade held zero tasks. Project, credential reference and settings checks matched. A read-only browser check exercised the Work keyboard menu, dependency graph, Notes and Inbox.

## Distribution verification

Apple accepted the app and disk image for build `20261221T023759Z`. Developer ID, Gatekeeper and stapled tickets passed for the app, DMG and app copies in the DMG and ZIP. The three app copies agreed across 7,633 files and links. Both blockmaps reproduced exactly. The 3.0.4 app’s designated signing requirement accepted the new app.

The packaged CLI ran fresh installation and repair in disposable homes on isolated ports. Installation Doctor passed. Strict Doctor returned 9 with Chromium absent. After browser provisioning, both checks returned 0 for installation and repair. The database identity and state file metadata stayed intact.

A packaged CLI test sent the same completion request through REST to isolated 3.0.4 and 3.0.5 projects and inspected the persisted ticket. The previous release completed the ticket and lost its blocker. Both 3.0.5 builds rejected completion in preview and apply, including a patch that also tried to clear the blocker. Each preserved the ticket and completed it after separate resolution.

## Publication and recovery

The [release receipt](./receipt.json) records the hashes, FTP actions and HTTPS checks. All six staged files matched while the public installer and feed still served 3.0.4. The installer switched first. After verifying that installer and the previous feed, the release operator switched the feed. All six public downloads matched the signed distribution. The four previous versioned files remained available at their recorded sizes.

An isolated Electron client reporting 3.0.4 downloaded the exact 239,570,965-byte ZIP from both loopback and the public feed. A missing feed disabled download and preserved the test database and authentication files. The checks stopped at **Install update and restart**. Native update installation and relaunch remain untested. The primary installation stayed unsigned.

To withdraw the offer, verify the saved rollback files against the [3.0.4 receipt](../stackos-3.0.4/receipt.json). Restore the previous feed first and the stable installer second. Verify both over HTTPS. Macs already upgraded require separate recovery.
