"""Local setup, migration, install, and maintenance commands."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated, Literal

import typer

from stackos.config import get_settings

from . import launchd as launchd_service
from .app import app
from .doctor_commands import _run_doctor as doctor
from .paths import _doctor_home


@app.command()
def init(
    force: Annotated[bool, typer.Option("--force", help="Overwrite existing config")] = False,
) -> None:
    """Initialize XDG dirs, seed, and bearer token.

    Idempotent: re-running on a populated state dir is a no-op (the
    seed and token are read but not regenerated). ``--force`` is
    accepted by the CLI shape; it is rejected here as too dangerous to wire
    blindly. Operators wanting to rotate seed
    should call ``stackos rotate-seed`` and ``rotate-token``
    explicitly so the side-effects (re-encryption, MCP re-registration)
    cannot be skipped accidentally.
    """
    if force:
        typer.echo(
            "error: --force on `init` is intentionally not implemented. "
            "Use `stackos rotate-seed --reencrypt` or `rotate-token --yes`.",
            err=True,
        )
        raise typer.Exit(code=2)

    from stackos.auth import ensure_token
    from stackos.crypto.seed import ensure_seed_file

    settings = get_settings()
    settings.ensure_dirs()
    ensure_seed_file(settings.seed_path)
    ensure_token(settings.token_path)
    typer.echo(f"init: state dir at {settings.state_dir}; seed + auth.token present (mode 0600).")


@app.command()
def migrate() -> None:
    """Run alembic migrations forward to head."""
    from stackos.db.migrate import upgrade_to_head

    settings = get_settings()
    result = upgrade_to_head(settings)
    if result.stamped_existing_schema:
        typer.echo("migrate: stamped existing create_all schema at alembic head.")
    typer.echo(f"migrate: alembic upgraded to head ({settings.db_path}).")


@app.command()
def install_browser() -> None:
    """Download, verify or repair Chromium in the daemon data directory."""
    from stackos.install import ensure_browser_runtime

    ok, message = ensure_browser_runtime(data_dir=Path(get_settings().data_dir))
    typer.echo(f"==> Browser runtime: {message}", err=not ok)
    if not ok:
        raise typer.Exit(code=1)


@app.command()
def install(
    skills_only: Annotated[
        bool,
        typer.Option("--skills-only", help="Only mirror the StackOS skill into runtimes."),
    ] = False,
    mcp_only: Annotated[
        bool,
        typer.Option("--mcp-only", help="Only register the MCP server."),
    ] = False,
    mcp_host: Annotated[
        str | None,
        typer.Option(
            "--mcp-host",
            help=(
                "Connect one AI tool: codex, claude-code, claude-desktop, "
                "antigravity, hermes, or grok."
            ),
        ),
    ] = None,
    mcp_profile: Annotated[
        str | None,
        typer.Option(
            "--mcp-profile",
            help="Target an existing Hermes profile (default: Hermes default profile).",
        ),
    ] = None,
    plugins_only: Annotated[
        bool,
        typer.Option("--plugins-only", help="Only mirror plugins and register marketplace."),
    ] = False,
    browser_launcher_only: Annotated[
        bool,
        typer.Option(
            "--browser-launcher-only",
            help="Only install or repair the global stackos.browser launcher.",
        ),
    ] = False,
    prepared_integrations: Annotated[
        bool,
        typer.Option(
            "--prepared-integrations",
            help="Only reconcile MCP host registrations and the global stackos.browser launcher.",
        ),
    ] = False,
    defer_optional_hosts: Annotated[
        bool,
        typer.Option(
            "--defer-optional-hosts",
            help="With --skip-doctor, leave new automatic MCP connections for Desktop.",
        ),
    ] = False,
    optional_hosts_only: Annotated[
        bool,
        typer.Option(
            "--optional-hosts-only",
            help="Connect newly available automatic MCP hosts after Desktop opens.",
        ),
    ] = False,
    require_launchd: Annotated[
        bool,
        typer.Option(
            "--require-launchd",
            help="With --prepared-integrations, exit 3 unless launchd owns the daemon.",
        ),
    ] = False,
    launchd: Annotated[
        bool,
        typer.Option("--launchd", help="Also install the launchd plist (macOS)."),
    ] = False,
    launchd_bootstrap: Annotated[
        bool,
        typer.Option(
            "--launchd-bootstrap/--no-launchd-bootstrap",
            help="Bootstrap the launchd job immediately when --launchd is set.",
        ),
    ] = True,
    force: Annotated[
        bool,
        typer.Option(
            "--force",
            help="Overwrite an existing differing launchd plist when --launchd is set.",
        ),
    ] = False,
    skip_doctor: Annotated[
        bool,
        typer.Option("--skip-doctor", help="Skip the post-install doctor check."),
    ] = False,
) -> None:
    """End-user one-liner install — clone-mode or pipx-mode.

    Auto-detects whether the package was installed from a checked-out repo or
    via pipx. Clone mode reads repo assets; package mode resolves bundled
    assets via ``importlib.resources``. The two paths land at the same end
    state.

    Re-running is idempotent: plugins are the default Codex runtime surface,
    Codex and Claude skill mirrors are hydrated from the same canonical
    StackOS skill, and MCP registration upserts existing entries.
    """
    from stackos import install as installer

    selectors = [
        skills_only,
        mcp_only,
        plugins_only,
        browser_launcher_only,
        prepared_integrations,
        optional_hosts_only,
    ]
    if sum(1 for s in selectors if s) > 1:
        typer.echo(
            "error: --skills-only, --mcp-only, --plugins-only, --browser-launcher-only, "
            "--prepared-integrations, and --optional-hosts-only are mutually exclusive.",
            err=True,
        )
        raise typer.Exit(code=2)
    if defer_optional_hosts and (not skip_doctor or (any(selectors) and not prepared_integrations)):
        typer.echo(
            "error: --defer-optional-hosts requires --skip-doctor and a full install "
            "or --prepared-integrations.",
            err=True,
        )
        raise typer.Exit(code=2)
    if optional_hosts_only and (not skip_doctor or launchd):
        typer.echo("error: --optional-hosts-only needs --skip-doctor without --launchd.", err=True)
        raise typer.Exit(code=2)
    if require_launchd and (not prepared_integrations or launchd):
        typer.echo(
            "error: --require-launchd needs --prepared-integrations without --launchd.", err=True
        )
        raise typer.Exit(code=2)
    if force and not launchd:
        typer.echo("error: --force is only valid with --launchd.", err=True)
        raise typer.Exit(code=2)
    if not launchd_bootstrap and not launchd:
        typer.echo("error: --no-launchd-bootstrap is only valid with --launchd.", err=True)
        raise typer.Exit(code=2)
    supported_mcp_hosts = {
        "codex",
        "claude-code",
        "claude-desktop",
        "antigravity",
        "hermes",
        "grok",
    }
    if mcp_host is not None and mcp_host not in supported_mcp_hosts:
        typer.echo(
            "error: --mcp-host must be one of: " + ", ".join(sorted(supported_mcp_hosts)),
            err=True,
        )
        raise typer.Exit(code=2)
    if mcp_host is not None and not mcp_only:
        typer.echo("error: --mcp-host requires --mcp-only.", err=True)
        raise typer.Exit(code=2)
    if mcp_profile is not None and mcp_host != "hermes":
        typer.echo(
            "error: --mcp-profile is valid only with --mcp-host hermes.",
            err=True,
        )
        raise typer.Exit(code=2)
    any_selector = any(selectors)
    do_skills = skills_only or not any_selector
    do_mcp = mcp_only or prepared_integrations or optional_hosts_only or not any_selector
    do_plugins = plugins_only or not any_selector
    do_browser_launcher = browser_launcher_only or prepared_integrations or not any_selector

    mode = installer.detect_mode()
    typer.echo(f"==> Install mode: {mode}")

    settings = get_settings()
    if require_launchd and not launchd_service._running_launchd_owner(
        settings, home=_doctor_home()
    ):
        typer.echo("install: packaged launchd ownership needs repair.", err=True)
        raise typer.Exit(code=3)
    if not any(selectors) or launchd:
        from stackos.operations.maintenance import runtime_identity

        from .upgrade_commands import prepare_for_upgrade

        if launchd and (
            issue := launchd_service._launchd_install_context_error(
                settings, home=_doctor_home(), host=settings.host, port=settings.port
            )
        ):
            typer.echo(f"install: {issue}", err=True)
            raise typer.Exit(code=1)
        maintenance = prepare_for_upgrade(settings, runtime_identity())
        if maintenance:
            typer.echo(
                f"==> Managed upgrade: {maintenance['status']}; run `stackos restart` after "
                "install, then inspect maintenance.upgradeStatus if held."
            )
    if not optional_hosts_only:
        settings.ensure_dirs()
        from stackos.auth import ensure_token
        from stackos.crypto.seed import ensure_seed_file

        ensure_seed_file(settings.seed_path)
        ensure_token(settings.token_path)
        typer.echo(f"==> Bootstrap state ready: {settings.state_dir}")

    if not any_selector:
        from stackos.db.migrate import upgrade_to_head

        migration_result = upgrade_to_head(settings)
        if migration_result.stamped_existing_schema:
            typer.echo("==> Database schema stamped at alembic head")
        typer.echo(f"==> Database schema ready: {settings.db_path}")
        if installer.desktop_provisions_browser():
            typer.echo("==> Browser runtime: StackOS will prepare the browser after startup.")
        elif not installer.platform_supports_managed_browser():
            typer.echo(
                "==> Browser runtime: Chromium provisioning is available only for "
                "macOS arm64; skipping."
            )
        else:
            install_browser()

    if do_browser_launcher:
        launcher_ok, launcher_message = installer.ensure_browser_launcher(settings=settings)
        typer.echo(f"==> Browser launcher: {launcher_message}")
        if not launcher_ok:
            raise typer.Exit(code=1)

    home = Path.home()

    runtimes: tuple[Literal["codex", "claude"], ...] = ("codex", "claude")
    if do_skills:
        for runtime in runtimes:
            target, count = installer.copy_skills(runtime, home=home)
            typer.echo(f"==> Installed {count} skills -> {target}")

    if do_plugins:
        target, count = installer.copy_plugins(home=home)
        typer.echo(f"==> Installed {count} plugins -> {target}")
        msg = installer.register_plugin_marketplace(home=home)
        typer.echo(f"==> {msg}")

    optional_hosts_pending = False
    if do_mcp:
        if mcp_host is not None:
            from stackos.host_mcp import register_host
            from stackos.host_mcp.service import host_installation_ok

            host_result = register_host(mcp_host, home=home, profile=mcp_profile)
            ok = host_installation_ok(host_result)
            messages = [host_result.message]
            if host_result.repair and host_result.blocking:
                messages.append(host_result.repair)
        elif defer_optional_hosts or optional_hosts_only:
            from stackos.host_mcp import repair_all

            aggregate = repair_all(
                home=home, scope="optional" if optional_hosts_only else "required"
            )
            ok, messages = aggregate.installation_ok, aggregate.summary_lines()
            optional_hosts_pending = aggregate.optional_hosts_pending
        else:
            ok, messages = installer.repair_mcp_hosts(home=home)
        for msg in messages:
            typer.echo(f"==> {msg}")
        if not ok:
            raise typer.Exit(code=1)

    if launchd:
        bootstrap_kwargs: dict[str, bool] = {} if launchd_bootstrap else {"bootstrap": False}
        ok, message = launchd_service._install_launchd_autostart(
            settings,
            home=_doctor_home(),
            force=force,
            host=settings.host,
            port=settings.port,
            log_level=settings.log_level,
            **bootstrap_kwargs,
        )
        if not ok:
            typer.echo(f"==> launchd autostart failed: {message}", err=True)
            raise typer.Exit(code=1)
        typer.echo(f"==> {message}")

    if not skip_doctor:
        typer.echo("==> Running doctor")
        # Preserve strict diagnostics, using Doctor's canonical installation
        # result rather than requiring every optional host to be executable.
        try:
            doctor(json_output=False, installation=True)
        except typer.Exit as exc:
            # A fresh install usually happens before the daemon is started.
            # Keep `doctor` strict when called directly, but let install finish
            # once state, assets, and MCP registration are in place.
            if exc.exit_code == 1:
                typer.echo(
                    "==> Doctor: daemon is not running yet. Start it with "
                    "`stackos start` or `make serve`, then open "
                    f"http://{settings.host}:{settings.port}/."
                )
            elif exc.exit_code not in (0, None):
                raise
    typer.echo("==> install complete")
    if defer_optional_hosts:
        typer.echo(json.dumps({"optional_hosts_pending": optional_hosts_pending}))


@app.command()
def uninstall() -> None:
    """Remove local integrations while preserving StackOS database and daemon state."""
    from stackos import install as installer

    settings = get_settings()
    home = _doctor_home()

    typer.echo("==> Removing launchd autostart")
    ok, message = launchd_service._uninstall_launchd_autostart(home=home)
    if not ok:
        typer.echo(f"==> launchd autostart removal failed: {message}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"==> {message}")

    launcher_ok, launcher_message = installer.remove_browser_launcher(home=home)
    typer.echo(f"==> Browser launcher: {launcher_message}")
    if not launcher_ok:
        raise typer.Exit(code=1)

    for runtime in ("codex", "claude"):
        target = installer.remove_skills(runtime, home=home)
        typer.echo(f"==> Removed StackOS {runtime} skill mirror from {target}")

    plugin_target, plugin_cache = installer.remove_plugins(home=home)
    typer.echo(f"==> Removed StackOS plugin from {plugin_target}")
    typer.echo(f"==> Removed StackOS plugin cache from {plugin_cache}")
    msg = installer.register_plugin_marketplace(home=home, remove=True)
    typer.echo(f"==> {msg}")

    ok, messages = installer.remove_mcp_hosts(home=home)
    for msg in messages:
        typer.echo(f"==> {msg}")
    if not ok:
        raise typer.Exit(code=1)

    typer.echo(f"==> Preserved database directory: {settings.data_dir}")
    typer.echo(f"==> Preserved daemon state directory: {settings.state_dir}")
    typer.echo("==> uninstall complete")


@app.command(name="rotate-seed")
def rotate_seed(
    reencrypt: Annotated[
        bool,
        typer.Option(
            "--reencrypt",
            help="Required — re-encrypt every daemon-held secret row under a fresh seed.",
        ),
    ] = False,
) -> None:
    """Rotate the daemon-held-secrets seed.

    Writes a fresh 32-byte seed, re-encrypts every encrypted row in a single
    SQLite transaction, and keeps the old seed at ``seed.bin.bak`` for one
    daemon boot. ``--reencrypt`` is mandatory because rotating without
    re-encrypting would orphan every existing credential.
    """
    if not reencrypt:
        typer.echo(
            "error: rotate-seed requires --reencrypt (rotating without re-encryption "
            "would orphan every credential row).",
            err=True,
        )
        raise typer.Exit(code=2)

    from sqlmodel import Session

    from stackos.crypto.aes_gcm import configure_seed_path
    from stackos.crypto.seed import (
        abort_staged_seed_rotation,
        commit_staged_seed_rotation,
        reencrypt_rows_for_seed_rotation,
        stage_seed_rotation,
    )
    from stackos.db.connection import make_engine
    from stackos.db.models import (
        Credential,
        IntegrationCredential,
        PayloadSecret,
        TelegramApplication,
    )

    settings = get_settings()
    settings.ensure_dirs()
    configure_seed_path(settings.seed_path)
    engine = make_engine(settings.db_path)
    db_committed = False
    try:
        with Session(engine) as session:
            from sqlmodel import select

            credential_rows = list(session.exec(select(IntegrationCredential)).all())
            account_by_backing = {
                account.integration_credential_id: account
                for account in session.exec(select(Credential)).all()
                if account.integration_credential_id is not None
            }
            payload_secret_rows = list(session.exec(select(PayloadSecret)).all())
            telegram_application_rows = list(session.exec(select(TelegramApplication)).all())
            credential_row_dicts: list[dict[str, object]] = []
            for row in credential_rows:
                account = account_by_backing.get(row.id) if row.id is not None else None
                if row.id is None or account is None:
                    raise RuntimeError(
                        "seed rotation found a credential backing row without an Account"
                    )
                credential_row_dicts.append(
                    {
                        "id": row.id,
                        "storage_kind": "integration_credential",
                        "credential_ref": account.credential_ref,
                        "provider_key": account.provider_key,
                        "encrypted_payload": row.encrypted_payload,
                        "nonce": row.nonce,
                    }
                )
            row_dicts = (
                credential_row_dicts
                + [
                    {
                        "id": r.id,
                        "storage_kind": "payload_secret",
                        "project_id": r.project_id,
                        "kind": f"payload-secret:{r.value_type}:{r.secret_ref}",
                        "encrypted_payload": r.encrypted_payload,
                        "nonce": r.nonce,
                    }
                    for r in payload_secret_rows
                ]
                + [
                    {
                        "id": r.id,
                        "storage_kind": "telegram_application",
                        "project_id": None,
                        "kind": "telegram-application",
                        "encrypted_payload": r.encrypted_payload,
                        "nonce": r.nonce,
                    }
                    for r in telegram_application_rows
                ]
            )
            new_seed, rotated = reencrypt_rows_for_seed_rotation(settings.seed_path, rows=row_dicts)
            stage_seed_rotation(settings.seed_path, new_seed)
            id_to_row: dict[
                tuple[str, int], IntegrationCredential | PayloadSecret | TelegramApplication
            ] = {}
            for credential_row in credential_rows:
                if credential_row.id is None:
                    raise RuntimeError("seed rotation found an unsaved credential row")
                id_to_row[("integration_credential", credential_row.id)] = credential_row
            for payload_secret_row in payload_secret_rows:
                if payload_secret_row.id is None:
                    raise RuntimeError("seed rotation found an unsaved payload secret row")
                id_to_row[("payload_secret", payload_secret_row.id)] = payload_secret_row
            for telegram_application_row in telegram_application_rows:
                id_to_row[("telegram_application", telegram_application_row.id)] = (
                    telegram_application_row
                )
            for rotated_row in rotated:
                target_row = id_to_row[(rotated_row["storage_kind"], rotated_row["id"])]
                target_row.encrypted_payload = rotated_row["encrypted_payload"]
                target_row.nonce = rotated_row["nonce"]
                session.add(target_row)
            session.commit()
            db_committed = True
        commit_staged_seed_rotation(settings.seed_path)
        # Drop any cached key from the old seed so subsequent calls in
        # this process re-derive from the fresh seed file.
        configure_seed_path(settings.seed_path)
        typer.echo(f"rotate-seed: rotated {len(row_dicts)} row(s); old seed → seed.bin.bak")
    except Exception:
        if not db_committed:
            abort_staged_seed_rotation(settings.seed_path)
        raise
    finally:
        engine.dispose()


@app.command(name="rotate-token")
def rotate_token(
    yes: Annotated[
        bool,
        typer.Option(
            "--yes",
            help="Required — rotating without confirmation changes the daemon bearer token.",
        ),
    ] = False,
) -> None:
    """Rotate the daemon bearer token and refresh bridge MCP configs.

    Writes a fresh 32 bytes to ``auth.token`` (mode 0600), then re-registers
    Codex + Claude Code so both clients keep using the local stdio bridge. The
    token itself is not stored in agent MCP configs. A daemon that is already
    running keeps accepting the token it loaded at startup until it is restarted.
    """
    if not yes:
        typer.echo(
            "error: rotate-token requires --yes (rotating changes the daemon bearer token).",
            err=True,
        )
        raise typer.Exit(code=2)

    import secrets

    from stackos import install as installer

    settings = get_settings()
    settings.ensure_dirs()
    new_token = secrets.token_hex(32)
    token_path = settings.token_path
    # Write under temp + rename for atomicity, mode 0600 enforced.
    fd = os.open(
        str(token_path) + ".new",
        os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
        0o600,
    )
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(new_token)
        f.write("\n")
    os.replace(str(token_path) + ".new", token_path)

    # Reconcile host MCP clients to keep them on the stdio bridge path.
    ok, messages = installer.repair_mcp_hosts()
    for msg in messages:
        typer.echo(msg)
    if not ok:
        typer.echo(
            "rotate-token: token rotated; MCP host repair needs attention. "
            "Run `stackos install --mcp-only` after restart.",
            err=True,
        )
    else:
        typer.echo("rotate-token: token rotated; MCP configs updated.")
    typer.echo("rotate-token: run `stackos restart` so the daemon loads the new token.")


# Re-export Settings on the module so tests can `from stackos.cli import Settings`
# (handy for end-to-end smoke tests that want to assert on env-derived paths).
