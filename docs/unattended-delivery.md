---
id: stackos-unattended-delivery
status: active
type: guide
domain: engineering
applies_to:
  - stackos/headless/
  - stackos/cli/headless_commands.py
  - plugins/engineering/workflows/bounded-slice.yaml
  - plugins/engineering/scripts/bounded_slice.py
tags: [delivery, headless, cli, tracker]
---

# Unattended issue delivery

`stackos headless` takes one tracked issue through build, proof, independent
review and publication while nobody is watching. It ends with a pushed branch
that a person merges, or with one question on the issue. Use it for a small
issue that fits one reviewable change. Use
[tracked delivery](./task-tracker.md#automated-task-delivery) for anything
larger.

## Set up a project

1. Connect the tracker to the project and approve the
   [`engineering.bounded-slice`](../plugins/engineering/workflows/bounded-slice.yaml)
   actions.
2. Choose a `delivery_agent` and a `review_agent`, each with an app and a
   model, in the project's [delivery settings](./task-tracker.md). StackOS
   never picks one for you. Every other role whose key starts with
   `review_agent` joins the review. The app must be Codex, Claude Code or
   Antigravity, because StackOS can switch off MCP tools only in those.
   A role kept in a repository file must name its StackOS preset at the start of
   a line, for example `Preset: stackos.sdlc.delivery v0.7.35`. That version or a
   newer one must be installed. A labelled SHA-256 that follows it in the
   same paragraph must match the installed version or one that project setup
   recorded. Each role
   receives the text of its preset, because it cannot load one during the run.
3. List your tracker user ref in `owner_principal_refs` in the project's
   [workflow extension](./workflow-templates.md#built-in-and-project-templates).
   Only those accounts can answer a question. The same extension holds the
   states, labels, limits and draft pull request commands.
4. List the repository in `~/.config/stackos/repos.yaml`. The
   [contract](../plugins/engineering/scripts/bounded_slice.py) documents each
   field. Only `path` is required.

   ```yaml
   repos:
     example:
       path: ~/code/example
       gateCommand: [make, verify]
       allowedWriteGlobs: ["src/**", "tests/**"]
   ```

   Without `gateCommand`, StackOS derives the proof command from files
   committed on the base branch, such as a `verify` target in a `Makefile`.
   A project that is not listed here runs in its primary folder, and only when
   you name it. Two projects on one tracker each need their own `queue_label`. Otherwise
   each would take the other's issues, and preflight refuses both.

5. Run the preflight and resolve everything marked `ACTION_REQUIRED`.

   ```bash
   stackos headless preflight --project example
   ```

Preflight fetches the base branch first, so it checks what the remote has now.
`--offline` contacts nothing and uses the last fetched base. Sign-ins, and
models that only an app's live list can confirm, are then reported as
`skipped_offline`. All local settings are still checked. In a partial clone, Git
may still fetch a file that is missing locally.

## Run it

```bash
stackos headless deliver ABC-12 --project example --dry-run
stackos headless deliver ABC-12 --project example
stackos headless watch
```

`deliver` handles the issue you name. `watch` handles the repositories listed in
`repos.yaml`, and no others. It resumes issues whose owner has answered, then
takes issues that carry both the queue state and the queue label. It works on
one issue at a time. Each command prints JSON. `watch --once` fails when a
project needs attention, also when nobody can answer a parked issue.

| Result | Meaning |
| --- | --- |
| `published` | The reviewed commit is on `stackos/<ISSUE>`, unmerged |
| `parked` | Nothing was published. A Decision Card on the issue asks one question |
| `skipped` | A person changed the issue before the builder started. Nothing was built |
| `busy` | StackOS or another run already owns the repository |
| `blocked` | An earlier run stopped or protected files changed during it. Inspect it, then queue the issue again, move it on or deliver it by key |
| `failed` | The pass could not finish. `detail` or `parked_needs_attention` says why. The next pass tries again |
| `ACTION_REQUIRED` | The setup is incomplete. The checks say what is missing |

## What each run guarantees

- One [lease](../stackos/headless/lease.py) per repository. It is refused while
  a daemon delivery or a project setup works there, and it is kept while any
  process group the run recorded is alive.
- The builder works in `.worktrees/<ISSUE>` within the file, line and path
  limits. Git metadata, `.stackos`, `repos.yaml` and every configured role file
  are [protected](../stackos/headless/jail.py).
- StackOS replaces a `stackos/<ISSUE>` branch or a `.worktrees/<ISSUE>` folder
  only if it created it. Otherwise it refuses the issue and changes nothing. It
  saves the commits, the staged files and the other files first. Ignored files
  and changes inside a submodule are not saved. A folder that holds another
  repository is refused.
- StackOS makes the commit, runs the proof command and gives reviewers that
  exact commit in separate sessions. Each reviewer receives the complete Git
  patch when it fits the prompt and can be sent unchanged. If the patch is
  too large, contains binary data, would lose line endings or triggers secret
  redaction, the reviewer must inspect the commit locally. If required evidence
  is unavailable, the reviewer must block. A P0 or P1 finding always
  [blocks](../stackos/headless/review.py).
- One missing reviewer parks the issue. With three or more reviewers, two
  thirds must answer and none may block.
- Role files and proof commands are read from the base branch, never from the
  files in your checkout.

Run records are stored under `.stackos/runs/<ISSUE>`. StackOS removes the
credentials it can recognize from records and comments. It cannot recognize
every secret a proof command might print, so comments never quote the output of
a command or the error of an agent app. They name the folder with the records
instead. What the builder and the reviewers write for you is posted.

When a reviewer returns no usable verdict, StackOS retries once in a fresh
session. The original `review_iter_1_review_agent.json` stays in place.
The retry gets `review_iter_1_review_agent.attempt-2.json`. Both records identify
the candidate, session, exit code and any native permission diagnostics.

For unattended Codex runs, preflight checks local help for direct `sandbox`
commands and the required `exec` option. Older bundles may support
MCP alone. Set `STACKOS_CODEX_BIN` to restrict discovery to one executable.
At launch StackOS selects a compatible CLI and verifies MCP and the sandbox.
A failed policy check stops the launch without switching executables.

When the branch is pushed but the tracker cannot be updated, the result carries
a `warning`. The next `watch` pass posts the delivery note and moves the issue.
It does not build or push again. If that keeps failing, or someone changed the
branch first, the issue stays under `parked_needs_attention` and the queue goes
on. When a person has moved the issue in the meantime, StackOS posts the note
and leaves the state alone. That also holds for an issue that is canceled after
the builder has started: its branch is still pushed.

## Answer a question

Reply on the issue from an account listed in `owner_principal_refs`. Comments
that start with `### StackOS` are never read as answers, so one account can post
both. The next `watch` pass resumes the issue, and the builder sees the whole
conversation between the owners and StackOS, and so do the reviewers. A reply is
used up only when a builder has started with it. An issue whose text and
conversation exceed 80,000 bytes is refused, because nothing is cut silently.

The builder continues from its earlier change. If the base branch has moved or
was rolled back since then, it starts again from the new base, and the earlier
work is saved under `refs/stackos/<ISSUE>/`. An issue that you queue again
without an answer starts from the base branch too. An answer counts with or
without the queue label. The builder always goes first, even when only a reviewer
was missing, because your answer may ask for a change.

## Use another tracker or Git host

Replace `action_contracts` in the project's workflow extension. Each entry
names an action and a `tracker_map` that says where that provider keeps its
fields. A Git host without an entry in `draft_pr_commands` gets a pushed branch
and a delivery note. Name the host there without a port.

## Limits

- The daemon does not check this lease before it starts its own work. The
  runner checks for daemon work before every build and before it pushes.
- A process that leaves its process group cannot be tracked or stopped.
- When an agent app cannot start, `watch` tries again on every pass. The issue
  changes state and back each time. If the tracker is down at that moment, the
  issue can stay in the working state. It is then listed under
  `parked_needs_attention` until you queue it again or move it on. An app that is
  signed out does start, so it parks the issue instead.
- Protected files are compared when a stage ends or is stopped. After a crash or
  a power cut nothing compares them, so inspect the repository before you queue
  that issue again.
- StackOS reads the issue again right before it claims it. A change that a person
  makes in that same moment can still be overwritten.
- A stopped or tampered run whose issue can no longer be read keeps the project
  blocked, because nobody can confirm that a person has looked at it.
- StackOS runs its own Git commands without repository hooks, including
  `pre-push`. Put required checks in the proof command.
- A builder may change the files that define the proof command, such as a
  `Makefile`. The reviewer is asked to block a weakened check. Use
  `allowedWriteGlobs` to rule such changes out.
- Protected files in your own checkout are watched as well. Changing one, for
  example by switching to a branch with another `.gitignore`, parks the issue.
- Host apps that StackOS starts, here and in tracked delivery, do not receive
  tracker, Git host or StackOS tokens from the environment.
- Unattended agents also get no MCP tools. Codex and Claude Code start without
  the servers. Antigravity still starts them, and a rule denies their tools.
- For unattended agents and the proof command, `gh` and `glab` find no saved
  sign-in, and Git refuses to push to a network address or to a remote of the
  repository. Fetching fails as well when Git signs in through `gh`, or when the
  remote has a separate push address that equals its fetch address.
- Codex refuses to start unattended when its `shell_environment_policy` would
  hide these limits from the commands that it runs.
- These limits stop mistakes. They do not contain an agent that sets out to get
  around them: it runs as you, so it can read files that you can read and change
  its own environment. A login shell can also load a token again from your shell's
  startup files. Hooks that you configured in the agent app still run.
