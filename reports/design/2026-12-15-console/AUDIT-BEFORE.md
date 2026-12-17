# Console usability audit · starting point

The visual language fits the local console. The account and return paths failed the continuity check. A review of individual screens had missed these sequences.

This report covers the interactive design concept before the follow-up corrections. The starting HTML fingerprint begins with `80d4b8811427`. All tests used sample data. The desktop and phone measurements are in CSS pixels.

| Dimension | Score | Evidence |
| --- | ---: | --- |
| Accessibility | 2/4 | Two small labels on the coral tile fell below 4.5 to 1. The daily data and workflow readers need keyboard access to scrolling. |
| Performance | 3/4 | Local assets and short transitions. Replacing whole views and layers during related steps can remount more than required. |
| Theming | 3/4 | Consistent palettes and series colors. Bright stops in a shared gradient weakened text contrast. |
| Responsive design | 3/4 | The full index fits at 390 and 1440. Small action labels and controls at opposite edges slow phone use. |
| Implementation integrity | 2/4 | Related steps alternate between the list, drawer and centered dialog. The originating page and filters can be lost. |
| **Total** | **13/20** | **Acceptable. Significant work needed on navigation and control placement.** |

## Findings

No task was blocked in the 33 pointer walkthroughs. Six major and three minor findings warranted changes.

| Priority | Location | Why it matters | Correction |
| --- | --- | --- | --- |
| P1 | AccountInventory.vue 62–86 and 189–247, AccountForm.vue 182–226 | A test leaves the drawer for a centered dialog. Review settings replaces that dialog and Cancel loses the account. A direct test on Operations mailbox requires a 593 px trip to Close on desktop. | Keep the result in the row or open account, keep one editing surface, and restore the inspected account after review. Use `$impeccable distill`. |
| P1 | kit.js 24–63, ConnectedTools.vue 18–31 | Closing a record entered from a scrolled Overview landed on Accounts at the top. Browser Back lost the mailbox search. | Return to the actual entry point with focus, filters and scroll intact. Respect dirty forms and Escape. Use `$impeccable harden`. |
| P1 | world.css, --hero-coral, Dashboard.vue 106–110 | Impeccable measured white text at 4.3 to 1 and 4.0 to 1 on the orange tile. The latter is the small word “left”. WCAG 1.4.3 calls for 4.5 to 1 for normal text. | Constrain the bright end to the mark area and darken the field under text in either theme. Use `$impeccable colorize`. |
| P1 | Layer.vue 53, Usage.vue 165 and WorkflowDetails.vue, report tables | Keyboard users can reach the footer while a long table or read-only section has no scroll target. The extended axe scan flagged Daily usage, Outputs, Roles, and other reading panes. | Give scrollable reading areas a name, focus and keyboard scrolling. Expose a reachable close action. Use `$impeccable harden`. |
| P1 | Projects.vue 134–140 | A compact ticket label uses a different reading order from its accessible name. Speech users may not be able to activate the text they see. | Name each control with its visible words and formatted number first, then the project. Use `$impeccable clarify`. |
| P1 | Spend.vue and FinanceOverview.vue monthly plots, FinanceToolbar.vue search | At phone width, chart targets measure about 22 px wide and adjacent months are close. The ledger clear control can be obscured. | Increase real hit areas, enable horizontal exploration and prevent search adornments from overlapping. Use `$impeccable adapt`. |
| P2 | WorkDetails.vue 232–248, LibraryReader.vue 134–141, BackupDesktop.vue 161–164, Tools.vue 101–106 | From the previous ticket to Task details and then Close required 677 and 683 px on desktop. Similar gaps recur between Back and Continue in restores. | Put non-destructive navigation and next actions together at one predictable edge. Keep destructive choices separate. Use `$impeccable layout`. |
| P2 | AccountInventory.vue 121–145, dashboard.css and shell.css | Several inline actions measured 18–21 px high. A passing spacing exception still leaves a small touch target. | Expand the hit area and allow useful row activation. Retest interrupted scrolling, touch, keyboard and small windows. Use `$impeccable adapt`. |
| P2 | Usage.vue 153–181, Pulse.vue and App.vue | Nine examples showed no action at the reading edge, leaving only the top close icon. The 805 px route from the daily table controls is one example. | Add a consistent nearby exit and keep dismissal behavior the same for keyboard and pointer users. Use `$impeccable polish`. |

## How the audit worked

- An expanded axe-core run found 5 flagged desktop examples in light mode and 42 phone examples in dark mode. The earlier smaller sample missed these. These are counts of examples, with repeated components.
- Measured target centers and recorded page, dialog, keyboard focus and scroll state before and after each action. The same 11 paths ran at 1440 × 900, 1024 × 768 and 390 × 844. Distance helps compare the same task. A shorter route that loses a result fails the task.
- Measured all 1,265 indexed examples on desktop and phone. Another 215 representative surfaces ran in landscape and with enlarged glyphs. Spread above 300 px identified candidates for review on desktop. Several examples use the same components, so 201 widely spaced examples are not 201 separate defects.
- Compared the rendered detector output for Overview, account details, the picker, the test dialog, Work and setup with source and browser evidence. Repeated Inter, hatched series and grouped tables are deliberate. The short setup line endings are polish opportunities. The orange contrast findings require action.
- Keep the explicit app and project scopes, sticky account search outside the scrolling results, preserved board position, stable chart bounds, typed dates, and movement-free alternative for reduced motion. Mobile checks use browser emulation.

## Recommended actions

Work through the P1 return, account, keyboard and contrast changes first. Then cluster actions, enlarge controls and replay the same paths. Finish with `$impeccable polish` and repeat the audit on the updated build.

