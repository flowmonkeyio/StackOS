# Console layout and interaction guide

This guide covers the revised [interactive console](index.html#overview). Use it for page composition and behavior alongside the [design system](DESIGN.md) and [theme tokens](.impeccable/design.json). It replaces the original opening layout examples in **Colors**, **Layout**, **Navigation** and **Do's and Don'ts**. This includes the orange lead tile, coral task progress in the Overview table, beside-title return link and the 1160px and 690px summary breakpoints retained in the original token file. Palette, typography and control shapes stay the same.

## Read the workspace at a glance

The top bar stays app-wide. The labeled rail and project selector identify the project in scope. Enabled plugins starts closed. The project selector opens next to the button. On phones, **Project pages** reveals the same names.

1. **[AI tool connections](index.html#overview/tool-budgets)** leads the page. Compare each reported allowance, its remaining and used percentages, and the next reset in Pacific time. Forty segments show the remaining share. Under 10% uses orange and still shows the precise number. A tool without a reported budget keeps a compact status row. Both the list and the tool inspector use the same component.
2. **[Active tasks](index.html#overview)** shows all 11 running examples with individual ticket progress. Teal segments in this table mark completed tickets. The board retains its coral progress treatment. Switch to Stopped, Waiting or All to see two, three or sixteen records respectively. The task jump beside the title scrolls to the table. Searching and returning from a task retains the filters. Delivery activity and local service share the space beside or below the list.
3. **[Usage](index.html#overview/usage)** shows the six trends, daily token types and ranked breakdowns. The information button beside first-review acceptance explains the denominator. The chart opens the daily records. A date change affects recorded activity while the budget snapshot and current tasks keep their own timestamps.
4. **Connected tools** shows the external service accounts and test results. Closing a service inspector returns to its row. The concept index remains available in navigation. There is no page footer.

Widths below refer to available content after navigation and gutters.

| Available width | Layout |
| --- | --- |
| Up to 707px in AI tool connections | Stack the tools and keep each model with its own reset. |
| Above 707px | Pair tools with comparable amounts of information. |
| Below 730px in the task area | Put activity and local service below the full task list, one per row. |
| From 730px | Pair activity and local service below the list. This includes the 1140px window with the rail open. |
| From 1110px with at least seven active records in scope | Give the table two thirds and stack activity plus local service in the remaining third. Determine the layout before applying search filters to prevent a sideways jump. |

## Change a project or workflow

- In [Projects](index.html#projects), drag a grip or use the arrows on a row. With row controls focused, Alt or Option with Up, Down, Home or End moves the same project. The chooser reflects the change immediately. When a filter or sort obscures the sequence, return to project order first.
- On [workflow details](index.html#workflow/engineering-tracked-delivery), the return control sits **above the title**, aligned with the start of the page. It names the originating list or setup view. A direct link falls back to the workflow’s domain. Returning restores the previous reading position and open details.
- In [Project setup](index.html#setup/updates), the striped segments represent available updates. In the meter, blue indicates queued or active work, solid ink indicates verified readiness, and gray represents unverified results. The legend names the applicable states. The separate row badges retain their own named status colors. **Requested scope** describes the work the agent should perform. Read the verified count to see how much is ready.
- Choose [Update](index.html#setup/single-update?show=launch-setup) on one result or [Update all](index.html#setup/updates?show=launch-setup) above the list. Check names and versions before confirming. Use **Check** or **Refresh** to advance the sample. A verification-only row is excluded from both actions.

## Inspect dependencies

[Work](index.html#work) keeps lane titles on the board. In the [graph](index.html#graph/parallel), open the [task picker](index.html#graph?show=pick-task) and search by title, number or status. Each result has one status, a ticket count and a check for the selected task.

The prototype uses StackOS’s existing graph panel, ticket nodes, layout, filtering, focus and viewport logic with local sample data. Select a ticket or edge to trace the connected work without moving the camera. **Current** returns to the active ticket and the fit control shows the whole graph. The inspector returns to the same selection. Board and graph keep their own scroll and zoom state.

All edits and checks in this guide run in the local sample. See [coverage](REVIEW.md) and [verification results](verification.json) for the implementation boundary.
