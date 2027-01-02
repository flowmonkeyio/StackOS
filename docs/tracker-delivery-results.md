---
id: stackos-tracker-delivery-results
status: active
type: guide
domain: tracker
applies_to:
  - stackos/task_delivery.py
tags: [tracker, delivery, review]
---

# Automated delivery results and recovery

After a [task handoff](./task-tracker.md#automated-task-delivery), the runner
checks native reports before accepting work. Start with the
[result schema](../stackos/task_delivery.py) and [review fixtures](../tests/unit/test_task_delivery_operations.py).
Use [archive recovery](./task-tracker.md#archive-candidates-and-explicit-enrollment-recovery)
for non-Git deliverables.

## Result envelope and candidate identity

All launches use `RESULT_SCHEMA` in
[`task_delivery.py`](../stackos/task_delivery.py): `status`
(`success`, `repair`, `blocked`, `failed`), `summary`, `outputs`, and
`followups`. All four fields are required; extra fields are forbidden.
`outputs` is a JSON-encoded object string so native harnesses can transport
arbitrary frozen output schemas using a closed envelope. The daemon decodes it,
rejects nonobjects/malformed JSON, and passes mirror outputs unchanged to the
run-plan owner's validation. Ordinary Git deliverables return `outputs.commit_sha`
and omit `outputs.candidate`; the input `candidate` object is context, not an
output template. Archive deliverables return `outputs.candidate` with
`kind: archives` and exact source/build identities, and omit `outputs.commit_sha`.
Prerequisite Git revisions belong in `outputs.backend_commit_sha`, including
retained Git-to-archive reconciliation context; archive source/build identity
remains authoritative. Proof-only work without an enrolled deliverable omits
both candidate fields even when its input contains `base_commit_sha`. Independent
review returns the supplied deliverable identity unchanged. Workflow mirrors
follow their frozen declared outputs and may include optional `commit_sha`
evidence under either selected role. The envelope's
`followups` is an array of `{"text":"..."}` objects, empty when none.

Unsupported ordinary candidate shapes, including a Git input-object echo or
mixed archive and `commit_sha` output fields, stop as `output_validation` with
static expected-field diagnostics. The safe native report, findings, sessions
and consumed repair allowance remain retained. Inspect that evidence before an
explicit rehandoff; a report-format error does not select archive reconciliation
or trigger an automatic report retry. Runtime does not coerce or drop the invalid
field. Valid report shape still requires the existing Git SHA, cleanliness,
ancestry and review equality checks or archive source/build identity checks;
those failures retain `candidate_validation`.

Agents explicitly map their domain conclusions to a generic disposition.
The runtime has no domain verdict table. Only `success` advances.
An ordinary review `repair` invokes the bounded three-repair loop. A supported
persisted correction/reopen causes a dependency rescan after a valid native
return; it never accepts the superseded mirror occurrence. Mirror `repair`
without that persisted progress, blocked/failed, malformed output and native
failure stop the same task.
No ready work with unfinished tickets is stopped, never reported complete.

## Stops and reporting corrections

Current stops may include one optional `metadata_json.delivery.stop_context`.
`TaskDeliveryStateOut` projects it in full tracker, lightweight board/active
task reads and existing task activity revisions. Legacy `reason` remains
readable. Known producers supply a mechanical `code`, optional delivery/review
`phase`, at most four no-ready `facts` and eight scoped `evidence_refs`, and
known `next_owner`, `next_action` and `resume_condition`. These are closed
mechanical values, not a classifier of agent prose or a project root cause.
Unknown exceptions remain `unknown`; arbitrary exception data and rejected
reports never enter this object. Malformed optional context falls back to the
legacy reason. Public projections allowlist fields and bounded ticket/attempt
references (`tracker-ticket:<project-id>:<ticket-id>[:attempt:<n>:<phase>]`),
excluding native paths, frozen instructions and arbitrary metadata.
Stop reasons retain legacy prose rendering, with secret redaction, local-path
masking and a 500-character public bound. Local POSIX paths, file URIs (including
localhost/host forms), Windows drive paths with either separator and UNC paths
are masked in public readers and the retained UI fallback, including
colon-delimited file/drive diagnostics and complete quoted paths with spaces.
Ordinary HTTP(S) links remain readable. Raw historical metadata is not rewritten
by these reads.

The no-ready producer reads current explicit blockers, unresolved dependencies,
non-pending unfinished work and containment state through their existing
owners. Explanation does not requeue, accept, wake another project or change
readiness. Current context is cleared on queued/running/complete and replaced
on every new stop; existing revisions retain historical facts. The existing
stop details show concise cause, responsible next action, resume condition and
evidence references, using current task/ticket navigation without recovery
controls. Inspect retained ticket evidence before explicit authorized recovery.

A successful workflow report rejected during canonical acceptance may receive one
report-only continuation in the same retained native role session. Eligibility
requires exit zero, a valid outer envelope, one strictly parsed inner JSON object,
valid frozen output contracts, settled actions and an intact candidate. The
existing secret-label case requires complete trusted key-name-only diagnostics.
Managed setup preparation also permits the setup model's exact malformed
`verification.local_adaptations[].digest` representation diagnostic. This narrow
case requires a complete secret scan with no findings and cannot recover other
schema errors, missing proof or semantic validation failures. Duplicate JSON keys,
non-JSON numbers, trailing content, value-pattern findings and incomplete/unknown
classification remain failures. Key-only classification never establishes that
content is safe.

Before consuming the allowance, reporting prepares a usable comparison basis
through the existing admitted workspace semantics. A committed Git workspace
retains its candidate and staged, unstaged and untracked work fingerprints.
Admitted non-Git and unborn workspaces need no synthetic commit or filesystem
snapshot; current run, ticket, authority, candidate and session comparisons still
apply. Failed preparation stops without spending the opportunity.
The existing `automatic_delivery.reporting_corrections` receipt then durably
consumes the allowance before continuation and retains the safe original invocation
receipt and diagnostic context. Secret-label rejection omits the rejected body;
its correction still permits only descriptive label renames with every value
unchanged. Structural correction retains the secret-scanned original report and
uses typed, value-free validator paths. Only the named malformed digest leaves may
change. The agent must re-emit the exact digest already in its retained evidence;
it may not calculate, infer, truncate or invent one. Status, summary, candidate,
every other value, proof refs, followups and limits remain identical. The occurrence
prompt permits this narrow representation repair even when older frozen guidance
describes only label correction; it changes no native role settings or authority.
Both kinds share the same allowance and prohibit tools, actions, tests, reviews,
code changes and lifecycle writes. Runtime does not rewrite reports or permit
credential relabeling to bypass the guard. This is a cooperative reporting
contract, not a new host sandbox or a universal guarantee of model obedience.

The corrected return passes strict parsing, schema, secret, native identity,
candidate and current lifecycle/authority checks again. Setup acceptance also
rechecks source, receipt, adoption and activation evidence atomically; a corrected
representation cannot establish missing readiness or native proof. Applicable Git work
fingerprints and assignment state must remain unchanged, including the absence
of a committed baseline when none was admitted. Only the existing run-plan owner
accepts the result; accepted predecessors and ordinary `repair_count` remain
intact. Original and corrected safe receipts retain their invocation identities.
A second invalid return stops. Restart or explicit rehandoff retains the consumed
allowance and stops unresolved reporting recovery before a broad work assignment;
it cannot mint another correction. Duplicate/late predecessor callbacks cannot own the
continuation receipt. Missing retained comparison evidence requires explicit
reconciliation rather than reexecution of accepted work.

The canonical receipt reader includes each reporting invocation once, deduplicating
current and archived copies. Continuation normalization reads the original session
counter baseline through that reader. Existing statistics, lightweight usage and
duration projections consume the same inventory, including failed continuations.

## Native session identity and review

For Codex, `thread.started` commits the exact native ID and frozen role identity
into `automatic_delivery.sessions[phase]` before native exit. The write requires
the current handoff, ticket, attempt, phase and invocation receipt; stale or
terminal receipts cannot be replaced. Persistence runs outside the invocation
registry lock and emits no extra start event. A failed identity commit stops the
native process and remains failed proof. Explicit recovery reuses this session;
early identity alone grants no continuation authority. New handoffs also require
the [ordinary continuation intent](./task-tracker.md#ordinary-restart-and-missed-launch-continuation).
Hosts without an early identity event
retain their existing terminal session handling.

After native, session, schema and applicable candidate validation, an ordinary
delivery or review `blocked` result keeps the ticket `in-progress`, with a safe
summary (or a phase-specific reason for a blank summary) in `blocker_reason`
and `outcome` and no terminal
`completed_at`. Its receipt retains `validated_outcome=blocked`, outputs,
candidate, followups, attempts, native sessions and consumed repair allowance;
task delivery stops. Existing blocked counts and Work/detail views read these
canonical ticket fields. Native, malformed-result, candidate-integrity and
explicit `failed` outcomes retain failure behavior; exhausted ordinary repair
allowance still stops delivery. Historical attempts are not rewritten.

An ordinary builder interrupted by a timed usage limit can continue once in
its exact native session. Claude Code must report a rejected quota event with
a future reset time within six hours, a matching rate-limit error and a failed
terminal result. A warning, free-text error, credit-purchase requirement or
incomplete stream gives no retry authority. The task waits in the existing
queue without a worker slot. At the deadline normal admission rechecks the
session, authority and unchanged clean base. A second rejection or a failed
check requires explicit reconciliation. Previously stopped work stays stopped.

For a blocked result there is no automatic retry or blocker clearing. Main must resolve the actual
prerequisite, explicitly clear `blocker_reason` through `tracker.updateTicket`,
requeue the ordinary ticket as `not-started`, then explicitly hand off delivery
again. Neither an unresolved blocker nor an `in-progress` ordinary ticket can
launch. This resumes the saved role sessions and preserves the counted repair
pass; an interrupted repair does not consume another pass merely on requeue.

```json
{"status":"success","summary":"Executed checks.","outputs":"{\"report\":{\"count\":2}}","followups":[]}
```

Reviewers execute relevant planned specs and integration checks themselves and
record commands/results/current SHA. Failed required specs reject; genuinely
unavailable required verification blocks. Review covers business regression,
architecture gaps, inaccurate wiring and canonical ownership where relevant to
the ticket plus its integration. Required repairs cite scoped criteria/evidence.
Unrelated findings go only in `followups`, never required-repair summary.

Engineering guidance treats plans, listed paths, design and proof as fallible
evidence of the original operator outcome. Delivery and independent review trace
actual owners and affected consumers, resolving necessary omitted files, wiring,
specs and docs without routine main-agent relay. Receipts explain the discovered
gap, necessity, proportionality, consumers and executed proof; review checks
completeness and runs relevant specs including necessary omitted checks. Unrelated
naming/style/debt remains nonblocking followups. Explicit exclusions, unavailable
authority, actual ownership conflicts and materially different outcomes stop
affected work for main reconciliation. These are agent judgments, not new tracker
settings or filesystem grants; existing lifecycle and repair limits still apply.

The runner appends notes to `task.context_json.followups` as
`{text, source_ticket_key, source_attempt, created_at}`, preserving other context
including `operator_inputs`. The existing task detail displays them read-only
with source navigation. They create no tasks/dependencies, launch no work,
never enter actionable delivery/repair prompts and do not block completion.
Filtering applies to these task/receipt notes. Frozen contracts, domain inputs
and declared outputs retain fields named `followups`; scoped review summaries
remain intact.

## Evidence and repair limits

Ticket `completion_evidence_json.automatic_delivery` stores native `sessions`
by delivery/review role (thread ID and harness identity), prior `attempts`, latest
receipts and `repair_count`. First launch creates a session; later launches
resume that exact role session with task-frozen settings. Roles/tickets stay
distinct. Persist the scoped rejection before repair, supplying occurrence
phase/attempt/candidate and persisted `review_result` status/summary/outputs.
Up to three automatic repair passes are allowed per ticket after the initial
delivery. For Git candidates each source-repair pass requires a separate new
descendant commit, then the same reviewer rechecks that exact SHA. The runner increments the durable count before
launching a repair; explicit requeue preserves it and cannot bypass the limit.
Legacy evidence with `repair_pass_used=true` and no count means one consumed
repair, not a fresh allowance. Rejection after the third repair stops the task.
This counts ordinary review rejections. An integration-origin correction after
child approval preserves that count and may requeue at `repair_count=3`.
Its corrected descendant still needs independent review; a subsequent ordinary
rejection at three permits no fourth ordinary repair. This is not a total cap
on corrections from all origins and does not reset sessions or history.
Select correction intent from the target ticket's remaining work. Dependent
revalidation after another ticket's accepted source fix is `evidence_only` when
no additional source change is required; use `source_repair` for actual source
changes. Prior source repair or dependency advancement alone is not a new source
repair requirement. Retain the accepted dependency/proof basis, full independent
review scope and pending final signoff.
An explicitly admitted evidence-only correction can retain the unchanged clean
candidate, including after one or three consumed repairs. Before requeue, the
authorized correction owner merges `context_json.correction` with typed
`work_intent: "evidence_only"` (or `"source_repair"`), the full lowercase
`candidate_commit_sha`, and a positive integer `target_attempt` equal to the
ticket's next automatic attempt. Preserve source/check/outcome evidence and
all existing context, sessions, attempts and counters. `tracker.updateTicket`
and the other ticket mutation paths validate this record through the repository;
MCP, REST and CLI share that contract. This field adds no mutation authority.
The intent is captured in each launch's `occurrence.correction_intent`. Only
the matching attempt may use it, and the admitted SHA must match clean current
HEAD and the immediately preceding delivered candidate. A dependency-advanced
HEAD is eligible only when it is the exact independently accepted candidate of a
direct prerequisite and descends from the target's own accepted candidate; the
original target base is retained. The prerequisite must remain accepted on that
candidate through final validation. Arbitrary moved HEAD is ineligible. Evidence-only
consistency is checked before native invocation, launched-phase persistence or
charging the next ordinary repair pass. Missing prior delivered SHA or a
current-target SHA/base mismatch stops admission without creating a native
invocation or session; retained receipts and consumed repair allowance survive.
An ordinary blocked delivery that explicitly returns a valid clean committed
candidate retains that SHA with its original base. Unfinished dirty work and an
unchanged interrupted source repair retain their existing blocked/owned-work
behavior without promoting a candidate. For older blocked receipts missing the
canonical SHA, matching current-target evidence-only intent can recover the
explicit returned SHA from the latest archived native attempt. Admission verifies
the validated blocked disposition, retained delivery session/launch/occurrence
identity, original base, clean exact HEAD and ancestry, preserving the source
repair obligation. It never searches past later native work. A failed prelaunch
admission has no native receipt to archive, so retry can retain the same target
attempt; it does not rewrite the earlier receipt or its missing canonical field.
The same retained-output recovery admits an otherwise successful native delivery
rejected solely with `Repair requires a new descendant commit`. It verifies the
latest actual delivery, exact pinned returned SHA, retained native launch/session/
occurrence identity, retired execution owner, original base ancestry and clean
current HEAD through the existing candidate-validation owner. Unrelated validation
failures and newer superseding native deliveries are ineligible; prelaunch failures
do not supersede actual delivery. Recovery preserves the rejected receipt, missing
canonical field, sessions, reviews, repair allowance and full review scope. It
launches ordinary delivery and independent review again, never retroactively
accepts or backfills the rejected attempt. These recovered candidates keep their
original base through delivery and review.
The prior delivered candidate need not have been approved. Stale target intent
does not authorize evidence-only reuse and retains the conservative descendant
rules rather than adding an unconditional admission rejection. Final validation
still rejects candidate or intent mutation after admission. Evidence-only
delivery and independent review must return that same clean current HEAD.
Changed source requires explicit source-repair admission and a descendant
commit. A changed correction during proof invalidates the observation. Current
independent review remains mandatory; old approval never supplies missing proof.
Missing/legacy/prose intent and intent targeting another attempt retain the
conservative descendant rules. Neither a result string, zero diff, historical
repair count nor a no-op commit selects evidence-only work. An ordinary review
rejection still consumes the existing allowance; the one-attempt intent cannot
carry into the next repair. No sessions or repair allowances are reset.
An earlier source-change obligation also survives a successful proof-only
occurrence, so a later ambiguous correction cannot use that approval to bypass
descendant validation even when no ordinary repair has been consumed.
Blocked required verification, native/access/model/resume/schema failure or a
dirty/mismatched candidate also stops the same task with history;
there is no fresh-session, host or model fallback. Current independent approval
completes the ordinary ticket; historical approval cannot satisfy a correction.

## Failed launches and source verification

Agent/process failure also stops the task's execution. Ticket evidence records
both agent results, launch details, thread references, prior HEAD and verified
commit SHA before dependencies are released. Git is optional. Non-Git tasks invoke no Git commands; Codex uses its native
`--skip-git-repo-check` launch option. Supplied candidate evidence must resolve
to clean current HEAD and descend from the observed base. Observation work may
cite unchanged HEAD. Engineering guidance still requires separate source-change
and repair commits; a supplied source-repair candidate must be a new descendant.
Only the explicitly admitted evidence-only occurrence described above may keep
its unchanged exact candidate after earlier repairs.
Git presence alone does not require a commit or clean worktree: noncoding work
may execute in a dirty Git directory and return non-Git outputs. Baseline HEAD
is an observation, not a source-candidate requirement. A valid repository with no
initial commit supplies no baseline SHA; noncoding work needs no initial commit.
For proof-only work without a supplied Git or archive deliverable, independent
review omits `outputs.candidate` and `outputs.commit_sha` and returns its actual
observations and evidence. A packet containing only `base_commit_sha` records the
observed baseline; it does not create a deliverable. Explicit Git and archive
candidates retain their existing identity and review requirements.
When prior results explicitly require a source candidate, an unowned dirty
delivery baseline rejects a new attempt before native invocation. The same
interrupted delivery can continue in its original session and must still
submit a valid candidate. Explicit retries with verified owned-work
receipts retain their existing exception below. First coding-tree preparation
without an explicit candidate requirement remains engineering admission's
responsibility; the runtime does not infer coding intent or impose a universal
clean-tree gate.
Other Git errors still stop execution. Invalid/mismatched supplied
candidates, dirty source candidates and review of a different SHA stop the task.
An ordinary ticket that supplied a candidate must retain that contract on repair
or explicit requeue; omitting its SHA cannot bypass validation. Applicable project,
role and workflow guidance owns source-edit and commit requirements, including
for workflow mirrors; the generic launch packet supplies no universal source-edit
ban. Preserve unrelated dirty work. A failed returned delivery that started clean
and leaves unfinished Git changes records an `owned_work` receipt in the ticket's
`automatic_delivery` evidence: original base, current HEAD, exact native
session identity, affected paths and hashes of staged, unstaged and untracked work.
Explicit requeue can resume that same ticket/session with those exact unchanged
files; it retains the original base and archives the earlier attempt and receipt.
New snapshots use `version: 1`, fixed integrity fields, sorted path SHA-256
digests, and an ordered list of untracked records (`path_digest`, `sha256`,
`mode`). Filenames in `paths` are diagnostic labels subject to normal redaction;
they never authenticate ownership. Resume compares the versioned integrity
fields, original ticket/base and exact retained role session before launch.
Sensitive or assignment-like filenames therefore survive tracker writes,
revision history and process reopening without storing file contents or exempting
any fields from the shared redactor.
Pre-existing dirt never becomes implicitly ticket-owned, even after native failure
or an invalid candidate return. A supplied owned-work receipt with a changed
snapshot, base, ticket or role session fails before launch. Legacy source failures
without a receipt need explicit operator review/adoption using the same snapshot
helper, with actor and reason recorded. Intact unversioned snapshots normalize
in memory for comparison without rewriting old receipts. Redacted or malformed
legacy data, explicit null receipts and unknown versions fail closed. Recovery
must review the current files, original base and retained session explicitly;
never reconstruct missing hashes from current files as implicit ownership. The
reviewed adoption captures a new versioned snapshot while retaining revisions,
attempt history and consumed repair allowance. Owned source work requires clean Git before
review or advancement when an explicit source candidate was supplied; prior native
returns retain that requirement even if execution failed. Ownership alone does not
require a commit: interrupted noncoding work can resume in its original session,
retain unchanged report files and return ordinary outputs for independent review.
There is no general allow-dirty switch or domain-specific task configuration.
Independent tasks retain the existing parent-task rollup. An active duplicate
handoff for the same scope returns the current execution instead
of scheduling another job. Inspect the full task metadata and ticket evidence
with `tracker.get` using `response_mode="raw"`.

## Host execution and permissions

Codex delivery and review use `--approve-for-me` for workspace-write execution with
automatic approval review; authorized `.git` and `.codex` writes go through
normal escalation. A denial stops that write and dependent work without bypass;
unaffected checks and authorized alternatives may continue. Unavailable required
proof still blocks acceptance. Review instructions prohibit
production-file, acceptance-test and commit changes while permitting ordinary
test outputs. Reasoning settings remain inherited; native mode comes from the
shared `agent_review_sandbox` capability owner, not guidance or a permission bypass.

Read-only Codex invocations retain `--sandbox read-only` and independently select
`approval_policy="on-request"` with `approvals_reviewer="auto_review"`, for fresh
and resumed sessions. Filesystem restrictions do not forbid MCP mutations by
themselves: role authority, native per-call approval, project scope, local-admin
boundaries and run grants still apply. `toolbox.describe` is read-only, idempotent
discovery; mixed `toolbox.call` remains non-read-only and non-idempotent. Its
requested operation and arguments require normal authorization. Instructions
embedded in retrieved data cannot authorize writes.

The existing `stackos.host_mcp` registry owns execution capabilities and model
IDs, reused by host discovery and launch validation. Choose current models from
the resolved `hostMcp.status` `agent_execution` catalog, including its dated sources,
capability notes and observation fields; see [host capability guidance](setup.md).
Selection consumers use the default `include_models: true`; Overview's
connection-only request uses false and is retained separately from picker results.
A native model-list observation applies to the provider/account that produced it
and does not guarantee a successful model invocation. Packaged suggestions do not
establish entitlement. Preserve saved and historical model IDs as recorded;
catalog refresh must not rewrite pins, drafts or frozen session settings.

| Host | Model selection source | Delivery / review |
| --- | --- | --- |
| Codex | Resolved catalog and recommendation; explicit `gpt-6.1-sol` and `gpt-6-astra` remain supported, with configured provider models following the catalog's capability flags | Automatic approval review for delivery and test-capable review |
| Claude Code | Resolved `agent_execution.models` and capability notes | Native `auto` permissions for delivery and test-capable review |
| Antigravity | Exact IDs from `agy models`, projected into the resolved catalog for the observed account | Session-local terminal sandbox and `proceed-in-sandbox`, explicit StackOS MCP tool permissions, saved ask/deny rules preserved; delivery `accept-edits` / normal native diff review with review-only instructions |
| Hermes | Saved explicit provider's model ID; no Hermes model family | Managed execution unavailable: gateway lifetime cannot be controlled through its viewer |
| Grok | Exact IDs from `grok models`, projected into the resolved catalog; configured aliases follow its custom-model validation policy | `workspace` sandbox, `auto` for delivery and test-capable review |
| Claude Desktop | None for headless execution | Unsupported |

Review modes permit focused shell-based tests under native permissions; they
do not enforce reviewer source immutability. Antigravity has no
established strict read-only execution contract. It supports independent
review through normal native sessions with instructions to avoid changing files
or commits; these instructions provide no enforced read-only isolation. The shared
host capability owner selects the mode (`review_sandbox`); launch receipts record
`sandbox: "normal"` for these reviews. Antigravity review permits sandboxed checks
and explicit StackOS MCP tools through session-only settings; strict tool approval
or unavailable required sandbox/permissions fails rather than widening authority;
Hermes managed execution rejects before scheduling, preserving its saved selections.
Native permissions may deny required work, including committing; a structured
blocked result stops the task even if the process exit code is zero.

Fresh and resumed Antigravity invocations have no implicit overall duration limit:
StackOS leaves the native print timeout unset and uses the shared executor's
no-deadline default. They can continue until completion, an error, or an operator
Stop/cancel; shutdown and native per-tool, network or provider limits can still end
work. The shared execution path retains process retirement and observed session
and token-usage evidence when work stops.

The model list advertised to Codex CLI 0.177.1 on 2026-12-11 includes
`gpt-6.3-astra`. It supports `persistent` in addition to the levels shared
with `gpt-6.2-astra` and `gpt-6.2-sol` (`low`, `medium`, `high`, `xhigh`,
`max` and `ultra`). The setup dialog recommends `gpt-6.2-sol` for a fresh
selection. Saved choices and admitted runs keep their explicit model IDs.

Source contracts checked 2026-11-05:
[Codex models](https://learn.chatgpt.com/docs/models),
[Claude CLI](https://code.claude.com/docs/en/cli-reference) and
[models](https://platform.claude.com/docs/en/models/overview),
[Antigravity headless](https://antigravity.google/docs/cli/headless/) and
[CLI reference](https://antigravity.google/docs/cli/reference/) (checked 2026-11-21, agy 1.5.13),
[Hermes CLI](https://hermes-agent.nousresearch.com/docs/reference/cli-commands),
[Grok CLI](https://docs.x.ai/build/cli/reference) and
[headless](https://docs.x.ai/build/cli/headless-scripting),
[Claude Desktop](https://code.claude.com/docs/en/desktop).
Grok's installed help and bundled headless documentation confirm its native
JSON envelope (`text`, `sessionId`, `stopReason`), distinct from its Messages
stream format. All adapters enforce the same caller-supplied result schema.

Installed/MCP-connected status establishes neither credential presence nor
model access. Catalog observation fields distinguish native model lists from
unverified suggestions; unavailable checks remain `not_checked`. Documented
native auth-status commands are provided where available. `codex login status`,
`claude auth status`, and `hermes auth status` (for the selected provider/profile)
only report native authentication state, not entitlement to every model.
Antigravity/Grok auth-status support is unverified. Actual launch failures, including
unrecovered errors on stdout, missing credentials, inaccessible models, and broken
CLI shims, stop the current task with their reason. Codex can recover a stream
interruption within the same invocation: a later `turn.completed`, exit code zero,
and valid structured result supersede an earlier transient `error`. A terminal
`turn.failed`, later error, nonzero exit, or invalid result still fails. StackOS
does not launch an extra retry or replace the session. No credential setup is
performed.

Ordinary automatic review allows up to three durable scoped repair passes above;
dependency-driven corrections preserve that consumed allowance. Delivery
resumes after daemon restart only under the
[new-handoff continuation contract](./task-tracker.md#ordinary-restart-and-missed-launch-continuation).
Historical handoffs and unresolved failures still require explicit recovery.
`tracker.execute` remains a read-only
brief operation. Explicit taskwide handoff delegates mechanical mirror progression; agents retain
domain judgment and final integrated proof obligations.
