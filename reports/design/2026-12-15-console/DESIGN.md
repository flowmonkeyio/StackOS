---
name: "StackOS console concept"
description: "An offline review of local operations across projects, from the active queue to a single ticket."
colors:
  bg: "#f6f6f6"
  bg-dark: "#121310"
  panel: "#fff"
  panel-dark: "#1e1f1c"
  soft: "#f6f6f6"
  soft-dark: "#282a26"
  hover: "#eeeeec"
  hover-dark: "#33352f"
  text: "#20211b"
  text-dark: "#f7f7f0"
  muted: "#5f605a"
  muted-dark: "#b9bab2"
  faint: "#6b6c66"
  faint-dark: "#a3a69c"
  line: "#ececea"
  line-dark: "#32342e"
  line-strong: "#dcdcd8"
  line-strong-dark: "#484a42"
  button: "#202019"
  button-dark: "#f4f3ed"
  on-button: "#fff"
  on-button-dark: "#1f201a"
  nav-ink: "#fff"
  nav-ink-dark: "#20211b"
  accent: "#bd4416"
  accent-dark: "#ff9568"
  accent-bg: "#fff0e9"
  accent-bg-dark: "#3e2a20"
  orange: "#f26435"
  orange-dark: "#ff794a"
  focus: "#b4411c"
  focus-dark: "#ff9467"
  green: "#11754d"
  green-dark: "#75dfab"
  green-bg: "#e8faef"
  green-bg-dark: "#14392b"
  amber: "#955006"
  amber-dark: "#ffc270"
  amber-bg: "#fff3db"
  amber-bg-dark: "#422f1a"
  red: "#bc3240"
  red-dark: "#ff96a3"
  red-bg: "#fff0f0"
  red-bg-dark: "#44282a"
  blue: "#355ca5"
  blue-dark: "#93bffe"
  blue-bg: "#edf3ff"
  blue-bg-dark: "#213451"
  chart-ink: "#201f19"
  chart-ink-dark: "#ecece5"
  chart-red: "#ef6536"
  chart-red-dark: "#ff7848"
  token-output: "#99632f"
  token-output-dark: "#f6bc68"
  chart-green: "#2da97d"
  chart-green-dark: "#52d5a9"
  danger: "#bd2d3d"
  danger-hover: "#a01f30"
typography:
  page-title:
    fontFamily: "Inter, sans-serif"
    fontSize: "clamp(29px, 2.7vw, 41px)"
    fontWeight: 565
    lineHeight: 1.18
    letterSpacing: "-0.034em"
  page-title-compact:
    fontFamily: "Inter, sans-serif"
    fontSize: "28px"
    fontWeight: 565
    lineHeight: 1.18
    letterSpacing: "-0.034em"
  usage-heading:
    fontFamily: "Inter, sans-serif"
    fontSize: "28px"
    fontWeight: 560
    lineHeight: 1.27
    letterSpacing: "-0.025em"
  section:
    fontFamily: "Inter, sans-serif"
    fontSize: "19px"
    fontWeight: 560
    lineHeight: 1.27
    letterSpacing: "-0.025em"
  task-title:
    fontFamily: "Inter, sans-serif"
    fontSize: "16px"
    fontWeight: 595
    lineHeight: 1.35
    letterSpacing: "-0.018em"
  body:
    fontFamily: "Inter, sans-serif"
    fontSize: "14px"
    fontWeight: 425
    lineHeight: 1.48
    letterSpacing: "-0.016em"
  button:
    fontFamily: "Inter, sans-serif"
    fontSize: "13.5px"
    fontWeight: 510
    lineHeight: 1.42
  button-primary:
    fontFamily: "Inter, sans-serif"
    fontSize: "13.5px"
    fontWeight: 525
    lineHeight: 1.42
  field:
    fontFamily: "Inter, sans-serif"
    fontSize: "13px"
    fontWeight: 440
    lineHeight: 1.45
  select:
    fontFamily: "Inter, sans-serif"
    fontSize: "13.5px"
    fontWeight: 460
    lineHeight: 1.45
    letterSpacing: "-0.01em"
  badge:
    fontFamily: "Inter, sans-serif"
    fontSize: "12px"
    fontWeight: 490
    lineHeight: 1.52
  hint:
    fontFamily: "Inter, sans-serif"
    fontSize: "12px"
    fontWeight: 450
    lineHeight: 1.5
  code:
    fontFamily: "ui-monospace, SFMono-Regular, Consolas, monospace"
    fontSize: "12px"
    lineHeight: 1.65
rounded:
  radius: "20px"
  inset: "16px"
  project-rail: "22px"
  dialog: "21px"
  inspector: "26px"
  control: "10px"
  select: "11px"
  search: "13px"
  menu: "14px"
  badge: "50px"
  button: "100px"
  capsule: "60px"
  chart-bar: "5px"
spacing:
  edge: "clamp(14px,1.45vw,26px)"
  space: "clamp(14px,1.4vw,22px)"
  inset: "clamp(15px,1.28vw,22px)"
  field-gap: "6px"
  toolbar-gap: "10px"
  form-gap: "16px"
  board-gap: "16px"
  shelf: "56px"
components:
  button-primary:
    backgroundColor: "{colors.button}"
    textColor: "{colors.on-button}"
    typography: "{typography.button-primary}"
    rounded: "{rounded.button}"
    padding: "7px 18px"
  button-secondary:
    backgroundColor: "{colors.soft}"
    textColor: "{colors.text}"
    typography: "{typography.button}"
    rounded: "{rounded.button}"
    padding: "7px 15px"
  button-secondary-hover:
    backgroundColor: "{colors.hover}"
  button-ghost:
    textColor: "{colors.text}"
    typography: "{typography.button}"
    rounded: "{rounded.button}"
    padding: "7px 15px"
  button-ghost-hover:
    backgroundColor: "{colors.hover}"
  button-danger:
    backgroundColor: "{colors.danger}"
    textColor: "{colors.on-button}"
    typography: "{typography.button-primary}"
    rounded: "{rounded.button}"
    padding: "7px 18px"
  button-danger-hover:
    backgroundColor: "{colors.danger-hover}"
  input:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.text}"
    typography: "{typography.field}"
    rounded: "{rounded.control}"
    padding: "9px 12px"
  choice:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.text}"
    typography: "{typography.select}"
    rounded: "{rounded.select}"
    padding: "9px 11px 9px 13px"
  badge-warning:
    backgroundColor: "{colors.amber-bg}"
    textColor: "{colors.amber}"
    typography: "{typography.badge}"
    rounded: "{rounded.badge}"
    padding: "3px 9px"
  app-nav:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.muted}"
    rounded: "{rounded.capsule}"
    padding: "7px"
    height: "{spacing.shelf}"
  task-card:
    backgroundColor: "{colors.panel}"
    textColor: "{colors.text}"
    rounded: "{rounded.radius}"
  series-control:
    backgroundColor: "{colors.soft}"
    textColor: "{colors.muted}"
    rounded: "{rounded.select}"
    padding: "10px 12px"
---

# Design System: StackOS console concept

## Overview

**Creative North Star — “Daily operations review”**

An operator can start with work across projects, find a stopped task, read the ticket that needs attention and return to the same place. The top bar keeps installation-wide pages together. The chooser and rail identify the project that owns the work.

The [offline concept](index.html) opens without a StackOS login and uses sample records and simulated actions. Open **Concept index** to compare screens, states and dialogs in either theme. **Components** collects the shared controls and their feedback states. These design decisions apply to this review build only. The installed console and public website keep their own design systems.

**Key characteristics**

- Floating navigation separates app pages from the selected project.
- Warm gray surfaces group related records while coral draws attention to measured values.
- A count, period or source stays beside the graphic it explains.
- Dialog frames stay in place while the operator moves between steps.

## Colors

White panels sit on a gray canvas in daylight. At night the canvas deepens to charcoal and the selected destination turns ivory. The names below follow `world.css` in the source archive. The suffix `-dark` records the value of the same property under `[data-theme=dark]`.

### Primary

| Role | Light | Dark | Use |
| --- | --- | --- | --- |
| Charcoal or ivory, `button` | #202019 | #f4f3ed | Base under the active gradient, checked controls, selected date and text selection |
| Foreground, `on-button` | #fff | #1f201a | Type and checkmarks on the solid selection fill |
| Burnt orange, `accent` | #bd4416 | #ff9568 | Selected list options, current day, caret and interactive text |
| Coral, `orange` | #f26435 | #ff794a | Task progress, first-review acceptance and notification dots |
| Focus, `focus` | #b4411c | #ff9467 | Keyboard outline |

The primary action and active navigation use `--active-ink`, a radial gradient over a solid `--button` base. In light mode the gradient runs from #4e4b43 through #2d2b24 to #1e1e19. In dark mode it runs from white to #ecece3. The active navigation label uses `--nav-ink`. Hovering a primary button replaces the gradient with a solid mix of 90% `--button` and 10% `--on-button` in sRGB. The base keeps the label readable when a new action such as **Reconnect** appears under the pointer.

The first tool allowance uses the same orange gradient in both themes. Keep the highlight near the upper-right corner and the white labels over the deeper orange. Read the percentage and reset date to judge availability.

### Neutral

| Role | Light | Dark | Use |
| --- | --- | --- | --- |
| Canvas, `bg` | #f6f6f6 | #121310 | Page, gaps and sticky lane headings |
| Surface, `panel` | #fff | #1e1f1c | Panels, navigation, fields, dialogs |
| Inset, `soft` | #f6f6f6 | #282a26 | Plot area, secondary actions and table headings |
| Hover, `hover` | #eeeeec | #33352f | Pointer feedback on controls |
| Text, `text` | #20211b | #f7f7f0 | Titles, names, values |
| Secondary, `muted` | #5f605a | #b9bab2 | Supporting facts and dates |
| Hint, `faint` | #6b6c66 | #a3a69c | Placeholders and small labels |
| Rule, `line` | #ececea | #32342e | Row dividers |
| Edge, `line-strong` | #dcdcd8 | #484a42 | Field outlines and plot rules |

### Status and charts

Success uses green, warnings amber, errors red and information blue. Pair each text color with its matching `-bg` tint and a readable label. The solid destructive button uses white on #bd2d3d in both modes.

**The Local Legend Rule.** Read each chart against its own labels. The striped coral segment means Stops in Delivery activity and Cache in Daily tokens.

| Mark | Light | Dark | Meaning |
| --- | --- | --- | --- |
| Ink, `chart-ink` | #201f19 | #ecece5 | Done or Input |
| Striped coral, `chart-red` | #ef6536 | #ff7848 | Stops or Cache |
| Ochre, `token-output` | #99632f | #f6bc68 | Output |

## Typography

Inter Variable is embedded in the review file with Latin, extended Latin and Cyrillic coverage. The console uses tabular numbers throughout. Monospace is reserved for identifiers, code and structured records.

| Role | Size and weight | Treatment |
| --- | --- | --- |
| Page title | 29–41px, 565 | 1.18 line height, −0.034em tracking. At 740px and below the title is 28px. |
| Usage heading | 28px, 560 | Starts the detailed report. At 760px and below it is 24px. |
| Section | 19px, 560 | 1.27 line height, −0.025em tracking. Overview task and chart headings use 20px. |
| Board title | 16px, 595 | 1.35 line height. Long task names wrap above progress. |
| Body | 14px, 425 | 1.48 line height, −0.016em tracking. Page descriptions run to 74ch. |
| Controls | 13–13.5px, 440–525 | Field values are lighter than action labels. |
| Hints | 12px, 450 | Help, source and timing details. |
| Code block | 12px, 1.65 line height | Wrap structured content inside the available width. |

## Layout

The desktop console centers within 2060px. Outside spacing scales from 14 to 26px, panel gaps from 14 to 22px and inner padding from 15 to 22px. The rail normally spans 202–250px and sits 16px from the top while scrolling. If it exceeds the available height, the whole rail scrolls with the page.

The opening row places active work, four tool allowances and delivery activity in three equal columns. Next, the task table gets about two thirds of the width alongside acceptance and service or project context. Usage follows with six trends, daily tokens and a ranked breakdown. Tool connections sit below the work.

| Available width | Adaptation |
| --- | --- |
| Up to 1200px | Narrow the rail to 193px and the navigation groups to 50px high. |
| Up to 1160px | Place activity below the first two summaries. Give the task table a full row. |
| Up to 1150px | Use three trend columns. Stack the token chart and ranking. |
| Up to 940px | Give app destinations their own row. Keep the project chooser visible and move its destinations into a drawer. |
| Up to 760px | Use two trend columns and put date fields side by side. |
| Up to 690px | Stack the three summaries. Keep the task name, ticket progress and row action visible. |
| Up to 580px | Expand task inspection and setup to the full viewport. Put the Daily usage switch beside the period on the second line. |
| Up to 390px | Wrap the four token selectors into a two-by-two grid. |

Work uses its own container width. The board shows one lane through 646px, two through 955px, three up to 1449px and four from 1450px. Lanes have 16px gaps and sticky headings. The board scrolls on both axes and remembers its position when returning from the graph.

Filter toolbars reserve space for search and selectors so changing a label or result count leaves the controls in place. At a container width of 1100px or less the toolbar takes a full row. At 845px the gap shrinks from 10px to 8px and Library and Plugins give search its own row. At 610px and below search spans the top row across the shared filter toolbars, with the remaining controls grouped beneath it.

## Elevation & Depth

Flat panels get separation from the canvas. The chart and ranking sit in softer wells. A shadow marks an overlay or a control that can open one.

**Shadow vocabulary**

- **Floating layer** uses `0 16px 48px #28241e1a, 0 2px 10px #28241e09` in light mode and `0 14px 45px #0007` in dark mode. Dialogs, listboxes, calendars and chart tips share it.
- **Project menu** uses `0 12px 40px #16171322, 0 2px 7px #1617130e` in light mode and `0 12px 40px #0009, 0 2px 7px #0004` in dark mode.
- **Modal backdrop** uses `rgb(12 16 21 / 44%)`. A direct handoff keeps it at the same opacity. A confirmation inside an open panel uses a lighter second backdrop at 30%.

**The Stationary Frame Rule.** Keep the dialog header, actions and page still. Move only the content that changed and restore the previous reading position on return.

Reserve the scrollbar gutter on the page and dialog body. The body scrolls independently between the header, optional toolbar and footer. When content overflows, the body becomes a keyboard-focusable region named by the heading, with a 2px accent outline inset by 3px. Opening sends focus to the designated control or heading. Closing returns focus to the opener when it remains available.

Button colors respond in 120ms. A step change starts 12px to the side at 42% opacity and settles in 200ms with `cubic-bezier(.18,.76,.22,1)`. A new step cancels the previous animation on the same element. Chart columns and ranking bars resize inside their plots in 220ms and 250ms respectively. Reduced motion removes CSS animation and transitions. Scripted reveals and feedback use opacity alone for 65ms and 55ms.

## Shapes

The 20px outer panel contains a 16px chart well. The rail uses 22px corners. A normal dialog uses 21px and the larger task inspector uses 26px. Drawers round the exposed left corners on desktop. Fields use smaller radii of 10px for text, 11px for a selector and 13px for search. Pill shapes connect related destinations and actions. Utility icons use circular targets.

## Components

### Navigation

The 56px desktop groups keep Overview, Accounts, Backups and Patterns together. The project chooser sits directly above Home, Work, Automations, Library and Finance. Connections, Spend, Agents and Plugins sit under Setup. Enabled plugins starts collapsed. The active destination uses the contrasting fill and inactive destinations use a soft hover. The chooser opens 8px below its trigger with Active and Archived filters, a search field and a scrollable list.

When a record leads to another page, the **Back to** button beside the title names the origin. Returning restores the project, filters, open sections and reading position for that visit, including the triggering control when available. For example, opening a service account from **Connected tools** and closing it leaves the operator at that row on Overview. A dialog opened from a page adds one browser history entry. Browser Back and Escape follow the active dialog’s back or dismissal behavior, including any draft check.

### Buttons and chips

The standard action has a minimum height of 38px, with 7px vertical and 15px horizontal padding. Primary and destructive actions have 18px side padding. Secondary actions start on a soft fill and ghost actions start transparent. Both gain a hover fill. Disabled controls use 55% opacity. The default keyboard ring is 3px with a 2px offset. Status chips use 3px by 9px padding, a short label and an optional 6px dot.

Place **Back** or **Close** beside the next action at the right edge of the footer. Keep destructive actions separate. The header close button remains available while reading. On touch screens without hover, standard footer buttons have a 42px minimum height. Compact icon buttons have a 36px minimum target.

### Inputs and menus

A field groups its label, control and help or error with a 6px gap. Text inputs use a 1px edge and 9px by 12px padding. The focus ring is 2px with a 1px offset. Invalid fields get a red edge and an actionable message. Read-only values stay legible against an inset fill.

Multiline fields grow and shrink with the text so the form keeps one vertical scroll area. The minimum height is the larger of 80px or the requested rows at the current line height plus 20px, with a default of three rows. The shared control uses `field-sizing: content` where available. Its fallback measures the text after width or value changes and preserves the surrounding scroll position.

Each form owns its validation. After an invalid submission, the top dialog looks only inside the submitted form. It focuses the first marked invalid control or a focusable error message and scrolls just far enough to reveal the field and its remedy. If the field is taller than the available space, the control takes priority. Typing alone leaves focus in place.

The custom selector opens a scrollable listbox with wrapped options, a checkmark on the selection and a sticky search field when enabled. Date entry accepts typed dates and a seven-column calendar. Arrow keys move by day or week, Page Up and Page Down change month, and Escape dismisses the calendar. Custom 17px checks and radios, a 34 × 20px switch and a 5px range track use the same theme.

### Tasks and inspection

Board cards start at 224px tall and grow with the title and blocker. The header gathers ID, priority and actions. Ticket segments sit beside the completed count. Automated work adds Input, Cache and Output, then agent identity, model and work time. The footer distinguishes assigned, live and last activity. Unavailable time reads N/A.

The task inspector places the task or ticket title above its identifiers. A 986px frame holds details and the ticket sequence. It widens to 1050px at 1600px, then adapts to a single column with a Tickets control at 840px and below. **Task details**, **Previous** and **Next ticket** sit together. Previous and Next change the selected ticket within the frame. Task details restores the task view, scroll and focus. A discard confirmation protects unsaved edits.

### Usage and limits

The first-review rate includes its numerator and denominator. The six trends cover tasks, tickets, acceptance, changes, stops and recorded work time. The daily chart offers All, Input, Cache and Output. Hovering or focusing a day reveals exact counts. Selecting a day opens its record. The table and breakdown preserve dates and full names, with grouping by agent, model or both. Missing reports appear as gaps with an explicit coverage message. Each tool allowance keeps its scope and reset time together.

The [Daily usage drawer](index.html#overview?show=usage-days) keeps **Delivery** and **Tokens** beside the header close control on desktop. Switching views keeps the first visible day in place as space allows. At 755px and below, rows become dated groups with labeled values. On a phone the switch sits below the close control, with a second **Close** at the bottom. The separate single-day view groups **Close**, **Previous day** and **Next day** in its footer.

### Accounts

App-wide Accounts hold external service settings. Use Connections to attach an account to a project. **Test** in the account list updates the row in place. In the [account drawer](index.html#accounts?show=account-detail), show the last test and its time separately from the account status. A connected account can still fail a test. Tests use saved settings, even when a draft exists.

Keep **Close**, **Test Account** and the next action together. At 560px and below the visible label shortens to **Test**. Offer **Reconnect** for expired access and **Review settings** when a connected account fails a check. The same drawer holds the overview, settings and authorization steps. **Back** restores the prior step and scroll position. Keep drafts available through **Resume editing**. Put removal in its own disclosure below attached projects.

### Dialogs, drawers and states

Use a centered frame for standalone decisions and a right drawer for longer lists and setup. Standard widths are 424, 540, 700 and 900px, limited by the viewport. The account drawer keeps search and category controls outside the scrolling results. Returning from a method restores the selected service and list position. Pending actions can prevent dismissal.

Keep a nested confirmation close to its trigger inside the parent panel. Place it above footer actions or below header actions, allowing 12px of clearance where space permits. For a control in the body, use the available space above or below. Reposition on resize and keep the destructive choice away from the original click.

Loading pairs a status message with placeholders. An empty page explains what belongs there. An empty search offers a way back to the full list. A failed refresh keeps the last saved data visible with its timestamp and a retry action. When the service is unavailable, the page describes how to recover. A short status message confirms a completed change.

## Do's and Don'ts

### Do:

- **Do** keep the selected project beside its navigation, including when the rail becomes a drawer.
- **Do** show the count beside a progress graphic and the denominator beside an acceptance rate.
- **Do** keep search outside scrolling results and restore focus when the user returns.
- **Do** group the next action and the way back at the same edge of the footer.
- **Do** use the 20px panel and 16px inset to group charts with their controls.

### Don't:

- **Don't** turn a missing report into a measured zero.
- **Don't** move the whole dialog when a service, ticket or method changes.
- **Don't** use the first allowance tile's orange fill as a warning signal.
- **Don't** drop the task identifier, period or source when a label wraps.
