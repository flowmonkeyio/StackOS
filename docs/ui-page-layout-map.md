---
id: desktop-page-layout
type: design
domain: desktop
status: active
tags: [desktop, navigation, settings]
applies_to:
  - ui/src/router.ts
  - ui/src/App.vue
  - ui/src/router.spec.ts
  - ui/src/components/ui/UiPageShell.vue
  - ui/src/components/ui/UiPageHeader.vue
  - ui/src/components/domain/ProjectPageHeader.vue
---

# StackOS Desktop Page Layout Map

Use the [route table](#route-and-wrapper-ownership) for navigation and
[desktop direction](./ui-redesign-direction.md) for actor and permission
boundaries. Check the [router](../ui/src/router.ts) and
[route tests](../ui/src/router.spec.ts) together. Settings, Diagnostics,
the former standalone Inbox, Activity and standalone Runs are retired
destinations. Place a new setting with its current owner. Schedules and
their runs belong to Automations.
The masthead supplies search and Needs attention.

## Shared contract

`App.vue` owns the document shell, skip link, masthead, project chooser and
navigation. Overview, Accounts, Backups and Patterns share the App group above
the workspace and remain available without a project. The masthead also holds
theme, search, Needs attention and Help. The chooser sits above the project
links. Projects and the Local service status control share the rail footer.
At 940px and below, App pages occupy a second row and **Project pages** opens
the navigation drawer with the same service action. Help and `/#local-service`
also open the inspector.

On desktop the rail sticks 16px from the top and fits the available height.
**Enabled plugins** starts open. Keep the chooser above the links and Projects
and Local service below them. At heights of 760px or more, only the plugin
links scroll when needed. Below 760px, all project links scroll together.
Wheel input passes to the document at either end. Short windows use the
compact masthead through 750px high. The console centers within 2060px.
Each `UiPageShell` fills its available column at `min-width: 0`.
Keep that width through loading, empty, failure and detail states. Confine
independent scrolling to the surfaces that need it, such as Board lanes, a
bounded results list or an inspector body. See the [layout reference](../ui/src/design/DESIGN.md#layout).

Before Vue mounts, `ui/index.html` shows the local launch phase. An entry
load failure replaces the progress track with a local Retry that reloads
the same URL. After entry load, authentication and project catalog errors
use the existing Vue recovery route.

### Page composition

All 18 named routes use [UiPageShell](../ui/src/components/ui/UiPageShell.vue).
The Projects query view has the same shell. For an ordinary list, follow
[Automations](../ui/src/views/project-detail/SchedulesTab.vue). The shell
sets the vertical spacing between the following siblings.

1. [UiPageHeader](../ui/src/components/ui/UiPageHeader.vue) supplies the
   title, description and actions. [ProjectPageHeader](../ui/src/components/domain/ProjectPageHeader.vue)
   adds project context. In the actions slot, put a named ghost
   `UiIconButton` for Refresh first, then secondary controls and the primary
   action last. Keep explicit **Retry** or **Check again** labels for recovery.
2. Put page tabs in a [TabBar](../ui/src/components/TabBar.vue) below the
   header. Plugins and Finance group related controls with their tabs.
   Connections retains its section navigation. Domain tabs belong to the
   corresponding section.
3. Give the current panel the full column. Use `--inset` for its section
   heading, count and filters, and scope their styles to that section.
   Place one `UiEmptyState` inside the panel with recovery buttons in
   `#actions`. When there is no surrounding panel, use `framed` for a
   full-width surface with a readable text measure.

Keep the shared dashboard layout on Overview and Home, the Board and Graph
switch in Work, return links on contextual pages and centered recovery on
`/auth-error`. Agents keeps a focusable section around the header and
directory with the same `--space` interval as the shell.

When changing a route, update the table below and exercise it in the
[console walkthrough](../ui/playwright/routes.ts). The
[design checks](../ui/playwright/e2e/design-system.spec.ts) compare action
order, icon centers and narrow layouts. The [Notes flow](../ui/playwright/e2e/project-notes.spec.ts)
compares tab spacing with Automations and checks focus when a sheet closes.

## Route and wrapper ownership

| Route | Human surface | Page-shell owner | Inner layout |
| --- | --- | --- | --- |
| `/` | Workspace overview | `HomeView` | Work and queues, AI tool connections, delivery activity, full-width active tasks across projects, Usage with project visibility and date controls, connected accounts |
| `/?view=projects` | Projects | `HomeProjectsSection` via `App.vue` | Project state, search, ticket status and order, project management, scoped links to Work |
| `/auth-error` | Local service recovery | `AuthErrorView` | centered recovery content within the full shell |
| `/projects/:id` | Project Home | `HomeConsoleView` | Project header and applicable setup reminder, work and queues, AI tools, delivery activity, full-width project tasks, Usage and connections. A task opens its graph. |
| `/projects/:id/setup` | Project setup | `ProjectSetupView` | contextual Home child for the retained setup attempt; no standalone sidebar destination or native host conversation link |
| `/setup` | Backups | `LocalSetupView` | installation-wide backup settings and coverage |
| `/projects/:id/schedules` | Automations | `ProjectDetailView` | `SchedulesTab` supplies its header, schedules and Runs with scoped inspection |
| `/projects/:id/cost-budget` | Spend | `ProjectDetailView` | `CostBudgetTab` supplies its header and budget controls |
| `/projects/:id/tasks` | Work | `TaskTrackerView` | Board and Graph switch above mode controls, scrollable Board lanes, graph task chooser, ticket or relation selection and explicit task or ticket inspection |
| `/projects/:id/plugins` | Plugins | `PluginsView` | Searchable catalog table, services and plugin inspection |
| `/projects/:id/plugins/:pluginSlug` | Domain | `PluginDomainView` | workflows and canonical saved information/files |
| `/projects/:id/plugins/:pluginSlug/workflows/:templateKey` | Workflow details | `WorkflowDetailView` | effective workflow contract and the same scoped records/files |
| `/projects/:id/workflows/:templateKey` | Configured workflow details | `WorkflowDetailView` | exact project/repository/user workflow contract selected from Home; return to that project's Home |
| `/projects/:id/library` | Library | `LibraryView` | Saved information and Files with typed source identity, filters and shared reader, plus project Notes and [Inbox](./project-inbox.md) |
| `/projects/:id/agents` | Agents | `AgentsView` | native project sources, Add/Edit and explicit saved-default adoption |
| `/projects/:id/finance` | Finance | `FinanceView` | Full-width horizontal Overview / Expenses & income / Reports, compact shared filter chips, stable loading region; contextual record and request inspection without inferred task links |
| `/accounts` | Accounts | `AccountsView` | Service cards across projects with an account chooser, project links, Test, Manage and reusable Account setup |
| `/patterns` and `/patterns/:patternId` | Patterns | `PatternsView` | installation-wide searchable guidance, selective Markdown reading and ordinary add/edit/delete |
| `/projects/:id/connections` | Connections | `ConnectionsView` | Project service cards with attached accounts, messaging setup, connectivity and diagnostics |

`/projects` redirects to Overview and does not own a shell. Replaced human
routes have no forwarding shims. Their shared backend APIs and records remain.
The configuration child components deliberately do not create a second
shell. `ProjectDetailView` supplies it. Project Home is the exception inside
that nested router because `HomeConsoleView` and its setup child own their complete page chrome.

## Mode continuity

Work uses one wrapper for Board and Graph.

```text
Project page header
  -> Board / Graph switch + view-specific controls
  -> Board filters, or selected task switcher + completion and task controls
  -> mode content (only this region changes)
```

Changing project preserves the current operating route. Board is the default.
Automated cards show whole-task usage. Manual cards omit it. Graph retains
the selected task independently of Board filters. The task chooser identifies
the task by number and title, followed by status, completion, lifetime usage
when applicable and Task details. Ticket nodes show their own usage.
Graph filters change visible tickets without changing the task total. Usage
wraps under the controls at narrow widths. On a shallow canvas the selected
ticket uses a narrow side inspector with the full title and sticky actions.
Fit reserves space around the visible inspector, minimap and controls.
Inspecting a ticket preserves the camera. Current recenters the active node.

Overview and project Home share `HomeDashboard`. On wide Overview layouts,
the first-review acceptance figure in Current work opens Usage. Project
Home uses that space for setup. Active tasks open the matching graph. Returning restores the task
filters, list position and focus. Usage pairs token metrics and
a keyboard-accessible daily chart with a ranked Agent, Model or Agent + model
breakdown. The full breakdown and daily table carry exact counts. Project
visibility filters apply to global Usage.

Accounts and the Services section of Connections use `AccountInventory`.
Each service shows one matching account at a time. A service with more than
one match offers a switcher in its heading. The choice stays local to the
directory. Global Accounts exposes Test and project links. Project Services
keeps Add and Manage in context, with separate attachment controls.

Library URLs preserve `tab=saved|files`, `plugin`, `type` and
`item=<source-kind>:<id>`. The `tab=notes` workspace keeps its search,
selection and draft local to the current project. Leaving a changed draft
requires confirmation. The notes list stays mounted while searching,
including when there are no matches. Opening a note or starting a draft
adds a sheet beside the list. At a workspace width of 670px or less, the
sheet occupies the column and **All notes** returns to search. Tag buttons
focus the filtered list, keeping the reader alongside it where space permits.
The outline moves focus to the selected heading. At 950px of workspace
width the navigation sits beside the article. Below that width a shortcut
above the text leads to the outline beneath it.

The [Inbox tab](./project-inbox.md#check-the-receiving-project) shows the
project unread total throughout Library. The `tab=inbox` view filters by
folder, kind and sender. **Refresh Library** keeps the selected message
open while it still matches. A project switch clears selection and filters.
Late responses cannot carry messages or counts into another project.

Switching projects preserves reusable filters and
domain/workflow identity, clearing selected record/file/task/ticket/request IDs.
Contextual configured-workflow links carry the exact template key. Plugin workflows
retain their plugin slug and domain route; project/repository/user workflows
without a plugin use the contextual `/projects/:id/workflows/:templateKey`
detail route. This route has no catalog/list owner. The plugin catalog remains
distinct from domain and workflow pages.
