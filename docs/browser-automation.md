# Native Browser Sessions

StackOS creates, reuses, discovers, and stops project browser sessions. Agents
operate them from their terminal with the upstream
[gstack browse CLI](https://github.com/garrytan/gstack/tree/6c3cf1baac93a794d37065da8b95340e14305126/browse):

```sh
stackos.browser --session browser-session:project-1:default:main goto https://example.com
stackos.browser --session browser-session:project-1:default:main snapshot
stackos.browser --session browser-session:project-1:default:main --help
```

Pass the full session ref every time. There is no global active or last-used
session. Session discovery returns `cli_argv`, a ready command prefix:

```json
{"cli_argv":["stackos.browser","--session","browser-session:project-1:default:main"]}
```

## Client Flow

Browser work uses StackOS lifecycle and the returned native CLI. Computer Use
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

1. Use `browser.session.list` to discover project sessions. Select the intended
   session or call `browser.session.start` with stable `profile_key` and
   `session_key` values to create/reuse it.
2. Append native gstack arguments to its `cli_argv` and execute in the host
   terminal. Use the same prefix for every command in that session.
3. Read the [native browser cookbook](../plugins/stackos/skills/stackos/references/browser.md)
   shipped with the StackOS skill for interaction, screenshots, comparisons,
   batching, and diagnostics. Consult native `--help` or the bundled
   [command reference](https://github.com/garrytan/gstack/blob/6c3cf1baac93a794d37065da8b95340e14305126/browse/sections/command-list.md)
   for syntax. StackOS does not maintain a second command vocabulary.

Session lifecycle/discovery remains available through MCP, generic REST,
`stackos ops call`, and the generic Operations UI. The pinned upstream package
provides a CLI; agents need host terminal access to operate it. StackOS does not
install gstack's full skill suite or run its global setup.

The cookbook is the shared agent reference. Browser-assisted engineering, SEO,
and branding guidance reaches it through this document or the installed
`stackos:stackos` skill. Maintain command recipes there; upstream owns the full
command vocabulary.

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

For background work in an existing tab, read native `tabs`, confirm the target
ID, and append upstream `--tab-id <id>` to each command:

```bash
stackos.browser --session <full-ref> tabs
stackos.browser --session <full-ref> goto https://example.com --tab-id 3
stackos.browser --session <full-ref> snapshot --tab-id 3
stackos.browser --session <full-ref> screenshot /tmp/page.png --tab-id 3
```

Native `tab <id>` explicitly brings the page to the front; do not use it before
each automated capture. `--tab-id` selects the command's tab without that focus
call and restores the prior active tab afterward. This is upstream behavior,
not a StackOS command rewrite. Verify the ID still exists before a work batch:
the pinned upstream warns and continues on the active tab if pinning fails.
Recheck page identity when accepting captures. Explicit `focus`, `connect`,
`tab`, and opening a new browser/tab can still raise a window.

## Launcher Contract

In an online environment, select the computer's private runtime environment
file (`STACKOS_ENV_FILE`) for both native MCP and `stackos.browser`. The existing
server browser repository retains profile/session metadata; server operations
return `status=unavailable` and no native context. They never inspect, launch or
stop a server browser. The connected CLI/MCP adapter validates the signed-in
owner, exact computer/project/folder binding and selected local runtime health,
then uses the existing local browser runtime. Missing, revoked, closed or foreign
connections refuse before native execution; no server fallback is available.
With multiple retained bindings, project ID, exact folder and any captured
connection must select the same record. Browser health requests use only
`?connection_id=<captured-id>` and compare the full authorized identity. A
sibling's aggregate failure cannot supply or replace that exact authorization.

The selected computer supplies the executable, cwd, `BROWSE_STATE_FILE` and
`CHROMIUM_PROFILE`. Server paths are never used as a native context. Local profile
and state paths are partitioned by server/environment/owner beneath the selected
data directory, preserving same-owner profile reuse without adopting another
owner's cookies. Native binaries remain in the existing computer installation.
Browser metadata responses keep server authorization and run-plan grants; the
runtime bearer cannot call browser operations. A browser login alone cannot
execute them on a computer.

`stackos.browser` consumes only the leading `--session <full-ref>`. It resolves
that exact project-scoped session with one authenticated `browser.session.status`
request, applies its native working directory and environment, and replaces
itself with the upstream executable using `execve`.

Every remaining argument goes to gstack unchanged, including `--help`, `stop`,
`restart`, `--force-restart`, `--`, a later `--session`, and future commands or
flags. Native stdin, stdout, stderr, terminal descriptors, exit status, and
signals remain ordinary OS behavior. There is no command capture, response
envelope, command filter, extra retry, or StackOS browser-command audit.

The local daemon must be reachable to resolve the selection. Missing or malformed
refs, unavailable runtime/context, and a competing live profile owner fail before
native execution. A stopped, stale, busy, or unhealthy selected session can still
resolve its native context; health is reported separately. Upstream decides what
its requested command does, including native startup and recovery.

Native commands can stop or restart the selected browser. Later StackOS session
observations reconcile its state. `browser.session.stop` remains available for
StackOS-managed shutdown and waits for observed process/state retirement.

Respect denied actions without bypassing them through another tool. Use an
authorized alternative and continue unaffected checks when an optional tool
call is denied. A protected `.git`/`.codex` write denial stops that write and
dependent work, not unrelated browser checks. If required proof remains
unavailable, report it as blocked; never turn missing or failed proof into a
pass. Native agent launch/access/model/resume failures retain their task-stop
contract.

## Context And Discovery

Selected start/status results retain `native_cli={executable,cwd,env}` for local
clients that need the launch context. Ordinary agents use `cli_argv` to avoid
assembling it themselves. Bulk discovery returns summary metadata and `cli_argv`
for every known session, including stopped/stale rows, without native contexts.
A prefix identifies a session; it does not promise that the runtime is ready.

The native environment selects the exact state file, persistent profile,
visible browser, bundled tools and browser assets. Ambient `BROWSE_`, `GSTACK_`,
`CHROMIUM_`, and `PLAYWRIGHT_` controls are removed before applying that context.
The handoff does not set `BROWSE_NO_AUTOSTART`. Other terminal environment and
standard streams are inherited.

StackOS never returns state-file contents, authentication tokens, cookies, or
stored credentials in session discovery. Selected paths are local capabilities.
Native page output is working data; agents decide what to preserve with generic
artifact operations under their normal authority. Historical browser receipts
remain stored.

Discovery inspects owned native state and OS process identity after daemon
restart. A live busy/unhealthy owner keeps its profile. Runtime repair preserves
profile directories and session history.

Upstream health reports browser liveness separately from active-tab
responsiveness. A healthy browser with a busy or unresponsive tab remains a
healthy session; it is not replaced and its profile ownership is unchanged.

## Install And Upgrade

Normal StackOS install/repair installs the current-user command at
`~/.local/bin/stackos.browser`; that directory must be on the agent terminal's
`PATH`. The managed launcher retains the configured daemon host, port, data and
state directories and points to the current StackOS installation. Repair refreshes
owned entries after package moves/upgrades and preserves unrelated same-name
files. Uninstall removes only StackOS-owned launchers.

The desktop payload includes a relocatable `bin/stackos.browser`. Doctor checks
launcher readiness and the installed upstream runtime. Restart host MCP sessions
after upgrading to refresh the lifecycle-only tool catalog.

The distribution pins gstack revision `6c3cf1baac93a794d37065da8b95340e14305126`
(version `1.91.242.0`), Bun `1.4.4`, and the upstream locked dependencies/browser
assets, retaining licenses and notices. It lives under `browser-runtime` in the
desktop payload or daemon data directory.

The macOS ARM64 installer uses the frozen production dependency set and prunes
Claude Agent SDK development packages and ONNX's Linux/Windows binaries after
compilation and sidebar asset preparation. The production Anthropic SDK, Darwin
ARM64 ONNX, Transformers, the security classifier, and sidebar assets remain.
The compiled CLI disables automatic loading of the caller's `.env` and
`bunfig.toml`. The runtime manifest includes a packaging revision so install/repair
rebuilds an older managed distribution instead of accepting its bulkier layout.
Packaged app runtimes stay immutable and are refreshed by replacing the app.

The upstream Playwright `1.62.1` lock and patch are retained, including Chromium
`151.0.7922.34`. Upstream documents a remaining certificate-trust limitation for
some certificate authorities in its
[browser notes](https://github.com/garrytan/gstack/blob/6c3cf1baac93a794d37065da8b95340e14305126/BROWSER.md).
This gstack/Bun update does not resolve that browser limitation.

Persistent profiles retain their existing `browser-profiles/playwright-chromium`
paths; the directory name preserves data and does not select the old driver.
Retired launch fields remain historical metadata. Native gstack may write its
extension bootstrap to `~/.gstack/.auth.json`; StackOS does not use it as a
session registry or expose its contents.

## Verification

Capture helpers should wait for page-specific content after navigation and
visually inspect each saved screenshot. Navigation success alone does not prove
the page has rendered. Helpers own their command deadlines and failure evidence:
retain elapsed time, exit status, stdout/stderr and host-tool errors. These are
caller responsibilities; the browser launcher does not capture or time commands.

Use a synthetic localhost page and stable proof profile. Create/reuse and
discover the same session, then operate it with the global command from fresh
shells. Verify native help, output, stdin, exit status, terminal behavior and
signals. Set a synthetic cookie/localStorage marker and verify it survives native
browser restart and StackOS daemon restart. Installed-app signoff also covers
managed-launcher repair, doctor, and restart from `/Applications/StackOS.app`.

### Measure StackOS shell layout

Use a ticket-owned tab on a disposable **source Vite** instance with the actual App, sidebar, router and CSS. For Home, use a synthetic project with one visible task and recorded usage. Start from a different route in a fresh tab. Use the [native cookbook](../plugins/stackos/skills/stackos/references/browser.md) to set the viewport, run each page script with `eval`, press keys and capture the viewport. Save the measurements with the candidate and viewport.

**Notification reachability.** At 1280×800 and 1024×768, save the top of a visible content landmark such as `.home-header-actions`. In the fixture tab, populate the real App queue:

```js
(async () => {
  const { useToastsStore } = await import('/src/stores/toasts.ts')
  const queue = useToastsStore()
  queue.clear()
  for (const n of [1, 2, 3]) {
    queue.add('warning', 'Task needs attention', ('W'.repeat(115) + ' ').repeat(3),
      0, { key: 'fixture-' + n, actionLabel: 'Open fixture ' + n,
           onAction: () => { window.lastFixtureAction = n } })
  }
})()
```

Wait for all three `.ui-toast` entries and their entry animations. The top of the content landmark should stay within one CSS pixel of its baseline. Measure the rectangle of `ul[aria-label="Notifications"]`; its top and bottom must be inside the viewport. Focus that list, then use Tab to reach **Open fixture 3**. Verify its rectangle is inside the list and its center hits the focused control or its descendant using `document.elementFromPoint`. Press Enter and check `window.lastFixtureAction === 3`. This exercises the real toast queue, layout, scrolling and keyboard action. The [App callback cases](../ui/src/App.notifications.spec.ts) cover how desktop notices enter that queue.

**Cold and retained project Home.** At 800×800 and 1280×800, hold only the selected project's `projectSetup.get` read. Use its synthetic project ID for `id` below. Install this fixture on the other route, then navigate to the project's Home using app links:

```js
(() => {
  const id = 1, original = window.fetch
  let release
  window.setupGate = {
    fail: false,
    hold() { this.wait = new Promise(resolve => { release = resolve }) },
    release() { release() },
    restore() { release(); window.fetch = original }
  }
  window.setupGate.hold()
  window.fetch = async (input, init) => {
    if (String(input).endsWith('/api/v1/operations/projectSetup.get/call') &&
        JSON.parse(init.body).arguments.project_id === id) {
      await window.setupGate.wait
      if (window.setupGate.fail) return Response.json({ detail: 'Fixture refresh failed' }, { status: 503 })
      return Response.json({ project_id: id, eligible: true, status: 'updates_available',
        folder_status: 'available', update_count: 3, current_attempt: null })
    }
    return original.call(window, input, init)
  }
})()
```

While setup is pending, wait for the first task and Agent activity data as well as `[aria-label="Loading project setup"]`. Use this read before and after `setupGate.release()` and the appearance of `[aria-label="Project setup reminder"]`:

```js
['.home-header-actions', '.home-setup-action', '.home-setup-slot',
 '.active-task-row__link', '.agent-activity__heading'].map(selector => {
  const { x, y, width, height } = document.querySelector(selector).getBoundingClientRect()
  return { selector, x, y, width, height }
})
```

Check that the setup action fits in the header, the reminder fits its reserved slot, and the task and activity landmarks keep their positions. Record any movement in CSS pixels and inspect wrapping/overlap at the narrow width. For a retained entry, navigate away, call `setupGate.hold()`, then return via the app. The accepted reminder and task should already be visible. Repeat the measurement across release. Set `setupGate.fail = true` and click **Refresh**; confirm the setup error is visible alongside the retained content. Set it to false, click **Check again**, and verify recovery. Restore the original fetch with `setupGate.restore()` and close the owned tab. The [Home component cases](../ui/src/views/HomeConsoleView.spec.ts) exercise ordering and retained state; use the browser measurements for physical layout.
