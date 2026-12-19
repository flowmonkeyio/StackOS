---
id: desktop-consistency-options
type: design
domain: desktop
status: proposed
tags: [desktop, consistency]
applies_to:
  - ui/src/components/DataTable.vue
  - ui/src/components/ui/
---

# Desktop consistency proposals

These open design questions require a scoped decision. Follow the
[current design system](./ui-design-system.md), [route map](./ui-page-layout-map.md)
and [component inventory](./ui-component-inventory.md) when shipping a change.
The earlier screen studies assumed destinations that were removed.
The [route tests](../ui/src/router.spec.ts) identify those exclusions.

## Scrolling and selection

[DataTable](../ui/src/components/DataTable.vue) supports both `maxHeight` and
`selectedId`. The original proposal would remove table caps after an audit
found 14 pages using offsets of 16, 22, 24 or 31 rem. The concern was nested
scroll traps. Compare flowing lists with bottom cursor controls against
bounded result lists, Board lanes, graph canvas and inspector bodies. Check
keyboard and wheel behavior at each edge. Keep the selected row visible,
distinguish zero data from zero matches and avoid a separate scroll container
for each JSON block. Revisit a shared master/detail layout only when repeated
consumers justify it. Decide which selections and tabs should survive a link
without carrying object IDs across projects.

## Density, disclosure and accessibility

The earlier build list included components that now exist. Inspect the
[shared primitives](../ui/src/components/ui/) and
[amount formatting](../ui/src/lib/stackos/format.ts) before introducing any
new component. Assess these proposals on affected views.

- Consider one section heading per card, at most one secondary header action,
  a count chip and rows with `px-4 py-3`. Compare page h1, section h2 rendered
  with `t-h3`, subsection h3 and drawer titles with `t-h2`. Distinguish
  keyboard-accessible content tabs from filter and mode controls.
- Use readable primary identities. Compare muted secondary IDs and detail-only
  credential references. Keep one main payload expanded and secondary metadata,
  provenance and schema JSON collapsed behind labelled disclosures. Preserve
  redaction. Assess one renderer shell with explicit collapse behavior.
- Compare inline metadata, compact fact grids (two columns in drawers, three
  or four at full width) and titled fact groups for tracker and communication
  detail. Review the description item slot and null display before removing
  any primitive.
- Compare domain status tones and icons, neutral disabled counts and danger
  alerts. Review round 7-unit and square 8-unit medallions with 4-unit icons
  and 3.5-unit secondary icons. Check whether the linear score meter could
  reuse the progress bar. Keep any diff treatment tied to a real consumer.
- Check small header, section, filter, row and callout actions, medium form
  primaries, quiet destructive actions and a stable loading state on refresh.
  Evaluate a four-unit form gap, explicit field IDs, descriptions and invalid
  state. Use shaped loading placeholders, persistent inline load errors and
  transient notifications for action results.

## Proof for adoption

Review primitives before renderers, details and page-level changes. For a
proposed migration compare screenshots across six viewports, light and dark
axe checks, keyboard behavior and zero console errors. Run type checks, lint,
unit and end-to-end tests on affected surfaces. These are proposed acceptance
conditions. [Release signoff](./release-signoff.md) governs present delivery.
