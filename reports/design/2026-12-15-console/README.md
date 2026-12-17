# StackOS console concept

Open [the interactive console](index.html) in a browser. The HTML contains the scripts, fonts, images, and styles. It works from disk and from a local web server. It has no StackOS login.

The concept uses a December 15, 2026 snapshot for key figures, plus illustrative projects, accounts, times, daily series, and responses. Changes made in the preview stay in the preview. Reload to reset sample edits. The browser can remember appearance preferences. The preview cannot operate the daemon, run work, contact providers, or write financial and backup records. Use example values in forms.

Choose **Concept index** or press **⌘ I** or **Ctrl I** to browse 32 sections with 1,267 examples. Search with **⌘ K** or **Ctrl K**. The sun and moon switch themes. **⌘ Shift L** or **Ctrl Shift L** works in dialogs as well.

## Current layout

The [layout guide](LAYOUT.md) covers the revised Overview, workflow updates, inline project order and production graph. It supersedes the opening layout examples in the design system.

## Usability review

The [interactive audit](audit.html) compares the earlier concept with this revision. It includes the pointer measurements at three screen sizes and direct links to the flows. [Audit notes](AUDIT.md) cover the limits of the checks. The [starting audit](AUDIT-BEFORE.md) documents the original findings.

## Suggested walkthrough

| Open | Try |
| --- | --- |
| [Overview](index.html#overview) | Check the budgets first. Jump to all 11 running tasks and inspect ticket progress. The top navigation stays app-wide. The named rail follows the selected project. |
| [Usage](index.html#overview/usage) | Compare the six measures and change dates. Select Input, Cache, or Output, inspect a day, and switch from agent to model or their combination. |
| [AI tool connections](index.html#overview/tool-budgets) | Inspect remaining allowances, usage, reset times in Pacific time, the last check, and missing data. Compare [exhausted](index.html#overview/exhausted) and [offline](index.html#overview/offline). |
| [Work](index.html#work) | Scroll the board, open a task, inspect a ticket, and close it to return to the same spot. |
| [Projects](index.html#projects) | Move a project with its grip or arrows and open the chooser to see its new position. |
| [Graph](index.html#graph/parallel) | Check the [task picker](index.html#graph?show=pick-task), trace an edge or a ticket and switch between fit and current. Compare [task](index.html#graph?show=task) and [ticket](index.html#graph/complete-ticket?show=ticket) views. |
| [Accounts](index.html#accounts) | Press **Test** on Operations mailbox. Then choose **Manage**, **Reconnect**, **Back** and **Close**. Try the same trip from a filtered list and from Overview. |
| [Add Account](index.html#accounts?show=add-account) | Scroll the list under the fixed search controls. Choose Google Workspace, select a method and change service to return. Try [validation](index.html#accounts/invalid-form?show=add-account). |
| [Add connection](index.html#connections?show=attach-account) | Attach an existing service account to this project or choose New account and return without losing the search. |
| [Workflow details](index.html#workflow/engineering-tracked-delivery) | Return to the parent list. Try the same workflow from Project setup with Result details expanded and return to the same row. |
| [Project setup](index.html#setup/updates) | Try a [single update](index.html#setup/single-update?show=launch-setup) and [Update all](index.html#setup/updates?show=launch-setup). Use Check or Refresh to advance the sample. Compare [operator input](index.html#setup/question) with [recovery](index.html#setup/recovery). |
| [Backups](index.html#backups) and [local service](index.html#recovery) | Review restore, update, repair, and unavailable states without touching local services or files. |
| [Components](index.html#components) | Compare input behavior, focus, validation, disabled and read-only states, dialogs, data displays, and foundations. |

A link can specify a theme. Try [light](index.html#overview?theme=light) and [dark](index.html#overview?theme=dark). Named example links restore sample state. They do not encode unsaved form values, arbitrary record selections, or scroll positions.

## Handoff

- [Current layout](LAYOUT.md), [design system](DESIGN.md) and [machine-readable tokens](.impeccable/design.json)
- [Coverage and verification](REVIEW.md) and [all examples](examples.json)
- [Pointer measurements](measurements.json) and [browser check results](verification.json)
- [Editable source and browser checks](source.zip) and [asset origins](assets.json)
- [Third-party notices](NOTICES.txt)

The source builds against the existing StackOS checkout. The preview is separate from the shipped Vue bundle, desktop application, and public website. A production implementation would still need to bind the reviewed components to their existing application owners and test the live flows.

To serve this folder again, run the command below from the repository root when port 4198 is free. Open [the local preview](http://127.0.0.1:4198/).

```sh
TPF_LLM_TOOL=codex tpf python3 -m http.server 4198 --bind 127.0.0.1 --directory reports/design/2026-12-15-console
```

