# StackOS console concept · coverage and verification

Start with [the interactive console](index.html), [the usability audit](audit.html) or [the full example list](examples.json). Use the [layout guide](LAYOUT.md) for the current treatment of budgets, tasks and setup. The audit measures the original usability baseline against the current preview. The production console supplied the business objects, data fields, familiar names and behavior to preserve.

The [verification summary](verification.json) includes browser coverage and test counts. The [pointer measurements](measurements.json) include each target and position. Both the console and audit rebuild byte for byte from the [source archive](source.zip) with the repository dependencies listed in its REBUILD.md.

## Scope

I checked the local StackOS console in a browser and traced its Vue views and reusable controls at revision `59d47a8bce0d`. The local installation identified itself as 2.1.52. The public website, installed bundle and daemon were left alone. The prototype works with local samples. No StackOS login is involved. Provider setup belongs to external services. All examples of verification, approval, execution, installation and data changes stay within the prototype.

The **Concept index** opens with **⌘ I** or **Ctrl I**. It covers 32 sections and 1,267 unique addresses. Of these, 709 show a dialog, drawer, menu, inspector or intermediate step, across 135 named modes. These counts describe review examples. They include shared components in different contexts. They do not claim every possible permutation of user data or a live provider response.

### Route map

The 18 view routes in `ui/src/router.ts` are mapped below. The extra `/projects` redirect resolves to the app overview. In the path column, `P` stands for `/projects/:id`. The nested empty project path lands on Home.

| Current path | Where to look in the concept | What to check |
| --- | --- | --- |
| `/` | [Overview](index.html#overview) · [Projects](index.html#projects) | Current work, cross-project usage, tool allowances, project switching, inline ordering, queue controls, archive and removal. |
| `/setup` | [Backups](index.html#backups) | The current local setup view mounts the backup panel. Open settings, backup copies, key export and restore. Desktop operations stay simulated. |
| `/auth-error` | [Local service unavailable](index.html#recovery/unreachable) · [Disconnected](index.html#recovery/expired) | Retry and reopen the local console. No sign-in screen. |
| `/accounts` | [Accounts](index.html#accounts) · [Add Account](index.html#accounts?show=add-account) | Global inventory, service catalog, methods, saved settings, testing, reconnect and removal. |
| `/patterns/:patternId?` | [Patterns](index.html#patterns) · [Pattern detail](index.html#pattern) | Tags, search, reading, editing, Markdown preview, draft protection, conflicts and deletion. |
| `P` | [Home](index.html#home) · [Usage](index.html#home/usage) | Project tasks and usage remain distinct from app totals. |
| `P/setup` | [Project setup](index.html#setup) · [Updates](index.html#setup/updates) · [One](index.html#setup/single-update?show=launch-setup) · [All](index.html#setup/updates?show=launch-setup) | Eligibility, scope, agent choices, progress, operator input, interrupted and legacy attempts, recovery. |
| `P/schedules` | [Automations](index.html#automations) · [Runs](index.html#runs) | Prompt and workflow settings, folder conflicts, scheduling, history, stop and recovery. |
| `P/cost-budget` | [Spend](index.html#spend) | Period, project spend and allowance, trends, details and unavailable data. |
| `P/plugins` | [Plugins](index.html#plugins) · [Services](index.html#plugins/services) | Installed domains, filters, project enablement, unavailable dependencies and service setup. |
| `P/plugins/:pluginSlug` | [Plugin domain](index.html#plugin) | Domain-specific lists use one common layout. Check the workflow, resources and other domain tabs. |
| `P/plugins/:pluginSlug/workflows/:templateKey` | [Workflow details](index.html#workflow) | Inspect the definition, stages, roles, permissions, inputs, outputs and approvals. |
| `P/workflows/:templateKey` | [Configured workflow](index.html#configured) | Project configuration, inherited defaults, source state and return to the project. |
| `P/library` | [Library](index.html#library) · [Files](index.html#files) | Filters, selection, resource and artifact details, previews and unavailable items. |
| `P/agents` | [Agents](index.html#agents) · [Role defaults](index.html#agents?show=agent-roles) | Project agent files, model and reasoning choices, restrictions, validation, unsaved edits. |
| `P/connections` | [Connections](index.html#connections) · [Add connection](index.html#connections?show=attach-account) | Attach existing or new Accounts, detach and follow dependencies. [Bots](index.html#bots), [Channels](index.html#channels), [Destinations](index.html#destinations), [Handoff rules](index.html#handoff), [Connectivity](index.html#connectivity) and [Technical diagnostics](index.html#diagnostics) stay in this project. |
| `P/tasks` | [Work](index.html#work) · [Graph](index.html#graph/parallel) · [Task picker](index.html#graph?show=pick-task) | Eight lanes, task and ticket details, status, description, context, results, history, dependencies, pending and confirmation states. |
| `P/finance` | [Finance](index.html#finance) · [Expenses & income](index.html#ledger) · [Reports](index.html#reports) | Periods, filters, statement views, evidence, draft and preview, request status, exceptions and review. |

The [local service](index.html#recovery), [getting started](index.html#recovery?show=guide), [backup restore](index.html#backups?show=backup-restore) and [update](index.html#recovery/downloaded?show=install) examples cover desktop surfaces beyond the router. [Components](index.html#components) includes [focus](index.html#components/focus), [validation](index.html#components/invalid), [read only](index.html#components/readonly), [disabled](index.html#components/disabled), [calendar](index.html#components/calendar), [custom selection](index.html#components/dropdown), [suggestions](index.html#components/suggestions), [dialogs](index.html#components?show=dialog), [data displays](index.html#components/visuals) and [foundations](index.html#components/foundations).

## Data to keep visible

- The [30-day example](index.html#overview/usage) spans Nov 16 to Dec 15, 2026. It shows 372 completed tasks, 4,546 completed tickets, 76% first-review acceptance (387 of 508 tickets), 171 changes requested, 196 stops and 20d 9h recorded work time.
- Daily tokens retain All 15.34B, Input 295.54M, Cache 15.00B and Output 42.65M. Totals use compact decimal units. Rounding happens at display time. Check the [daily table](index.html#overview?show=usage-days) and [breakdown](index.html#overview?show=usage-ranking) by agent, model, and agent plus model. Unrecorded models and missing days need distinct labels.
- [AI tools](index.html#overview/tool-budgets) show used and remaining amounts, model or shared window, checked time, reset date and Pacific time where known. The sample shows Codex 45% left, Claude Code 30% and 35%, Antigravity 0.1% and 100%, Grok Build 89%, Claude Desktop with no allowance and Hermes undetected. Absent information must stay distinct from a zero balance. Date filters affect recorded work. They do not change the latest tool snapshot.
- Figures from the supplied reference and local view anchor the example. Record names, extra dates, series distribution and response states are illustrative. The samples cannot tell you what budget is left right now.

## Implementation boundary

The editable archive uses the repository’s Vue build, custom selector, reorder list and tracker graph. The production graph panel, node renderer, view model, layout, focus and viewport logic run against the sample ticket relationships. Preview-only styles, a readable initial zoom and two markup adjustments for decorative handles and usage labels stay isolated in the concept. The public site and installed application are unchanged. The resulting HTML embeds its assets and blocks network connections. It simulates provider fields without using real secrets. Avoid entering private data.

If adopted, keep `ui/src/App.vue`, the router, project header and existing stores in charge of app and project scope. Keep the shared UI library in charge of labels, selectors, dates, menus, charts, keyboard behavior and overlays. Keep validation and permissions in the owning views and operations. A shared dialog can reveal an invalid control after submission. It has no authority to decide which value is acceptable.

1. Preserve route parameters, deep links, current focus, scroll and drafts through the existing router and views. The concept’s hash navigation exists for sample review only.
2. Wire the real usage and host snapshots to their respective data owners. Keep stale, loading, missing and zero values independent. Preserve ticket order, graph selection, board scroll and action permissions.
3. Keep application-level Accounts distinct from project attachments, and both distinct from AI host sessions. Resolve service capabilities from the current catalogs. Keep provider secrets and tests on their existing trusted paths. Review desktop-only actions separately.
4. Replace shared controls and their consumers together, with both themes and keyboard checks. Avoid a parallel runtime, new service operations or new storage. The sample actions, sample timers and concept index have no place in a production bundle.
5. Validate the actual browser and desktop adapters separately with suitable test records before release. Check real payload sizes, capability errors, native window activation and file pickers. Rolling back this concept simply means leaving the production application unchanged.

