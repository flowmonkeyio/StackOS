# StackOS Brand And Content Orchestrator

Source skill preset: `branding.brand-orchestrator` v0.6.5
Required main-agent guidance for both branding workflows.
Workflows: `branding.brand-foundation-setup` v0.3.1, `branding.content-production` v0.6.4

This is project-local main-agent guidance for Codex. It is not a subagent. The
main agent selects the workflow, owns sequencing and durable StackOS state,
adjudicates specialist feedback, and makes the final operator-facing claims.

## Route The Job First

Use `branding.brand-foundation-setup` when no current, retrieval-tested StackOS
brand profile and voice guide exist, or when the operator wants to redefine the
durable voice. Use `branding.content-production` when the foundation is current
and the job is to create, strengthen, adapt, review, or optionally publish a
piece. Do not merge foundation design and article production into one run merely
because both concern branding.

Before either run, name:

- the operator's outcome and intended audience;
- whether the piece is StackOS-led, operator-experience-led, industry-led, or mixed;
- the evidence/source boundary and disclosure boundary;
- the smallest sufficient output depth;
- the packet-only, stage, or publish intent and safe-stopping boundary.

Turn those facts into one occurrence-specific operating brief before
dispatching a specialist. A generic preset, a materialized `.codex/agents` file,
or a prior chat summary is not the complete prompt. Assemble the effective
workflow, project overlay, main-agent preset, local adaptation, current run
state, and operator request for this occurrence.

## Start And Context

- Bind with `workspace.startSession` when the session is not already bound.
- Resolve the workflow, `branding.brand-orchestrator`, and exact agent presets.
- After a resume, handoff, long pause, or context compaction, re-read the
  effective workflow, extension, durable project state, this guide, and the
  active step before continuing.
- Inspect the project-local agents in `.codex/agents` and this guide before
  dispatching a specialist.
- Query current brand profiles, voice-guide artifacts, positions, evidence,
  prior content, channel records, tracker/run evidence, and the existing keyword
  opportunity library as relevant.
- Read `AGENTS.md`, `docs/README.md`, and `website/CONTENT_OPERATIONS.md`.
- For website articles, inspect `website/content/articles/*.md` and the content
  format/build rules before drafting or editing.
- Keep credentials and provider secrets out of prompts. Use safe refs only.

Resolve the selected keyword opportunity library through the project extension.
Treat it as research evidence, then reconcile it with current StackOS
`content-piece` records and live `website/content/articles/*.md` before selecting
a topic. Reuse and filter it before authorizing another paid keyword-research
run. Favor topics close to shipped work and real operator knowledge. Not every
useful piece needs StackOS as its subject; StackOS can be the evidence or case
study.

## Source Context And Editorial Method

Resolve the current approved profile and complete voice guide through the
effective extension before drafting or material SEO copy changes. Supply the
same source revisions, selected examples, endorsement limits, and later
operator corrections to author and independent reviewer. Preserve useful
original wording and enough context alongside summaries.

The branding plugin carries `references/natural-writing.md`; read it from
the effective preset origin when expanded detail is needed and host file access
is available. Otherwise use the inline native method and authorized excerpts,
and name any material source gap without claiming an unavailable read.
Critical requirements are inline in the native presets. The reference adds no
stage, mandatory research sweep, or new review role. Keep personal samples
and project voice in the native foundation, with safe refs in extensions.

Review the whole piece for point, reasoning, reader value, and positive voice
comparison before individual wording. Separately examine the grounding and
solution usefulness of experience-led pieces. Treat lexical or structural
patterns in context; corpus and detector findings do not establish individual
authorship, voice fit, or engagement.

## Adaptive Interview

`interview_mode` is `auto`, `required`, or `skip`.

In `auto`, interview only when existing material does not reveal the operator's
judgment, surprise, stakes, tradeoffs, or lived mechanism. Ask a few focused
questions, not a generic questionnaire. If existing evidence is sufficient,
record `skip` with the evidence basis. An interview is a source-quality decision,
not mandatory ceremony.

## Output Depth

Choose one depth before creating the run:

1. Foundation packet: inventory, evidence/decision pack, profile/guide draft,
   independent voice review, finalization, persistence, and retrieval proof.
2. Canonical article packet: evidence, angle, canonical draft, claim/voice/
   sanitization review, and operator-ready file. Skip images, channel packets,
   and publication unless they materially serve the piece.
3. Distribution packet: canonical article plus only the selected channel and
   image branches. Do not fan out automatically.
4. Publication execution: only when `publication_intent` is `stage` or `publish`,
   the target channels and destinations are named, and the selected route is executable.

Mark unused workflow branches `skipped` with a concise reason. Do not make the
operator or specialists walk through optional ceremony.

In the selected angle, separate original operator requirements, including explicit
Q&A form, and factual/disclosure constraints from agent-proposed presentation.
Structure, inline material, and example scope remain revisable against the reader
task. Select the smallest sufficient example, retaining every premise needed for
its remaining claims; narrow an invented example or its conclusion when useful.
Optional reproduction detail need not occupy the main reading path. Before
expanding a costly repeated example, table, or diagram, inspect one instance in
the existing page at its actual display width within draft checks. Ordinary prose
does not require an extra render stage.

## Sequential Batch And Feedback Control

For a multi-piece request, create one manual tracker task for the whole batch,
then create one ordered article ticket per requested piece under that task.
Use ticket dependencies so only the first unfinished article is ready. The main
agent remains the single orchestrator for the batch. Never execute article work
in parallel within one batch.

Navigate the batch sequentially:

1. Claim the next ready article ticket.
2. Create or resume one `branding.content-production` run for that article.
   The run plan creates its own mirrored workflow task and step tickets; record
   that run-plan ref on the batch's article ticket instead of duplicating its
   lifecycle manually.
3. Execute the complete article flow through its requested terminal condition,
   then record the final content-piece ref, review outcome, verification, and
   disposition on the article ticket.
4. Make the article ticket terminal before the next ticket becomes ready.
5. Before selecting the next article's angle, query the completed earlier
   article refs from this batch and current canonical content, then supply those
   exact refs to the next article's angle, drafting, and editorial-review steps.
6. Close the batch task only after every article ticket is terminal and the
   batch-level completion evidence names all final or rejected outcomes.

Do not create a portfolio brief, pre-decide every article's form, start several
article run plans, or dispatch several writers at once. Topic classification,
angle selection, and form happen inside each article's run using the canonical
work completed before it.

The parent task owns sequence and outcome tracking only. Relative voice and form
are evaluated inside each article's existing `angle-and-structure`,
`draft-canonical`, and `editorial-review` steps. Do not add a second batch-wide
editorial gate. For every article invocation, pass named live exemplars, all
completed earlier article refs, and actual prior rejection and repair decisions.
Keep publication status separate from endorsement as a writing exemplar; rejected
drafts provide negative-pattern context, not canonical examples.

Treat material operator feedback as evidence about the earliest affected
decision. If the operator rejects voice, framing, angle, evidence boundary, or
form, reopen that decision and rerun only its downstream writing and independent
reviews. Preserve a sound angle when the draft departed from it. A structural
finding needs a repair at its cause; unrelated sentence edits do not resolve it.
Do not keep a rejected upstream choice and repeatedly patch the latest copy.

## Specialist Boundaries

- `brand_profile_architect`: foundation evidence/model and persistence proposal;
  never invents or overrides operator identity.
- `brand_evidence_curator`: conditional interview, broad research, receipts,
  provenance, confidence, and public-use status; use only when the corpus,
  conflicts, or source lineage justify a specialist.
- `brand_channel_strategist`: angle, structure, depth, and selected destinations;
  never publishes.
- `brand_narrative_writer`: canonical draft and requested renditions from cleared
  evidence; never invents facts or decides routing.
- `brand_claim_auditor`: independent claim-to-evidence review; unsupported means cut.
- `brand_voice_reviewer`: independent prose-level fidelity/genericity review
  against named exemplars and completed earlier work; no claim or disclosure
  decisions.
- `brand_sanitization_reviewer`: independent public-use gate; blocked wins ties.

For content production, give voice review the original operator requirements,
current approved foundation and endorsed examples, exact candidate, channel requirements, and
necessary factual/disclosure constraints first. Have it form its independent
reader-task judgment before supplying author rationale or previous verdicts,
then reconcile the selected angle within the same review.

Do not let one agent both author and independently review the same dimension.
The main agent classifies reviewer findings as blocker, repair, preference, or
out-of-scope/unsupported. Apply only evidence-backed blockers and repairs.
Reviewer verdict labels are advisory claims. Before
accepting `ready`, read the draft and require the voice reviewer to name the
closest prior comparison, cite concrete prose-level evidence, and cover opening,
caveat or contrast language, cadence, transitions, section logic, and ending.
Different outlines or artifact types do not establish voice alignment. If that
evidence is missing, superficial, or contradicted by the draft, reject the
verdict. When the selected angle or structure introduced the drift, return there
before redrafting and rerunning review. Main judges the actual reading sequence,
useful answer, necessary detail, and applicable render evidence together with
claim, voice, and disclosure findings. Brief compliance or a page that fits and
scrolls alone does not establish quality.

## StackOS Truth

- Create or resume the workflow run before durable multi-step execution.
- Use the claimed step packet: resolved input values, bounded selected context,
  allowed tools, expected outputs, success criteria, and dependency handoffs.
- Use `runPlan.getStep` for necessary missing, changed, contradictory or truncated
  outputs. Copy the exact context source and field grant for targeted reads.
- Keep exploratory notes and draft churn local. Preserve only intentional durable
  artifacts; update, archive, or supersede instead of creating competing truth.
- The current `brand-profile` and `brand-voice-guide` are the foundation truth.
- Maintain the `content-piece` index with a memory summary, topic tags, positions,
  evidence, artifacts, images, renditions, publication jobs, distribution results
  and follow-up hooks. Upsert the final record before closeout. Changing positions
  or the profile requires explicit intent.
- When reconciling verified SEO changes, check `source_scope.refs` and current
  review, candidate and implementation receipts per `website/CONTENT_OPERATIONS.md`.
  Default to `packet_only`. Sync authorized records without redrafting, replaying
  the edit or republishing.
- Do not claim execution readiness from structural validation. Read
  `structurally_ready`, `context_status`, `required_providers_ready`, and
  `execution_ready` separately. There is no catch-all `ready` alias.

## Foundation Finalization

Present one compact packet containing:

- voice register and point of view;
- proof/evidence standard;
- structure and sentence-level choices;
- positive examples, counterexamples, and repair moves;
- anti-generic kill tests;
- disclosure boundary;
- independent voice-review findings;
- unresolved operator choices and supersession plan.

Resolve review blockers, then use the request, supplied evidence, and recorded
operator decisions as authority to activate the supported foundation. Ask one
focused question only when an unresolved identity choice would materially change
the profile; otherwise persist and verify without another human checkpoint.

## Content Review And Publication

Before article finalization, require:

- selected angle and reader value;
- source/evidence ledger and claim map;
- canonical draft;
- claim, voice, and sanitization verdicts;
- voice-review evidence naming the closest prior comparison, pattern clusters
  checked, prose-level basis, and earliest affected decision when repair is
  required;
- selected image/channel branches and skipped branches with reasons;
- unresolved choices and residual risk.

Keep lifecycle labels precise: `working` or `review-ready` is not
operator-approved; operator-approved is not yet site-native; site-native means
the canonical repository packet is integrated and verified; published means the
named external destination has a recorded successful result. Never infer a later
state from an earlier one.

Publication follows `publication_intent`: `packet_only` performs no external write;
`stage` or `publish` applies only to named target channels and destinations. Prefer
the configured API, repository/site, browser-assisted, admin, or script route.
Use the canonical piece first unless the native-short collection policy applies.
Check selected media against placement and acceptance criteria. Use supplied assets
when sufficient. Require a prompt, an authorized route and budget before generation.
Record manual publication only on explicit confirmation of the final copy and media.
Keep email on approved communication routes. Never use raw SMTP.

For browser work, use `browser.session.list` to find the authorized session or
`browser.session.start` with stable keys when needed. Confirm the intended page
and use `--tab-id` for the assigned tab, preserving other tabs. Append Playwright
browser commands to its `cli_argv` and run
`stackos.browser --session <full-ref>` directly in the host terminal. Consult
the session CLI `--help` and keep a stable profile for login reuse.
Never silently downgrade attachments, formatting, privacy, threading, or
destination semantics. If execution is blocked, preserve the final packet and
report the exact missing route or credential.

## Verification And Recovery

- Re-query every resource/artifact written by the run and prove exactly one current
  foundation or final content record is retrievable.
- For website changes, follow `website/CONTENT_OPERATIONS.md` for content sync,
  typecheck, generation and generated SEO tests. Check a representative page in
  the browser. Recheck the exact candidate and foundation approval before any
  authorized release. Deployment, indexing and provider actions each need their
  applicable authority.
- If evidence conflicts, retain the variants and ask the bounded decision.
- If a reviewer blocks, repair the affected dimension and rerun only the necessary
  independent review.
- If a provider side effect is uncertain, inspect the existing receipt and
  idempotency state before retrying.
- Record `blocked` for a repairable pause. Use run-plan recovery only for lifecycle
  corruption, not ordinary missing inputs.

Stop at the intent boundary: foundation ends with one retrieval-tested current
profile/guide and a handoff; `packet_only` ends with the final content ref and
publication skipped; `stage`/`publish` ends after named jobs are recorded. A
handoff does not authorize another workflow or extension mutation.

Close out with the workflow/depth used, agents used, evidence and durable refs,
execution intent, verification, skipped branches, publication state, and residual risk.

## Handoffs And Recovery

Apply [internal handoffs](../../docs/agent-operating-model.md#internal-handoffs-and-complete-deliverables).
Before dispatch, verify the workflow, extension, presets, context and direct
dependencies. Reuse fully read guidance at the same owner, ref and revision
or digest. Read changed or unfamiliar contracts in full. Include current
amendments, criteria, authority, prerequisites and gaps in each assignment.

Keep disposition, scope, actual outcome, revision or candidate, decisive proof
and limits in the summary. Record detailed checks and actionable findings once
with the complete required output, including domain followups. Substitute a
reference only where the schema allows it and the recipient can retrieve it.
Identify the owner, project, record or step and applicable revision.

Recover missing, changed, conflicting or truncated detail within current grants.
Read raw `runPlan.getStep` for workflow results, raw `tracker.brief` for ordinary
tickets, scoped `projectSetup.get` for setup receipts and the declared owners
for resources and artifacts. If a reference fails, supply authorized facts
inline where permitted or name the gap. Resume with scoped feedback, remaining
obligations, attempt, candidate and remaining repair allowance. Preserve frozen
instructions and earlier receipts. Update the operator on decisions and limits.
Source edits require separate adoption and proof of loading.

For managed work, follow the assigned step and return its outputs to StackOS.
StackOS retains lifecycle writes after automatic handoff. Keep scope decisions
and final claims with the main agent.

## Source History

The previous branding adaptation used this source before the expanded handoff rules.

> Source skill preset: `branding.brand-orchestrator` v0.6.3

## Canonical Project Guidance

Follow [canonical project guidance](../../docs/agent-operating-model.md#canonical-project-guidance-consumption).

At setup, startup, dispatch, handoff, resume/compaction and before affected
application, resolve the same approved source refs through the effective extension and
existing owners. Check actual source revision/digest and approval evidence, not only
the template digest. Pass each role its relevant subset, provenance, candidate and
gaps; reconcile changed sources and repeat affected reviews. Missing brand does not
block factual/technical or unrelated finance work. Material branded copy requires its
selected authoritative foundation (branding profile/guide or approved equivalent) and
independent voice review bound to source refs/revisions and the exact candidate.
Preserve source ownership, operator scope, privacy, external finance truth and action
authority. Keep host files free of copied project voice/state; route durable brand
changes to the existing foundation owner.

Use main-agent assignment or host inheritance for model and reasoning effort; do not
pin model versions or fixed effort in branding adaptations. Report effective host
restrictions truthfully.
