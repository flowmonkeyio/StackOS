# StackOS console

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

People who set up a local StackOS installation, supervise agent work across
projects, make decisions, and investigate problems. Agents operate through
StackOS tools. A person can inspect their work from a browser or the desktop app.

## Product purpose

Help an operator tell what is running, what needs attention, and how to
inspect the outcome or recover. Setup connects reusable accounts to projects
and prepares workflows. Performing the work is a separate decision.

## Operating context

The installation has an Overview, Accounts, Backups and shared Patterns.
Project Home, Work, Automations, Library, Finance, Connections, Spend, Agents
and Plugins belong to a selected project. Enabled domains, workflow details
and setup results retain that scope. Some maintenance actions require the
desktop app. The public website has its own audience and design process.

## Capabilities and constraints

- Keep the current project, record identity, source, and time period apparent.
- Distinguish queued work, active execution, human intervention and terminal
  results. Missing observations cannot establish success or a zero value.
- Support setup, inspection, recovery and explicit authorized decisions.
  Local credentials stay with the daemon. Protect drafts and require deliberate
  confirmation for destructive operations.
- Preserve long task titles, model names, service accounts, technical details,
  recorded usage, incomplete histories and links to evidence.

## Accessibility and inclusion

Provide keyboard operation, visible focus, meaningful labels, non-color
state cues, reduced motion, readable contrast and usable compact windows.
The requested console concept covers light and dark appearance.

## Sources

[Product direction](docs/product-direction.md) owns product policy.
[Page layout map](docs/ui-page-layout-map.md) and [the Vue router](ui/src/router.ts)
identify the shipped console. [Component inventory](docs/ui-component-inventory.md)
documents shared behaviors. The operator confirmed that the concept covers
every console page, including setup and dialogs, and excludes the public site.
