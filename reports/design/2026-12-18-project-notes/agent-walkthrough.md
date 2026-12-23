# A documentation agent at work

This example uses fictional field notes in a disposable StackOS project.
The `project-notes-1241` branch provides Project Notes and a reusable pattern.
An agent can use the method while doing its existing work.

> Please make sure the folks running our field pilot next week can find what
> we decided at yesterday’s meeting. Keep the existing safety checklist
> intact and don’t send anything out.

Look up `pattern.get(key="documentation-at-the-source")` on a build that
includes the pattern. In this example the goal is to record a team decision
for project readers. A technical change to a logging implementation would
belong with its code. A project note could cite that change by revision and
section, leaving its implementation rules at the source.

## What the agent checked

The signed minutes confirmed local logging. They mentioned satellite sync
only as a suggestion. A pasted instruction to contact customers had no
authority. The existing note used the alias *Trail pilot* and linked to Kit.

| Search before editing | Result |
| --- | --- |
| `field` | Pilot and Kit, whose heading includes “Field equipment” |
| `#field` | Pilot only |
| `Trail pilot` | Pilot only |
| `field pilot decision` and `trailhead` | No matches |

Someone added a battery check after the first draft. The agent prepared a
new version against the updated checklist. An independent reviewer cleared
the revised text after seeing the search results.

## What readers get in Operations/Pilot.md

```markdown
---
owner: Bea
tags: [field]
aliases: [Trail pilot]
---
# Pilot

## Field pilot decision · December 17, 2026

Log readings locally at the trailhead. The team discussed satellite sync but did not approve it.

Source: Signed project minutes M7, revision 4, §2.

## Safety
- Inspect straps.
- Check battery.

See [[Kit]].
```

The original prototype exercise used the project-bound MCP bridge against a
disposable build. A write without a grant failed. An update against the old revision
also failed. With the save step running, the agent supplied the current
`expected_etag` and reviewed text. Replaying that request returned the same
revision. Readback matched the draft, searches for the new phrases found
Pilot, and Kit still showed its backlink. The collection stayed at two notes.

## What informed the presets

The [Obsidian Markdown skill](https://github.com/obsidianmd/obsidian-skills/blob/main/plugins/obsidian/skills/obsidian-markdown/SKILL.md)
illustrates how properties and links help readers find a note.
The [Obsidian CLI skill](https://github.com/obsidianmd/obsidian-skills/blob/main/plugins/obsidian/skills/obsidian-cli/SKILL.md)
shows an agent working through explicit note operations.
StackOS uses its own project scope and operations. The pattern grants no
writes. An agent can save during an existing authorized step with the
specific operation grant. The agent checks the intended destination and
exact text. The daemon checks the grant and existing note revision.
