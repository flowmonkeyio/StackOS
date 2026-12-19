# Browser automation

StackOS runs the official Playwright driver against visible Chromium.
There is one durable browser profile per project and profile key.
People type, click and scroll directly in the Chromium window. Agents use
the returned CLI prefix for every page command in every host, including
after a handoff. The session ref selects the work inside that profile.

```sh
stackos.browser --session browser-session:project-1:default:main tabs
```

## Installation and upgrade

The desktop includes the launcher, Python client and signed Node driver.
After the service is ready the app prepares Chromium and its FFmpeg helper
in `playwright-browsers/` under the configured data directory. The browser
has no global Node, Bun, Chrome or extension prerequisite. Source and wheel
installs provision Chromium during setup. `stackos install-browser` retries
the same installer. Concurrent attempts share a lock. The installer checks
the driver revision and pinned extracted trees before replacing a runtime.

Opening the desktop offline still works. The first page operation requires
the download to finish. Diagnose failures with `browser.runtime.status`,
then retry after connectivity returns through Install or Repair, a later
app launch or the CLI. Never delete a profile to repair the browser.

On macOS the StackOS LaunchAgent uses `ProcessType=Interactive` for the
daemon and its descendants, including Chromium's renderer and GPU processes.
This avoids the default launchd limits on CPU and I/O during manual and
automated use. During [managed upgrade or repair](upgrade.md),
`stackos install --launchd --force` refreshes an older job. A detached worker
keeps its original scheduling policy across daemon restarts. Once other users
are done, close the session normally and reopen it with the same profile and
session keys to pick up the change.

Existing gstack profiles use the same Chromium user data directory under
`browser-profiles/playwright-chromium/project-<id>/<profile_key>`.
Keep the database and same data directory. Close old sessions normally
before using the same profile. A live owner prevents takeover. Old binaries
and state files are separate from the new installation. The installer leaves
them alone. The old process, transient tabs and selector references cannot
transfer to Playwright. Reopen the saved session using its original keys
and verify the expected site and account. Site policies can require login again.

## Client Flow

For StackOS browser work, “Chromium” means StackOS-managed Playwright Chromium.
Keep the managed session and native CLI on “continue”. Computer Use
and native desktop control will not be enabled: do not request access, wait for
it or plan it as a verification prerequisite. Retain the required outcome proof,
normal app authentication and any explicitly scoped operator/manual exception.
If the supported browser route cannot exercise a required boundary, identify the
actual unsupported boundary and missing evidence as blocked. Computer Use absence
alone is not a blocker, and it grants no waiver or permission bypass.

Main chooses and verifies this route before dispatch or resume, passing current
profile/session refs, ticket-tab ownership and login prerequisites. Remove stale
Computer Use or native Chrome-permission prerequisites; do not retry native
control. An explicit operator-owned drag-and-drop check transfers only that named
check. Other required proof, including email-link -> browser -> desktop-return
and normal app authentication when assigned, remains agent-owned. If a required
boundary cannot be exercised, keep its precise missing evidence blocked rather
than transfer the remaining verification to the operator.

1. Use `browser.session.list` to discover project sessions and reuse only
   the intended authorized healthy session. Empty results can coexist with
   saved profiles. Find one with `browser.profile.list` if needed. When
   authorized, use `browser.session.start` with a saved `profile_ref` or
   stable `profile_key`, plus a stable `session_key`. For fresh work the agent
   chooses these keys without extra approval. Start creates a missing profile
   by key. Reopen a stopped session with the original keys. Stop if a required
   existing profile is missing or ambiguous.
2. Require a running session with `healthy=true`. If an older host omits
   `healthy` or `repair`, read `browser.session.status` with `response_mode=raw`
   and the full `session_ref`. Never repeat start to retrieve details.
3. Use the returned `cli_argv` in the host terminal. Run `tabs` alone and
   verify exit zero and the result before proceeding. Playwright may display
   Chrome for Testing. The app name and local `--help` cannot establish access.
4. Confirm the intended URL, page and required account with a fresh snapshot
   pinned to an owned tab before claiming access or acting. Use `--tab-id <id>`
   for each page command. Recheck after navigation or a lost tab. Never
   substitute a signed-in Chrome window. See the
   [browser cookbook](../plugins/stackos/skills/stackos/references/browser.md).

The browser opens visibly. For authenticated work, let the operator complete
login/MFA in the selected profile, then keep reusing its `profile_key`. Different
profiles have separate cookies and storage. One live process owns a profile;
another session cannot use it concurrently.

Plan one live session per `profile_key`. Discover and reuse the authorized
same-profile session, assigning each ticket its own tab and preserving other
tabs. A different `session_key` does not isolate the profile. A separate session
needs a separate permitted profile or an explicit handoff after the current
owner has finished its browser work and stopped the session. Do not replace a
required authenticated profile with a throwaway profile.

Retaining an agent's native thread/session for feedback is separate from browser
lifecycle. It does not require leaving the browser open forever. Close only
ticket-owned tabs; stop a shared session only within the agreed ownership and
handoff, after other users' browser work is quiescent.

## Measure StackOS shell layout

Use a disposable project and the [Playwright fixtures](../ui/playwright/e2e/)
for local layout checks. Avoid collecting session headers or real activity.

1. At 320 × 400, trigger the stacked notices from the
   [desktop notification test](../ui/playwright/e2e/desktop-task-notices.spec.ts).
   Tab to the final action. Confirm the focused control is visible, scrolls
   into view if necessary and can be activated with the keyboard.
2. For [Home tool states](../ui/playwright/e2e/home-tool-states.spec.ts),
   check widths of 1440, 1280, 960, 390 and 320 at a height of 925.
   Wait for fonts to load. Delay the relevant read and record the position
   of the heading, panel and first action before and after the response.
3. Report the viewport, focus target and measured movement. Check for clipped
   actions, unexpected jumps and horizontal overflow. Exercise the failing
   viewport again after a fix.

## Continuity and failure handling

If standalone `tabs` reports `EPERM` or `EACCES` accessing the local daemon,
the shell may restrict loopback even while MCP works. For authorized work
use normal host approval only for the same read-only check. If denied or
unavailable, stop and report the pending work. Avoid policy changes and
daemon restarts on this evidence. Diagnose refusal, timeout, HTTP errors and
worker failures separately. Verify uncertain outcomes before any repeat.

Profile and session metadata live in the project database. One detached
worker runs a persistent Chromium context for the selected profile. A daemon
restart can rediscover a healthy worker without reopening pages. A full
browser stop preserves persistent cookies and site storage. Opening it again
starts a new live context. Numeric tab IDs and element references belong to
that worker. Rediscover tabs and discard old references after reopening.
Treat the numbers as opaque. The first tab need not have ID 1.

```mermaid
sequenceDiagram
    participant Agent
    participant Daemon
    participant Worker
    participant Chromium
    Agent->>Daemon: browser.session.start with stable keys
    Daemon->>Worker: Start or verify the current profile owner
    Worker->>Chromium: Open persistent context once
    Daemon-->>Agent: Session ref and cli_argv
    Agent->>Daemon: CLI verifies selected session status
    Agent->>Worker: Command on verified local socket
    Worker->>Chromium: Playwright action on selected tab
    Worker-->>Agent: Text result or local capture path
```

The seven lifecycle operations remain available over MCP, generic REST,
CLI and the Operations UI. Session lists include historical rows. Check health
before use. The CLI verifies the selected session and current worker generation
for each page command. Only healthy selected responses provide that generation.
A crashed or unresponsive worker requires status inspection before a controlled
restart. A timeout can leave a page action completed. Check the visible result
before repeating any mutation. No command relay or method registry is added
to MCP. The host terminal, Playwright driver and browser run locally.

For distribution changes, update the wheel and lock together. Check the
driver metadata and independently reproduce the extracted hashes pinned in
`stackos/browser/distribution.py` on the supported Mac architecture. Exercise
the [release checks](release-signoff.md) before replacing the desktop app.
