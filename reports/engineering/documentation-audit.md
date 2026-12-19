# StackOS documentation audit · December 2026

This is a repository snapshot. For current instructions, follow the
[documentation index](../../docs/README.md) and [root guide](../../AGENTS.md).
The comparison starts at `2834db2b`, the accepted project Notes source.

## What changed

| Measurement | Before | After |
| --- | ---: | ---: |
| Tracked Markdown files | 202 | 204 |
| Files without a Markdown link path from the root README | 120 | 0 |
| Maintained pages without a path through maintained guides | 19 | 0 |
| Instruction chains over 32 KiB | 3 | 0 |
| Largest instruction chain, bytes | 42,278 | 31,860 |
| Root instructions, bytes | 29,081 | 18,424 |
| Broken file or heading references in maintained guidance | 1 | 0 |
| Scoped YAML records in `docs/` | 0 | 5 |

The two additions are the [scoped instruction reference](../../docs/agent-instructions.md)
and this audit. The root keeps the triggers for opening detailed rules.
Code changes follow repository guides and their tests. A project note can
explain a change for other readers and cite the applicable revision. The
shared pattern `documentation-at-the-source` teaches that distinction.

- **Discovery.** The root and scoped guides link in both directions.
  [Operations](../../docs/operations.md) and [tracker](../../docs/task-tracker.md)
  route common questions to existing sections. The [contract directory](../../docs/integration-contracts/README.md)
  includes its review gate and previously omitted providers.
- **Corrections.** Workspace selection now covers directories and global
  sessions. The operation example uses `resource.get`. Tracker examples
  name the current mutation module. The missing [shell measurement recipe](../../docs/browser-automation.md#measure-stackos-shell-layout)
  now resolves. The UI index distinguishes current guidance from proposals.
- **Preservation.** All 1,686 original heading destinations still resolve at
  their original paths. The 101 original files outside the maintained set
  remain byte-for-byte unchanged.
  Two repeated long passages span maintained files. Both are required
  operating guidance shared by independently consumed agent contracts.
  Keep those until their owners can supply the rules to each consumer.
  Similar titles in host skills, examples and frozen reports retain their
  original names.

## Reader checks

A fresh agent followed the repository links through eight Markdown files.
It located the Notes update contract, the grant requirement and the tests
that exercise it. A second agent chose the new pattern from the search
results in a disposable installation. Given a test case with a 30-day
retention rule and a newer 60-day proposal, it kept the rule at its owner,
labelled the proposal and returned an unsaved draft when it lacked a grant.
These checks cover the two scenarios. They do not measure search speed or
embedding quality.

## How to check

Run `uv run pytest tests/unit/test_documentation_routes.py -q` in the
checkout. It checks routes from the root through maintained guides,
links to local files and Markdown headings, instruction sizes, scoped IDs,
status, existing paths and supersession relationships. Use the project's
[release checks](../../docs/release-signoff.md) for a full change.

The inventory uses tracked Markdown files and follows parsed Markdown links,
including directory links to a README. It excludes code examples. For the
maintained subset, exclude website material, reports, archived audits,
the former plan and the root design QA snapshot. The archive links below
count only toward the full inventory. Each instruction chain adds two
separator bytes between scopes. Repeated passages use exact paragraph
text after whitespace normalization, at least 180 characters in two files.

## Historical exceptions

The frozen [website baseline](../design/2026-10-05-template-review/implementation/baseline/website/README.md)
references `./DEPLOYMENT.md`, absent from that snapshot. Leave the original
untouched. For current deployment information see the
[website guide](../../website/DEPLOYMENT.md). Nine historical line references
still point within their files, but the text may have shifted since the
original reviews. Ten site-relative references in reports and 498 distinct
external URLs across the inventory were recorded without network checks.

## Archive and publication index

These links are for finding records by subject and date. A historical
assessment or publication cannot amend current project instructions.

### Engineering and design

- [design-qa](../../design-qa.md)
- [design / 2026-10-05-template-review / implementation / baseline / website / README](../../reports/design/2026-10-05-template-review/implementation/baseline/website/README.md)
- [design / 2026-10-05-template-review / implementation / baseline / website / content / articles / how-ai-orchestrators-triage-feedback](../../reports/design/2026-10-05-template-review/implementation/baseline/website/content/articles/how-ai-orchestrators-triage-feedback.md)
- [design / 2026-10-05-template-review / implementation / baseline / website / content / articles / how-to-do-keyword-research-for-ai-search](../../reports/design/2026-10-05-template-review/implementation/baseline/website/content/articles/how-to-do-keyword-research-for-ai-search.md)
- [design / 2026-10-05-template-review / implementation / baseline / website / content / articles / how-to-refine-ai-agent-workflow](../../reports/design/2026-10-05-template-review/implementation/baseline/website/content/articles/how-to-refine-ai-agent-workflow.md)
- [design / 2026-10-05-template-review / publication / frozen / getting-started](../../reports/design/2026-10-05-template-review/publication/frozen/getting-started.md)
- [design / 2026-10-28-work-navigation / board-polish / design-qa](../../reports/design/2026-10-28-work-navigation/board-polish/design-qa.md)
- [design / 2026-10-28-work-navigation / board-polish / prior-popup-qa](../../reports/design/2026-10-28-work-navigation/board-polish/prior-popup-qa.md)
- [design / 2026-10-28-work-navigation / implementation / design-qa](../../reports/design/2026-10-28-work-navigation/implementation/design-qa.md)
- [design / 2026-10-28-work-navigation / implementation / evidence / prior-design-qa](../../reports/design/2026-10-28-work-navigation/implementation/evidence/prior-design-qa.md)
- [design / 2026-10-28-work-navigation / stability / evidence / behavior-research](../../reports/design/2026-10-28-work-navigation/stability/evidence/behavior-research.md)
- [design / 2026-10-28-work-navigation / stability / evidence / prior-design-qa](../../reports/design/2026-10-28-work-navigation/stability/evidence/prior-design-qa.md)
- [design / 2026-10-29-board-card-polish / design-qa](../../reports/design/2026-10-29-board-card-polish/design-qa.md)
- [design / 2026-10-29-board-card-polish / prior-design-qa](../../reports/design/2026-10-29-board-card-polish/prior-design-qa.md)
- [engineering / agent-experience-audit-2026-12-11](../../reports/engineering/agent-experience-audit-2026-12-11.md)
- [engineering / engineering-workflow-audit-2026-12-11](../../reports/engineering/engineering-workflow-audit-2026-12-11.md)
- [engineering / pattern-audit-2026-12-11](../../reports/engineering/pattern-audit-2026-12-11.md)
- [engineering / workflow-creation-audit-2026-12-11](../../reports/engineering/workflow-creation-audit-2026-12-11.md)

### Release evidence

- [releases / 2026-10-28-streamlined-backups / design / design-qa](../../reports/releases/2026-10-28-streamlined-backups/design/design-qa.md)
- [releases / 2026-10-28-streamlined-backups / verification](../../reports/releases/2026-10-28-streamlined-backups/verification.md)
- [releases / stackos-2.1.23-2026-09-06](../../reports/releases/stackos-2.1.23-2026-09-06.md)
- [releases / stackos-2.1.30-2026-09-28](../../reports/releases/stackos-2.1.30-2026-09-28.md)
- [releases / stackos-2.1.31-2026-09-29](../../reports/releases/stackos-2.1.31-2026-09-29.md)
- [releases / stackos-2.1.31 / independent-artifact-review](../../reports/releases/stackos-2.1.31/independent-artifact-review.md)
- [releases / stackos-2.1.31 / independent-source-review](../../reports/releases/stackos-2.1.31/independent-source-review.md)
- [releases / stackos-2.1.40 / verification](../../reports/releases/stackos-2.1.40/verification.md)
- [releases / stackos-2.1.41 / release-verification](../../reports/releases/stackos-2.1.41/release-verification.md)
- [releases / stackos-2.1.46 / verification](../../reports/releases/stackos-2.1.46/verification.md)
- [releases / stackos-2.1.47 / verification](../../reports/releases/stackos-2.1.47/verification.md)
- [releases / stackos-2.1.48 / verification](../../reports/releases/stackos-2.1.48/verification.md)
- [releases / stackos-2.1.49 / verification](../../reports/releases/stackos-2.1.49/verification.md)
- [releases / stackos-2.1.50 / verification](../../reports/releases/stackos-2.1.50/verification.md)
- [releases / stackos-2.1.51 / verification](../../reports/releases/stackos-2.1.51/verification.md)
- [releases / stackos-2.1.52 / verification](../../reports/releases/stackos-2.1.52/verification.md)
- [releases / stackos-3.0.0 / verification](../../reports/releases/stackos-3.0.0/verification.md)
- [releases / stackos-3.0.1 / verification](../../reports/releases/stackos-3.0.1/verification.md)
- [releases / stackos-3.0.2 / verification](../../reports/releases/stackos-3.0.2/verification.md)

### Research and publication drafts

- [audits / seo / 2026-08-08-stackos-seo-audit](../../audits/seo/2026-08-08-stackos-seo-audit.md)
- [audits / seo / 2026-08-08-stackos-seo-findings](../../audits/seo/2026-08-08-stackos-seo-findings.md)
- [audits / seo / 2026-08-08-stackos-site-inventory](../../audits/seo/2026-08-08-stackos-site-inventory.md)
- [audits / seo / 2026-09-05-indexing-redirect-investigation](../../audits/seo/2026-09-05-indexing-redirect-investigation.md)
- [agency-articles / 2026-09-06 / editorial-notes](../../reports/agency-articles/2026-09-06/editorial-notes.md)
- [agency-articles / 2026-09-06 / managing-a-solo-agency-with-ai-agents](../../reports/agency-articles/2026-09-06/managing-a-solo-agency-with-ai-agents.md)
- [finance-articles / 2026-09-06 / 01-finance-department](../../reports/finance-articles/2026-09-06/01-finance-department.md)
- [finance-articles / 2026-09-06 / 02-receipt-processed](../../reports/finance-articles/2026-09-06/02-receipt-processed.md)
- [finance-articles / 2026-09-06 / 03-payment-invoice-open](../../reports/finance-articles/2026-09-06/03-payment-invoice-open.md)

### Website guides and articles

- [website / CONTENT_OPERATIONS](../../website/CONTENT_OPERATIONS.md)
- [website / DEPLOYMENT](../../website/DEPLOYMENT.md)
- [website / README](../../website/README.md)
- [articles / ai-agent-experience](../../website/content/articles/ai-agent-experience.md)
- [articles / ai-agent-vs-workflow-vs-orchestrator](../../website/content/articles/ai-agent-vs-workflow-vs-orchestrator.md)
- [articles / ai-workflow-automation](../../website/content/articles/ai-workflow-automation.md)
- [articles / building-ai-finance-department-one-person-business](../../website/content/articles/building-ai-finance-department-one-person-business.md)
- [articles / check-ai-workflow-diagram](../../website/content/articles/check-ai-workflow-diagram.md)
- [articles / choose-pages-to-improve-with-search-console](../../website/content/articles/choose-pages-to-improve-with-search-console.md)
- [articles / customer-paid-invoice-still-open](../../website/content/articles/customer-paid-invoice-still-open.md)
- [articles / how-ai-agents-should-explain-blockers-to-humans](../../website/content/articles/how-ai-agents-should-explain-blockers-to-humans.md)
- [articles / how-ai-agents-use-accounts-safely](../../website/content/articles/how-ai-agents-use-accounts-safely.md)
- [articles / how-ai-orchestrators-triage-feedback](../../website/content/articles/how-ai-orchestrators-triage-feedback.md)
- [articles / how-to-build-ai-agent-workflow](../../website/content/articles/how-to-build-ai-agent-workflow.md)
- [articles / how-to-build-ai-content-workflow-that-does-not-sound-generic](../../website/content/articles/how-to-build-ai-content-workflow-that-does-not-sound-generic.md)
- [articles / how-to-do-keyword-research-for-ai-search](../../website/content/articles/how-to-do-keyword-research-for-ai-search.md)
- [articles / how-to-fact-check-ai-generated-content](../../website/content/articles/how-to-fact-check-ai-generated-content.md)
- [articles / how-to-refine-ai-agent-workflow](../../website/content/articles/how-to-refine-ai-agent-workflow.md)
- [articles / how-to-separate-issue-investigation-from-implementation](../../website/content/articles/how-to-separate-issue-investigation-from-implementation.md)
- [articles / how-to-use-product-evidence-without-writing-a-product-pitch](../../website/content/articles/how-to-use-product-evidence-without-writing-a-product-pitch.md)
- [articles / keep-brand-voice-consistent-across-ai-tools](../../website/content/articles/keep-brand-voice-consistent-across-ai-tools.md)
- [articles / make-dense-ai-guide-easier-to-use](../../website/content/articles/make-dense-ai-guide-easier-to-use.md)
- [articles / managing-a-solo-agency-with-ai-agents](../../website/content/articles/managing-a-solo-agency-with-ai-agents.md)
- [articles / prioritize-technical-seo-audit-findings](../../website/content/articles/prioritize-technical-seo-audit-findings.md)
- [articles / search-intent-content-brief-worked-example](../../website/content/articles/search-intent-content-brief-worked-example.md)
- [articles / use-codex-claude-gemini-with-existing-tools](../../website/content/articles/use-codex-claude-gemini-with-existing-tools.md)
- [articles / what-ai-agent-handoff-should-include](../../website/content/articles/what-ai-agent-handoff-should-include.md)
- [articles / what-is-an-agentic-workflow](../../website/content/articles/what-is-an-agentic-workflow.md)
- [articles / when-is-a-receipt-actually-processed](../../website/content/articles/when-is-a-receipt-actually-processed.md)
- [guides / getting-started](../../website/content/guides/getting-started.md)

### Downloadable examples

- [check-ai-workflow-diagram / README](../../website/public/examples/check-ai-workflow-diagram/README.md)
- [check-ai-workflow-diagram / corrected-text](../../website/public/examples/check-ai-workflow-diagram/corrected-text.md)
- [check-ai-workflow-diagram / flawed-text](../../website/public/examples/check-ai-workflow-diagram/flawed-text.md)
- [check-ai-workflow-diagram / relationship-audit](../../website/public/examples/check-ai-workflow-diagram/relationship-audit.md)
- [check-ai-workflow-diagram / source-process](../../website/public/examples/check-ai-workflow-diagram/source-process.md)
- [choose-pages-to-improve-with-search-console / decision-sheet](../../website/public/examples/choose-pages-to-improve-with-search-console/decision-sheet.md)
- [choose-pages-to-improve-with-search-console / page-snapshots](../../website/public/examples/choose-pages-to-improve-with-search-console/page-snapshots.md)
- [keep-brand-voice-consistent-across-ai-tools / observations](../../website/public/examples/keep-brand-voice-consistent-across-ai-tools/observations.md)
- [keep-brand-voice-consistent-across-ai-tools / voice-package / AGENTS](../../website/public/examples/keep-brand-voice-consistent-across-ai-tools/voice-package/AGENTS.md)
- [keep-brand-voice-consistent-across-ai-tools / voice-package / CLAUDE](../../website/public/examples/keep-brand-voice-consistent-across-ai-tools/voice-package/CLAUDE.md)
- [keep-brand-voice-consistent-across-ai-tools / voice-package / README](../../website/public/examples/keep-brand-voice-consistent-across-ai-tools/voice-package/README.md)
- [keep-brand-voice-consistent-across-ai-tools / voice-package / facts](../../website/public/examples/keep-brand-voice-consistent-across-ai-tools/voice-package/facts.md)
- [keep-brand-voice-consistent-across-ai-tools / voice-package / voice-guide-v2](../../website/public/examples/keep-brand-voice-consistent-across-ai-tools/voice-package/voice-guide-v2.md)
- [keep-brand-voice-consistent-across-ai-tools / voice-package / voice-guide](../../website/public/examples/keep-brand-voice-consistent-across-ai-tools/voice-package/voice-guide.md)
- [make-dense-ai-guide-easier-to-use / source-passages](../../website/public/examples/make-dense-ai-guide-easier-to-use/source-passages.md)
- [make-dense-ai-guide-easier-to-use / transformation-notes](../../website/public/examples/make-dense-ai-guide-easier-to-use/transformation-notes.md)
- [prioritize-technical-seo-audit-findings / README](../../website/public/examples/prioritize-technical-seo-audit-findings/README.md)
- [prioritize-technical-seo-audit-findings / evidence](../../website/public/examples/prioritize-technical-seo-audit-findings/evidence.md)
- [prioritize-technical-seo-audit-findings / queue](../../website/public/examples/prioritize-technical-seo-audit-findings/queue.md)
- [search-intent-content-brief-worked-example / README](../../website/public/examples/search-intent-content-brief-worked-example/README.md)
- [search-intent-content-brief-worked-example / completed-brief](../../website/public/examples/search-intent-content-brief-worked-example/completed-brief.md)
- [search-intent-content-brief-worked-example / rejected-outline](../../website/public/examples/search-intent-content-brief-worked-example/rejected-outline.md)
- [search-intent-content-brief-worked-example / result-observations](../../website/public/examples/search-intent-content-brief-worked-example/result-observations.md)
- [search-intent-content-brief-worked-example / source-ledger](../../website/public/examples/search-intent-content-brief-worked-example/source-ledger.md)
