# Lifecycle Smoke Verification

Use this checklist before release closeout when changes touch install, repair,
upgrade, uninstall, backup, desktop startup, or local state custody.

The goal is narrow confidence, not a broad release suite. Prove the lifecycle
paths that changed, keep destructive operations inside a temporary home, and
record any skipped check with a reason.

## Automated Checks

Run the checks that match the changed surface:

```bash
.venv/bin/python -m pytest tests/unit/test_cli_install.py -q
.venv/bin/python -m pytest tests/integration/test_routes/test_upgrade_callers.py tests/integration/test_routes/test_managed_upgrade_routes.py -q
.venv/bin/python -m pytest tests/integration/test_install_scripts -q
pnpm --dir desktop check
git diff --check
```

Notes:

- `tests/integration/test_install_scripts` builds wheel-layout fixtures and may
  need network access for Python build requirements.
- `pnpm --dir desktop check` covers the desktop scaffold checks plus service
  readiness and upgrade-state tests.
- Add focused tests for any new lifecycle branch before relying on the broad
  suite.

## Manual Smokes

Use disposable HOME, data and state directories, unique ports and only
processes owned by the fixture. A different app path, port or HOME does not
isolate a user's launchd domain. For launchd tests use an isolated macOS
account or VM, or explicitly coordinated maintenance. Never run destructive
cleanup against the operator's real home.

### Install And Repair

1. Stop the daemon from the supported lifecycle path.
2. Run desktop or CLI repair/install through the public entrypoint under test.
3. For a CLI install without autostart, run `stackos start` if needed.
   Confirm the daemon health endpoint returns OK.
4. Run `stackos doctor --json` after health succeeds. Check both strict
   and installation results against [the CLI contract](setup.md#health-checks).
   Record whether the [desktop flow](desktop-distribution.md#installer-flow)
   ran Doctor itself or this was a separate verification step.
5. Confirm existing local DB, `seed.bin`, and `auth.token` are still present.

Expected evidence:

- command used
- health result
- doctor/readiness status
- preserved-state assertion

### Upgrade

1. Run `node desktop/scripts/test-service-upgrade.cjs`.
2. In a temp user-data directory, simulate payload A prepared successfully.
3. Re-run with the same payload and path. Confirm it skips full installation
   and still checks external registrations. Move the packaged command path
   in a separate fixture and confirm repair even with unchanged payload A.
4. Re-run with payload B and confirm it repairs.
5. Start again from prepared payload A. Simulate a failed payload B repair.
   Confirm payload A remains the last good state and the next launch retries.

Expected evidence:

- skipped/current result
- payload-change repair result
- failed-upgrade preservation result

For managed continuation, also exercise the actual caller/operation envelopes:
source capability probe and preparation precede replacement; the staged ZIP/CLI
identity matches the running target; target health and successful doctor precede
finish. Preserve install/restart/doctor failures and prove retry keeps the same
upgrade/checkpoint identity. Include a mixed safe/held continuation: `partial`
must fail the caller even when `fenced=false`, preserve the desktop's last good
install state, and name the original upgrade/checkpoints. Repair the cause and
retry with `finish-upgrade --upgrade-id <original-upgrade-id>`; confirm only the
remaining checkpoint is consumed, safe/unrelated work stays unchanged, and
repeated named finish creates no duplicate continuation.
Test a pre-handshake source with admitted synthetic
work: refusal names its owners, leaves the service running and changes no work.
Only a coordinated quiescent bootstrap may install the feature there.

Full packaged install/repair and signed desktop update/relaunch require the
isolated macOS environment or maintenance window above. Mocked lifecycle
tests and detached CLI fixtures cannot satisfy that installed-app gate.

### Uninstall

Test the [two removal paths](setup.md#uninstall) on **separate** populated
disposable installations when either path changes. Recreate the fixture before
the second command. A missing registration after the first run proves nothing
about removal by the second. Keep launchd isolated as described above.

```bash
STACKOS_HOME="$tmp_home" HOME="$tmp_home" .venv/bin/python -m stackos uninstall
STACKOS_HOME="$tmp_home" HOME="$tmp_home" make uninstall
```

Confirm removed:

- launchd plist
- managed browser launcher and StackOS Codex and Claude skill mirrors
- StackOS Codex plugin source
- StackOS Codex plugin cache
- Managed StackOS MCP registrations via CLI. Check Codex CLI and Claude Code
  explicitly for Make, which can ignore errors and does not cover every host.
  Record any remaining registrations and report parity gaps.

For host-lifecycle changes, also prove the canonical state matrix in a temp
home:

- absent optional and unselected available hosts are nonblocking;
- only selected StackOS-owned stale entries report `repair_needed`;
- unmanaged same-name entries report `review_required` and are not mutated;
- ChatGPT-bundled Codex capability probing falls back to standalone Codex;
- Hermes remains unselected during bulk repair, and an explicit existing
  profile preserves sibling skills and profile state.

Confirm preserved:

- `~/.local/share/stackos/stackos.db`
- `~/.local/state/stackos/seed.bin`
- `~/.local/state/stackos/auth.token`

### Backup

In an isolated temp home with a synthetic SQLite DB, seed, token and finance
folder, follow [backup setup](./backups.md). Keep test recovery keys outside
the data/state, finance and archive directories:

```bash
STACKOS_HOME="$tmp_home" HOME="$tmp_home" .venv/bin/python -m stackos backup --output "$tmp/archive.sbak"
STACKOS_HOME="$tmp_home" HOME="$tmp_home" .venv/bin/python -m stackos restore "$tmp/archive.sbak" --private-key-file "$tmp_keys/private.pem" --output-dir "$tmp/recovered"
```

Confirm:

- archive mode is `0600`
- archive is encrypted; raw bytes reveal neither token nor finance originals
- verified recovery includes manifest, `data/stackos.db`, `state/seed.bin`,
  `state/auth.token` and `state/seed.bin.bak` when present
- every enrolled finance original/master/review matches the source bytes/hash
- copied SQLite DB passes integrity and contains expected WAL-committed data
- wrong key, tampering, unsafe members, busy writer and missing targets fail
  without publishing partial archives or recovery folders
- fresh startup makes no backups; explicit enable survives restart, due work
  creates a recoverable archive, and disable stops subsequent execution
- a failed attempt preserves the previous success and manual archives survive
  scheduled retention
- recovery never overwrites live files or activates a schedule

## Closeout

Before marking lifecycle verification complete:

1. Every delivered lifecycle ticket has automation and manual evidence.
2. Deferred lifecycle scope is named explicitly.
3. `docs/product-direction.md` status matches the tracker.
4. The worktree is clean after commits.
5. The run-plan verification step records run commands, manual smokes, skipped
   checks, and residual risks.
