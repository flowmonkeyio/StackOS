# StackOS Setup

StackOS is the product/runtime, package, CLI, plugin slug, and MCP identity.

Setup has one goal: install StackOS once, connect the project and provider
accounts once, then let agents use the same contracts through the MCP bridge,
REST API, or CLI. The UI remains a local-admin and observability surface for
projects, readiness, connections, runs, action calls, resources, and artifacts.

This document is the technical install and repair reference. For the plain,
user-facing answer to “I installed StackOS—what next?”, use the canonical
[getting-started guide](https://stackos.flowmonkey.io/getting-started). The
desktop app opens that page from **Help → Getting Started**, and agents fetch
the page's Markdown through `guide.gettingStarted`. Keep detailed first-use
guidance on that website page instead of copying it into this document.

## Setup Contract

Every supported setup path should land at the same state:

1. Create local data and state directories.
2. Create `seed.bin` and `auth.token` with mode `0600`.
3. Run database migrations.
4. Install the managed `~/.local/bin/stackos.browser` launcher and include
   that directory on the agent terminal's `PATH`. The desktop starts the
   [Chromium download](browser-automation.md) after service readiness.
   Package and source installs prepare the browser during `stackos install`.
5. Hydrate the `stackos` skill mirrors for Codex and Claude from the canonical
   package-managed skill.
6. Hydrate the `stackos` Codex plugin from bundled assets and refresh any
   existing Codex runtime cache copy.
7. Register the stdio MCP bridge for supported agent runtimes.
8. Start the daemon now, or install daemon autostart.
9. Open the StackOS UI at `http://127.0.0.1:5180/`.
10. Create or select a project.
11. Enable needed plugins.
12. Add provider connections.
13. Connect any working repository through workspace binding.
14. Run workflow templates, run plans, browser sessions, and action calls.

Agents never receive the auth token, seed, API keys, OAuth tokens, SMTP
passwords, app passwords, or encrypted credential payloads. They receive safe
provider/account ids, auth method refs, scopes, status, and diagnostics.
In setup docs, agent means the MCP/tool consumer. StackOS project binding does
not grant repository filesystem access; any repo read/write capability is
provided separately by the host agent runtime.

## Dev Clone Setup

Use this path when working from this repository:

Install `stackos-connectors==0.2.10` from the locked PyPI distribution.
Keep `pyproject.toml` and `uv.lock` together. See
[packaging dependencies](desktop-distribution.md#packaging-dependencies) for
the frozen export and artifact identity requirements.

```bash
make install
make serve
```

`make install` syncs Python dependencies, initializes state, runs migrations,
installs the Playwright-managed Chromium browser, checks the committed UI bundle, installs
Codex and Claude skill mirrors, installs plugin assets, refreshes any existing
Codex plugin cache copy, registers MCP bridge entries, and runs `doctor`. It is
normal for the final doctor check to report `daemon_up: False` before
`make serve` starts the daemon.

`make serve` runs the daemon in the foreground on:

```text
http://127.0.0.1:5180/
```

For UI development, keep the daemon running and start Vite:

```bash
make dev-ui
```

Open:

```text
http://127.0.0.1:5173/
```

The Vite app proxies `/api` and `/mcp` to the daemon on port `5180`.

### Moving a checkout

Get operator approval before moving a checkout or changing its remote or
host registrations. Preserve Git history and the previous remote until all
refs and downstream integrations are verified. The checkout name can differ
from the package, CLI, plugin and MCP name `stackos`.

Stop the old Serena wrapper before moving. Check the wrapper path and
`SERENA_PROJECT` in `.codex/config.toml` and `.mcp.json` in the new checkout.
Restart the affected host sessions. Serena starts on demand through the
[repository wrapper](../.mcp/serena-mcp-wrapper.py). Keep it out of launchd.
Repair stale absolute bridge registrations through the normal host setup.
Check `workspace.resolve` before starting work in the new location. Confirm
the original project identity and follow the [binding rules](./agent-instructions.md#workspace-and-project-selection)
if unresolved. An existing binding cannot be redirected from the session.
For an approved reinstall use `make install`, then verify with `make signoff`.

## Package Or Operator Setup

After the pinned connector version is published separately, build the StackOS
wheel and let the installer resolve its dependency from PyPI:

```bash
uv build --wheel --out-dir dist
pipx install /absolute/path/to/dist/stackos-VERSION-py3-none-any.whl
```

Replace `VERSION` with the built StackOS version. The installed application does
not require a source checkout. `stackos install` configures application state
and assets after Python dependencies are installed; it does not install missing
Python packages.

The host wheel resolves its connector from PyPI. The desktop build
uses the same release from the frozen export.

Use this path when StackOS is installed as a Python package or pipx app:

```bash
stackos install
stackos start
```

`stackos install` initializes local state, runs database migrations, hydrates
Codex and Claude skill mirrors from the package-managed `stackos:stackos`
skill, installs the Playwright-managed Chromium browser, hydrates plugin assets, refreshes
any existing Codex plugin cache copy, registers MCP bridge entries, and runs
`doctor`. Operators and customers should
not edit the managed StackOS skill by hand. Project-specific agent guidance
belongs in project docs, workflow templates, tracker tasks, and adapted agent
presets. A daemon-down doctor result is treated as a first-run warning during
install; run `stackos start` next to start the singleton daemon in the
background.

Use `stackos restart` when a daemon is already running and should reload
settings, token rotation, or package code.

`serve` reserves its listening socket before writing the PID file or starting
application recovery. A competing process that cannot bind the port exits
without changing the running daemon's PID or delivery state.

Use `stackos stop` to shut down the singleton daemon without immediately
starting it again. This is useful when testing a packaged desktop app launch and
you want the app to prove it can start its bundled daemon path from a cold
state.

`start`, `stop`, and `restart` only control launchd when the installed plist
matches the requested daemon's data directory, state directory, host, and port.
A custom port leaves an unrelated launchd job alone. A malformed plist, or one
that uses the requested port with a different data or state directory, is
rejected before process control; repair the intended service with
`stackos autostart install --force`.

## macOS Desktop App

The macOS desktop app is named `StackOS`. It is an Electron shell around the
same local daemon and UI. On first launch for an app version or packaged payload
build id, it runs:

```bash
stackos install --launchd --force
stackos restart
```

That means desktop installs converge on the same local state as package and
clone installs: DB, `seed.bin`, `auth.token`, migrations, plugin assets,
managed skill mirrors, MCP registrations, and daemon autostart. The desktop app
does not store provider secrets and does not rotate `seed.bin` or `auth.token`
on install or update. After install or repair, the desktop service consumes the
same `stackos doctor --json` readiness envelope used by the CLI.

When a source installation already exists, full install/repair prepares managed
upgrade maintenance before changing migrations, shared assets or launchd. Restart
then verifies the intended running target and doctor before continuing its selected
deliveries. A skipped install doctor does not waive continuation postflight.
For staged upgrades and the initial quiescent bootstrap from pre-handshake
2.1.44, follow [managed upgrade ordering](upgrade.md#what-happens-during-upgrade).
Registration-only repairs remain lightweight. Automatic continuation does not
resume unrelated stopped or failed work.

When the app version and packaged payload are already prepared, desktop launch
still runs a lightweight MCP registration reconciliation before the UI becomes
ready. This covers late host installs, reset MCP config, and drag-and-drop app
replacement without reinstalling the full local runtime, and prevents the first
status report from racing stale pre-repair state. Optional host absence remains
advisory and does not block startup.

After a Mac migration or restore, an Antigravity or Grok skill folder can have
new filesystem identifiers. During registration, StackOS refreshes only the
ownership record when the original path, recorded file list and bundled files
match exactly. Doctor and uninstall never renew a stale record. If a restored
folder has different regular files and the host connection is current, StackOS
leaves the folder alone and shows **Review required**. Preserve your custom
files before retrying setup. Unsafe links or invalid records cannot be
automatically adopted.

Workflow automations are eligible only while the native StackOS process is
running and the computer is awake. Minimized windows and closing the last
macOS window keep the app running; **Quit StackOS**, a crash, connection loss,
or suspend removes future workflow timers. A healthy background daemon or an
open browser tab alone does not enable them. Opening the app, reconnecting,
or resuming arms the next strictly future cron time; missed times are skipped.
This admission rule does not stop workflows that already started, the runs
reaper, or backup maintenance.

The desktop home and project toolbars keep a visible **Getting started** action,
and **Help → Getting Started** remains the menu fallback. Every entry opens
`https://stackos.flowmonkey.io/getting-started` in the default browser. They
must remain links to the canonical website guide; the desktop package does not
ship a separate copy of the walkthrough.

Desktop Home reads the narrow connection report rather than running all of
Doctor just to render AI-tool status:

```bash
stackos mcp-host-status --json --no-include-models
```

Browser Home uses the authenticated local-admin `hostMcp.status` read operation
with `include_models: false` over the same inspector. Desktop passes that demand
through both the warm daemon and CLI fallback. Runtime/version and connection
checks remain active; Home skips native model-list commands. Agent settings and
Setup keep the default `include_models: true` to refresh their model choices.
Inspection reuses its resolved executable and any already-observed version;
each subsequent refresh still checks the native state afresh. An absent optional
host may still require one bounded login-shell discovery.
The operation returns safe host status fields, not commands or
configuration contents, and does not change host registration or restart
markers. All connection cards and Refresh are visible in both environments.
Restart, Run doctor, and Install or repair remain native desktop controls;
the browser shows them disabled with a desktop-only explanation.

In **Overview → AI tool connections**, Codex, Claude Code and Grok Build can
also show the signed-in plan, the percentage used in each reported quota
window and its local reset time. Bars turn orange at 75% used and red at 95%.
Returning to Overview within a minute reuses
the last check. **Refresh** reads the native tools again. Antigravity reads
`agy --print /usage --output-format json` and shows the reported Gemini Models
and Claude and GPT models weekly windows. Its optional plan name comes from
the native status-line `plan_tier` metadata using a short terminal read with
session-only settings, no model prompt, and no saved configuration changes.
Both reads share the quota check's 12-second budget. If plan metadata is absent
or fails, **Plan unavailable** preserves that unknown while quota bars remain
usable. Account identity and credits are not included. Failed, timed-out or malformed
quota reads show **Quota unavailable** and an **N/A** reset footer.
Claude Desktop shows its MCP connection and Hermes shows its
profile status. A missing quota reading does not affect the connection badge.

This reports the canonical connection state for ChatGPT / Codex, Claude Code,
Claude Desktop, Antigravity, Hermes, and Grok. **Repair needed** means a selected,
StackOS-owned entry is stale and safely repairable. Unselected detected hosts
are **Available**, arbitrary same-name entries are **Review required**, and
absent optional hosts are **Not detected** and nonblocking. The Vue UI renders
the backend-owned state, label, message, and blocking flag; it does not infer
lifecycle from adapter-native status.

ChatGPT / Codex is one logical host. Discovery prefers Codex bundled with
ChatGPT, then a capable standalone Codex CLI, while retaining `Codex.app` as a
compatibility candidate. The StackOS plugin is the forward ChatGPT/Codex
distribution path and direct Codex registration keeps standalone and legacy app
readiness; both use the same local bridge with `--runtime codex`.

The optional [task delivery handoff](task-tracker.md#automated-task-delivery)
uses this same host registry and CLI discovery. Execution capability, native
model choices and review modes come from that registry; connection readiness
does not prove execution or model access. Save project agent defaults in
`TaskTracker.config_json.delivery` through the local-admin, REST-only
`tracker.configureDelivery` operation. Task overrides merge by role and freeze
at handoff. Fresh Codex roles require exact project-native source references;
other hosts retain supported inline contracts. Saving defaults installs no agent.
Antigravity reviewers use normal native permissions with review-only
instructions; receipts do not claim enforced read-only isolation. Supported
native review controls remain in use on other hosts. See the task handoff
contract for setup examples.

In the project console, **Setup → Agents** lists and edits actual Codex project
files and explicitly adopts selected role references into delivery defaults.
Under **Configure roles**, switching Delivery or Review away from Codex
prefills an editable copy of the linked file's name and instructions when
available. Saving unlinks the file from that role. Later file changes do
not sync. Use **Import from Codex** to copy the current text again, or
select a project file when switching back to Codex. Switching between
other apps carries the inline text into the new draft.
The existing Setup/Update launch dialog edits main-agent model, reasoning and
supported provider/profile choices. Both forms use the shared `hostMcp.status`
execution catalog; inherited and custom choices follow its capability flags.
Saved selections remain visible when absent from the current catalog, and
loading or retrying that catalog does not change the draft.
Connection or installation status does not establish authentication, subscription,
or model access. Source saves use digest-checked `projectAgent.update`; default
adoption and main preferences use local-admin REST `tracker.configureDelivery`
and saved readback. Main preferences also apply to fresh scheduled occurrences.
Queued/running work, setup continuations and resumed native sessions retain
their admitted settings. Editing or adopting choices starts no work.
Generic agent presets remain a separate read-only catalog.

The same host registry reports `agent_execution.runnable` separately from MCP
connection, plus the observed `cli_version` (null when unknown). A connected
Hermes shim that exits 127 is unavailable for execution; Claude Desktop is
MCP-only. Explicit status reads run bounded `--version` and supported native
model-list probes; rendering does not start a polling job or model turn.
Concurrent editor requests for the same app catalog share the pending read.
A version check that times out after three seconds gets one five-second
retry if the executable is unchanged. When the CLI remains unverified,
use **Retry agent apps** in the role form to check again without losing edits.
`agent_execution.managed_execution` separately states whether StackOS can own
the accepted work's lifetime. Hermes managed launches are unavailable even with
a runnable CLI: its gateway continues after the viewer exits.
Antigravity uses exact `agy models` IDs, including Gemini 4 and Claude 5.5
variants. Grok uses `grok models`. `catalog_source=native` and
`model_access=observed` identify the current native list, not a guarantee that
a model invocation will succeed. Packaged suggestions remain unverified when
native listing is unavailable. They include Codex `gpt-6.3-astra` alongside `gpt-6.2-astra`,
and include Claude `claude-fable-5-2` and Grok `grok-4.7`/`grok-4.7-build-fast`.
Fresh launches use the same list and validation; exact resumes retain frozen
choices. Refresh changes no saved pins, drafts, defaults, or active sessions.
Late account/host results are marked stale, and sibling failures are isolated.
Executable identity is rechecked after the complete refresh, including sibling
waits. Single-host setup inspection checks the account in its owning daemon's
data directory; changed or unresolved observations require a fresh check.

Harness account switching is declared by the host's native account adapter.
The local account inventory includes supported hosts before enrollment.
Adopting the default account verifies the existing native sign-in in place.
Adding another account starts first-party sign-in in an isolated profile, and
the account holder completes that sign-in. An explicit selection becomes the
desired account for managed native consumers. Each consumer establishes which
account its own session actually uses. See
[native harness account controls](operations.md#native-harness-account-controls).

To remove an account from the list, open **AI tool connections** on Home.
Open the Codex, Claude Code or Grok menu and choose the remove button beside
the account. Check the email and confirm **Remove account**. The account
stays off the list until you use **Add account** to add it again.

Removing an account leaves the native tool signed in. For the current
account, you can also choose to sign out of the tool on this Mac. Finish
managed work for that tool before choosing this additional option.

The host connection model has one brain:

1. the shared bridge contract owns the local stdio command, runtime label,
   token/daemon preflight, and StackOS command-ownership test;
2. host adapters report only native discovery, saved config, restart, and
   profile facts;
3. the shared lifecycle service alone maps those facts to canonical state,
   blocking status, repairability, and next action;
4. Doctor, CLI, desktop IPC, and Vue present that result without rebuilding
   host-specific policy.

Registration checks compare the effective bridge context: omitted host, port,
data and state settings agree with explicitly written canonical defaults.
Equivalent registrations need no rewrite when Doctor and the daemon inherit
different default environment variables. Launcher paths, runtime labels,
workspace roots and custom settings must still match; foreign entries retain
their existing ownership checks. Pending Claude Desktop restart markers use
the same comparison, so equivalent defaults do not dismiss a required restart.

The canonical states are:

| State | Meaning |
| --- | --- |
| `connected` | A selected StackOS-owned entry points at the current bridge. |
| `available` | The host or explicit target is available but not connected. |
| `repair_needed` | A selected StackOS-owned entry is stale and safely repairable. |
| `review_required` | The selected entry is unsafe, unreadable, or not StackOS-owned. |
| `update_required` | A selected host version cannot support the contract. |
| `restart_required` | Config is current, but the host must reload it. |
| `unavailable` | The optional host was not detected. |
| `error` | An explicit operation or selected connection failed. |

Bulk repair connects unselected targets only for automatic hosts, repairs only
`repair_needed`, and never mutates an unmanaged same-name entry. Removal uses
the same ownership gate. Safe status responses include `display_name`,
`connection_state`, `status_label`, `selected`, `managed`, `repairable`,
`setup_policy`, and safe target refs. Automatic hosts are reconciled before the
desktop UI loads; these fields describe the result rather than asking the user
to choose a repair action.

Host readiness and install success are separate. Restart, review, update, or
optional-host availability can remain visible in the status report without
preventing StackOS from opening. The shared host lifecycle supplies the same
installation interpretation to bulk repair and Doctor. `doctor --json` retains
its strict `ok`, `code`, checks, and host diagnostics, and also emits
`installation: {"ok": true|false, "code": <exit code>}`. Normal CLI install
postflight and desktop install/repair consume that installation result; desktop
also requires successful restart, health, a complete valid Doctor envelope and
the matching process exit status. An optional host requiring attention stays
unready for execution even when installation succeeds.

Failed shared bootstrap, failed host operations, unreadable configuration,
remaining stale or unsafe StackOS-owned wiring, and required state, assets or
runtime failures still fail install/repair. Foreign same-name entries remain
unchanged for review. CLI install retains its first-run daemon-down warning;
desktop must observe a healthy running service before opening.

Managed restart and named `finish-upgrade` recovery run
`doctor --json --installation`. This selects the same installation policy for
the actual process exit code while preserving strict `ok`/`code` and host
warnings in the JSON diagnosis. The private command receipt retains that exact
command, its real exit status and output. Continuation still requires exit 0,
a valid successful installation result, matching target identity and health.
Ordinary `doctor --json` keeps its strict exit semantics.

Claude Desktop reports **Restart needed** only after StackOS actually changes
its config while Claude is open; a no-op repair must not renew that state.
Antigravity uses the runnable `agy` CLI and user-scoped
`~/.gemini/config/mcp_config.json` (`mcpServers`). The shared JSON owner
inspects, registers, repairs and removes only the StackOS-owned stdio entry,
with `--runtime antigravity` and the selected daemon context. It preserves
foreign entries and malformed files for review. An executable shim alone does
not prove that Antigravity is installed; discovery requires a successful bounded
native version probe. See the [native MCP contract](https://antigravity.google/docs/mcp/).
For task routing, `.agents/mcp_config.json` does not override a same-name global
server. Antigravity keeps the already-running server on a name collision
([CLI configuration contract](https://antigravity.google/docs/settings/#other-configuration-files)).
StackOS rejects conflicting definitions for selected task servers before admission
or launch, including exact-session resume. Identical JSON definitions are
unambiguous; differently named entries retain their native scope. Remove a
conflicting workspace entry and verify that the intended global route matches the
task. This check neither rewrites native configuration nor proves a live connection.
The bridge exposes underscore tool names to Antigravity (for example,
`workspace_startSession` and `toolbox_call`) because its native tool-name
validator rejects dots. It accepts both spellings at that boundary; operation
refs inside toolbox arguments remain canonical, such as `project.get`.
Native task execution uses session-only `--settings`: terminal sandbox enabled,
`proceed-in-sandbox`, non-workspace access disabled, and explicit names for the
StackOS MCP tools. Saved ask/deny rules are carried forward; strict approval and
malformed settings fail closed. A denied tool observation or permission-related
stderr message is retained as a bounded diagnostic code and observation count,
without raw messages, commands or paths. It does not by itself invalidate a later
valid completion or stop usage observations. Native cancellation, nonzero exit,
terminal failure, identity/protocol errors and invalid structured reports still
fail. Required proof that remains unavailable must be reported blocked; the
normal delivery owner interprets that report. A diagnostic grants no permission
to retry a denied action or bypass its restriction. Daemon project scope, grants
and approval checks still apply. Native init identity is published
through the existing invocation/receipt owner before exit, with distinct completed
step usage observed live and terminal usage reconciled once. Exact resume retains
the conversation; usage without a native pre-invocation baseline stays unknown.
Install/repair also mirrors the canonical StackOS mechanics skill into
`~/.gemini/config/skills/stackos/`, the
[shared app and CLI skill location](https://antigravity.google/docs/customization-discovery/).
The existing managed-skill owner records its files in
`~/.gemini/config/skills/.stackos-ownership.json`; repair refreshes a missing or
outdated owned skill even when MCP is already current. Uninstall removes only
owned files, including when the CLI is no longer installed, and preserves user
additions and sibling skills. An unowned conflicting skill is preserved for
review. A fresh conversation loads the skill; an existing CLI conversation can
use `/skills reload`. Project workflow guidance and specialist roles still use
the normal project setup process rather than global installation.
Gemini CLI is retired as a StackOS host. Lifecycle cleanup removes only a
positively identified obsolete StackOS entry in `~/.gemini/settings.json`;
foreign settings and Google/Gemini API consumers remain intact. Historical
Gemini sessions and receipts keep their original identity, and saved retired
host selections require explicit reselection instead of automatic migration.

In packaged macOS mode, launchd owns the daemon after install, repair, and
upgrade. Verify `stackos autostart status --json` as well as Doctor when
testing desktop lifecycle changes.

Build and release details live in
[`desktop-distribution.md`](./desktop-distribution.md).

## Autostart

On macOS, StackOS can install a launchd job for the current user:

```bash
stackos autostart install
stackos autostart status
stackos autostart uninstall
```

The plist runs:

```text
python -m stackos serve
```

using the same Python environment that installed StackOS. It stores no bearer
token and no provider secrets. Logs go to:

```text
~/.local/state/stackos/daemon.log
```

Packaged desktop installs also associate the launchd job with the
`io.stackos.desktop` app bundle. This lets macOS attribute the background item
to StackOS in notifications and Login Items instead of falling back to the
organization name in the Developer ID certificate. Clone-mode CLI installs do
not declare an app association.

If an existing plist differs, the installer refuses to overwrite it unless
called with:

```bash
stackos autostart install --force
```

The clone-mode convenience target delegates to the same CLI-owned behavior:

```bash
make install-launchd
```

## Uninstall

The default uninstall path removes local integration artifacts while preserving
user-owned state:

```bash
stackos uninstall
```

From a clone checkout, the Makefile convenience target performs the same
default-preserve cleanup:

```bash
make uninstall
```

It removes the launchd job, StackOS skill mirrors, StackOS Codex plugin source
and cache entries, and Codex/Claude MCP registrations. It preserves the local
database under `~/.local/share/stackos/` and daemon state under
`~/.local/state/stackos/`, including `seed.bin` and `auth.token`.

## Backup

In the desktop app, open **Backups** in the App footer and choose **Enable
backups**. Choose a backup folder, then save the recovery key using the native
file dialog. StackOS enables automatic backups and creates the first encrypted
archive. If that first backup fails, the setup remains in place; use **Back up
now** to retry.

An existing setup opens with its current key, destination, schedule, retention
and enrolled folders intact. Opening the page does not change configuration.
Use **Manage → Backup settings** to change the schedule or pause automatic
backups, then save the changes. **Manage → Included data and history** shows
coverage and previous backup details.

Use **Export backup** and **Export key** to save your recovery materials, or
**Manage → Open backup folder** to view the backup folder. Keep an archive and
the recovery key somewhere accessible if this device is lost. Exporting a key
for an older setup may ask you to select the original recovery key; it does not
generate a replacement.

**Restore backup** asks for the archive, recovery key, and a new output folder.
It verifies recovery into that separate folder and leaves the live installation
in place. Native setup, export and restore require the current desktop app.
The browser console can inspect status, create a backup, and edit an existing
schedule. See [backup and recovery](./backups.md) for advanced folder enrollment
and local commands.

Every new backup encrypts `stackos.db`, its matching `seed.bin`, `auth.token`,
the manifest and every enrolled external folder. Files are private (`0600`).
Automatic backups require explicit opt-in and start disabled. The Backups page
and `stackos backups status` show coverage and the last success or failure.
`stackos restore` verifies recovery into a fresh inert folder; it requires the
separately stored private recovery key. It does not include TDLib's
Account-owned native database; Telegram user Accounts need a new sign-in after
archive-only recovery on another machine. An in-place upgrade preserves that
native database. Existing plaintext ZIP backups remain plaintext.

## First Run In The UI

After the daemon is running, use the UI in this order:

1. Open `http://127.0.0.1:5180/`.
2. Create or select the project that represents the business, site, product, or
   client.
3. Review the installed plugin catalog and confirm the project has the domains
   it needs, such as engineering, SEO, media buying, GTM, publishing, or utilities. The
   browser should not become a broad plugin-mutation console. Catalog mutation
   belongs in a deliberate admin path such as CLI, REST-admin, or an
   agent-owned setup operation that still writes the same project state.
4. Review runtime and agent-host status in App Overview. Project Home summarizes
   connections and workflows; Plugins shows integration availability. Use
   Configure to open Connections, Automation, Spend, or Plugins directly.
5. Add connections for each provider account. A provider may allow multiple
   connections, for example multiple Meta ad accounts or several SMTP profiles.
6. Review workflow templates available from enabled plugins.
7. Create a run plan from a template or from an agent-authored plan.
8. Grant only the tool actions needed by the run plan.
9. Review action calls, resources, artifacts, learnings, experiments, and
   decisions after the run.

StackOS should render generic objects instead of bespoke workflow pages. A
plugin can define resources, templates, and actions; the agent still decides
strategy and passes explicit inputs.

## Agent Setup From Any Repo

Ordinary workflow Setup/Update targets `ready_to_use`; only an explicit
`infrastructure_only` request stops after preparation. Managed work uses one
`core.project-setup` run: one preparation ticket for that explicit scope, or
preparation and activation verification for `ready_to_use`, through normal delivery.
The [canonical setup method](workflow-templates.md#agent-workflow-setup-lifecycle)
selects proof from the effective workflow/presets: canonical configuration/readback,
actual native consumption, reuse of current covered completed evidence, then only
missing or invalidated small harmless checks inside the owning setup/task. It does
not create a competing proof workflow or start the configured business workflow.
Existing-agent reporting retains its external session. Existing parent review remains independent; standalone
setup follows its method and genuine evidence. Prepared files, task overrides,
aborted/incomplete/simulated evidence and `activation_pending` cannot establish
ready-to-use activation. Missing authority or safe proof stays explicit, while
unrelated business actions remain outside setup authority.

Host connection discovery and automated agent execution share the existing
`stackos.host_mcp` registry. Host status includes an `agent_execution` capability
and model catalog with dated sources. Installation and MCP connection are
separate from credential presence and model access, which remain `not_checked`
until independently established. A discovered CLI can still fail to run (for
example, a broken Hermes shim). StackOS performs no account or credential setup
as part of task delivery. See [task harness choices](task-tracker.md#automated-task-delivery)
for native delivery/review limits and per-role model/provider selection.

After install, agents can use the `stackos` plugin from a business or
website repository without copying setup files into that repo.

The bridge command is a local stdio launcher:

```text
python -m stackos mcp-bridge
```

Packaged desktop installs register the bundled `stackos mcp-bridge` launcher
instead, so Claude Code and Codex do not depend on a system Python install.
The bridge reads the local daemon token from the state directory and forwards
MCP traffic to the singleton daemon. If the daemon is not already listening,
the bridge attempts a loopback-only auto-start and logs to:

```text
~/.local/state/stackos/mcp-bridge-autostart.log
```

Sanitized bridge failures are also saved automatically to
`~/.local/state/stackos/mcp-bridge.log` (10 MiB plus five rotated backups), even
when the daemon is unavailable. A non-default state directory relocates both
logs. Match the JSON-RPC error's `diagnostic_id` against the persistent log.
Initialization and startup discovery default to a 15-second network inactivity
timeout, adjustable with `STACKOS_BRIDGE_STARTUP_TIMEOUT_SECONDS` (positive,
at most 300). Long-running tool response reads remain unlimited. See
[bridge diagnostics](./bridge-failure-diagnostics.md) for retry boundaries,
automatic persistence and lookup.

For a stopped native delivery, use the
[interruption diagnosis guidance](./task-tracker.md#diagnosing-interrupted-delivery)
to distinguish cancellation, approval transport failure, denial, unavailable
access and suspected sleep/wake. Reconcile uncertain writes through authoritative
readback before retrying; retain source, running-process and installed evidence
as separate observations.

Project context is directory-first and host-dependent. StackOS does not require
a Git checkout to identify a workspace. The bridge accepts an explicit
`--workspace-root` argument or `STACKOS_WORKSPACE_ROOT` environment value,
prefers Claude Code's `CLAUDE_PROJECT_DIR` when present, and only then falls
back to process cwd. Git remote detection is optional metadata for an existing
directory binding. Only the explicit StackOS flag/environment value establishes
deliberate workspace selection; `CLAUDE_PROJECT_DIR` and cwd are ambient hints.
Global hosts can supply generated directories, so neither runtime nor path
shape identifies a global chat. `/` is treated as missing workspace context.

Directory binding inheritance stops at a nested Git checkout or worktree
boundary (`.git` directory or file). For example, a binding for `~/.codex`
does not own an unbound worktree under `~/.codex/worktrees/...`. An exact
binding or a binding inside that repository still applies to ordinary
subdirectories. Git remotes suggest projects but never choose one. When a Git
boundary excludes a saved ancestor, startup waits for explicit connection even
without a known remote; `workspace.resolve` reports `repo_hints.git_boundary_root`
and the `workspace.connect` next step.

When creating a worktree for an already selected project, an operator can use
CLI/admin `workspace.connect` to create a distinct binding for its actual
directory before launching the bridge. Alternatively, start a fresh bridge in
the worktree, inspect the unbound resolution, and explicitly connect it to the
confirmed project before execution. The parent checkout's scoped bridge cannot
supply a different child root or fingerprint. Keep the original checkout binding
and existing run unchanged. A bridge that
already captured an incorrect ancestor retains its protected session scope:
restart that bridge after upgrading or correcting the binding. Changing cwd
or requesting `rebind_existing` inside the captured session cannot switch it.
Historical exact bindings are not automatically reassigned.

For a chosen working folder, call `workspace.startSession` normally; it creates
or reuses the binding and the bridge injects `project_id`. Existing bindings
and explicit StackOS roots stay protected. For known global intent, such as
ChatGPT “Choose project / This computer” or Claude “Local / No folder”, make
the first successful call `workspace.startSession` with
`{"global_session":true,"project_id":42}` using the chosen existing ID, or
omit the ID to discover projects. If intent is unclear, clarify before startup.
Unbound ambient initialize/tools-list is read-only and leaves that choice
pending; normal folder startup without an ID retains automatic setup.

Global startup creates no project or directory binding. Pass a positive
existing `project_id` on every scoped call; for `toolbox.call`, it goes inside
`arguments`. Include it on direct browser calls and run-aware
`toolbox.describe` too. Returned setup/resolve IDs never become defaults.
An explicit ID with omitted/false global intent on an unbound directory is
rejected before writes. Use explicit global intent or bind the intended folder.
See [setup examples](agent-operating-model.md#setup-path) for named creation
and saved-ID adoption. This selection is not a filesystem permission grant.
Use `action.run`
for one explicit direct action; use workflow templates, run plans, and
step-granted `action.execute` for multi-step work. Provider-specific actions
should be added as plugin action contracts, not as one-off MCP tools.

## CLI, MCP, REST, And UI Flow

Callable behavior is registered once as a StackOS operation or plugin action.
The entrypoints differ, but the execution path converges:

```text
MCP / CLI / REST / UI
-> operation or action contract
-> input validation
-> run-plan grant checks when required
-> server-side credential resolution
-> connector or internal repository call
-> redaction
-> structured response and audit record
```

The agent-facing MCP surface stays small and generic. Scripts that are not AI
agents can use `stackos ops ...`, `stackos actions ...`, or REST for
the same operation catalog. Run-plan claim/record/action mechanics are
intentionally explicit because the primary execution user is an agent, not a
human clicking through a bespoke workflow UI.

## Local Communication Ingress

Slack, HubSpot, and future webhook-based communication providers use one
project-level public ingress endpoint. Telegram bot and user updates use each
Account's daemon-managed TDLib session instead. The daemon still binds to
`127.0.0.1:5180`; only provider-verified `/api/v1/ingress/*` paths are allowed
to receive tunnel or deployed Host headers.

Production uses a deployed HTTPS base URL:

```bash
printf '%s' '{"driver":"public-url","public_base_url":"https://stackos.example.com"}' \
  | stackos ops call ingressEndpoint.configure --project 1 --input -
stackos ops call ingressEndpoint.sync --project 1
```

Local development can use a tunnel driver. For ngrok, start the tunnel to the
daemon port, then let StackOS discover the public HTTPS URL from the ngrok agent
API:

```bash
ngrok http 5180
printf '%s' '{"driver":"local-tunnel","driver_config":{"provider":"ngrok"}}' \
  | stackos ops call ingressEndpoint.configure --project 1 --input -
printf '%s' '{"sync_profiles":true}' \
  | stackos ops call ingressEndpoint.refresh --project 1 --input -
```

Agents should prefer the same operations through MCP when available:
`ingressEndpoint.configure`, `ingressEndpoint.refresh`,
`ingressEndpoint.routes`, `ingressEndpoint.sync`, and
`ingressEndpoint.status`. Local tunnel provider settings, including ngrok, belong
only in `driver_config`; provider routes stay provider-agnostic and are
regenerated from the stored project endpoint.

Slack needs the generated Slack ingress URL in two Slack app screens:

- **Event Subscriptions -> Request URL** for message and mention events.
- **Interactivity & Shortcuts -> Request URL** for Block Kit button clicks.

Use the same profile-specific URL from `ingressEndpoint.routes`, for example
`https://public.example/api/v1/ingress/slack/{project_id}/{profile_key}`.
If Events are verified but buttons show a warning marker in Slack, Interactivity
is missing or failing.

## Health Checks

Run:

```bash
stackos doctor
```

Important exit codes:

| Code | Meaning |
| --- | --- |
| 0 | Install is healthy. |
| 1 | Daemon is down. Start it with `stackos start` or `make serve`. |
| 4 | Database migration head mismatch. Run migrations or restart the daemon. |
| 7 | Auth token is missing or has the wrong file mode. |
| 8 | Seed is missing, has the wrong mode, or credentials cannot decrypt. |
| 9 | Installed StackOS plugin or managed skill assets are missing or stale. |

Use JSON output for automation:

```bash
stackos doctor --json
```

MCP `workspace.startSession` and `workspace.resolve` health fields come from
the daemon response path and include a `check_source`. A shell-side
`stackos doctor` can still fail when the calling environment cannot reach local
loopback; treat that as a caller-environment diagnostic before assuming the
daemon itself is unhealthy.

The JSON envelope includes `checks.provider_readiness_available` and
`info.provider_readiness`. Provider readiness is advisory: missing provider
credentials do not make the local install unhealthy, but the details point
operators and agents to the project Connections page plus `readiness.check`,
`connection.list`, and `account.test`. The envelope never includes raw provider
secrets.

## Local Paths

Default paths:

| Item | Path |
| --- | --- |
| SQLite DB | `~/.local/share/stackos/stackos.db` |
| Generated assets | `~/.local/share/stackos/generated-assets/` |
| Auth token | `~/.local/state/stackos/auth.token` |
| Credential seed | `~/.local/state/stackos/seed.bin` |
| Daemon log | `~/.local/state/stackos/daemon.log` |
| Persistent bridge diagnostics | `~/.local/state/stackos/mcp-bridge.log` |
| PID file | `~/.local/state/stackos/daemon.pid` |
| Codex skill mirror | `~/.codex/skills/stackos/SKILL.md` |
| Claude Code skill mirror | `~/.claude/skills/stackos/SKILL.md` |
| Grok Build MCP config | `$GROK_HOME/config.toml`, default `~/.grok/config.toml` |
| Codex plugin | `~/.codex/plugins/stackos` |
| Codex plugin runtime cache | `~/.codex/plugins/cache/local-stackos/stackos/*` |
| Plugin marketplace | `~/.agents/plugins/marketplace.json` |

Moving an install to another machine requires copying the DB, `seed.bin`, and
`auth.token` together. Without the original seed, encrypted provider
credentials cannot be recovered.

## Repair And Upgrade

Re-run install to repair plugin assets, stale Codex plugin cache copies, and MCP
registration:

```bash
stackos install
```

In clone mode:

```bash
make install
```

If only the host-agent skill mirrors are stale, use:

```bash
stackos install --skills-only
```

or, in clone mode:

```bash
make install-skills-codex
make install-skills-claude
```

If only MCP registration is stale, use:

```bash
stackos install --mcp-only
```

or, in clone mode:

```bash
bash scripts/register-mcp-codex.sh --force
bash scripts/register-mcp-claude.sh --force
```

MCP registration is repaired through the shared host lifecycle service.
Automatic hosts use the same local stdio bridge with a host-specific runtime
label. Only selected StackOS-owned stale entries are repaired; unmanaged
same-name entries fail closed. Hosts installed after StackOS are picked up by
rerunning `stackos install --mcp-only`, desktop Repair, or the next desktop
launch.

Grok uses the official [Grok Build CLI](https://docs.x.ai/build/overview).
Connect or repair only Grok with:

```bash
stackos install --mcp-only --mcp-host grok
```

StackOS registers through `grok mcp add --scope user`. Uninstall removes the
owned native user entry directly, so cleanup also works after Grok is removed
or its CLI becomes incompatible. The TOML update preserves unrelated settings,
comments, file permissions, and intentional config-file symlinks; changed or
unowned entries are left untouched.
It inspects the native user entry in `$GROK_HOME/config.toml` (default
`~/.grok/config.toml`) and verifies the saved command after registration.
The generated entry has this shape; the actual launcher is resolved from the
current StackOS installation and retains non-default daemon context:

```toml
[mcp_servers.stackos]
command = "/absolute/path/to/stackos"
args = ["mcp-bridge", "--runtime", "grok"]
enabled = true
```

Grok's CLI preserves unrelated settings and sibling servers, but may reformat
TOML and remove comments. StackOS leaves unrelated same-name entries for review
and does not read Grok authentication files. Native user configuration is the
registration authority: imported Claude settings do not count as a Grok
registration. A project `.grok/config.toml` can override the user server;
`grok inspect` shows its origin. StackOS does not change those project files.

Grok also reads `AGENTS.md` project instructions. Registration mirrors the
canonical StackOS mechanics skill into `$GROK_HOME/skills/stackos/` (default
`~/.grok/skills/stackos/`) using the same package-owned helper as Hermes.
Installation records the skill's directory identity and managed file paths in
`$GROK_HOME/skills/.stackos-ownership.json` before copying. That receipt sits
outside the skill tree and survives partial installation or removal. Repair
restores the canonical files, while cleanup removes recorded files even if they
were modified, partially deleted, or the MCP entry and Grok executable are gone.
Unlisted user files and sibling skills are preserved; the receipt is removed
after its owned files are cleaned. Exact legacy mirrors and copies backed by an
owned MCP entry can be adopted during repair or cleanup. A replaced directory,
invalid ownership record, or unrelated unowned content is never claimed merely
because it is named `stackos`.

Grok setup does not generate root instructions,
install workflow-specific agents globally, or copy provider credentials. Named
workflow setup still resolves and adapts the existing presets into the host's
project-local format. See Grok's official
[MCP](https://docs.x.ai/build/features/mcp-servers),
[settings](https://docs.x.ai/build/settings),
[project rules](https://docs.x.ai/build/features/project-rules), and
[skills](https://docs.x.ai/build/features/skills-plugins-marketplaces) contracts.

Hermes is explicit and profile-scoped. StackOS never installs Hermes or creates
a profile. Connect an existing named profile with:

```bash
stackos install --mcp-only --mcp-host hermes --mcp-profile work
```

This adds the local StackOS MCP bridge and only the canonical StackOS skill to
that profile. It does not change provider auth, personality, memories, agents,
or sibling skills. StackOS uses Hermes's documented `-p/--profile`,
`mcp add/remove/list`, per-profile `config.yaml`, and per-profile `skills/`
contracts; default-profile operations explicitly target `-p default` rather
than inheriting the user's active-profile preference.

Hermes registration and profile inspection remain available. Automated delivery,
review and setup reject before native submission because StackOS has no verified
exact-turn termination contract for its shared gateway. A viewer exit alone
cannot establish retirement; StackOS never kills the shared gateway to infer it.
Saved selections remain available for inspection and repair. Other hosts are
unaffected.

The upstream product contracts are OpenAI's
[shared ChatGPT/Codex plugin directory](https://learn.chatgpt.com/docs/plugins)
and Hermes's
[profile](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/reference/profile-commands.md),
[MCP](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/user-guide/features/mcp.md),
and
[skills](https://github.com/NousResearch/hermes-agent/blob/main/website/docs/user-guide/features/skills.md)
documentation.

Claude Code registration uses `claude mcp add --scope user --transport stdio`.
Claude Desktop registration writes
`~/Library/Application Support/Claude/claude_desktop_config.json` and requires
restarting Claude Desktop before the app sees the updated MCP server. Legacy
`~/.claude/mcp.json` entries are cleaned only when they belong to StackOS; they
are not the primary registration source. Claude Desktop does not provide a
per-repository workspace root through that global config. Such a session can
start globally and pass explicit project IDs for each task through the same
connection. When an operator deliberately wants a protected local workspace,
registration can pass `stackos mcp-bridge --workspace-root /path/to/workspace`.
That root prevents global startup; it is not needed for global project access.

After token rotation or package upgrades, restart the daemon:

```bash
stackos restart
```

See [`upgrade.md`](./upgrade.md) for upgrade and cross-machine move details.
