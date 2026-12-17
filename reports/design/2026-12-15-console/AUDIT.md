# StackOS console usability audit

[Interactive comparison](audit.html) · [Open the concept](index.html) · [Starting audit](AUDIT-BEFORE.md) · [Current layout](LAYOUT.md)

The scores below belong to the first usability pass. The current preview adds the workspace layout, project ordering, workflow and graph changes described below. The browser and travel measurements in this document use the revised preview.

| Dimension | Starting score | Revised score | Main evidence |
| --- | ---: | ---: | --- |
| Accessibility | 2 | 3 | Reading panes support keyboard scrolling. Forms expose the invalid control. The automated checks at both reference sizes found zero violations. Full assistive technology testing remains open. |
| Performance | 3 | 3 | The account frame stays in place through short transitions. A very large, line-heavy text insertion exceeded the automation timeout in two engines. |
| Theming | 3 | 4 | Text contrast on the orange tile was corrected. A hovered Reconnect action now has an opaque base in both themes. |
| Responsive design | 3 | 4 | Short, narrow and enlarged-text layouts retain controls. Touch scrubbing, horizontal charts, form reflow and page scroll were exercised. |
| Implementation integrity | 2 | 4 | App and project scope, service setup, task inspection and returns each follow a consistent set of controls. |
| **Total** | **13/20** | **18/20** | **Excellent on the Impeccable design rubric.** |

## Implementation integrity

**Pass for the concept.** The selected visual language supports the operator’s work. Account connection status and the result of a test stay separate. Opening a task keeps its project, board, selected ticket and context intact. The project switcher opens at its own control. Global navigation remains distinguishable from project destinations. The [route map](REVIEW.md) names the current product owners.

Impeccable inspected seven revised screens. It identified 30 status edges on the shared graph nodes, the established Inter face on seven screens, five grouped table or graph surfaces, a patterned data series and three isolated last words. I retained the graph’s status cues, typography and data patterns. I balanced the short lines in setup results and required workflow information. Independent reviewers used Impeccable’s fallback review instructions in separate contexts because the dedicated roles were unavailable.

## Executive summary

The [initial pass](AUDIT-BEFORE.md) found six major and three minor issues. All nine were addressed. Follow-up checks also uncovered and corrected a first-frame flash on Reconnect, a moving automation editor footer, errors below the visible part of the form and a longer phone route in Daily usage.

The initial audit left one stress case open. The current checks cover the offline concept. A production release and formal accessibility certification would require separate evidence.

## Remaining finding

**P2 · Large multiline insertion**. In the Pattern editor, inserting 200,000 characters containing more than 13,000 line breaks in one synthetic browser operation exceeded 24 seconds in Chromium and WebKit. The same operation exceeded the same limit in a plain HTML textarea. This is an automated stress case. Actual clipboard paste speed on the installed desktop app is unmeasured.

Both engines accepted a 200,000-character example with ordinary paragraph lengths. In Chromium, WebKit and Firefox the editor loaded a 199,999-character record with the extreme number of breaks, accepted the last allowed keystroke, refused an extra character, previewed the saved text and preserved it on return. The same test passed at four viewport sizes. The editor keeps native text selection and undo. The test cases are in `editflow.py`, with the original stress comparison in `typeperf.py`. Use `$impeccable optimize` for profiling a real large paste if this workload is common.

## Corrections verified

| Starting issue | Change | Check |
| --- | --- | --- |
| P1 · Accounts required a second dialog for testing and lost the inspected record after repair | Test in the row or the existing account drawer. Keep Reconnect and Back close together. Show saved settings and the new result on the same account. | [Try Operations mailbox](index.html#accounts?show=account-detail). Test, reconnect, return to the form, return to the record and close. |
| P1 · Account details lost the source page, filter and scroll | Remember the entry, selected row, open disclosures and return focus. Protect edited drafts. | Enter from [Overview](index.html#overview), Home, a filtered [Accounts list](index.html#accounts) and project Connections. The scrolled example returned at 2,173 px on desktop. |
| P1 · Small white text on orange | The revised Overview puts every allowance on a neutral surface. Low budgets retain a colored number and an exact amount. | Checked the [allowances](index.html#overview/tool-budgets) in both themes. |
| P1 · Long reading panes lacked keyboard access | Give scrollable text or data a named focus target. Provide a footer exit. | [Daily table](index.html#overview?show=usage-days) and [workflow outputs](index.html#workflow?show=outputs) accept keyboard scrolling. |
| P1 · Project progress label differed from its accessible name | Keep status text and counts together in the project row. Name each up or down control for its project. | Checked [inline project order](index.html#projects), keyboard movement and the full automated accessibility results. |
| P1 · Narrow plot controls and overlapping search actions | Enlarge the monthly targets, support horizontal motion and separate clear from submit. | [Spend](index.html#spend), [Finance](index.html#finance) and [ledger](index.html#ledger) at phone width. |
| P2 · Forward and return actions on opposite edges | Put Back, Next and Close in one area. Keep destructive actions separate. | [Ticket sequence](index.html#graph/complete-ticket?show=ticket), [file reader](index.html#files?show=file) and [restore review](index.html#backups?show=backup-restore). |
| P2 · Small inline actions | Increase the actionable area around buttons, switches, filter labels, task selection and removal icons. | Inspected the actual target and any clickable parent label. Dense daily marks also offer scrubbing, keyboard navigation and a table. |
| P2 · Long panels with only the top close icon | Add a close control at the reading edge. Keep Escape and the top button available. | Compared dismissal at all tested sizes, including the [token breakdown](index.html#overview?show=usage-ranking). |

## Changes after review

- [Overview](index.html#overview) puts allowances and resets in one place. All 11 running tasks appear immediately. At 1140px the full table sits above a pair of activity and local service panels. First-review acceptance has one home in Usage with a definition beside the percentage.
- [Projects](index.html#projects) supports dragging and keyboard or arrow moves on the page. The project chooser uses the same order. A moving row stays opaque. The focused control follows the project after the move.
- [Project setup](index.html#setup/updates) distinguishes update availability from verified readiness. A single update leaves other versions unchanged. Update all includes only eligible rows. Returning from workflow details restores the expanded result and keyboard focus.
- The [graph](index.html#graph/parallel) renders the product graph panel over a sample with 19 tickets and 26 dependencies. The picker shows one status per task. Selecting a connection or inspecting a ticket keeps the graph in place. The board retains its position.
- The loopback browser check opened the direct Engineering workflow link and returned to the named list. Each browser then resized Overview through 44 widths from 320 to 1920px and back. The 264 measurements checked major panel bounds, trend alignment, readout clearance and the two activity breakpoints.
- Each engine ran the five revision flows at 1440, 1140, 390 and 320px. This covers 60 walkthroughs across Chromium, Firefox and WebKit, divided between light and dark themes and between normal and reduced motion.

## Measured pointer travel

The initial and revised builds ran through the same 11 tasks at each width. Distances are the summed straight-line travel between consecutive target centers, rounded per step in CSS pixels. The first click costs zero. These tests use recorded control positions. They cannot estimate time saved, reading effort or typical operator behavior. Scrolling, text entry and keyboard commands are excluded.

| Chromium viewport | Earlier concept | Revised concept | Change |
| --- | ---: | ---: | ---: |
| 1440 × 900 | 11,887 | 5,967 | −49.8% |
| 1024 × 768 | 11,753 | 5,194 | −55.8% |
| 390 × 844 | 6,936 | 4,186 | −39.6% |
| **Total** | **30,576** | **15,347** | **−49.8%** |

Travel fell in 32 of the 33 comparisons. Desktop search through Manage to Test moved from 964 to 965 px. A direct list test now takes one click and leaves the result visible. Repair and reconnect each add one explicit Close step because Back now reaches the inspected record. Across the whole benchmark, that tradeoff changes the number of recorded clicks from 126 to 129. The most important difference is the destination. The previous build sometimes dropped the record, list search and original scroll position.

[Compare the 11 paths](audit.html) or inspect [the recorded coordinates](measurements.json). The earlier HTML fingerprint begins with `80d4b8811427`. The current HTML fingerprint begins with `de66bf05c715`.

## What held up

- The 1,267 examples produced 7,602 renders. The six width and palette combinations were 320 dark, 390 dark, 1024 light, 1140 dark, 1440 light and 1920 dark. These checks reported no page overflow, missing heading or missing expected layer. A separate pass covered 3,176 layouts, including landscape and enlarged text. It reported no unintended nested scroll areas or focus escaping an open layer.
- The control checks covered 62,298 placements with default disclosures and 63,422 with expanded disclosures. All 125,720 centers were reachable after any needed scrolling. The fixed regions held their position. Repeated controls count separately. These measurements check geometry. Walkthroughs exercise individual actions. The dense daily chart marks support touch scrubbing and a table alternative. The graph also retains its small library attribution link.
- The full accessibility scan used axe-core WCAG A and AA rules on all 1,267 examples at 1,440 px in light mode and 390 px in dark mode. Starting counts were 5 and 42 flagged examples. Both revised counts were zero. No claim extends to all actual screen readers, physical devices or operating system preferences.
- All 83 methods for 58 services reached the expected sample stage at both entries. Of those 166 checks, 162 reached the saved view and four reached the separate sign-in step. Telegram and Google flows were also exercised through their sample continuation, back and cancellation steps. No live provider request was made.
- Chromium, WebKit and Firefox each passed 56 account management checks, eight project attachment checks, 52 panel checks, 44 return paths, 40 confirmation-placement checks, 56 form validation checks and 20 multiline editing flows. Checks covered both keyboard and pointer paths. The [verification notes](REVIEW.md) explain the scope.
- The earlier account review covered selection, return and reconnect. The current motion review examined 54 more frames for a project move, opening the bulk update and cancelling it. The reviewer returned **ship** on the two corrected effects in these captures, the transient row shadow and the reduced-motion backdrop. The new labels and layout were checked separately in the final preview.
- The finish reviewer returned **ship** on three revisions. The first-review metric now appears once, the setup meter labels availability separately from readiness, and the [layout guide](LAYOUT.md) supersedes the original page examples. These verdicts cover the reviewed changes.

## Before production integration

Compare real large-text paste and undo on the installed desktop. Check screen readers and physical touch devices, plus desktop permissions and native windows. Validate all mutations and error paths against the actual data owners separately.

