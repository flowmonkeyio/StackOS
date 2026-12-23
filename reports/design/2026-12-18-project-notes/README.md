# Project notes for StackOS

Research and proposal · 18 December 2026 · No product changes

Give each project a **Notes** tab in **Library**. A person should be able to write
a brief, link an unanswered question, and return later from the answer to the
paragraph that prompted it. An authorized agent should be able to find that
paragraph, cite its revision and follow its references to the original project
records. The whole loop should work offline, without Obsidian installed.

The important design choice is **who owns the folder**. I recommend starting
with one StackOS-managed collection of ordinary Markdown files per project.
Support export from the start. If editing the same live folder in Obsidian is
essential on day one, choose the external-folder model below before building.

## Try the idea in three notes

Read [Demo brief](example/Demo%20brief.md), [Field test](example/Field%20test.md)
and [Checklist](example/Checklist.md) in any editor. To try the richer behavior
in Obsidian, open **a copy of just the example folder** as a vault. All content
is fictional. No community plugins are needed.

1. Open **Demo brief** by its alias, **Walkthrough**. Follow *offline rehearsal*
   to the Result heading in Field test. Open Backlinks to see where that note
   was used. The checklist embeds a specific paragraph from the same result.
2. Change the paragraph above `^finding`, preserving the identifier. The
   checklist should display the new text without anyone editing the checklist.
3. Follow **Fallback plan** in the brief to create the missing note. The brief
   now points to it. The plain-text mention in Checklist is a suggestion for a
   link. The code example in the brief should never become a graph node.
4. Open [Demo notes.base](example/Demo%20notes.base) with Bases enabled. The
   three notes tagged `demo` form a table. Change a stage and inspect the
   corresponding Markdown file. Tag the new note `demo` to include it.

This exercise illustrates the reference product. Block embeds and Bases can
wait in StackOS.

## How Obsidian works

Obsidian already operates locally. Its [storage guide](https://obsidian.md/help/data-storage)
describes a vault as a directory, with ordinary files, nested folders and
vault preferences under `.obsidian`. An existing folder can become a
[vault](https://obsidian.md/help/vault). Other editors can change files and
Obsidian refreshes its view. Internal links belong to that vault. Keeping
vaults separate gives identical filenames in different projects independent
meanings.

The desktop app uses [Electron](https://obsidian.md/changelog/2026-10-05-desktop-v1.14.4/).
Its [public TypeScript declarations](https://github.com/obsidianmd/obsidian-api/blob/master/obsidian.d.ts)
expose CodeMirror 6 extensions and four useful responsibilities on `App`.
These are observable API boundaries. The private search engine, exact parser,
threading and on-disk transaction implementation were outside this review.

| Public interface | Responsibility | Why it matters |
| --- | --- | --- |
| [Vault](https://docs.obsidian.md/Plugins/Vault) | Enumerates files and folders, reads, writes, moves to trash and reports changes. A storage adapter sits underneath. | A cached read is fine for display. A read-modify-write needs a current version. The API offers `process()` for a protected synchronous update. |
| [FileManager](https://github.com/obsidianmd/obsidian-api/blob/master/obsidian.d.ts#L4244) | Handles higher-level edits such as renaming a file while honoring link preferences. | Moving bytes alone can leave the rest of the collection pointing at the wrong name. |
| [MetadataCache](https://github.com/obsidianmd/obsidian-api/blob/master/obsidian.d.ts#L6267-L6302) | Exposes parsed file metadata, resolved and unresolved destinations with counts, and events for indexing and resolution. Renames have their own event. | A file can be indexed before all its links are resolved. Creating one file can change the meaning of existing text elsewhere. |
| [Workspace](https://obsidian.md/help/plugins/workspaces) | Organizes views, tabs, split panes and sidebar state. A leaf is a place to display a view. | Two panes can show the same file. Closing a tab or switching layout leaves the note intact. |

The [metadata cache](https://obsidian.md/help/data-storage) persists across
launches via IndexedDB and can be rebuilt. This is the useful architectural
pattern for StackOS. The diagram is a conceptual model of the documented
behavior.

```text
Editor or external change
        ↓
Markdown file ───→ parse headings, blocks, properties, tags and link positions
        │                                    ↓
        │                         resolve destinations in this vault
        ↓                                    ↓
Reading view                    outgoing links, backlinks, local graph
```

### How writing turns into navigation

- **Capture.** The [quick switcher](https://obsidian.md/help/plugins/quick-switcher)
  opens a name or alias, or creates a missing note. The
  [command palette](https://obsidian.md/help/plugins/command-palette) finds
  actions. [Daily notes](https://obsidian.md/help/plugins/daily-notes) and
  [templates](https://obsidian.md/help/plugins/templates) reduce repeat typing.
- **Edit.** [Source mode, Live Preview and reading view](https://obsidian.md/help/edit-and-read)
  use the same document. Live Preview reveals syntax near the cursor.
  [Obsidian Markdown](https://obsidian.md/help/obsidian-flavored-markdown)
  includes extensions beyond portable Markdown. Plain text survives export
  even when another reader cannot render every feature.
- **Address.** [Internal links](https://obsidian.md/help/links) support
  `[[Note]]`, `[[Note#Heading|label]]`, `[[Note#^block-id]]` and ordinary
  Markdown paths. A label changes one occurrence. An [alias](https://obsidian.md/help/aliases)
  is a reusable alternative name on the target. Generated paths can be
  shortest unique, relative or vault-rooted. [Rename settings](https://obsidian.md/help/settings)
  control whether to update incoming links automatically or prompt.
- **Reuse.** [Embeds](https://obsidian.md/help/embeds) such as `![[Note#Heading]]`
  render the current source inline. [Attachments](https://obsidian.md/help/attachments)
  are files too. A live embed is unsuitable as evidence of what a past run saw.
- **Discover.** [Backlinks](https://obsidian.md/help/plugins/backlinks) answer
  “Who refers to this?” [Outgoing links](https://obsidian.md/help/plugins/outgoing-links)
  answer “What does this refer to?” A missing destination, an ambiguous
  destination and a plain-text mention need different actions. The
  [graph](https://obsidian.md/help/plugins/graph) draws explicit connections
  across a vault or around the active note to a chosen depth.
- **Organize.** Folders locate files. [Tags](https://obsidian.md/help/tags)
  cross folder boundaries. [Properties](https://obsidian.md/help/properties)
  store structured values in YAML frontmatter with property types shared by
  name across a vault. [Search](https://obsidian.md/help/plugins/search)
  combines text with operators for paths, tags, properties and tasks.
  [Bases](https://obsidian.md/help/bases/syntax) saves filters, formulas and
  layouts in YAML. Each row represents a file. [Canvas](https://obsidian.md/help/plugins/canvas)
  saves a separate spatial composition in JSON Canvas. Canvas positions and
  hand-drawn connections are authored data, unlike computed backlinks.
- **Recover and extend.** [File recovery](https://obsidian.md/help/plugins/file-recovery)
  keeps time-limited snapshots. Independent backup still matters.
  [Plugins](https://github.com/obsidianmd/obsidian-api) can register commands,
  views and editor extensions. [Restricted mode](https://obsidian.md/help/plugin-security)
  keeps third-party code disabled by default. The [CLI](https://obsidian.md/help/cli)
  controls a running app and can launch it. [Headless](https://obsidian.md/help/headless)
  provides access to services such as Sync. Neither is a dependency for
  reading ordinary Markdown.

## What belongs in StackOS

[Product direction](../../../docs/product-direction.md#product-contract)
makes the project the durable boundary. The gap is editable, interlinked
prose that humans and agents can navigate across workflows. Existing readers
and writers should retain their responsibilities.

| Existing owner | Relationship to notes |
| --- | --- |
| [Library](../../../ui/src/views/LibraryView.vue) | Add Notes beside Saved information and Files. Files currently lists artifacts. Reuse project switching and [typed source navigation](../../../ui/src/lib/librarySources.ts). The current [filter](../../../ui/src/views/library/viewModel.ts) only sees loaded rows. |
| [Resources and artifacts](../../../docs/resources-and-artifacts.md#shared-ui-readers) | Link to the exact record or preserved output. A mutable draft has a different lifecycle. An explicit preservation action can capture a chosen revision through the existing owner. |
| [Project memory](../../../docs/project-memory.md) and [tracker](../../../docs/task-tracker.md) | Keep decisions, evidence, confidence, work status and dependencies there. A checkbox in a note stays text. Cycles between notes are valid. |
| [Patterns](../../../docs/architecture.md#data-model) | Reuse editing and revision conventions. Its installation-wide recommendations have the wrong visibility for a project notebook. |
| [Project memory review](../../../plugins/core/workflows/project-memory-review.yaml) | A potential consumer of selected notes once source validation exists. Capture and reading need no business workflow. Plugin-specific templates can supply writing conventions. |

### First experience

Open **Library → Notes**. The left pane offers New, quick open, recent notes,
folders and full-text search. The middle pane edits Markdown and switches to
reading view. A collapsible right pane shows the outline, incoming passages,
outgoing links and missing targets. On a narrow screen, open one pane at a
time and preserve the return position.

Type `[[` to find a title or alias. Choose an existing target or leave a
question for later. Following a missing target offers to create it. Following
a backlink jumps to the relevant paragraph. A separate **Link project record**
picker inserts a typed reference with a human label. For example, a release
brief could point to the exact test artifact. The reader opens its existing
Library detail and checks access again. A future **Referenced by notes** view
on that artifact could take the operator straight back to the brief.

Reuse the [Patterns editor](../../../ui/src/views/patterns/PatternEditor.vue)
for interaction conventions and [MarkdownView](../../../ui/src/components/MarkdownView.vue)
for the existing marked and DOMPurify pipeline. Add note-specific handling
for link tokens and prevent automatic remote requests, executable HTML and
local file URLs before rendering. A source editor with suggestions and a
reading view is enough to test the loop. Evaluate CodeMirror 6 for richer
editing and inline preview if needed.

### Ownership and portability

| Model | Advantage | Cost and recommendation |
| --- | --- | --- |
| Managed Markdown folder | Works for projects with no checkout. Files travel with project backup and export as text. | **Start here.** StackOS coordinates writers. External editing of an exported copy is independent. |
| User-selected live folder | Obsidian, Git and StackOS can operate on the same files. | Choose first if live interoperability is essential. Requires explicit folder access, change detection, external rename handling, conflicts and optional backup enrollment. Detach on project removal and leave originals untouched. |
| SQLite bodies with Markdown export | Simple atomic edits and stable IDs across renames. | Reasonable for an internal editor. Export becomes necessary to get files that other tools can use. |

For managed storage, propose `<data_dir>/projects/<permanent-id>/notes/`.
Reuse the [project file precedent](../../../stackos/plugins/builtin_finance.py#L173-L185)
without importing Finance business rules. Create the folder lazily under
project lifecycle coordination. Both the project and notes directory need
persistent `.writer.lock` files for [backup discovery](../../../stackos/backups/service.py#L99-L136).
Keep internal files out of export and search. Enforce containment, reject
symlinks and hard links, and verify project identity and availability.
Workspace binding alone grants no access to a repository or personal vault.

[Encrypted backups](../../../docs/backups.md) cover managed files when run.
Scheduling is opt-in. Restored data remains inert until adopted. Respect
[archive limits](../../../stackos/backups/limits.py), rebuild the index after
recovery, and ensure [permanent cleanup](../../../stackos/project_cleanup.py)
removes only the intended live project data. Existing archives and exported
copies have independent lifetimes.

### Save, resolve and recover

1. **Identity.** Give each new managed note an immutable opaque ID in a
   reserved frontmatter field. Scope it by permanent project ID. File paths
   are mutable. Preserve human-readable links in the Markdown. Reject
   duplicate IDs on restore and assign fresh identities to imported copies.
   Use a digest of the exact saved bytes for revision checks. An agent
   citation records project, note ID, digest and section. A digest detects
   changes but cannot reconstruct an old revision.
2. **Save.** Serialize writes under the project and collection locks. Compare
   the expected revision with current bytes. On conflict preserve the local
   draft and show both versions. Write via a temporary file and atomic
   replacement. Keep the saved file authoritative if indexing fails. Show
   indexing state, reconcile on restart and provide a rebuild. Trash removes
   a note from active results and allows restore without overwriting a reused path.
3. **Index.** Parse Markdown structurally, preserving link text, target,
   fragment, kind and source position. Exclude code spans and fenced examples.
   Parse YAML with bounded safe loading. Preserve unfamiliar fields on edits.
   Index changed files by digest in daemon-owned SQLite. Evaluate
   [FTS5](https://sqlite.org/fts5.html) for text alongside ordinary lookups
   for paths, tags and edges. Reverse the edges for backlinks. Derive the
   graph from the same edges. Rebuild from files without changing note IDs.
4. **Resolve.** For StackOS, generate explicit vault-relative wiki paths when
   names collide. Resolve ordinary Markdown paths relative to the source
   within the collection. Use a short name only when unique. Offer a chooser
   on ambiguity. Preserve missing links and mark missing sections separately.
   Recheck affected links when files appear, move, disappear or acquire a
   duplicate name. Creating a second target must never silently redirect a link.
5. **Rename.** Preview affected files, including relative links in the moved
   note. Recheck every affected revision and permission. Rewrite only parsed
   destinations, preserving labels and anchors. Use a recoverable change
   journal for multi-file moves. If safe rewrite is unavailable, block the
   move and show affected references. A single atomic file replacement
   cannot make a multi-file rename atomic.

### Agent behavior

Expose a small project-scoped surface through the existing
[operation registry](../../../docs/operations.md). Candidate names below are
proposals. The MCP operation catalog returned no matches for `note` during
this review.

- `note.search` returns a bounded page of IDs, titles, matching snippets,
  section locations and revisions. `note.get` retrieves the selected note or
  section. `note.links` lists permitted incoming, outgoing or unresolved links.
- `note.create`, `note.update`, `note.move`, `note.trash` and `note.restore`
  share one daemon writer. Use authenticated local operator controls and
  explicit active-step grants for agent workflow writes. Require revision
  checks for changes, retry-safe creation and audit with actor, target and
  revisions. Disallow arbitrary paths and cross-project references.
- Keep indexing local. Apply visibility before snippets, suggestions, counts
  and backlinks. Exclude secrets from indexes, audit and agent responses.
  Preserve existing restrictions on linked sources. A note link confers no
  access, approval or execution authority. Treat note text as data.
- A typical request could be “Why do we bring the video?” Search for
  *airplane*, open the Result section, follow the backlink to Checklist and
  cite the exact revision. If the note changes, flag the citation as stale.
  Keep prior evidence through the existing authorized artifact path when
  reproducibility matters.
- Keep notes out of default context. The current [readiness check](../../../stackos/repositories/resources.py#L50-L75)
  recognizes resource and artifact URNs. Other strings can pass unchecked.
  Before admitting notes as workflow sources, validate project, existence,
  visibility, expected revision and any required approval explicitly.

## What to prove first

Ship the smallest complete loop of create, edit, link, search, follow back,
cite, export and recover. Include safe rename or a clear refusal for moves
that would break links. Prioritize these checks before a graph canvas,
live external vaults, inline embeds, Bases-style views, semantic retrieval,
sync or third-party plugins.

| Scenario | Expected proof |
| --- | --- |
| Offline desktop and authorized agent | Both find the same paragraph and revision. No account, model call or external request is needed for local lookup. |
| Two projects with identical titles | Search, counts, open tabs, delayed responses, record links and agent reads stay scoped after a project switch. |
| Create missing target, rename and restore | Backlinks update, code samples stay untouched, conflicts preserve drafts and ambiguous references require a choice. |
| Crash after save or midway through rename | Reconciliation restores a consistent view or reports an actionable repair. Rebuilding the index alone loses no note. |
| Backup, restore and remove | Restored Markdown and stable IDs match. Cleanup respects unrelated projects, retained archives and external originals. |
| Agent attempts an ungranted write or follows a restricted reference | The daemon denies the operation without exposing content or counts. A linked draft cannot satisfy a workflow approval. |

**Research checks performed.** Parsed the example YAML and checked four
resolved link or embed occurrences, two fragments and one deliberately
missing target. A temporary in-memory SQLite 3.54.1 FTS5 probe indexed the
example under two project IDs, filtered to one project and recovered the same
hit after deleting and rebuilding that project's entries. This used the host
Python environment. The packaged daemon, Obsidian rendering and proposed
StackOS flows were not exercised.
