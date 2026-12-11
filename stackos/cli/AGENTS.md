# CLI Agent Notes

Read with the [root guide](../../AGENTS.md),
[setup contract](../../docs/setup.md),
[upgrade contract](../../docs/upgrade.md),
[backups contract](../../docs/backups.md), and
[local runtime ownership notes](../local_runtime/AGENTS.md).

## Responsibility & Ownership Map

`stackos/cli/` owns the Typer `stackos` CLI entrypoint, local daemon/launchd
lifecycle commands, doctor/repair checks, managed upgrade commands, backup CLI,
and generic operation invocation:

- [`app.py`](app.py) composes the root Typer application and mounts command
  groups.
- [`daemon_commands.py`](daemon_commands.py),
  [`daemon_processes.py`](daemon_processes.py), [`launchd.py`](launchd.py),
  [`local_commands.py`](local_commands.py), and [`paths.py`](paths.py) own
  install, repair, start, stop, restart, uninstall, launchd plist management,
  PID/port-blocker detection, and local runtime service startup.
- [`doctor_commands.py`](doctor_commands.py) owns operator-readable and JSON
  health/readiness diagnostics across daemon, database, launchd, and `host_mcp`.
- [`upgrade_commands.py`](upgrade_commands.py) owns managed upgrade prepare,
  status, and finish commands coordinated with `stackos.delivery.managed_upgrade`.
- [`operation_commands.py`](operation_commands.py) and
  [`api_client.py`](api_client.py) expose `stackos ops list/describe/call` over
  the REST operation adapter using local auth tokens.
- [`backup_commands.py`](backup_commands.py) and
  [`finance_recovery_commands.py`](finance_recovery_commands.py) own encrypted
  backup/restore CLI commands and Finance storage recovery flows.
- [`server_session.py`](server_session.py) is a compatibility re-export of
  `stackos.local_runtime.server_session` (keep core session ownership in
  `local_runtime`, never reverse the dependency).

## Invariants & Non-Goals

- Install, repair, upgrade, restart, and uninstall are one lifecycle state
  machine: preserve `~/.local/share/stackos/stackos.db`, skills, plugins, host
  MCP registrations, and auth refs on upgrade/uninstall by default, and never
  leave launchd booted out on restart failure.
- Bind the standalone daemon to loopback (`127.0.0.1`) only; reject `--host 0.0.0.0`.
- Keep CLI errors operator-readable and secret-free; never print daemon bearer
  tokens, recovery keys, or provider credentials.
- `stackos ops call` defaults to raw inline output unless explicitly overridden;
  never duplicate business validation that belongs in `OperationDispatcher`.

## Focused Verification

- [`tests/unit/test_cli_daemon.py`](../../tests/unit/test_cli_daemon.py)
- [`tests/unit/test_cli_install.py`](../../tests/unit/test_cli_install.py)
- [`tests/unit/test_cli_ops.py`](../../tests/unit/test_cli_ops.py)
- [`tests/unit/test_cli_api_client.py`](../../tests/unit/test_cli_api_client.py)
- [`tests/unit/test_backup_cli.py`](../../tests/unit/test_backup_cli.py)
- [`tests/integration/test_install_scripts/test_install_doctor.py`](../../tests/integration/test_install_scripts/test_install_doctor.py)
