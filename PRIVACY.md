# Privacy

The StackOS [daemon](stackos/config.py) binds to loopback and stores its
SQLite database locally. The daemon must not send telemetry or phone home.
Local storage does not mean offline operation.

## Local Data

The daemon stores project configuration, task/ticket state, resource records,
artifacts, communication history received through configured providers or ingress
routes, run logs, provider metadata, encrypted credentials, and write-only
encrypted action payload transit values in
`~/.local/share/stackos/stackos.db` by default. The
per-machine encryption seed and bearer token live under
`~/.local/state/stackos/` with mode `0600`.

Telegram TDLib stores encrypted Account authorization and local session data
under `~/.local/share/stackos/telegram-tdlib/` by default. Disconnect keeps
that authorization for a later explicit Connect.

Backup and restore use the local filesystem. StackOS does not upload archives.
Check whether your chosen folder syncs elsewhere.

[Backups](docs/backups.md) include the database, seed, token, managed
project files (including Finance and Notes) and enrolled external folders.
Keep the recovery key separate. A restore writes a new directory and leaves
the active installation in place. Follow the [move procedure](docs/upgrade.md#cross-machine-moves)
before startup. The original seed is necessary to decrypt old credentials
and transit values. Telegram's native authorization database is outside the
archive.

[Project Notes](docs/project-notes.md) are local Markdown files. The managed
collection includes trashed notes. Exported copies have their own retention
and backup needs.

## Outbound Calls

Provider traffic depends on the connections, actions, routes, jobs and
workflows you configure and run. Examples include the following services.

- Communications providers such as Telegram through TDLib, Slack Web API, SMTP
  servers, and IMAP servers.
- Publishing providers such as WordPress and Ghost.
- GTM and RevOps providers such as CRM, enrichment, outbound, workspace, and
  pipeline tools declared by the enabled GTM plugin.
- Media-buying providers such as Meta Ads, Google Ads, Taboola, Outbrain, or
  project-local media tools when those action contracts are configured.
- SEO and research providers such as DataForSEO, Ahrefs, Google Search
  Console, Reddit, Firecrawl, Jina Reader, sitemap targets, and configured
  HTTP endpoints.
- Utility providers such as OpenAI Images for generated image assets.

Live vendor calls are operator-triggered through configured credentials,
scheduled jobs, or granted run-plan actions. The daemon must not send project
data to vendors outside these explicit integration paths. Review what you pass to an agent host and
which services that host uses. StackOS cannot control [external host
telemetry or provider logs](docs/security.md#write-only-action-payload-transit).

Other network requests can occur independently of a business workflow.

- [Packaged desktop startup](desktop/src/main.js) requests [browser preparation](desktop/src/service.js).
  An incomplete runtime can trigger a [Playwright download](stackos/install.py).
- When enabled on macOS, the [update prompt](ui/src/composables/useDesktopUpdates.ts)
  can check the configured feed when it mounts. The [updater](desktop/src/updates.js)
  disables automatic package downloads.
- [`guide.gettingStarted`](stackos/mcp/tools/guides.py) fetches public
  Markdown with a user agent that includes the StackOS version.

## Browser UI

The Vue UI is served by the same localhost daemon. REST and MCP requests
use bearer authentication, with [specific exceptions](docs/security.md#public-auth-exceptions)
for health, console token bootstrap, the OAuth callback and provider-verified
Slack and HubSpot ingress. The browser uses a derived console token.

## Logs

Run and step logs are local database rows. Daemon logs are local files
under the state directory. Request/response audit rows retain opaque transit
refs and remove exact values resolved by StackOS so those values are not
intentionally written to logs.

## Removing Data

[Uninstall](docs/setup.md#uninstall) preserves the database, project files,
seed and token. Check host registrations separately, particularly when using
the Make target. Delete local data and state directories manually only when
you are sure you no longer need the contents or encrypted credentials.
Account for separate backup archives, recovery keys and exported copies.
