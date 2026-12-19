# StackOS website

The public-facing StackOS business website. It is intentionally isolated from
the [operational Vue/Vite console](../ui/AGENTS.md). Start with the
[repository map](../docs/README.md) for the product contracts behind public claims.

## Find the source

- For onboarding, edit the [getting-started guide](content/guides/getting-started.md).
  [Guide sync](scripts/sync-getting-started.mjs) copies it to the public Markdown
  endpoint. Run `pnpm guide:check` after sync to detect drift.
- For [articles](content/articles/), [example downloads](public/examples/) and
  catalog changes, follow [content operations](CONTENT_OPERATIONS.md).
  Check the [collection schemas](content.config.ts) and [catalog generator](scripts/sync-library-catalog.mjs)
  before changing fields.
- For a static release, follow [deployment and verification](DEPLOYMENT.md).
  The server build below is for development.

## Develop and verify

Run these [package scripts](package.json) from `website/`. Supply the
[required public settings](DEPLOYMENT.md#build) before starting Nuxt. Run
the development server separately from the checks.

```bash
pnpm install --frozen-lockfile --strict-peer-dependencies
pnpm dev
pnpm typecheck
pnpm build
pnpm test:e2e
```

The page content is server-rendered by Nuxt. Vue Flow is a client-side visual
enhancement with a semantic workflow summary beside it, so the product story
remains useful before hydration and with reduced motion.

After content-rendering changes, run `pnpm typecheck`, `pnpm generate`, and
`pnpm test:seo:generated`. The generated check verifies that all opted-in evidence
records and decisions remain in semantic server-rendered HTML.
