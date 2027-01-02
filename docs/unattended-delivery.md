---
id: stackos-unattended-delivery
status: active
type: guide
domain: engineering
applies_to:
  - stackos/headless/
  - stackos/cli/headless_commands.py
  - stackos/task_delivery.py
  - plugins/engineering/workflows/tracked-delivery.yaml
  - plugins/engineering/scripts/bounded_slice.py
tags: [delivery, headless, cli, tracker]
---

# Unattended issue delivery

`stackos headless` connects an external tracker to
[tracked delivery](./task-tracker.md#automated-task-delivery). The running daemon
owns the `TrackerTask`, the `RunPlan` and execution of
[`engineering.tracked-delivery`](../plugins/engineering/workflows/tracked-delivery.yaml).
The CLI reads the issue, prepares its Git worktree, and publishes verified work
as a draft for human review. It never merges.

## Before intake

Start the daemon from the same installation as the CLI. Bind the project to its
primary checkout. Configure the project’s delivery and review agents, models and
StackOS MCP routes in [delivery settings](./task-tracker.md). Connect the tracker
and authorize the actions used for intake, comments, labels and state transitions.
The daemon resolves the project credential and refreshes expired OAuth access
tokens. Agents do not need tracker or forge credentials.

Keep repository settings in `~/.config/stackos/repos.yaml`, owned by you and
writable only by you. The file contains a `repos` mapping. Each key is a local
selector. Its value is an absolute checkout path or a mapping with the fields
below. See the [repository contract](../plugins/engineering/scripts/bounded_slice.py)
for validation rules.

| Setting | Use |
| --- | --- |
| `path`, `projectId` | The primary Git checkout and an optional check on the bound project ID. |
| `baseBranch` | The remote base. Defaults to the remote’s symbolic HEAD. |
| `queueState`, `queueLabel` | Both must match for watch intake. Defaults are `Todo` and `stackos`. Give projects or separate watcher hosts sharing a tracker distinct queues. |
| `workingState`, `reviewState` | Default states are `In Progress` and `In Review`. |
| `ownerLabel`, `ownerPrincipalRefs` | The attention label defaults to `needs-owner`. Only listed tracker principal references can answer Decision Cards. An empty list disables comment-based resume. Principal references are installation-scoped (derived from the local installation seed and active tracker credential) and must be refreshed from `stackos headless preflight` (`viewer_principal_ref`) whenever an installation seed or tracker credential is replaced. |
| `bootstrapCommand` | Optional argument list to hydrate ignored inputs before handoff and on a safe base refresh. Make it repeatable. |
| `gateCommand` | Argument list for the final local gate. If omitted, a proof command must be discoverable in the committed base. |
| `stageTimeoutMinutes` | Time limit for each bootstrap or gate command, default 60. |
| `allowedWriteGlobs`, `maxFiles`, `maxDiffLines` | Relative path restrictions and publication limits. Default limits are 30 files (counted across the union of branch commits) and 2500 changed lines (or 200-byte patch equivalents). Protected paths always take precedence. |
| `trackerActions` | Optional replacement for the [default tracker mappings](../plugins/engineering/scripts/tracker_actions.yaml). These are controller actions, separate from step grants. |
| `draftPrCommands` | Commands by forge hostname. The GitHub default probes authentication and creates a draft with the GitHub CLI. Supply a draft creator for other forges. |

Commands are argument lists run directly without a shell. A draft configuration
has a required `create` list and an optional `probe` list. The creator receives
substitutions for `{repo}`, `{branch}`, `{base}`, `{title}` and `{body_file}` and
must print the draft URL. Keep secrets out of configuration and arguments.

## Run and observe

```bash
stackos headless preflight
stackos headless deliver <ISSUE> --project <SELECTOR> --dry-run
stackos headless deliver <ISSUE> --project <SELECTOR>
stackos headless watch --once
stackos headless watch
```

Replace the bracketed values with the external issue key and the local
repository selector. A project ID or slug also selects a bound repository.

- Preflight checks project binding, delivery settings, workflow validation,
  Git author and committer identities (rejecting unreplaced `<...>` template
  placeholders), the fetched base, proof configuration, tracker access and the
  configured forge probe. Live preflight also reports the authenticated tracker
  `viewer_principal_ref` and warns when a non-empty `ownerPrincipalRefs` list
  omits that viewer. Every configured role, including the main agent and
  specialists, must have a supported host, sandbox and CLI before intake. Live
  Codex discovery checks both execution flags and MCP listing. `--offline` still
  uses the local daemon and the last fetched base.
  It skips remote fetch, tracker sign-in and forge probes.
- A dry run checks intake and reads the issue without moving it or creating a
  worktree. Explicit delivery follows one issue until publication or a hold.
- Watch polls existing tasks and owner replies before taking queued issues.
  `--once` performs one pass. A queued or running task stays with the daemon
  when the CLI exits. Run watch again to collect its result.
- Repository leases live in the local `state_dir` (`headless/slice_leases.json`)
  and coordinate processes on one machine only. Do not point `watch` on two
  machines at the same tracker queue label simultaneously, or both hosts can
  claim and branch the same issue concurrently.
- The daemon handles admission, directory ownership, capacity, planning,
  executable child tickets, result validation, independent review, retained
  native sessions and repair limits through the same workflow engine, StackOS
  resources and step-granted connectors as UI runs. Unlike interactive UI
  sessions, `main_agent` does not hold a clarification chat; workflow steps
  dispatch directly to their assigned roles and stop on a Decision Card when
  blocked. Inspect the reported workflow task in StackOS, or pause and take
  control through the normal task controls.

## Isolation and evidence

The adapter binds `.worktrees/<ISSUE>` on `stackos/<ISSUE>` to the same
project. It runs bootstrap and the final gate there with `CI=true`, no interactive
input and a time limit. Bootstrap may produce ignored assets. It must leave
the tracked tree, index, HEAD and protected controls unchanged.

Because `git worktree add` omits ignored directories such as `node_modules` and
`.venv`, and strict unattended sandboxes (`allowNonWorkspaceAccess: false` in
Antigravity and `bwrap` workspace jails in Codex) cannot read
`../../node_modules` in the primary checkout, hydrate ignored worktree
dependencies with `bootstrapCommand`. For JavaScript/TypeScript repositories
whose primary checkout already has locked dependencies installed, a repeatable
zero-disk-space hardlink command avoids per-issue reinstalls:

```yaml
bootstrapCommand: ["sh", "-c", "test -d node_modules || cp -al ../../node_modules node_modules"]
```

Install any repository-required helper CLIs globally in `/usr/local/bin` rather
than private `$HOME` directories that `bwrap` sandboxes mask during unattended
turns.

A clean worktree parked before its first accepted step can advance to a newer
base. StackOS preserves ignored files and refuses collisions. It snapshots
displaced work under `refs/stackos/` before resetting tracked content. A change
that would invalidate retained work or accepted proof requires reconciliation.

Agent turns retain the active workflow step’s StackOS MCP grants. Codex pins
the verified bridge to the worktree, disables apps and plugins, and checks
the effective MCP list again after disabling unrelated servers. Claude Code
uses a strict per-launch configuration containing only the verified StackOS
bridge and denies its browser tools. Antigravity denies unrelated servers and
checks the linked Git directory before granting builders and reviewers read
access to the checkout and shared Git metadata. Review launches also deny
file writes and disable optional Git locks. Because unrelated host MCP servers
and `stackos/browser_*` tools are disabled during unattended turns, role
instructions must rely on local CLI tools rather than external MCP servers, and
browser-assisted flow scenarios must either run through local test CLIs in the
worktree or be marked operator-owned or waived.

Bootstrap, proof and agent processes lose controller credentials and normal
Git push and forge sign-in routes. These safeguards assume trusted local
commands and agent apps.
They do not contain arbitrary hostile processes.

## Linux and Tailnet hosts

- **Ubuntu 24.04+ sandbox and `systemd --user` environment:** Ubuntu 24.04+
  restricts unprivileged user namespaces by default
  (`kernel.apparmor_restrict_unprivileged_userns=1`), so `bwrap`-backed agent
  CLIs require an AppArmor `userns` profile permitting `/usr/bin/bwrap` (loaded
  with `apparmor_parser -r`). In `systemd --user` units (with
  `loginctl enable-linger`), set a non-empty `SSH_CONNECTION` marker (for
  example `Environment="SSH_CONNECTION=127.0.0.1 0 127.0.0.1 22"`) so headless
  Antigravity (`agy`) uses its non-GUI auth store instead of waiting on a
  desktop keyring, and add
  `UnsetEnvironment=ANTHROPIC_API_KEY OPENAI_API_KEY GEMINI_API_KEY GOOGLE_API_KEY`
  so subscription CLIs never accidentally bill ambient API keys.
- **Tailnet reverse-proxy binding:** Keep `stackos serve` bound strictly to
  `127.0.0.1` (for example `127.0.0.1:5180`). Expose Caddy or Tailscale HTTP
  reverse proxies only on the `tailscale0` interface / Tailnet address (for
  example `100.64.0.10:5180`, forwarding `Host: 127.0.0.1:5180` to the loopback
  daemon) with UFW denying all public inbound ports and allowing inbound access
  on `tailscale0` only.

## Holds and publication

A stop produces a Decision Card with a fixed explanation and a local workflow
reference. Because Decision Cards omit prompt text, questions and CLI
diagnostics so local context never leaks to an external tracker, inspect the
daemon’s task evidence (`workflow-<ID>`) and local `.stackos/runs/<ISSUE>/`
receipts before answering.
For a resumable hold, an owner can reply on the issue or return it to the
configured queue. The cursor ignores earlier answers, unlisted authors and
StackOS’s own comments. A reply authorizes continuation of the interrupted
work, including independent review of the same committed candidate when
eligible. On an ordinary child ticket the daemon preserves the successful
delivery, its repair count and the owner’s replies. It checks the running
parent step and exact clean commit before replacing a stopped reviewer.
If the host failed before creating a thread, the daemon requires evidence
that the read-only launch finished, retired and inspected that same commit.
A missing thread alone never authorizes a retry. Unverifiable stops require
local reconciliation.

A failed publication gate can be retried without launching an agent.
A manual takeover, changed protected files or an unverifiable candidate
requires local reconciliation.

Publication requires both the completed task and completed plan. The adapter
checks the exact committed HEAD, clean index and worktree, linear history,
write limits and protected controls before and after the local gate. Because
`allowedWriteGlobs`, `maxFiles` and `maxDiffLines` are enforced on candidate
retention and final publication rather than before planning, sizing those
budgets below a multi-ticket change’s code, test and documentation footprint
parks the finished run for manual reconciliation after agent turns complete.
It creates the remote branch only if absent. For a configured forge, it waits
for the draft URL before posting a Delivery Note and moving the issue to
the review state. If creation is uncertain, check the forge before authorizing
another attempt. A successful push is retained across tracker interruptions.
