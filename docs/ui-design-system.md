# UI Design System

Use the [console design guide](../ui/src/design/DESIGN.md) for visual and
engineering rules, the [page layout map](./ui-page-layout-map.md) for route
ownership and the [component inventory](./ui-component-inventory.md) for
implementation. Inspect real operator screens in both themes. Demos and action
prototypes stay outside production routes.

## 1. Product UI principles

1. **Show the current work first.** Put scope, the selected item and its condition where operators can scan them. Keep exact values and provenance available on inspection.
2. **Respect action ownership.** Agents own workflow execution. The console shows state, history, readiness and artifacts. Local administration and human decisions use explicit registered surface contracts. See the [desktop mutation boundary](./ui-redesign-direction.md#3-desktop-mutation-boundary).
3. **Keep a stable place.** Preserve scroll position, keyboard focus, filter intent and valid drafts across reads within the same scope. Retire data and actions when a project, item or permission changes.
4. **Name the state.** Distinguish initial load, refresh, empty results, missing history, denied access, error and recovery. Explain disabled controls. Announce meaningful changes without repeating every poll.
5. **Support the keyboard.** Provide a logical Tab sequence, visible focus, named controls and keyboard alternatives for dragging, hover and chart inspection.

## 2. Visual language

- Use a warm canvas, raised neutral surfaces and ink for primary actions and selected navigation. The Mac app icon, console header and favicon share five stacked stones with one orange stone. Keep coral for focus and specific data series. Give every tool the same neutral surface.
- Use Inter for interface text and JetBrains Mono for identifiers or technical values. Keep numbers tabular where columns update. Let names and labels wrap before reducing type.
- Group related navigation and actions in compact rounded controls. Give panels and fields distinct surfaces and radii. Reserve elevation for actual depth, especially menus, dialogs and drawers.
- Local chart legends define each series. Daily tokens uses ink Input, striped coral Cache and ochre Output. Pair marks with labels, exact counts and a keyboard path to the table. Distinguish measured zero from unavailable coverage.
- Keep the first-review acceptance scale fixed at 0–100%. Let the line markers extend into the chart padding so the whole dot remains visible at either limit. Leave gaps for missing readings.
- The console supports both light and dark themes and reduced motion. Reuse shared focus, overlay, loading and transition styles so every state stays recognizable.

## 3. Tokens

[Foundation CSS](../ui/src/design/colors_and_type.css) and the paired
[TypeScript tokens](../ui/src/design/tokens.ts) own the shared vocabulary.
[Shell CSS](../ui/src/shell.css) owns responsive dimensions. Components consume
semantic variables. For example, the active ink treatment combines the button
surface and its foreground in both themes.

| Family | Implementation |
| --- | --- |
| Surfaces | `--bg`, `--panel`, `--soft`, `--color-bg-surface`, `--color-bg-sunken` |
| Text and focus | `--text`, `--muted`, `--color-border-focus`, `--on-button` |
| Selection and feedback | `--active-ink`, `--hover`, semantic success, warning, danger and info tokens |
| Spacing | 4px scale, with `--edge` at the document edge and `--space` between dashboard panels |
| Radius | xs 5px, sm 10px, md 16px, lg 20px, xl 21px, full |
| Motion | Fast 120ms, base 200ms, slow 240ms. Respect reduced motion for transitions and progress indicators. |
| Layering | Sticky 100, dropdown 1000, overlay 1100, modal 1200, popover 1300, tooltip 1400, toast 1500. Use the shared overlay stack for nested interactions. |

## 4. Layout rules

- `App.vue` owns the masthead, document scroll and current project rail. The masthead places the brand beside App navigation and utilities. Overview, Accounts, Backups and Patterns work without a selected project. Projects opens the directory at `/?view=projects`. Backups retains `/setup`.
- The chooser sits above Home, Work, Automations, Library and Finance. **Setup** holds Connections, Spend, Agents and Plugins. On desktop, **Enabled plugins** starts open. Preserve the operator’s choice to collapse it across navigation and resizing. Finance remains visible before enablement and owns setup. Plugins is a service catalog. Domain pages own their workflows and scoped Library links.
- Center the document within 2060px. Keep the desktop rail within the viewport, with the chooser, Projects and Local service always reachable. Give overflowing links one native scroll area. Keep the focused or selected link visible after resizing without moving the page. At 940px and below, put App navigation on its own row and expose project links through **Project pages**.
- Overview and project Home share a dashboard. Give the project its name once in the heading. Align the first row with the navigation below the chooser when the header fits on one line. Let longer names and actions wrap.
- At desktop widths, group Current work, AI tool connections and Delivery activity across the top. Active tasks spans the dashboard at every width. As space narrows, keep the work filters and Task queues together above the list. Follow the [dashboard layout](../ui/src/design/DESIGN.md#layout) for the column changes.
- Keep Local service beside Projects in the rail footer. A single control pairs a status dot with the version and a small settings icon. Show Warning or Offline in place of the version when attention is needed. Keep full details and recovery actions in the service inspector.
- Changing the reporting period updates Delivery activity and Usage. Tool balances keep their own check times, and task membership and lifetime values keep their own scope. A task opens its graph. Preserve the search, filters, scroll position and focus on return.
- Show ticket completion as one continuous bar and an exact fraction in Active tasks, on the Work board and beside the selected task in Graph. For AI tools, pair a liquid level with the exact balance, model scope and Pacific reset. Use amber below 10%.
- Accounts and project Connections share a service grid. One card shows one matching account, with Add in the header and Manage beside the verification result. Use the service name to switch between multiple matches. Global Accounts includes project links and Test. Connections shows the accounts attached to the current project.
- Work owns results and history in context. Library owns saved information, files, [project notes](./project-notes.md) and the [project Inbox](./project-inbox.md). Finance requests remain inspectable at their origin even without a task. Use shared renderers for workflows, run plans, resources, artifacts, context, action schemas and plugin navigation. Keep execution in its registered operation path.
- Notes pairs folder search with a Markdown workspace. On narrow screens **All notes** returns to the list. Preserve drafts across conflicts and keep syntax examples inert. The reader uses the local resolver for navigation and suppresses external HTML, images and links before sanitizing the preview.
- Patterns uses the app-wide `/patterns` list and `/patterns/:patternId` reader. Search, scope and freeform tags combine through the bounded catalog operation. Source badges come from server metadata. Preserve sanitized Markdown, dirty draft protection and deletion confirmation.
- Use the page header for title, scope, contextual return and utilities. Allow actions to wrap without squeezing labels. Reserve independent scrolling for the relevant table, lane, inspector or other bounded content. Preserve selection and page width during empty, error and refresh states.

## 5. Component usage rules

**UiButton.** Default `secondary`. Reserve `primary` for the main permitted action on the surface: navigation, a local utility, or an explicitly registered setup/human-decision operation. `danger` is reserved for explicit local-admin revocation/destructive controls. Icon-only slots center the supplied icon in both axes; the button owns the hit target and the icon keeps its declared dimensions.

Content defaults to centered. Use `align="start"` for full-width menu choices
instead of competing justification utilities; icon-only buttons stay centered.

**UiCard.** For real things such as projects, plugins, runs, resources, and integrations. **Never nested.** When you want a card inside a card, you want a `UiPanel` or a `UiSectionHeader` + plain divider.

**UiSectionHeader.** Use for section titles inside a page, panel, or card. Keep actions in the action slot; they align right on desktop and wrap below the heading copy on narrow screens so titles and descriptions never squeeze into one-word columns.

**UiDialog.** Header / body / footer. Footer right-aligned, ghost cancel + primary confirm. Trap focus. `Esc` requests close; the owning flow protects unsaved or in-flight work. The backdrop teleports to `body` and covers the viewport independently of page spacing, scrolling or transformed ancestors. The canonical close control is a nonshrinking `UiIconButton` at `md` (34 × 34px before narrow-screen adjustments), with a centered registry close icon aligned to the first header row.

When pending work disables every control, the dialog frame remains a
programmatic focus target and contains Tab/Shift+Tab. The owning flow can move
focus to the retained title when disabling the focused action; it does not
enable close or another submission to keep keyboard focus inside.
The top dialog also recovers focus to its frame after content disables or
removes the active control. Tab and Shift+Tab recover into its
enabled controls, preserving nested overlay ownership and final opener return.

Use `layout="detail"` for stable reading/editing dialogs. This opt-in preset has height `min(880px, 100dvh - 48px)`, fixed header/footer regions and one flexible, vertically scrolling body with `min-height: 0`. Width still follows `size` (`lg` is 700px) and the viewport clamp. Long headings wrap to two lines with their full text available as the title; the body wraps long content and prevents horizontal overflow. The default content-sized dialog remains unchanged. A detail flow keeps one shell mounted while switching its internal content; the flow owns identity, retained reading/draft state and intentional focus, never the primitive.

`detailHeight` optionally sets the detail frame's preferred height while keeping
the same viewport clamp. Project setup uses 720px through catalog loading,
errors, host and optional-field changes, and pending submission.

**UiSelect.** Menus portal to `body` and flip above the trigger when needed.
Preserve each option’s natural height. For variable rows use `fitOptions` to
open on the selected option with as many complete neighbors as fit. Keep the
search field above the list and place outer spacing outside option hit areas.
Clicking a gap must leave selection and keyboard focus intact. Preserve the
native scrollbar, text selection and touch scrolling. Arrow keys move within
the list without scrolling the form. Escape closes the top menu. Tab and
Shift+Tab continue from its logical trigger in a dialog. Standalone menus
leave the page free to scroll.

**Service cards.** The Services tab counts all active provider groups in the
project. Filter counts refer to accounts within the current search and category.
Search includes accounts hidden behind the current choice. Changing the visible
account affects only its card. Keep the selection through refresh while that
account still matches. Move attention to a surviving heading or search control
if an action disappears, never to the same action on a different account.

Reserve the footer for the latest test attempt, its time and actions. A
connection can be Connected and still have an Untested or Failed verdict.
Announce progress and results in place, keeping the surrounding cards still.
Open the verdict or Manage for full diagnostics. Show a settings issue at
Manage separately from the test. On a failed Accounts refresh, keep valid
cards visible and put the last read time and details under **Stale data** beside Retry.

`UiPopover` joins the stack without locking page scroll. Keep the panel 4px
from its anchor when space permits. Flip to the other side if it fits there,
then clamp both axes to the client area with 8px margins, excluding scrollbars.
Recheck placement when content arrives, the anchor or viewport resizes, or
the page scrolls. Keep long content scrollable and every action reachable.
Portaled selects share pointer ownership with the panel. Escape closes the
menu first and focus returns to the opener when the panel closes.

**UiSidePanel.** A right-edge panel defaults to 480px. Choose the size for the content and clamp to the viewport. Keep its body scrollable between the header and footer. Add Account and Connection drawers reserve both footer action slots across steps.

Dialogs and side panels share `overlayStack.ts`: opening order owns layering and keyboard handling, only the top overlay handles Escape/Tab, and the body remains locked until the final overlay closes. Closing restores the opener; removing a lower overlay preserves the surviving overlay's final return target. Do not add local stacking wrappers around these primitives.

`UiConfirmDialog` places its explanation and optional supplemental slot content
in the body, between the title and actions. `UiDialog.describedBy` links an
accessible description supplied by body content; ordinary dialog descriptions
remain in the header. Confirmation actions and dismissal keep their existing
flow ownership, including pending and unsaved-edit guards.

**UiToast.** Use the shared live queue for short notifications, up to three visible. Keep recovery actions with the affected content.

**UiFormField.** Associate the control with a label and the applicable help or error. Show when a value has unsaved changes.

**UiCallout.** Use sparingly. One per region. `info` for context, `warning` for attention, `danger` for failure, `success` for confirmation.

**Status and badges.** Lifecycle state uses `StatusBadge` with a domain and
status key. `UiBadge` may be used for compact metadata chips such as provider,
kind, scope, or count descriptors. When a `UiBadge` represents state, derive
its tone from `resolveStatus()` rather than inline string comparisons.

**Tables.** Use `DataTable` for shared sticky headings, sorting, hover,
selection and row actions. Give long lists an explicit scroll region where
needed. Keep selected rows visible. Preserve readable labels and access to
the full value when a compact cell truncates. Use the responsive layout for
narrow windows and keep distinct keyboard targets for row actions.

**Work cards and task header.** Put the title, status and priority above
Input, Cache and Output. Board columns fit one to four lanes according to
the available width. Cards grow from 224px with wrapping titles, counts and
state. Keep controls and the execution footer in flow. Manual work uses the
same minimum card geometry and omits usage. Current
execution uses the canonical host mark, readable recorded role and exact model;
retained execution is explicitly `Last:`. The same footer slot shows compact
Work time (`0m`, `<1m`, `14m`, `2h 22m`, `1d 4h`) with an accessible Work time
label, independently of identity, automation or tokens. The canonical
`work_duration` projection unions recorded managed invocation intervals across
delivery, review and repair; task totals union all ticket intervals, counting
overlap once. Queued, stopped and reopened gaps add nothing. Recorded duration
has no coverage qualifier; coverage remains in the data. Unavailable history
shows `N/A`, never a guessed zero.
Only the exact owned live identity in that projection can extend its total after
`observed_at`, once, using the shared Work heartbeat without per-card timers.
Stopped, closed and disconnected observations freeze at the supported total;
the final receipt replaces the provisional observation. Lifecycle dates retain
their own meaning and never fill missing duration. Work time is invocation wall
time, including unobserved machine sleep, not CPU-active time.
Task and shared ticket details use the same presentation and omit duplicate
Started facts. Ordinary assignment
never invents an occurrence. Genuine prerequisites use actual ticket titles
in a bounded bottom-edge badge with full text available on inspection. Board
has no Graph handles.

**Work Graph.** The task number and title form the searchable switcher.
Keep one status per option. Place completion, lifetime usage when applicable
and Task details within reach as the toolbar wraps. Use 328 × 224px tickets.
Selection highlights dependency direction, dims unrelated tickets and shows
the full title and metadata in a compact inspector. Preserve the camera when
selecting a ticket, opening Details or returning. Fit measures the current
inspector, controls and minimap. Current centers the active node.

**StackOS renderers.** `TemplateRenderer`, `RunPlanRenderer`,
`ResourceViewRenderer`, `ArtifactRenderer`, `ContextQueryRenderer`,
`ActionSchemaRenderer`, and `PluginNavRenderer` render server-sanitized payloads
only. They may format, group, filter by explicit ids, and redact defensively;
they must not infer workflow meaning, choose providers, mutate data, or expose
secrets. Opaque refs such as `credential_ref` are displayable; token-like
fields are not.

Action and execution-context UI should show stable `action_ref`, `context_ref`,
`credential_ref`, provider scope summaries, risk level, output policy,
artifact pointers, and action-call audit metadata. It must not offer internal
generated inventory keys as selectable or callable actions; those are
storage/audit implementation details.

**Detail disclosure.** Use `UiDescriptionList` for compact ungrouped facts,
`UiFactGroups` for grouped detail drawers, and `UiAdvancedJsonPanel` /
`UiJsonSection` for raw sanitized payloads. Do not rebuild custom fact grids
unless the primitive cannot express the layout.

## 6. Accessibility

- WCAG AA contrast for all text (semantic tokens are tuned for this in both modes).
- Use the shared focus ring (3px outline with a 2px offset), an inset ring at clipped edges and the 2px field outline.
- `aria-label` on icon-only buttons.
- Dialogs trap focus, restore on close, label via `aria-labelledby`.
- Toasts go in a `role="status"` live region (or `role="alert"` for danger).
- Use `?` for Help, `⌘/Ctrl+K` for search, `⌘/Ctrl+Shift+L` for theme and `Esc` to close the top layer. Skip to content focuses `#cs-main` without changing the URL.
- Headings are semantic (`<h1>` per page, then nested), not styled `<div>`s.
- Tables use `<th scope>`. Sort buttons inside `<th>` with `aria-sort`.
- Forms: every input has a `<label for>`. Errors linked via `aria-describedby`.

## 7. Desktop scope

Verify the local console in Chromium at small and large desktop sizes,
short-wide windows and phone widths down to 320px. Include both themes,
keyboard-only use, reduced motion, long labels, delayed reads and denied or
failed requests. Check the built entry as well as mounted routes.

Keep the five stones, title and track centered as the native splash gives
way to the console. Only the native splash animates the stones into place.
Hold the last native fill at 94% while the console announces the current
read. A direct browser launch uses an indeterminate track. Respect reduced
motion in both paths. If the entry module fails, replace the artwork and
track with the app icon, a recovery message and Retry at the original URL.

## 8. Dark mode

- Triggered by `data-theme="dark"` on `<html>`.
- Component CSS uses tokens only. **Do not write `dark:` Tailwind variants** in components.
- Backgrounds invert (lightest → darkest), foregrounds invert, borders soften.
- Status tones desaturate slightly to avoid neon in low light.
- Focus ring keeps the same accent — recognition matters across themes.

## 9. Anti-patterns

- ❌ Marketing hero sections with oversized type or background gradients.
- ❌ Cards inside cards. Panels inside cards is fine. Cards inside panels is fine.
- Avoid decorative gradients and glass backgrounds. Preserve active ink, neutral tool cards and the chart patterns.
- ❌ Emoji as status indicators.
- ❌ Hand-rolled icon SVG when `UiIcon` / Heroicons ships one.
- ❌ Two primary buttons in one cluster.
- ❌ Toast for non-actionable info that belongs in the page state.
- ❌ Spinners on synchronous transitions.
- ❌ `dark:bg-...` in component code — use semantic tokens instead.
- ❌ Bouncy / spring animations.
- ❌ Purple as a primary brand color.
- ❌ Hidden focus styles (`outline: none` without replacement).
