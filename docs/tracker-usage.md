---
id: stackos-tracker-usage
status: active
type: guide
domain: tracker
applies_to:
  - stackos/host_mcp/result.py
  - stackos/repositories/tracker/agent_stats.py
  - ui/src/lib/liveUsage.ts
tags: [tracker, usage, statistics]
---

# Task usage, time and agent statistics

Use [recorded statistics](#recorded-agent-statistics) for completed observations
and [live usage](#live-usage-during-native-calls) for provisional activity.
See the [task model](./task-tracker.md#model), [host result](../stackos/host_mcp/result.py),
[aggregation](../stackos/repositories/tracker/agent_stats.py) and
[retained usage tests](../tests/integration/test_repositories/test_retained_usage.py).

## Native usage receipts

Optional native usage travels separately from agent-authored outputs through
`AgentRunResult.usage`. The shared owner in `host_mcp/result.py` validates
`usage_snapshot(scope, basis, input_count, output_count, total, *, cache_read=None,
cache_write=None, reasoning=None)` and measures
`normalize_usage(usage, session_id=..., resumed=..., previous=...)` for the
receipt. Numeric fields use safe names because credential redaction masks keys
containing `token`, including numeric values; credential redaction is unchanged.
The receipt's `usage` value has this shape:

```json
{
  "unit": "tokens",
  "scope": "gemini.models",
  "basis": "session",
  "session_id": "native-session-id",
  "snapshot": {"input": 160, "output": 70, "total": 230, "cache_read": 100, "cache_write": null, "reasoning": 10},
  "status": "measured",
  "reason": null,
  "measured": {"input": 60, "output": 20, "total": 80, "cache_read": 20, "cache_write": null, "reasoning": 5}
}
```

Only `measured` is additive. `basis=invocation` contributes its counters once.
For `basis=session`, a fresh session contributes its snapshot; a resumed call
contributes the difference from the immediately preceding invocation of that
same role/session/unit/scope/basis. For example, snapshots 150 then 230 contribute
150 then 80. A legacy resumed session without a compatible baseline retains its
snapshot but contributes no measured value; its next compatible snapshot can
produce a delta. Missing intervening telemetry is not bridged. Negative or
inconsistent deltas are unavailable, never clamped to zero. Unavailable usage
has `status=unavailable`, `measured=null` and a reason (`missing_or_unsupported`,
`malformed`, `missing_session`, `missing_baseline`, or `invalid_delta`). Valid
snapshots retain unit/scope/basis/session metadata even when the delta is
unavailable. Missing telemetry is unknown, including on historical receipts.
Current receipts and archived `attempts` preserve these same facts and sessions;
no separate ledger or historical rewrite is involved. A receipt occurrence is
identified by ticket, attempt number and phase; tracker-history copies are not
additional invocations.

Managed upgrade, account-switch and ordinary runtime continuation retain
`automatic_delivery.upgrade_interruptions`, `account_interruptions` and
`runtime_interruptions` observations. Those invocations keep their original
attempt and phase. The shared
receipt inventory includes each distinct interrupted invocation once alongside
the resumed invocation; duplicate copies of an already current/archived invocation
do not add work. The existing derived statistics index uses `observation_key` to
distinguish these records, using the actual invocation ID when available and a
source-list locator for incomplete observations. A locator never supplies a native
ID, missing time or usage. Ordinary current/archive precedence remains unchanged.
Known native start times order retained observations across interruption modes so
resume selects the latest preceding invocation. Missing times stay missing and
retain stable legacy observation order.
The additive index migration rebuilds derived rows from canonical ticket evidence
without rewriting attempts, sessions, candidates, usage or repair allowance. A
downgrade refuses while distinct retained observations require the newer reader.

Duration, task/ticket statistics, dated reports and delivery trends consume that
same inventory. Interrupted outcomes remain unclassified rather than becoming a
quality decision. Resumed usage uses the immediately preceding receipt of the
phase, including its latest interrupted observation. The shared usage normalizer
still requires the same native session/unit/scope/basis; an intervening missing
snapshot blocks subtraction from an older attempt. Repeating continuation or
projection rebuild adds neither another invocation nor its measured usage twice.

The optional detail fields are `cache_read`, `cache_write`, and `reasoning` in
both `snapshot` and `measured`. New snapshots always include these keys with
nonnegative integers or `null`; older three-counter maps remain valid. Raw input
already includes cache reads and writes; output already includes reasoning.
Total remains raw input + output. Displayed Cache means cache read; displayed
Input excludes it through the paired `remaining_input` projection. Cache write
is retained detail, not another headline or an extra total.
Known details satisfy cache_read + cache_write <= input and reasoning <= output.
A malformed, negative, or out-of-bounds detail becomes null without discarding
valid parent counters. If both cache values individually fit but their sum does
not, both are unknown. Each detail needs its own compatible baseline on resume;
decreasing or out-of-bounds detail deltas become null independently of base usage.

For example, fresh Codex counters contribute their full snapshot:

```json
{"input":100,"output":50,"total":150,"cache_read":20,"cache_write":10,"reasoning":5}
```

A same-session snapshot of input 160, output 70, cache read 40, cache write 10
and reasoning 5 contributes this `measured` map, including measured zeros:

```json
{"input":60,"output":20,"total":80,"cache_read":20,"cache_write":0,"reasoning":0}
```

If the preceding snapshot contains only input 100, output 50 and total 150,
the same current snapshot still contributes valid base usage:

```json
{"input":60,"output":20,"total":80,"cache_read":null,"cache_write":null,"reasoning":null}
```

The current detailed snapshot then provides the next compatible detail baseline.
This also holds when the preceding receipt has `status=unavailable`,
`reason=operator_reset`, `measured=null` but retains its native snapshot. The
marker changes analytics eligibility, not the snapshot's resume identity. An
intervening missing snapshot still prevents bridging. No historical backfill is
performed by collection.

Current native usage contracts (and retained historical Gemini provenance):

| Host / scope | Native basis and arithmetic |
| --- | --- |
| Codex / `codex.turn` | Native `exec --json` emits cumulative thread usage on `turn.completed`, verified with CLI 0.167.0 fresh/resume captures and the [native producer](https://github.com/openai/codex/blob/rust-v0.167.0/codex-rs/exec/src/event_processor_with_jsonl_output.rs) (`usage_from_last_total`). Normalize as session snapshots: 18442 then 36925 contribute 18442 then 18483, totaling 36925. Input plus output gives total; cached input/cache writes and reasoning output are already included subsets. `last_token_usage` covers only the latest model request and is not a substitute for a multi-request invocation. No historical version boundary is inferred from the captures. |
| Claude Code / `claude.model-usage.v2.1` | The [Agent SDK cost-tracking contract](https://code.claude.com/docs/en/agent-sdk/cost-tracking#accumulate-costs-across-multiple-calls) defines a version boundary for `claude -p`: stable 2.1 releases before 2.1.277 report per-invocation `modelUsage`; 2.1.277+ restore session totals on resume. A bounded `--version` probe of the same selected executable establishes the basis. Unknown, prerelease, unsupported-series or failed version probes leave usage unavailable and preserve execution. Sum models' input, cache-read and cache-creation counts for input, plus output for total. The narrower main-loop `usage` is not a fallback. Missing counters and potentially zeroed crash results are unavailable. |
| Antigravity / `antigravity.headless` | The [native headless contract](https://antigravity.google/docs/cli/headless/) and owned agy 1.5.14 fresh/resume capture (2026-11-22) supply per-step counters and cumulative terminal counters. Captured native input/total exclude cache reads (a step reports input 2184 and cache 9821); full input is `input_tokens + cache_read_tokens`, and total adds output. Require valid native input/output/cache counters and native total equal to input plus output; thinking is already included in output. Fresh processes prefer valid terminal usage, otherwise sum distinct completed step indexes once; never add step and terminal totals. Resumed usage remains unavailable without a verified exact-session pre-invocation native baseline; neither the first post-work event nor an old StackOS receipt supplies one. Historical `antigravity.fresh-process` receipts retain their original accounting provenance. |
| Gemini CLI (historical) / `gemini.models` | Retained receipts from the retired host used [headless JSON](https://google-gemini.github.io/gemini-cli/docs/cli/headless.html) `stats.models` and [telemetry hydration](https://github.com/google-gemini/gemini-cli/blob/main/packages/core/src/telemetry/uiTelemetry.ts) on resume. Input is prompt (already includes cached), output is candidates plus thoughts plus tool; total must match their sum. No active Gemini runner remains and historical usage is not rewritten. |
| Hermes (historical) / `hermes.oneshot.main.v0.23.3` | Retained main-loop session counters use full input `input_tokens + cache_read_tokens + cache_write_tokens`, plus output for total. Reasoning is included in output. Existing session-delta rules apply only with a matching baseline; auxiliary usage remains excluded. No new Hermes invocation or usage report is produced. |
| Grok / `grok.headless` | Native `--output-format json` reports invocation usage, verified with CLI 1.0.77 fresh/resume captures and the [headless contract](https://github.com/xai-org/grok-build/blob/main/crates/codegen/xai-grok-pager/docs/user-guide/14-headless-mode.md#json). Full input is `input_tokens` + `cache_read_input_tokens` + `cache_creation_input_tokens`; output already includes `reasoning_tokens`. Require all counters and a matching `total_tokens`. The captured calls contribute 15709 and 15796 (31505 total). Do not add `modelUsage` again or apply this arithmetic to persisted session `inputTokens`, which already includes cache. Missing, malformed or explicitly incomplete native usage remains unavailable; agent-authored usage is ignored. |

Native detail mappings (same scope and basis as their parent counters):

| Host | cache_read | cache_write | reasoning |
| --- | --- | --- | --- |
| Codex | `cached_input_tokens` | `cache_write_input_tokens` | `reasoning_output_tokens` |
| Claude Code | Sum `modelUsage.*.cacheReadInputTokens` | Sum `modelUsage.*.cacheCreationInputTokens`; TTL partitions are not added again | Sum `modelUsage.*.thinkingTokens`, only when every model reports a valid subset of its output |
| Grok | `usage.cache_read_input_tokens` | `usage.cache_creation_input_tokens` | `usage.reasoning_tokens` |
| Antigravity (fresh only) | `usage.cache_read_tokens` | Unavailable | `usage.thinking_tokens`, already included in output |
| Gemini CLI (historical) | Sum `stats.models.*.tokens.cached`, only when every model reports a valid subset of its prompt | Unavailable | Sum `stats.models.*.tokens.thoughts`, already included in output; nested roles are not added |
| Hermes (historical main loop) | `cache_read_tokens` | `cache_write_tokens` | `reasoning_tokens`, already included in output |

Hermes execution is unavailable until StackOS can retire the exact owned gateway
turn. A client exit or detachment alone remains insufficient evidence during
Stop, restart and upgrade. Historical receipts keep their recorded protocol and
accounting provenance; cleanup does not rewrite them or launch new Hermes work.
Upgrade preparation recognizes settled historical requests only when retained
daemon-owned protocol provenance, exact session identity and successful terminal
facts agree. Unknown provenance, interrupted viewers and failed retirement remain
unconfirmed.

Claude and Grok managed calls consume native Messages streams (`stream-json
--verbose` and `streaming-messages-json`, respectively). Only the native
`system/init` establishes early session identity; startup hooks, requested IDs
and a terminal ID without init do not. The shared process/observation boundary
persists that identity before exit and retains it on interruption. Exact resume,
ownership and persistence failures remain failures, with no replacement session.
Native init/assistant models provide early observation. A single terminal
`modelUsage` key identifies the model for its aggregate; multiple models remain
ambiguous. This preserves native alias differences without changing selection.

Claude aggregate usage becomes observable when its native result event arrives,
before process exit, retaining its versioned cumulative basis. Grok aggregate
usage is withheld until process exit and complete stdout/stderr observation:
its Messages format zero-fills missing/incomplete usage and warns on stderr,
which can arrive after the result event. Any stderr diagnostic conservatively
withholds Grok usage without turning a warning into execution failure. Early
Grok session and model observation remains available. Failed output decoding
also leaves Grok accounting unknown. Earlier partial/message
counters cannot establish complete session or invocation totals for either host
and remain unknown. Grok Messages totals sum the three disjoint input buckets
and output once per invocation, including on resume. This format omits reasoning
detail; it stays unknown. All-zero Grok Messages counters are unknown. Captured
Claude 2.1.330/Grok 1.0.92 fresh/resume projections are maintained in
`tests/fixtures/claude_grok_streams_20261122.json`; their completed calls do not
claim native first-call interruption or installed StackOS activation.

Claude, Grok and current Antigravity headless accounting require their native
cache buckets to compute valid full input; an absent bucket cannot be assumed
zero. For Antigravity, an incomplete usage-bearing completed step invalidates the invocation
aggregate and its live/provisional measurements; valid authoritative terminal
counters can restore measurement. Drained output after cancellation must also
clear invalidated usage from final receipts. Stop continues to fence positive
live updates and outcome acceptance. Surviving steps alone cannot supply a full
invocation total. Missing optional thinking or reasoning never erases valid base usage.
Codex and historical Gemini missing optional cache detail likewise preserves
their already-inclusive input. Native arguments,
version checks, session identity, scopes and bases are unchanged. Grok fresh and
resumed invocations each contribute their entire map once, even with a previous
receipt; they are never differenced. Historical Gemini mappings retain their
original provenance; Antigravity does not inherit their resume basis. The
[native usage specs](../tests/unit/test_host_agent_usage.py) preserve minimal
native-shaped Codex, Claude and Grok captures; positive Codex cache-write
behavior was not observed in those native samples.

Usage is optional evidence, including when native execution, result/schema
validation or session checks fail. Malformed or unsupported telemetry never
changes host/model/default selection, resume matching, candidate validation,
review/repair allowance or stop behavior. Source capture tests do not establish
installed-daemon activation or real native/API/UI reconciliation.

Claude's version probe runs after the agent process, without changing its
arguments or retrying it. It times out after three seconds and never becomes an
auth, model, session or execution gate. The `v2.1` scope identifies the supported
stable release series and excludes snapshots recorded under the earlier
unproven `claude.model-usage` scope from cumulative baselines. A missing compatible
baseline stays unavailable even when the current version is known.

Codex receipts recorded with the former `basis=invocation` mapping cannot serve
as cumulative baselines. On resume, retain the new session snapshot with
`reason=missing_baseline`; the next compatible receipt can produce a delta.
Correcting collection does not rewrite historical receipts or activate an
already installed daemon. Historical repair and installed activation require
their separately reviewed evidence.

Workflow 779's one-off `scripts/repair-agent-usage.py` uses a frozen, hashed
allowlist of 112 pre-779 project-1 occurrences on 59 completed tickets. It has
no inventory/discovery mode. The separate allowlist and dry-run manifest are
review evidence, not a new statistics store. Run it from this source checkout
with the repository Python environment:

```bash
TPF_LLM_TOOL=codex tpf env -u PYTHONHOME -u PYTHONPATH .venv/bin/python scripts/repair-agent-usage.py --database /path/to/stackos.db --allowlist /path/to/reviewed-allowlist.json --manifest /path/to/new-dry-run.json --source-commit <full-reviewed-source-sha>
```

Dry-run opens SQLite with `mode=ro` and `query_only=ON`. Native session metadata,
project directory, turn boundaries, launch interval and exact terminal result
hash must agree. Persisted Codex `total_token_usage` is cumulative in the
[0.166.0 native protocol](https://github.com/openai/codex/blob/rust-v0.166.0/codex-rs/protocol/src/protocol.rs#L2339-L2372),
also observed in the 0.167.0 captures. The tool checks that native shape and
uses the shared normalizer with the immediately preceding completed native
turn's compatible snapshot. Creation version is provenance, not proof of a
later resume executable. Missing/intervening usage, ambiguous results,
decreasing counters and unfinished native sessions remain unsupported; an
unsupported occurrence is left unchanged. No transcript or result text enters
the manifest. Historical selected role/outcome remain unknown without the
original frozen assignment, schema and candidate/output validation chain;
phase or a raw approve/reject is insufficient.

Only the separately authorized historical-apply ticket may add `--apply`,
`--reviewed-manifest-sha256 <file-sha256>` and `--backup <new-private-file>` to
that command. Independent exact-commit review must precede apply. The tool
checks the allowlist, manifest/source/database identity, native file hashes and
every expected full-row hash, then backs up the exact affected rows in a private
file before one narrow transaction. Only receipt `usage`, `selected_role` and
`validated_outcome` may change; current/archive copies are synchronized. The
full-merge tracker mutation API would change history/lifecycle metadata, so
this explicitly authorized repair writes only existing evidence JSON directly.
Results, launches, sessions, commits, attempts, repair allowance, ticket/task
lifecycle, existing audit and other projects remain intact. Reapplying the
same reviewed manifest is a no-op; concurrent row or native-file changes refuse
apply and require a fresh reviewed dry-run. Keep the private backup and manifest
with the apply receipt and reconcile the shared statistics projection afterward.

## Recorded work time

Task and ticket reads expose `work_duration`, including task-index, filtered
snapshots, graph nodes, briefs and the existing usage-refresh stream. Compact
responses preserve this typed projection, including nulls. `total_seconds` is
the union of recorded managed invocation wall intervals. Delivery, review and
repair receipts use the existing ticket-local attempt/phase identity, with
current receipts replacing duplicate archived observations. Task totals union
all their tickets, regardless of visible filters; overlapping work counts once.

Closed intervals use `launch.started_at` and the native exit's canonical
`finished_at`. The execution owner records that finish during the synchronous
receipt handoff, including failures and cancellation. A transient registry copy
can supply the same closed endpoint until the durable receipt is committed.
Reads capture one bounded timing copy before selecting fresh SQL receipts;
retirement after that copy cannot erase the last supported observation. Open
intervals stop at the copy's observation time, and a freshly selected canonical
finish replaces it. Shared task/ticket stream refresh uses the same request copy;
no registry lock is held across SQL and no second invocation history is retained.
Only an exact currently owned invocation matching project, task, ticket,
attempt, phase and recorded execution identity supplies an open interval,
bounded at `observed_at`. Final receipts supersede that copy once. No token
measurement is required. Queued, stopped, complete and reopened gaps add nothing.

`observed_at` is the supported observation endpoint: the current registry
snapshot time while live, the latest canonical finish when closed, or null
without a valid interval. Closed/unavailable projections remain stable across
reads. `endpoint_at` is the latest measured endpoint. `live` lists only the exact owned
identities that can extend the union after `observed_at`; once none remain,
clients must freeze the total. `coverage` is `complete`, `partial` or
`unavailable`, with `recorded_intervals`, `unavailable_intervals` and explicit
`issues`. Missing/invalid/offset-free historical endpoints, reversed clocks,
future endpoints and stale execution state are omitted and disclosed. An
entirely unrecorded scope has a null total with `no_recorded_invocations`;
a recorded zero-length interval has measured zero. Lifecycle dates, usage
checkpoints and token silence never fill gaps. This is invocation wall time,
including any unobserved machine sleep, and does not claim CPU-active time.
Every included ticket without receipt history retains `no_recorded_invocations`
in a task aggregate, so a measured sibling total has partial coverage. Unknown
history adds no interval to `unavailable_intervals`; that count describes
retained receipts with unusable endpoints, not a guessed number of missing calls.
The existing `tracker.usage.changed` notification also invalidates timing-only
receipt changes, with unchanged durable timing/usage inputs suppressed. Existing
connected streams receive corrected work time without a poller or reconnection.

Legacy task-linked `schedule.runs` rows carry canonical task `work_duration`
and its measured `total_seconds` as `duration_seconds`. Native main-thread rows
keep their own process duration and return null `work_duration`, even when linked
to a task; child work time is not substituted. Lifecycle dates retain their
original meaning. The deterministic independent expectations and real managed
exit/handoff scenarios live in `test_work_duration.py`. Backend acceptance does
not require downstream UI delivery.

## Recorded agent statistics

`tracker.agentStats` reads one project's default tracker with enforced project
scope. `tracker.agentStatsAll` is a local-admin read over the same query:
`is_active=true` (default) selects active projects, `false` archived projects,
and `null` all projects. A project read includes its receipts even when archived.
Neither operation creates a tracker, launches work, or changes configuration.

Both return `TrackerAgentStatsOut`: scope (`project_id`, `is_active`), `as_of`,
`group_by`, `start_date`, `end_date`, `timezone`, `totals`, `rows`, `daily`, and
`undated`. `group_by` accepts `agent`, `model`, or `agent_model` (default).
Agent and Agent+model preserve project identity globally. Explicit Model groups
combine the visible projects and expose `project_ids`; singular project fields
are null for a multi-project group. `group_key` is an opaque stable series key.
Role and host do not split groups. They remain metadata when uniform, otherwise
null. Agent labels come from recorded launches. Model attribution prefers an
unambiguous native `model_observation` for that exact invocation/session, then
falls back to the recorded `launch.model` selection only when observation is
absent. Requested `launch.model` and execution `model` remain unchanged and
separately traceable. Row `model_basis` is `observed`, `selected`, or `mixed`
when a group combines those bases; it is null for unknown identity. A selected
model is intent, without a claim of native observation. Conflicting, malformed
or mismatched observation leaves attribution unknown even with a selection.
No current defaults, role names, neighboring runs or transcript prose supply
identity. Missing historical identity stays null/unrecorded; historical receipts
are not backfilled or rewritten, and their known selections remain intact.

Statistics exclude exactly `usage.status="unavailable"`,
`usage.reason="operator_reset"`, and an explicitly present `usage.measured=null`
before counting, classification, grouping, coverage and daily projection. Near
misses, including an absent `measured` key, remain eligible. The canonical
`invocation_receipts` operational inventory, archived/current deduplication,
snapshots, sessions, outcomes and recovery state are unchanged. Reset-only
scopes have empty metrics and no rows.

- **Launch attempts** (`launch_attempts`) count recorded invocation receipts once
  per ticket/attempt/phase across current and archived attempts. Resumes are new
  occurrences. Tracker history, configured unused roles and group tickets without
  invocation receipts contribute nothing. An attempt need not have reached a model.
- **Reported tokens** (`reported_usage`, unit `tokens`) sum only normalized
  `usage.measured` contributions: `input`, `output`, `total`, nullable
  `cache_read`, `cache_write`, and `reasoning`. Cache read/write are subsets of
  Input; reasoning is a subset of Output; total remains Input+Output. Snapshots
  and native/provider fields are never guessed or added again. Optional detail
  validation reuses the native result owner's subset validator and cannot erase
  valid parent totals. No usable contribution means null; measured zero is zero;
  an empty scope has zero totals.
- **Recorded reviewer rejects** (`recorded_reviewer_rejects`) count explicit
  `selected_role=review_agent` plus `validated_outcome=repair`, including reviewer
  mirrors stored in the delivery phase. Failed, blocked, native/schema/candidate
  validation errors do not count. Phase, title and agent name never classify a reject.

Totals and rows include `coverage`: `usage_measured_attempts`,
`usage_unavailable_attempts`, `classification_known_attempts` and
`classification_unknown_attempts`. `usage_status` and `classification_status` are
`empty`, `complete`, `partial` or `unavailable`. Explicit null validated outcomes
record known validation failure unless the receipt carries `cancelled=true`.
That positive fence evidence keeps the attempt and measured usage but leaves its
decision unclassified; it contributes neither `validation_failed` nor a reviewer
reject. Null outcomes, unexplained signals and truthy non-boolean cancellation
values do not establish cancellation. Absent outcomes or roles remain unclassified.
`coverage.fields` maps each of `input`, `output`, `total`, `cache_read`,
`cache_write`, `reasoning` to `measured_attempts`, `unavailable_attempts`, and
`status` with the same coverage enum. Each denominator is all eligible attempts
in that scope. A partial cache sum describes only known measurements; it does
not imply zero cache for the others. `review_outcomes` counts explicit
review-role validated `success`, `repair`, `blocked`, `failed`, or
`validation_failed` (explicit null without evidenced cancellation); absent/unknown role or outcome remains
unclassified. This is not an approval rate. Keep missing-data accounting in the
API and accessible exact-value coverage. Fixed Input / Cache / Output summaries
show compact muted N/A when measurement is absent; measured zero remains 0.
The shared display projection checks per-field measured attempts (paired cache
coverage for Input), never numeric zero alone. Retained group/daily columns use
N/A for missing cells; wholly unsupported columns and optional panels stay omitted.
Empty/unavailable chart samples remain null, including absent agent series;
they do not become zero-height measured bars or synthetic totals.
Compact and raw responses retain
identical complete facts, including daily series and missing-date disclosure, excluding prompts,
instructions, raw output and credentials. Neither operation accepts `ack`.

For Tokens chart composition, `remaining_input` sums Input minus cache read
**only on receipts with known cache read**, including cache write in that
remainder. `input_with_unknown_cache` is measured Input on receipts whose
cache-read split is unknown. These three internal accounting portions (known
cache read, known remainder, Input with unreported split) reconcile to measured
Input. The unknown-cache portion is not a displayed chart series. Tokens shows
only available Input, Cache and Output, in that order; Input uses `remaining_input`.
When the plotted stack differs from
the reported Input + Output, concise available-measurement context distinguishes
it from a complete total. Exact accessible values use **Available tokens**.
When all cache reads are unknown, cache and remainder stay null; an all-empty
API scope returns additive zeros with empty coverage, displayed as N/A in fixed
summaries. Do not subtract a partial cache sum from all Input.

Supply `start_date` and `end_date` together as inclusive local calendar dates,
ordered and at most 366 days, with an IANA `timezone` (default `UTC`). Invalid
filters reject before the query. UI owns the last-30-calendar-days default
and browser timezone selection. Daily attribution uses only offset-aware
`launch.started_at`, converted to the requested timezone; completion time and
receipt order are not substitutes. Each date appears once, including empty
days. Totals, table rows and daily totals use exactly the same selected
occurrences. Every day also carries `by_agent`, `by_model` and `by_agent_model`
summaries with stable keys, produced by the same `_group_rows` owner as the
table. The existing Agent / Model / Agent + model selection controls both table
and identity chart. Model labels preserve the exact recorded version; combined
labels include agent and version. Both use the loaded response's `group_by`
while a regrouping request is pending. Shared group-key colors match the daily
bars, below-plot legend, tooltip and table markers without client receipt
aggregation. These series and each day's totals reconcile, including
per-field coverage and review facts.

`undated` summarizes eligible receipts with missing, invalid or offset-free
launch dates in the selected project visibility. With a date range they are
excluded from totals/rows/days and disclosed separately. Without dates,
totals/rows cover retained lifetime usage including `undated`, and `daily` is
empty (no unbounded all-history time series). Work projections always use
retained lifetime usage, independently of these analytics filters.

Statistics reads use the existing receipt owner's derived
`tracker_receipt_projections` index. It contains only the inputs to usage,
classification, source-time history and recorded duration, keyed by ticket,
attempt and phase. Raw results, prompts, configuration and recovery packets
remain in the authoritative ticket evidence and its complete detail reads.
The usage inventory requires a recorded launch; duration retains its existing
unfiltered inventory. A malformed current launch therefore cannot erase an
otherwise eligible archived usage contribution or fabricate a duration endpoint.

The index is backfilled during migration or explicit lost-schema-stamp recovery.
Canonical ORM receipt writes and
the explicit usage-repair script update it in the source transaction. Finalization,
repair/requeue and clearing evidence replace or remove only changed contributions;
ticket/task/project deletion cascades. Project visibility and tracker membership
are joined from current source rows, rather than cached. Date requests select the
UTC bounds of the requested local calendar range before receipt decoding, plus
the deliberately lifetime-scoped undated disclosure. Dated and undated ranges
use separate index searches. A short report never decodes unrelated raw history.

`ReceiptProjection` belongs to one read request. Task/ticket projections in a
snapshot or usage refresh share its selected rows, provisional copy and normalized
facts. The live copy is captured before fresh scalar SQL; persisted final usage
and closed timing endpoints still win. Later requests create a new projection.
At the same statistics owner, bounded in-process LRU reuse (16384 source entries)
keys pure decoding/normalization and per-receipt history preparation by the complete
projected source value and ticket identity where needed. Changed source values
cannot reuse an older contribution. This cache contains no scoped report result,
authorization decision or live registry state; eviction only recomputes a fact.
Outputs own their mutable models. Reporting fans each normalized receipt into
period/day/agent/model accumulators in one pass; history replaces changed cumulative
contributions rather than resumming every invocation at each checkpoint.

The reusable disposable performance workload builder is
`tests/helpers/agent_statistics.py`. Local proof covers repeated terminal reads
and a seven-day selection over its longer archive; the assembled delivery gate
owns the single large-load campaign and useful-page timing. No statistics read
seeds production data or performs an implicit index backfill.

### Shared delivery trends

Both statistics operations additionally return `delivery_trends.totals` and
`delivery_trends.daily`, using the same authorized scope, inclusive dates and
timezone. The six widgets consume this single projection; they never read raw
receipts or recompute history. Existing usage, identity groups and launch-date
daily series retain their semantics. Without dates, trend totals cover retained
lifetime evidence and the trend daily list is empty.

- `completed_tasks.total` and `completed_tickets.total` count the first recorded
  successful complete transition per stable entity ID from `TrackerRevision`.
  Reopen/recompletion and repeated same-state writes add nothing. Ordinary
  tickets and workflow mirrors each count as tickets; tasks are separate.
  The event's UTC instant determines its reporting day. If retained evidence
  already begins complete, a later completion cannot invent the missing first
  event. Imports without recoverable completion history remain unknown.
- `first_review_acceptance` exposes `accepted`, `reviewed` and nullable `rate`
  (0 to 1). Each ticket's first explicit review-role success or repair in the
  canonical receipt occurrence order supplies at most one verdict, regardless
  of storage phase. Earlier blocked, failed and validation failures do not
  enter this denominator. Its finish instant determines the reporting day;
  unknown occurrence identity or finish time stays unavailable. Period rate
  divides period accepted by period reviewed, rather than averaging daily rates.
- `changes_requested.total` counts distinct explicit review-role repair
  receipts once by ticket/attempt/phase, on the verdict finish day. It reuses
  statistics eligibility/classification, including exact operator-reset
  exclusion; native failures, blocked calls and amendments add no rejects.
- `stops.total` counts task revision transitions from a non-stopped
  `metadata_json.delivery.status` to `stopped`. Repeated stopped metadata writes
  add nothing; a real resume and another stop count again. Missing active
  execution and blocked ticket/step attempts are not stops. Imported histories
  without creation provenance disclose retained-only coverage.
- `work_time.total_seconds` uses the canonical invocation endpoint validator,
  deduplication and final-over-live precedence. It clips recorded intervals to
  each reporting bucket, unions overlaps within each task, then sums distinct
  tasks once. Parallel tasks can contribute concurrently; this is **summed
  task work time**, not elapsed scope age or CPU time. It never adds task totals
  to ticket totals. A known empty period is zero; unsupported history is null.

Each trend metric carries `coverage` (`status`, `recorded`, `unavailable`,
`issues`). Coverage is deliberately lifetime-scoped, also on daily buckets:
a date filter cannot repair missing earlier defining history. Completion
coverage counts entities with recoverable history versus unknown entities;
review coverage counts quality verdicts with usable identity/time versus
unavailable verdicts, disclosing unclassified receipt history separately in
`issues`; stop coverage counts tasks with creation provenance
versus retained-only histories; work coverage counts validated intervals versus
unusable receipts or included tasks/tickets without recorded invocations.
No missing receipt count is inferred. Counts/rates describe known observations,
with partial/unavailable coverage explicit rather than fabricated zero events.

The receipt index also retains validated finish bounds, closed-state presence
and explicit review classification, updated in the canonical source transaction.
Migration (or explicit lost-stamp recovery) backfills these derived fields.
Short reports select overlapping intervals before receipt JSON decoding and
reduce first-completion/first-review provenance before date filtering. Scalar
coverage reductions and selected timing rows share one SQL snapshot, so a native
final receipt committed during a report cannot erase supported work time or its
coverage. These reads preserve lifetime gaps without decoding unrelated history.
One bounded query path supplies all six trends; no report cache or analytics store
is introduced. Completion and stop reads use the covering
`ix_tracker_revisions_delivery_stats` expression index instead of fetching full
revision snapshots. Its fixed JSON paths are shared with the reader; SQLite
maintains the index in the source write transaction. Migration `0053` indexes
retained rows once without rewriting history. `test_delivery_trends.py` provides
independent reopens, stops, review, overlap, DST, scope, missing-history and
read-budget ledgers.

Request example for `tracker.agentStats` (`tracker.agentStatsAll` accepts the
same filters and `is_active` instead of `project_id`):

```json
{"project_id":1,"group_by":"agent_model","start_date":"2026-11-01","end_date":"2026-11-03","timezone":"America/Los_Angeles","response_mode":"compact"}
```

The reusable deterministic receipt fixture is
[`tests/fixtures/agent_statistics_dated.json`](../tests/fixtures/agent_statistics_dated.json).
`seed_dated_statistics` in `test_agent_statistics.py` loads it into an isolated
test database, including a duplicate current/archive occurrence, a fall-back
hour repeated twice, measured zero with unrecorded identity, missing cache/date,
a reset-only agent and an archived project. Primary-project response excerpts:

```json
{
  "totals": {
    "launch_attempts": 4,
    "recorded_reviewer_rejects": 1,
    "review_outcomes": {"repair":1},
    "reported_usage": {"unit":"tokens","input":350,"output":60,"total":410,"cache_read":160,"cache_write":30,"reasoning":9,"remaining_input":140,"input_with_unknown_cache":50},
    "coverage": {"fields":{"cache_read":{"measured_attempts":3,"unavailable_attempts":1,"status":"partial"}}}
  },
  "undated": {"launch_attempts":1,"reported_usage":{"input":7,"output":1,"total":8}},
  "daily": [
    {"date":"2026-11-01","reported_usage":{"input":300,"output":50,"total":350,"cache_read":160}},
    {"date":"2026-11-02","reported_usage":{"input":50,"output":10,"total":60,"cache_read":null,"remaining_input":null,"input_with_unknown_cache":50}},
    {"date":"2026-11-03","reported_usage":{"input":0,"output":0,"total":0,"cache_read":0}}
  ]
}
```

This is an excerpt, not a replacement schema; generated `ui/src/api.ts` exposes
the complete typed rows, daily color series and coverage. Primary lifetime
total is 428; All-project dated total is 454; the combined `selected-sol` Model
group is 394 across the primary and archived projects. Consumers should render
these returned metrics directly and retain explicit missing-data coverage.

For example, delivery 10 → reviewer repair 20 → resumed delivery 30 → reviewer
success 40 produces four attempts, 100 reported tokens and one reject, even when
the current attempt also appears in the archive. A one-phase reviewer mirror
with validated repair adds one attempt and one reject.

`tracker.get` also returns `agent_stats` on each task and ticket, using the same
`AgentStatsMetricsOut` summarizer and coverage semantics as project/global totals.
A ticket counts only its own deduplicated invocation receipts. A task counts all
its tickets' own receipts, including group and workflow-mirror invocations, once;
it never adds recursive parent subtotals. Ticket/graph visibility filters do not
change the task total, so a focused graph and its board card share one scope.
An empty task has zero totals with `empty` coverage; missing usage on recorded
attempts remains null with `unavailable` coverage, and measured zero stays zero.

The task index batches whole-task metrics alongside its ticket summaries and
keeps tickets, dependencies and links empty. Consumers read the returned metrics
without per-card statistics requests or receipt arithmetic. Compact task/ticket
projections retain the complete safe metrics, including null usage and coverage;
they omit private receipt content. Generated API and maintained tracker types
expose the same `agent_stats` field. The optional/null schema default supports
objects without an attached projection; it does not establish measured zero.

Project Home and the main Overview share a **Usage** section backed by
these operations. Daily tokens stacks Input / Cache / Output segments in one bar
per date in All mode,
with individual metric inspection and an Agent / Model / Agent+model breakdown.
Displayed Input is the existing paired `remaining_input`, Cache is `cache_read`,
and Output is `output`. Raw API `input` remains inclusive. Summary, breakdown
and chart use the same selected date range, defaulting to today plus the
previous 29 local calendar days in the visibly identified browser IANA timezone.
All retains the reported period total independently of its split datasets.
Input uses the repository's paired Input-minus-Cache projection,
never an aggregate subtraction that invents a remainder for missing cache.
The shared UI mapping also owns summary values and exact hover/keyboard values.
Input availability and coverage follow
paired cache measurements. For receipts 100/80/5 and 50/unknown/3, the known
display is Input 20, Cache 80, Output 8; those 108 tokens are not the full raw
total of 158. Complete 11,545,485/11,232,768/46,397 counters display Input 312,717,
Cache 11,232,768, Output 46,397, preserving total 11,591,882. A measured zero
remains zero; no second subtraction or historical counter mutation occurs.
The breakdown retains reported totals by the selected grouping. Incomplete
composition stays explicit in exact chart details. Tiny positive components
receive a two-pixel painted mark only in All mode, without changing values or
giving zero/missing usage a mark. Home omits Token details and Daily values
expansions. Exact hover/keyboard values follow the
[shared Home component contract](ui-component-inventory.md#view-decomposition-pattern).
Overview retains its existing Active/Archived/All project visibility. Agent
groups retain project identity; Model grouping combines the selected projects.
Model labels reflect recorded selections, independent of current Agent defaults.

A measured zero stays `0`; fixed Input / Cache / Output summaries and missing
cells in retained columns show `N/A` without measurement. Unsupported optional
metrics, columns, legends, sidebars and details remain omitted;
known Input/Cache/Output remain visible and null remains null in the API. There
is no synthetic unknown-cache series. A fixed-column, vertically bounded daily
table shows Date and available Input, Cache, Output and Total, independent
of agent count. Compact values retain exact focus/hover labels. Agent identities
are preserved unchanged, as are exact recorded model versions. Breakdown rows
have plain labels with compact review facts; project IDs/lists, host names,
repeated identity and isolated counts do not create row disclosures. Token
details retain supported cache-write/reasoning values, while compact summary/row
facts show recorded review counts (passed, changes requested, blocked, failed or invalid result), with no
empty review sentences, raw role keys, classification prose or inferred approval
rate. Exact-value accessible labels retain field coverage for partial measurements.
A failed refresh retains same-scope values with a warning and
their original update time. Regrouping retains the dated chart/totals and the
returned grouping label on existing rows until the next response; date, project
and visibility changes clear those values. Both pages reuse
their existing refresh owner, with no statistics writes, receipt aggregation in
Vue, or extra timer.

## Live usage during native calls

The host execution service extends the same active-call registry with one
replaceable provisional contribution and up to 120 measured, timestamped samples
per call. One daemon collector samples at five-second intervals only while calls
are active. Codex identity is exposed before process exit; the exact native
rollout path is resolved once by exact ID in the native thread index, metadata
checks its ID and working directory, and
subsequent reads advance a byte cursor and retain up to 120 source checkpoints
from each read, rather than collapsing them into the last timestamp. A newly
announced file may not exist yet;
the reader waits for that exact path, without searching historical sessions.
Resumes skip the pre-invocation file prefix and use the unchanged previous
invocation baseline and native ID.

The same bounded reader also allowlists Codex `turn_context.payload.model`
and checks its `cwd` against the owning directory. Optional `model_observation`
in the native result and safe execution receipt carries `status`, nullable
`model`, `source="codex.turn_context"` and exact `session_id`. A single consistent
model is `observed`; conflicting models, invalid or unreadable context, loss of
the reader, a record still incomplete at native exit, context records exceeding
its 64 KiB bound, or known usage preceding the first model context make attribution
`ambiguous` for the whole invocation. Oversized `response_item` records (which
carry neither `turn_context` nor `token_count`, such as initial tool definitions
or large messages) are discarded without changing model attribution both before
and after the first `turn_context`. Oversized `event_msg` and `compacted`
records are discarded without changing model attribution only after this
invocation has already observed a `turn_context`. Before the first context,
oversized `event_msg` records (which can hide `token_count` usage) and any
`compacted` record (oversized or bounded, because Codex 0.171 pre-turn
compaction can run on a previous model and cannot be attributed solely from a
following `turn_context`), as well as oversized `turn_context` or unrecognized
headers at any point, remain ambiguous; nested payload text never establishes
the record type or model.
Without per-model counters, mixed totals cannot be allocated to one model.
Resumes require new context after their cursor rather than inheriting model
evidence from the old prefix. Other hosts supply no model observation through
this reader. Claude/Grok use the existing stream callback boundary instead,
with `source="claude.messages"` or `source="grok.messages"` and the same exact
session/host validation. Final handoff, retained receipt indexing and index rebuild preserve
this evidence without changing counter normalization or deduplication. This
adds no native-session scan, poller, ledger or historical repair.

The newest source instant owns provisional totals independently of retained
history. Previously unseen in-window checkpoints arriving later are retained in
source-time order without rolling those totals backward. Identical timestamp
and counter observations are deduplicated; conflicting same-time counters reach
the shared projection as uncertainty. The bounded tail keeps the newest 120
source observations, not the last 120 arrivals.

These are native `token_count` checkpoints, not continuous token streaming.
Repeated cumulative polls replace provisional usage; they are never summed.
Existing receipt normalization and aggregation serve ticket, task, project,
daily and grouped summaries. A persisted final receipt wins over any in-flight
provisional observation. Native result/error handling and repair rules remain
unchanged. Missing or unsupported telemetry is N/A; final collection still runs
for every supported host. Claude/Grok Messages callbacks expose early session
identity and native model observation. Full-scope per-message subagent/cache
checkpoint accounting is unproven for both hosts and remains unavailable.
Claude can publish aggregate usage at its result event; Grok publishes it only
after process exit and complete diagnostic validation, as described above.

The rolling ten-minute history bounds active-call samples only; collection and
final totals cover the entire invocation. Native-session reads are independent
of UI visibility and view count. No sample table or per-tick tracker write exists.

At native exit the registry immediately removes the live identity and closes its
reader. Its bounded samples and counters survive only the synchronous receipt
handoff, then unregister releases them on success, error or cancellation. A
supported final native counter supplies a real final observation even when no
live checkpoint was collected. Automatic delivery commits the safe `execution`
identity and up to 120 measured samples to the existing invocation receipt;
the later final save preserves those observations, including failed results.
Result, session and candidate validation still determine the outcome afterwards.
Thus delayed final-receipt validation does not make recorded totals temporarily
regress. The handoff uses final native counters and the same fixed resume baseline,
and never adds a second receipt. The snapshot is released even if notification
fails; it is not a pending-history store or a retry queue.

Changes to recorded receipt statistics emit `tracker.usage.changed` in the
receipt write's existing transaction. The shared SSE owner uses its safe task
and ticket keys to refresh those projections even when no call or status is
changing. Repeated identical receipt writes emit no usage change. The UI consumes
the usage frame without a second whole-page Work reload; reconnect reads the same
committed totals.

An explicit `task_key` scopes both the stream's executions and its task/ticket
usage projections, including the initial snapshot, reconnect and later
receipt-only changes. Unscoped project/global streams retain their full scope;
transient usage frames never advance the durable status-event cursor.

UI-demand replacements additionally report `covered_event_id`: the highest
durable event read in that same poll, or null for a transient-only frame.
This is coverage metadata, not an SSE `id` or a tracker revision. Home's shared
read owner coalesces those same-poll status companions even for existing writers
without a revision, while later event IDs still invalidate. Graph retains the
structured events for highlights. The legacy unscoped and explicit task-key
contracts are unchanged; initial/reconnect replacements still revalidate data.

Each statistics projection copies provisional counters before selecting fresh
receipt evidence. If a call disappears before that copy, its handoff has already
committed; if it disappears afterwards, the request keeps its own counter copy.
Recorded measured usage and samples win over an older copy, including the early exit
handoff before result validation. Ticket metrics use a batched scalar evidence
query rather than potentially stale ORM ticket rows. SSE task/ticket projections
share one request copy. These bounded copies contain no native reader,
hold no registry lock during SQL, and live only for the projection call.

Work task/ticket `agent_stats.samples` replay those deduplicated observations as
at most 120 cumulative lifetime points. Each checkpoint replaces its invocation's
contribution; it is never added to the preceding checkpoint. Delivery and review,
including measured rejected, failed, blocked, cancelled and repaired attempts,
all contribute regardless of acceptance. Task projections include all their own
tickets, independent of visible filters; ticket projections include only their
own receipts. Equal timestamps combine into one point. Input uses the sample's
paired `remaining_input`, Cache uses known cache reads, and Output remains
independently available. Unknown metrics are null; measured zero remains zero.
An old final total with a recorded observation time can supply one real point.
If a measured legacy receipt has no observation time, the cumulative timeline is
unavailable rather than showing a narrower scope or inventing timestamps.
Existing analytics projections keep their date/group semantics and do not replay
Work history.

`agent_stats.last_execution` is a safe identity from the latest actual recorded
call by start time, including between calls and after reload. It carries no live
state, samples, private native paths or prompts. `active_execution` remains
current-only. The existing filtered SSE usage projection carries these fields
inside `agent_stats`; `usageUpdates` preserves them with the rest of that object.
Fresh/resumed delivery, reviewer and mirror prompts omit this telemetry through
the existing prompt projection while retaining canonical evidence refs.

Automated Board cards and the Graph task header use whole-task lifetime numbers
and measured samples; Graph ticket cards use only their own ticket lifetime.
Each Input / Cache / Output metric reserves fixed number and mini-canvas slots
before the first measurement, during execution, between calls and after terminal
states or reload. Slots do not hide according to activity, sample count or text
fit, and values do not wrap or resize the card. Numbers remain lifetime totals;
the temporal projection pairs checkpoints within each invocation before combining
task or ticket scope. `agent_stats.samples[].intervals` retains each change's
kind, start boundary and paired counters. First retained cumulative contributions
are `baseline`, never activity from another call. Native changes spanning at most
one minute are `checkpoint` and use the source event's minute, including events
read late in one collector poll. Longer gaps and final-only changes are `batched`;
counter decreases are `reset`. Optional field gaps are not bridged. A final save
does not move an existing native observation to receipt-save time.

Bars show source checkpoint increments and interval averages for known sparse
deltas, not per-token consumption times. A sparse delta contributes to each
one-minute bucket in proportion to its overlap with the measured interval;
clipped windows receive only their overlap, without an endpoint spike. Legacy
counter-only frames preserve the first baseline and use the same projection for
valid differences spanning more than a minute. Existing hover/accessible text
identifies interval averages and retains exact observation amounts and bounds.
Baselines, resets, conflicting timestamps and missing counters cannot supply
activity. Unknown bounds remain observations without bars or overlays.
`DEFAULT_USAGE_BAR_COUNT` sets the shared
default of 20 intervals; `UsageTrace.barCount` supports 5–60. Bars stay at most
2 CSS pixels wide as the chart uses the available metric-column width.
Every chart keeps the same baseline and one metric color: Input blue, Cache lime,
Output green. The first observation never supplies an invented increment from
zero. Missing values, absent
observations and negative corrections leave gaps; observed unchanged values
remain measured zero. Each metric uses its own zero-based scale. Exact totals,
coverage and chart interval values remain accessible. Active charts advance
from the shared feed clock; inactive charts freeze at their last observation.
Retaining history does not keep native sampling or per-card polling active.

Task details show task totals, and ticket details show only that ticket's totals,
through the same compact summary and retained mini-canvases. The current agent
and start time appear separately as identity, without another token summary for
the current call. Totals and traces continue to update through the shared usage
subscription and remain after the call ends. Manual work has no usage furniture.
Neither presentation adds smoothing, a synthetic zero prefix, a speed estimate,
animation or per-card polling.

Home, Overview and Work share the existing SSE transport through
`usageUpdates`; `useAgentStats` retains date/group/scope and stale-response
protections. Home's 30-second page poll no longer refreshes usage. Manual and
filter refreshes still use the shared statistics owner; unrelated overview,
ticket-count, health and host polling remain unchanged. Work patches usage in
place from minimal server projections rather than fetching ticket history or
doing another whole-page reload on usage events. Reconnect replaces the safe
project usage snapshot, including ended calls. A shared latest-value revision
protects newer measurements from an older pending Board/Graph/detail response;
it holds no invocation history and is released with the last scoped subscriber.
Project-keyed route mounting owns subscription lifetime; explicit statistics
loads reconcile a changed project ref and release the previous subscription.
Work provides this existing subscription's health to its descendant components.
A red `Live` mark requires an actual active execution and a fresh replacement
snapshot on the current connection. Heartbeats keep a quiet agent live even
when token counts do not change. Disconnects and EOF show `Reconnecting`;
45 seconds without frames retires and reopens the existing stream. One deadline
per shared channel is cleared on hide or final unsubscribe. This reports feed
health, not proof that the native reader produced a new token measurement.
`UsageTrace` redraws its canvas backing store on data updates, container resizes,
theme changes and device pixel ratio changes. Its observers and listeners are
released on unmount. The compact summary adds no fit-based visibility gate or
refresh timer.
