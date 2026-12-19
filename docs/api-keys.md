# StackOS Account and Connection Setup

Use [Accounts and Connections](./auth-providers.md#setup-flow) to store
credentials locally and attach an Account to the intended project. The
[method contract](./auth-providers.md#one-brain-auth-method-contract) owns
field handling, encryption, renewal and permission checks. The examples here
use the field names declared in the installed catalog.

1. Have the agent check `readiness.check` for the selected action or workflow.
   Use `connection.list` for the missing provider. Follow the scoped setup link
   to project Connections.
2. Select an existing Account or create and attach a named Account. Enter
   secret fields only in the local setup form. Keep credentials out of chat,
   tickets, project files, plugin configuration and run-plan inputs.
3. Use `account.test` on the attached Account with its opaque `credential_ref`.
   Inspect the result and confirm the action's required access separately.
   A successful test only proves what that probe exercised.

For other services, start with [provider contracts](./integration-contracts/README.md)
or the [OAuth guide](./oauth-provider-setup.md). Check costs with the provider
and review project limits under Spend before starting paid work.

## DataForSEO

In [DataForSEO](https://app.dataforseo.com), locate the API login and API
password. In Connections choose `basic`. StackOS treats `login` as safe
configuration and `password` as a secret. Review the available balance.
`seo.keyword.research`, `seo.serp.analyze` and `seo.paa.extract` use this
provider. The [cost reconciliation test](../tests/integration/test_integrations/test_dataforseo.py)
checks the returned task cost.

## Serper.dev

Used by: the SEO `seo.serper.search` action for bounded Google Search result
evidence.

1. Sign up at <https://serper.dev/>.
2. Create or copy an API key from the Serper dashboard.
3. In Connections -> Serper.dev, choose the `api_key` method, enter the key,
   and save the profile.

The connector sends the key inside the provider boundary as `X-API-KEY` and
posts explicit query, country, language, page, and result-count inputs. The
auth test uses a minimal search because Serper does not expose a separate
public account-probe endpoint.

## Google Search Console, Google Analytics 4, and Google Tag Manager

Enable the API for each required service in Google Cloud. Create separate
Accounts for `google-search-console`, `google-analytics` and
`google-tag-manager` as needed. Attach each to the appropriate projects.

- For user consent follow [Google OAuth setup](./oauth-provider-setup.md#google-service-scopes).
  These three providers also declare manual access-token and refresh-token
  methods. Imported tokens still need acceptable scope evidence.
- For a [service account](./integration-contracts/google-service-accounts.md),
  select `service-account` and grant that identity access to the actual
  property or container. Store `service_account_json` in the local form.
- Search Console defaults to read-only. Only select `access_mode=sitemap_write`
  for approved sitemap submission. Follow the [scope and consent rules](./integration-contracts/google-search-console.md#access-and-scope-evidence)
  for both single and batch submissions. A mode change alone cannot establish
  Google permissions or grant an agent a write.

Analytics reporting and Tag Manager inventory stay read-only. Analytics edits,
Measurement Protocol and Tag Manager publishing would require new contracts,
tests and grant review.

## OpenRouter

Used by: Utilities provider setup for future workflow-owned model access. The
current StackOS contract stores and auth-tests the connection only; it does not
expose a generic text-generation action.

1. Open <https://openrouter.ai/settings/keys>.
2. Create an API key with the least scope needed for the project.
3. In Connections -> OpenRouter, choose the `api_key` method and enter the API
   key.
4. Optionally fill **HTTP Referer** and **Application Title** so OpenRouter can
   attribute requests. StackOS sends those as safe attribution headers during
   setup probes and future provider calls.

The auth test calls the read-only models endpoint. The credits endpoint requires
credit-management access and is excluded from this normal setup probe.
Do not paste model prompts
or OpenRouter keys into agent chat; a future model action must define workflow
policy, grants, budgets, output persistence, and audit shape first.

## Firecrawl

Create an API key with [Firecrawl](https://firecrawl.dev) and choose
`api_key` in Connections for `utils.web.scrape`, `utils.web.crawl` and
`utils.web.map`. Asynchronous `utils.web.extract` remains deferred pending
a status/read action and artifact contract.

## Runtime LLM keys

Used by: the operator runtime, outside StackOS. Writing and planning
are agent-led: Codex, Claude Code, or another MCP client performs the work
and uses that runtime's own model credentials.
Do not store prose-generation OpenAI/Anthropic keys in StackOS
just so the daemon can spawn unattended writer sessions.

## OpenAI Images

Use the [API keys page](https://platform.openai.com/api-keys) to create a
dedicated key with the least permissions needed for image generation or
editing. Select `api_key` in Connections → OpenAI Images. The
[utility manifest](../stackos/plugins/manifest.py) declares
`utils.image.generate` and `utils.image.edit`. Generation defaults to
`gpt-image-2`. Inspect the [media runbook](./integration-contracts/media-generation-runbook.md)
for generated assets and verification. Reconcile estimates against actual
provider charges independently of runtime model use.

## WordPress

Used by: `publishing.wordpress.post.create` and WordPress credential probes.

1. In WordPress, open **Users → Profile → Application Passwords**.
2. Create a dedicated application password for a least-privileged user. Do not
   use an administrator account for automation.
3. In Connections → WordPress select `application_password`. Enter
   `username` and `application_password` in their individual secret fields.
   Set `wp_url` to the site root, for example `https://example.com`.

The wrapper probes ``GET /wp-json/wp/v2/users/me?context=edit`` using Basic Auth
with the application password. The publishing action posts the agent-supplied
``post`` object to ``POST /wp-json/wp/v2/posts`` through direct ``action.run``
for one explicit call or run-plan-scoped ``action.execute``.
Successful authentication at `users/me?context=edit` does not establish
permission to create or publish posts; WordPress enforces that on the write.

## Ghost

Used by: `publishing.ghost.post.create` and Ghost credential probes.

1. In Ghost Admin, create a **Custom Integration**.
2. Copy the Admin API key in ``id:secret`` form.
3. In Connections → Ghost use the `admin_api_key` field for the key.
   Set `ghost_url` to the Ghost Admin domain root, for example
   `https://example.com`. The optional `api_version` field defaults to `v5.0`.
   Both publishing methods come from the [publishing manifest](../plugins/publishing/plugin.yaml).

The wrapper signs a short-lived HS256 JWT with ``aud="/admin/"`` and
sends it as ``Authorization: Ghost <token>`` with ``Accept-Version``.
The probe hits ``GET /ghost/api/admin/users/?limit=1&include=roles``. The
publishing action posts the agent-supplied ``post`` object to
``POST /ghost/api/admin/posts/?source=html`` through direct ``action.run`` for
one explicit call or run-plan-scoped ``action.execute``.

## Reddit

Follow [Reddit application approval and setup](./oauth-provider-setup.md#reddit)
before connecting. StackOS uses `client_credentials` with `client_id`,
`client_secret` and `user_agent` for `utils.reddit.search-subreddit` and
`utils.reddit.top-questions`.

## Google PAA

Use [DataForSEO](#dataforseo) for People Also Ask. A separate Firecrawl-based
wrapper does not make a `google-paa` action available. A future action would
need an explicit provider and budget policy.

## Jina Reader

`utils.web.read` accepts a URL and does not require an Account. If using
a [Jina Reader](https://jina.ai/reader) key, the method is `api_key`.

## Ahrefs

Check API access and usage limits with [Ahrefs](https://ahrefs.com/api).
Choose `api_key` for `seo.competitor.keywords` and `seo.backlink.research`.
For keyword and search-result work, the [SEO manifest](../plugins/seo/plugin.yaml)
also declares separate DataForSEO actions. Choose the applicable action and
check its prerequisites explicitly.
