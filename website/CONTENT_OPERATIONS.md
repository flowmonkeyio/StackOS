# StackOS Library content operations

See [website development](README.md) for local checks and [deployment](DEPLOYMENT.md) for release gates.

The Library uses a hybrid content model.

- Nuxt Content Markdown stores semantic article prose.
- Typed frontmatter stores search intent, authorship, dates, visual mode, and explicit relationships.
- MDC components place interactive workflows and concept visuals inside the article body.
- Generated JSON exposes a sanitized public catalog of StackOS workflows, agents, and orchestrators.

The public workflow catalog is generated directly from each workflow's
`experience` and `public` contracts. Agent cards use each preset's explicit
`role_class`. Agent detail pages expose only the public allowlist from
`prompt_contract`: `mission`, `responsibilities`, `must_do`, `must_not_do`,
`handoff_inputs`, `handoff_outputs`, and `success_criteria`. Do not expose raw
prompts, credentials, authentication data, hidden workflow context, or
unreviewed fields. Do not add manual description maps, hard-coded inventory
counts, or global jargon replacements in the website generator. Improve the
owning workflow or preset when the public copy is weak.

## Create an article

Resolve the project's selected approved foundation through current owner refs
in `selected_context_json` and scoped reads. A branding profile/guide or an
approved external, document or legacy equivalent is valid. Use
`branding.brand-foundation-setup` when foundation work is needed; missing brand
guidance does not block factual inventory or technical checks. Then use
`branding.content-production` for the editorial run. Its interview mode is
`auto`, `required`, or `skip`; auto should interview only when first-hand
judgment or experience would materially improve the piece. The final website
packet writes one Markdown file directly under [content/articles/](content/articles/).
Include all of these fields in the editorial handoff, even where the
[collection schema](content.config.ts) defaults `featured` to false or a related list to empty.

- `title`, `description`, `publishedAt`, `updatedAt`, `author`, and `category`
- `topics`, `readingTime`, `featured`, and `searchIntent`
- `visual`
- `relatedWorkflows`, `relatedAgents`, and `relatedArticles`

Material page copy and SEO refreshes use the same current foundation as articles.
Resolve the profile and complete guide from native selected-context refs; include
their current revisions, relevant original wording, selected examples, and each
example's endorsement limits in both author and independent reviewer handoffs.
Project voice and personal examples stay in the native foundation rather than
host instructions. The packaged
[natural-writing reference](../plugins/branding/references/natural-writing.md)
explains the reusable method and research limits; it adds no publication stage or
mandatory research task. Website purpose, source-backed product claims, and
search intent still govern each page's content.

Orient the reader quickly and make the article's answer discoverable, but do not
force every opening into a direct-answer template. The selected angle, evidence,
and active voice guide decide whether the piece should open with the answer, a
real tension, an observed constraint, or an operating moment. The rest of the
piece should add first-hand product evidence, examples, limitations, and useful
next actions. Do not create FAQ schema; ordinary question headings are enough.

Article content uses native Nuxt Content components. Use [`ArticleEvidenceRow`](app/components/content/ArticleEvidenceRow.vue)
for narrative records with an evidence passage and a decision: its `label`,
`record-heading`, `evidence-label`, and `decision-label` props retain the original
labels, with Markdown in the named `evidence` and `decision` slots. Keep actual
comparisons and reference data as Markdown tables. The article-only
`article-prose--reading` treatment does not change the getting-started guide.

## Add visuals

Visuals are editorially optional. Set `visual: none` for a text-only article
hero and cards without a generated product diagram. The required `visual`
frontmatter records the selected page mode; it does not require every article to contain an embedded
workflow or concept visual. Use an embedded workflow when it materially
clarifies a real process:

```mdc
::article-workflow-visual{workflow="branding-content-production" title="From request to published result"}
::
```

Use a concept visual when it materially clarifies relationships that are not one
workflow:

```mdc
::article-concept-visual{mode="connections" title="Keep the tools you use" caption="StackOS connects the conversation to the work."}
::
```

Generated editorial images are optional. When the content workflow selects them, require an image plan with placement, aspect ratio, alt text, acceptance criteria, and a within-budget check before calling OpenAI Images. Store the final public path and dimensions in `heroImage`; never put a credential or provider response in the article.

The StackOS OpenAI Images budget is capped at $5/month with an 80% warning. Prefer deterministic workflow visuals and generated social cards when they communicate the idea without paid generation.

## Cross-linking

Use stable public slugs in the three related arrays. The [catalog sync](scripts/sync-library-catalog.mjs)
checks top-level article files for missing article, workflow and agent targets,
including workflow visuals written with `workflow="…"` as above. Nuxt's
recursive collection glob also admits nested articles, which this check misses.
Keep articles at the top level. Run `pnpm content:sync` from `website/` and
check its exit status. The generator writes catalog files before validating
relationships, so inspect those changes even after failure. Article pages
render these relationships automatically.

## SEO and publishing

Page callers provide an unbranded subject title to `useSiteSeo`. That one
composable owns the canonical URL and aligned document, Open Graph, and Twitter
metadata; the global title template appends `| StackOS` once. Public HTML uses
trailing-slash canonical paths. Never hand-author a slashless canonical, social
URL, sitemap URL, RSS article URL, or internal HTML link.

`updatedAt` is a source date, not a build stamp. Change it only when the
article or guide receives a meaningful editorial update. Static and generated
catalog routes use the reviewed records in `content/sitemap-lastmod.json`;
family defaults cover shared template/catalog changes and item overrides cover
one materially changed entry. Every record needs a defensible evidence note.
Do not use generation time, deployment time, crawl time, file modification
time, or the generated catalog timestamp as `lastmod`.

Integration and agent pages must add source-backed value rather than generic
word-count padding. Integration details may render provider setup, auth type,
capabilities, actions, risk boundaries, and official links from the generated
catalog. Agent pages may render only the public contract fields listed above.
The integrations index must expose every provider as a server-rendered direct
link. `core`, `linear`, `shopify`, and `trackbooth` plugin detail routes are
consolidated to their provider pages.

Before publishing a new cluster:

1. Filter the project's reviewed 500-keyword opportunity library, then reconcile
   it with current StackOS `content-piece` records and live site articles.
   Classify each candidate as new, strengthen, refresh, or hold. Run
   `seo.keyword-research` only when the library has no relevant current fit;
   authorize paid research separately when needed.
2. Pass the selected opportunity to `branding.content-production.source_scope.refs`
   through a durable handoff artifact naming its exact record/revision,
   review/adjudication, evidence index, existing-page disposition, gap evidence,
   intended scope, selected foundation refs/revisions and next owner. Do not
   substitute a keyword phrase or the whole library for that reviewed selection.
3. Run independent claim, voice, and disclosure review; repair blockers and
   finalize the canonical website packet.
4. Run `pnpm --dir website content:sync`,
   `pnpm --dir website typecheck`, `pnpm --dir website generate`, and
   `pnpm --dir website test:seo:generated`.
5. Deploy only when `publication_intent` is `stage` or `publish`, and only to
   the named target channels and destinations.
6. After an authorized deployment, validate the production canonical, header,
   sitemap, and feed matrix. Submit the sitemap or request indexing in Search
   Console only with explicit operator authorization. IndexNow is also an
   explicit post-deploy action; dry-run the payload first and never invoke it
   from content sync, build, generate, or tests.
7. Use `seo.content-refresh` when evidence or performance shows the article needs an update.

Author and independent reviewers use the same exact candidate and selected
foundation revisions. Re-read both before an authorized apply or publication;
changed applicable guidance requires affected review even when content is
unchanged. Historical review receipts do not establish current approval.

After a verified SEO edit, keep canonical branding content-piece synchronization
separate from implementation and measured outcome. Reuse existing authorization
when it covers the owner update and current grants support it; otherwise prepare
a pending `source_scope.refs` handoff with exact candidate, foundation/review
revisions and implementation/readback receipts. The receiving run defaults to
`packet_only` unless already authorized otherwise. Reconcile records without
redrafting, republishing or replaying the applied edit; an assessment-only run
does not authorize that canonical update.

Use lifecycle labels literally:

- `working`: research, angle, or draft is still changing;
- `review-ready`: the packet is ready for operator review but is not approved;
- `operator-approved`: the operator accepted the content, but it may not be
  integrated into the site;
- `site-native`: the canonical Markdown and relationships are integrated and
  pass the repository checks;
- `published`: the named deployment or external destination succeeded and has a
  recorded result.

Do not call an article published merely because a Markdown file exists, and do
not treat approval as permission to deploy unless publication intent says so.

[Public build settings](DEPLOYMENT.md#build) supply the canonical site URL
and GA4 measurement ID. The [analytics client](app/plugins/analytics.client.ts)
gates loading and page views on analytics consent.
