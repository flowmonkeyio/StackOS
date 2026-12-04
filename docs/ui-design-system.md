# UI Design System

The canonical reference. Tokens live in code; rules live here. If you find yourself making a one-off button, you're wrong — extend the primitive instead.

There is no exposed design-system route in the shipped app. The operator UI is
the reference surface; keep demos and action prototypes out of production
routes.

## 1. Product UI principles

1. **Operational, not promotional.** This is admin tooling. Calm > exciting.
2. **Density is a feature.** Operators scan many rows. 13/18 body, 32px controls.
3. **Observer-first.** Agents own workflow execution. The UI shows state, history, readiness, and artifacts, with explicit local-admin and human-decision writes only through their registered surface contracts. See [desktop mutation boundary](./ui-redesign-direction.md#3-desktop-mutation-boundary); this does not imply every proposed control is implemented.
4. **Keyboard-readable.** Every control reachable with `Tab` + `Enter`/`Space`. Focus rings always visible.
5. **Predictability over delight.** Same shape, same place, same shortcut, every screen.
6. **State is information.** Loading, empty, stale, error, disabled — all explicit, all consistent.

## 2. Visual language

- Neutral grayscale base; one lime interaction accent from the semantic tokens.
- Status tones used semantically only: emerald (success), amber (warning), red (danger), blue (info), and neutral gray.
- Subtle borders > heavy shadows.
- Radius scale: xs 4px, sm 6px, md/lg 8px, xl 10px. Controls use sm,
  cards use lg, and dialogs use xl.
- Dark mode flips the semantic layer; component CSS does not branch.

## 3. Tokens

All defined in `ui/src/design/tokens.ts` and mirrored as CSS variables in `colors_and_type.css`. Categories:

| Token group | Examples |
|---|---|
| Color · surface | `bg.app`, `bg.surface`, `bg.surfaceAlt`, `bg.sunken`, `bg.inverse`, `bg.providerInverse`, `bg.overlay` |
| Color · foreground | `fg.strong`, `fg.default`, `fg.muted`, `fg.subtle`, `fg.disabled`, `fg.inverse`, `fg.link`, `fg.onAccent` |
| Color · border | `border.subtle`, `border.default`, `border.strong`, `border.focus` |
| Color · accent | `accent.primary`, `accent.primaryHover`, `accent.primarySubtle`, `accent.primaryFg` |
| Color · status | `success.*`, `warning.*`, `danger.*`, `info.*`, `neutral.*` |
| Spacing | `0–24` (4px grid) |
| Radius | `xs:4`, `sm:6`, `md:8`, `lg:8`, `xl:10`, `full` |
| Shadow | `xs`, `sm`, `md`, `lg`, `xl` |
| Z-index | `dropdown:1000`, `sticky:1100`, `popover:1200`, `tooltip:1300`, `modal:1400`, `toast:1500` |
| Typography | `display.lg`, `display.md`, `h1`, `h2`, `h3`, `body.lg`, `body`, `body.sm`, `overline`, `mono` |
| Layout | `width.narrow:768`, `width.default:1280`, `width.wide:1536`, `sidebar:240`, `topbar:52` |
| Focus | `ring.width:2`, `ring.offset:2`, `ring.color: border.focus` |

**Rule:** components consume semantic tokens. They never reference raw palette values.

## 4. Layout rules

- Sidebar: 256px desktop rail.
- The project picker directly precedes the scrollable project navigation.
  Home, Work, Automations, Library and Finance lead without a category heading. **Setup**
  contains Connections, Spend, Agents and Plugins. The following **Plugins**
  group contains direct enabled-domain links. Finance remains visible before
  enablement and owns its setup screen; Plugins is a catalog, not an activation
  step. Domain links never expand into Data/Workflows submenus.
- A separated **App** footer holds Overview, Accounts, Backups, and Patterns outside the
  project navigation scroll, above the theme control. All four are available
  without a project. Backups retains the global `/setup` route.
  Domain-specific surfaces are plugin contributions or generic resource links,
  not new top-level product lanes. The root `/` shows local system status and
  active work across projects; `/projects/:id` is the project Home. Both retain
  existing Usage followed by Connected tools. See
  [`ui-redesign-direction.md`](./ui-redesign-direction.md).
  There are no Attention, Activity, Execution, Catalog, Data & evidence,
  Settings, Diagnostics or Advanced navigation wrappers. Work owns contextual
  results/history; Library owns saved information/files; domain pages own their
  workflow details. Finance request inspection stays at its origin even before
  a tracker task exists. See the [route map](./ui-page-layout-map.md).
- Patterns uses global `/patterns` list and `/patterns/:patternId` reading
  routes. Search, source selection and clickable freeform tags combine through
  the shared bounded catalog operation. Source badges are server-derived
  metadata. Add/edit uses ordinary fields and sanitized Markdown preview;
  shared dialogs protect dirty drafts and confirm app-wide deletion.
- Top bar: 52px. Sticky. Solid `bg.surface`, no blur.
- Page content: max `1536px` (wide), `1280px` (default), `768px` (reading).
- Page header: title, slug, description, and utility controls (right). Breadcrumbs optional, above title.
- Tab bar separates the page header from page body. 32px tab height, 2px active underline in `accent.primary`.
- Dense goal-oriented console pages may use `SubNav` as an in-page section
  rail: vertical on desktop, horizontal on narrow screens, with one rendered
  section at a time. Keep section labels task-oriented rather than
  schema-shaped.
- List pages: filter bar (sticky), table, pagination/footer. Bulk action bar appears on selection, takes filter bar's slot.
- Detail pages: page header, tab bar, tab content. No nested cards.
- Product controls support inspection and explicitly registered local-admin/human-decision operations. They do not create a second workflow execution path; setup writes must follow the operation's browser-safe contract.
- Workflow UI is generic. Templates, run plans, resources, artifacts, context,
  action schemas, and plugin nav render through reusable renderers; do not add
  per-workflow or per-channel pages for campaign creation, content production, or
  provider-specific steps.

## 5. Component usage rules

**UiButton.** Default `secondary`. Reserve `primary` for the main permitted action on the surface: navigation, a local utility, or an explicitly registered setup/human-decision operation. `danger` is reserved for explicit local-admin revocation/destructive controls. Icon-only slots center the supplied icon in both axes; the button owns the hit target and the icon keeps its declared dimensions.

Content defaults to centered. Use `align="start"` for full-width menu choices
instead of competing justification utilities; icon-only buttons stay centered.

**UiCard.** For real things such as projects, plugins, runs, resources, and integrations. **Never nested.** When you want a card inside a card, you want a `UiPanel` or a `UiSectionHeader` + plain divider.

**UiSectionHeader.** Use for section titles inside a page, panel, or card. Keep actions in the action slot; they align right on desktop and wrap below the heading copy on narrow screens so titles and descriptions never squeeze into one-word columns.

**UiDialog.** Header / body / footer. Footer right-aligned, ghost cancel + primary confirm. Trap focus. `Esc` requests close; the owning flow protects unsaved or in-flight work. The backdrop teleports to `body` and covers the viewport independently of page spacing, scrolling or transformed ancestors. The canonical close control is a nonshrinking `UiIconButton` at `md` (32 × 32px), with a centered 16 × 16px registry close icon aligned to the first header row.

When pending work disables every control, the dialog frame remains a
programmatic focus target and contains Tab/Shift+Tab. The owning flow can move
focus to the retained title when disabling the focused action; it does not
enable close or another submission to keep keyboard focus inside.
The top dialog also recovers focus to its frame after content disables or
removes the active control. Tab and Shift+Tab recover into its
enabled controls, preserving nested overlay ownership and final opener return.

Use `layout="detail"` for stable reading/editing dialogs. This opt-in preset has height `min(880px, 100dvh - 48px)`, fixed header/footer regions and one flexible, vertically scrolling body with `min-height: 0`. Width still follows `size` (`lg` is 672px) and the viewport clamp. Long headings wrap to two lines with their full text available as the title; the body wraps long content and prevents horizontal overflow. The default content-sized dialog remains unchanged. A detail flow keeps one shell mounted while switching its internal content; the flow owns identity, retained reading/draft state and intentional focus, never the primitive.

`detailHeight` optionally sets the detail frame's preferred height while keeping
the same viewport clamp. Project setup uses 720px through catalog loading,
errors, host and optional-field changes, and pending submission.

**UiSelect.** Menus portal to `body`, flip above the trigger when needed, and
scroll within the available viewport space. Opening or navigating options never
scrolls the containing form. The shared overlay stack owns menu layering;
Escape closes the menu first, and Tab/Shift+Tab continue from its logical trigger
in the parent dialog. Search, grouped/disabled options, slots and right metadata
retain the same contract. Standalone menus do not lock page scrolling.

`UiPopover` also joins this stack without locking page scroll. Its portaled
select descendants share logical pointer ownership, so interacting with search
or options stays inside the parent; menu-first Escape and final trigger focus
follow the same opening order.

**UiSidePanel.** Right edge, 480px default, 720px for editors. Same H/B/F structure as dialog.

Dialogs and side panels share `overlayStack.ts`: opening order owns layering and keyboard handling, only the top overlay handles Escape/Tab, and the body remains locked until the final overlay closes. Closing restores the opener; removing a lower overlay preserves the surviving overlay's final return target. Do not add local stacking wrappers around these primitives.

`UiConfirmDialog` places its explanation and optional supplemental slot content
in the body, between the title and actions. `UiDialog.describedBy` links an
accessible description supplied by body content; ordinary dialog descriptions
remain in the header. Confirmation actions and dismissal keep their existing
flow ownership, including pending and unsaved-edit guards.

**UiToast.** Top-right, 320px, auto-dismiss after 5s except `danger` (sticky). One queue, max 3 visible. Live region.

**UiFormField.** Label + control + help OR error (not both) + dirty indicator. 12–16px between rows.

**UiCallout.** Use sparingly. One per region. `info` for context, `warning` for attention, `danger` for failure, `success` for confirmation.

**Status and badges.** Lifecycle state uses `StatusBadge` with a domain and
status key. `UiBadge` may be used for compact metadata chips such as provider,
kind, scope, or count descriptors. When a `UiBadge` represents state, derive
its tone from `resolveStatus()` rather than inline string comparisons.

**Tables.** Compact density (32px row), comfortable for editor density
(40px row). Never auto-wrap; use `truncate` + tooltip on overflow. Sticky
header. Selection column: 32px. Long ledgers and catalog registries should use
`DataTable`'s `max-height` so rows scroll inside the table region, and
master/detail pages should pass `selected-id` to keep the active row visible.

**Work cards and task header.** Concept 3 keeps title/status primary, then
quiet Input / Cache / Output slots and a fixed 56px execution footer. Graph
tickets are 328 × 224px. Board columns have a 336px minimum; cards start at
224px tall and grow with their wrapping header. Priority, Auto (accessible as
Automated task delivery), completed/total counts and state labels remain fully
visible. The body and 56px footer follow the header in normal flow, including
large counts and run-action controls. Manual work uses the same minimum card
geometry and omits usage. Current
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
has no Graph handles. The contextual task header groups identity/Automated,
status and completion, inline task-lifetime usage, then Task details. At narrow
desktop container widths it uses two fixed rows; changing values never selects
the layout. Redundant ticket/dependency counts and an extra agent row are absent.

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
- All interactive elements have a focus ring (2px outline, 2px offset, `--color-border-focus`).
- `aria-label` on icon-only buttons.
- Dialogs trap focus, restore on close, label via `aria-labelledby`.
- Toasts go in a `role="status"` live region (or `role="alert"` for danger).
- Keyboard: `?` opens shortcut help, `⌘K` opens command palette, `j/k` move list selection, `Esc` cancels.
- Headings are semantic (`<h1>` per page, then nested), not styled `<div>`s.
- Tables use `<th scope>`. Sort buttons inside `<th>` with `aria-sort`.
- Forms: every input has a `<label for>`. Errors linked via `aria-describedby`.

## 7. Desktop scope

Selected-server catalogue projects expose Work and Automations through the
existing components. Automations uses explicit computer IDs/status without an
automatic selection, placement-aware timing copy, bounded manually refreshed
history and focused Work links. It excludes local folder lookup, usage streams,
abort and graph controls; standalone retains those existing consumers. Keep
pending writes locked and uncertain outcomes visible with the retained draft;
require explicit authoritative refresh before another write. Label transient
retained data stale and clear private state on authority loss.

This is a local desktop operator console. Design, QA, and screenshots target the
desktop viewport used by Playwright (`1280x800`) plus wide desktop inspection
when a dense table or artifact needs it. Mobile-specific drawers,
full-screen dialogs, and breakpoint tours are intentionally out of scope.

## 8. Dark mode

- Triggered by `data-theme="dark"` on `<html>`.
- Component CSS uses tokens only. **Do not write `dark:` Tailwind variants** in components.
- Backgrounds invert (lightest → darkest), foregrounds invert, borders soften.
- Status tones desaturate slightly to avoid neon in low light.
- Focus ring keeps the same accent — recognition matters across themes.

## 9. Anti-patterns

- ❌ Marketing hero sections with oversized type or background gradients.
- ❌ Cards inside cards. Panels inside cards is fine. Cards inside panels is fine.
- ❌ Decorative gradients, mesh, blobs, glass/blur backgrounds.
- ❌ Emoji as status indicators.
- ❌ Hand-rolled icon SVG when `UiIcon` / Heroicons ships one.
- ❌ Two primary buttons in one cluster.
- ❌ Toast for non-actionable info that belongs in the page state.
- ❌ Spinners on synchronous transitions.
- ❌ `dark:bg-...` in component code — use semantic tokens instead.
- ❌ Bouncy / spring animations.
- ❌ Purple as a primary brand color.
- ❌ Hidden focus styles (`outline: none` without replacement).
