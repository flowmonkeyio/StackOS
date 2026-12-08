# StackOS Resources And Artifacts

Resources and artifacts are the generic storage layer for StackOS. The rule is
the same everywhere: the agent decides what matters; StackOS stores, retrieves,
filters, redacts, and audits static data.

Their product role is defined in the
[`Product Contract`](./product-direction.md#product-contract): resources hold
durable, queryable project truth; artifacts hold intentionally preserved
payloads. They must not become hidden workflow logic or competing state owners.

## Resources

A resource is a plugin-declared schema, such as `core.learning`,
`seo.keyword-opportunity`, `media-buying.campaign-brief`, or
`utils.generated-image`.

Resource schemas live in plugin manifests and are synced into the catalog. They
are not workflow logic. They describe record shape so generic UI, agents, and
validators can render and retrieve data without every plugin needing custom
screens. `resource.upsert` validates the redacted `data_json` against the
declared JSON Schema before persistence and returns bounded issue paths when
the payload is invalid.

Project records live in `resource_records`:

- `project_id`: the project context the record belongs to.
- `resource_id`: the plugin-declared schema.
- `external_id`: optional stable id for idempotent upsert.
- `title`: optional human-readable label.
- `data_json`: the record payload.
- `provenance_json`: optional source/run/tool metadata.

MCP read tools:

- `resource.get`
- `resource.query`

Compact reads keep bounded resource/record summaries, record ids, `data_json`,
timestamps, counts, and cursors so agents can choose the next call without a
raw retry.

MCP write tool:

- `resource.upsert`

Writes are granted through run plans/tool grants. They are not global
agent powers.

`engineering.engineering-evidence` uses the versioned
`stackos.engineering-evidence.v2` contract. Authored records capture reviews,
decisions, limitations, and other non-executed claims without inventing a test
receipt. Executed records always include an execution receipt and counts;
repository-bound execution additionally includes the exact repository
fingerprint. `scope.covered_paths` is the canonical path scope. Pre-v2 records
are historical context, and records whose covered state changes become
`invalidated`, `superseded`, or `historical`; they must not be presented as
current proof.

## Artifacts

An artifact is a stored reference to generated or fetched material: image,
video, export, screenshot, page snapshot, document, or any other blob-like
output. Artifacts are intentional durable records, not the default scratchpad
for normal agent iteration. Use them for approved outputs, final publication
packets, durable evidence, operator-approved draft records, or workflow outputs
that the workflow deliberately preserves. Local working drafts, research notes,
angle exploration, and review scratch should follow the current project's local
agent instructions instead of being forced into StackOS artifacts.

Artifact rows live in `artifacts`:

- `project_id`: optional project owner.
- `plugin_id`: optional plugin/provider owner.
- `resource_record_id`: optional link to a generic resource record.
- `kind`: generic type such as `image`, `web-document`, `video`, or `export`.
- `uri`: local or external artifact reference.
- `status`: lifecycle state, normally `draft`, `approved`, `superseded`, or
  `archived`.
- `superseded_by_artifact_id`: optional replacement artifact pointer.
- `name`, `mime_type`, `size_bytes`: optional display/storage metadata.
- `metadata_json`, `provenance_json`: sanitized metadata.
- `managed_file_json`: private custody for actual generated files and verified
  shared leaves from derived project directories;
  absent from public artifact inputs/outputs and immutable through artifact tools.
  It records the producer's root/path and filesystem identity for safe project
  cleanup. Public provenance is descriptive metadata and cannot authorize file
  deletion. Verified custody passes to surviving shared references during
  project purge, so the last reference retains cleanup responsibility. Root-owned
  leaves such as action responses retain their original project boundary and
  filesystem identity even when there was no source Artifact. Custom
  output roots remain external. Legacy custody can recover from successful
  daemon-owned producer receipts. The action-output owner decodes recognized
  legacy envelopes and passes normalized artifact/file facts to this repository;
  generic project cleanup does not interpret provider responses. Recovery requires
  the artifact's current URI to match the receipt URI. Missing evidence returns
  exact artifact IDs for explicit local-admin ownership reconciliation. See
  [internal project cleanup](./security.md#internal-project-cleanup).
- `created_at`, `updated_at`: lifecycle timestamps.

MCP read tools:

- `artifact.get`
- `artifact.query`
- `artifact.read`
- `artifact.download`

MCP write tools:

- `artifact.create`
- `artifact.upload`
- `artifact.update`
- `artifact.archive`
- `artifact.supersede`

`artifact.create` creates a durable artifact row. New artifacts default to
`draft` unless the caller supplies a different lifecycle status. Use
`artifact.update` to refine an intentionally durable artifact, attach review
metadata, or mark it `approved`. Use `artifact.supersede` when a durable draft
or output is replaced by another artifact. Use `artifact.archive` for accidental
artifact clutter or records that should no longer appear in normal active
queries. Hard delete is intentionally not the default lifecycle operation
because artifacts are part of workflow evidence and audit history.

`artifact.query` returns active artifacts (`draft` and `approved`) by default.
Pass `status` to query a specific state or `include_inactive=true` to include
`superseded` and `archived` rows.

Metadata and provenance are deep-redacted for secret-looking keys such as
tokens, API keys, passwords, authorization headers, and credentials.

## Shared UI readers

`stackosResources` owns resource schemas, resource records and the only UI
artifact list/cache. `projectData` reads core decisions, learnings and
experiments and exposes a project-checked view of that same artifact owner;
RunDetail also consumes it. New Library, domain and Work consumers must reuse
these owners rather than fetching a second artifact inventory.
RunDetail links artifacts only through explicit top-level `run_id` in metadata
or provenance within the same project; unrelated nested numbers are not links.

`toLibrarySource` in `ui/src/lib/librarySources.ts` wraps the original row with
`source_kind`, `source_id`, `project_id`, `plugin_slug`, `resource_key`, a typed
identity and a canonical REST `read_ref`. Resource records and artifacts have
individual read endpoints. Core decisions/learnings/experiments use their
project list endpoint; select the exact `source_id` from its pages, never add an
unsupported ID query filter or match a title. Payloads retain their native
schemas and explicit links. Resource decisions, core decisions and engineering
evidence remain distinct even when titles match. No task/run link or current
evidence verdict is derived from a title or arbitrary metadata.

Primary saved information consists of resource records, core decisions,
learnings and experiments (which carry the recorded hypothesis, variants and
status). Files consist of artifacts, including historical/unlinked rows.
Snapshots, events, experiment observations and metrics retain their APIs and
contextual readers, but are not primary Library sources. Nothing is deleted or
backfilled. Plugin filtering applies only to sources with an actual plugin
owner; core `domain` is not treated as a plugin relationship.

Each source exposes independent `items`, `next_cursor`, `total_estimate`,
`loaded`, `loading` and `error` state. Resource readers expose `recordPage` /
`artifactPage`, `refreshRecords` / `refreshArtifacts`, and `loadMoreRecords` /
`loadMoreArtifacts`. Core readers expose `pages`, `refreshSource` and `loadMore`.
Use the current source's retry; successful sources survive a partial failure.
REST paging uses `limit=50` and `after=<next_cursor>`; artifacts explicitly
include inactive rows. Null estimates remain unknown. Counts/search describe
loaded rows until every applicable cursor is exhausted. Scope changes clear
incompatible rows immediately and invalidate late reads; same-scope refresh
keeps the current rows during the read and replaces them with the first page
on success. Page consumers own selection and reading position using typed IDs.

`SourceDetailRenderer` is the shared inner detail composition for resource,
artifact and core source adapters. Resources use only matching schema
`summary_fields`, `table_columns` and `detail_sections`; unknown hints fall
back to sanitized Details. Core adapters show actual recorded fields. Full
sanitized native payloads and identity follow readable fields in Details.
Reference actions accept credential-free HTTP(S) URLs only. Raster image
preview is opt-in, sends no referrer and reports load failure; neither a URL
nor MIME metadata asserts availability. Unsupported/local/missing references
stay metadata only. Finance artifacts suppress reference actions and private
URI/metadata/provenance; Finance retains original-file custody and retrieval.
No universal download or filesystem/proxy endpoint is added.

## File-Backed Action Outputs

### Private files and explicit local downloads

On a selected online server, Artifact and ActionCall identifiers resolve through
their persisted project owner before retrieval. A supplied project or URI never
grants access. Generated asset URLs are not public online. File reads reject
traversal, encoded aliases, symlinks, and the private `imap-transfers` and
`stripe-invoice-transfers` staging trees. Online managed Artifact files use
`projects/<project_id>/` beneath generated assets; sanitized action outputs use
the existing `action-outputs/project-<project_id>/` owner. Arbitrary server paths
and legacy local-only references cannot be adopted through an Artifact row.
The existing shared media writer, HubSpot export writer, and Telegram managed
file copy place fresh authenticated outputs in that same project namespace.
Standalone producer paths remain unchanged; previously stored files are not moved.

Use `artifact.download` with `project_id` and `artifact_id`, or
`actionCall.download` with `project_id` and `action_call_id`. These raw-only read
operations return an authenticated `download_uri`, byte size, and SHA-256.
The URI requires current access to the underlying session/project; it is not a
public or bearer-in-URL link. The file route rechecks ownership on every fetch
and returns an attachment with `Cache-Control: no-store`.

For an actual local file, call the operation through the native MCP bridge with
`destination_path` naming an absolute **new file** in an existing local directory.
The bridge removes that host-only argument before dispatch, downloads only from
the selected StackOS server, refuses redirects, verifies size and checksum, and
publishes without overwriting an existing file. Only then does it return
`local_path`. Workflow calls require the corresponding current step grant.
REST/CLI callers omit `destination_path` and download the authenticated URI
using their selected StackOS session; the server never writes a client path.
An unsupported local-only target fails explicitly and never uses server loopback
as the user's computer.

### Authorized local file uploads

Use `artifact.upload` (or direct `POST /api/v1/projects/{project_id}/files/upload`
with `multipart/form-data`) to publish an existing regular local file into
private managed project storage. The server never opens client filesystem paths.

Online uploads store files with mode `0600` under
`projects/<project_id>/uploads/<uuid><safe_ext>` beneath generated assets
(`0700` directories); standalone uploads store under `uploads/<uuid><safe_ext>`.
Filenames are sanitized for display and safe ASCII extensions while storage names
are server-generated. Every uploaded artifact records private `managed_file_json`
custody inside the same serialized transaction as artifact creation and
intent-bound `IdempotencyKey` persistence, so `project.delete` cleans up both
the database rows and managed bytes on disk. `metadata_json` rejects `path` and
`absolute_path` and is deep-redacted; `provenance_json` enforces server-derived
`actor`, `source: "artifact.upload"`, and `run_id`. Uploads enforce
`STACKOS_MAX_UPLOAD_BYTES` (default 50 MiB, max signed 32-bit int), bounded
multipart headers/parts/metadata (64 KiB, max JSON nesting depth 32), explicit
ASCII RFC 6838 `mime_type` validation, UTF-8/finite JSON checks, and optional
`expected_bytes`/`expected_sha256` verification before publication. Reusing an
`idempotency_key` with matching intent returns `replayed: true` (and
`X-Idempotency-Replay: true`) without creating duplicate files; differing intent
returns HTTP 409.

Over MCP, `artifact.upload` is raw-only (`allowed_modes=("raw",)`,
`ack_safe=False`) and step-gated (`grant_policy="run-plan-step-grant"`): it stays
out of direct and setup toolboxes unless granted to the active running step.
Native MCP callers pass `source_path` naming an absolute path to an existing
regular local file. The native bridge intercepts `artifact.upload` with
`source_path` before `/mcp`, enforces active project scope and `run_token`
injection, refreshes session headers, strips `source_path` (never transmitted)
and `Content-Type` (setting `Accept: application/json`), opens the local file
once with `O_RDONLY | O_NOFOLLOW | O_NONBLOCK` (rejecting leaf symlinks,
directories, FIFOs, devices, missing, and oversized files while keeping
parent-directory symlinks such as macOS `/tmp -> /private/tmp` working),
verifies `S_ISREG` and pre/mid/post `fstat` `(st_dev, st_ino, st_size, st_mtime_ns)`,
computes exact `expected_bytes` and `expected_sha256`, rewinds and streams that
same file descriptor in one no-redirect multipart POST without automatic retry,
validates returned `project_id`/`bytes`/`sha256`/`download_uri`, and returns
sanitized MCP `structuredContent`. Local, transport, and HTTP failures return
structured `local_upload_failed` repair errors with `automatic_retry: false`.

Direct REST/CLI callers POST `multipart/form-data` directly to
`/api/v1/projects/{project_id}/files/upload` using a verified server owner
session (`Origin` + `X-CSRF-Token`) or standalone daemon-admin authority;
standalone UI tokens and computer runtime credentials are refused. Calling
`artifact.upload` without `source_path` returns structured 422 guidance naming
`upload_uri`.

Online action-output pointers contain `uri`, `download_operation`, and
`download_arguments`; they contain no local filesystem path. An online
`output_policy_json.path` is rejected before connector execution. Standalone
local action outputs retain their existing local path behavior.

External provider actions executed through `action.run` or `action.execute`
write sanitized request+response envelopes to generated-assets files by default.
Execution contexts or one-off action calls can still set `output_policy_json`:

- `{"mode": "inline"}` keeps the sanitized action output inline.
- `{"mode": "file_if_large", "max_inline_bytes": 16000}` writes oversized
  sanitized JSON outputs to the generated-assets directory.
- `{"mode": "always_file"}` always writes the sanitized JSON output to a file.
- Add `path: "/absolute/project/or/workspace/path"` when the agent wants the
  response file written under a specific directory. The path must be absolute,
  and StackOS generates the filename.

The file uses `schema_version: stackos.action-output.v1` and includes sanitized
project/run/action metadata, request `input_json`, provider context, connector
`output_json`, connector metadata, cost, and duration. `action.run` and
`action.execute` return a compact pointer with the filesystem path, byte size,
SHA-256 checksum, content type, semantic name, `schema_ref`, and
`schema_operation`. Read the file only when the agent needs the full
request/response envelope. If the agent needs the envelope schema, call
`schema.get` with the returned `schema_ref`; do not depend on StackOS source
file paths.

These default response files are not artifacts or resources. Standalone agents
can read the returned filesystem path; online agents explicitly download through
`actionCall.download`. Use `artifact.read` only
for intentional artifact rows created by `artifact.create` or connector actions
that deliberately return artifact ids.

`artifact.read` follows the same response-mode contract as other operations:
compact mode returns metadata and omits the content body; pass
`response_mode=raw` with a narrow `json_path`/`max_bytes` when the artifact
content should enter the agent context.

## Plugin Ownership

Domain plugins own domain records as resources. SEO can own keyword
opportunities and content pieces. Publishing can own published-post refs and
publish targets. Media-buying can own campaign briefs, creative variants,
placements, or spend snapshots. GTM can own lead segments or outreach tasks.
The core does not create typed tables or workflow screens for those domains.

## Agent Boundary

- resource/artifact reads are bounded and filterable.
- writes require explicit grants.
- secrets are never returned to agents.
- tools remain static execution/storage surfaces, not decision engines.

This keeps StackOS useful for context retrieval and durable memory while
preserving the clean separation: agents decide, StackOS stores and executes
explicit requests.
