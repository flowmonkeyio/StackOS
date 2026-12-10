"""Local setup, migration, install, and maintenance commands."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Literal

import typer

from stackos.config import get_settings

from . import launchd as launchd_service
from .app import app
from .doctor_commands import _run_doctor as doctor
from .paths import _doctor_home


@app.command()
def login(email: Annotated[str, typer.Option(prompt=True)]) -> None:
    """Sign in to the selected StackOS server for CLI and local stdio MCP."""
    import httpx

    from .server_session import ServerSession

    try:
        selected = ServerSession(get_settings())
        password = typer.prompt("StackOS password", hide_input=True)
        selected.login(email, password)
        typer.echo("Signed in to the selected StackOS server.")
    except (ValueError, OSError, httpx.HTTPError):
        typer.echo("Sign-in failed. Check the selected environment and verified account.", err=True)
        raise typer.Exit(1) from None


@app.command()
def logout() -> None:
    """Revoke this native client's server session before removing its local copy."""
    import httpx

    from .server_session import ServerSession

    try:
        selected = ServerSession(get_settings())
        saved = selected.load()
        selected.catalogue_request("logout", csrf=saved.csrf_token.get_secret_value())
        typer.echo("Signed out of the selected StackOS server.")
    except (ValueError, OSError, httpx.HTTPError):
        typer.echo(
            "Sign-out not confirmed; local session retained. Check the selected server.", err=True
        )
        raise typer.Exit(1) from None


@app.command(name="connect")
def connect_computer(
    project_id: Annotated[int, typer.Option(min=1)],
    folder: Annotated[Path, typer.Option(exists=True, file_okay=False, resolve_path=True)],
) -> None:
    """Authorize this computer for one private project and deliberately chosen existing folder."""
    import httpx

    from stackos.local_runtime.connection import LocalConnectionStore, connect

    from .server_session import ServerSession

    try:
        settings = get_settings()
        if settings.process_role != "runtime":
            raise ValueError("select the computer's runtime environment file")
        selected = ServerSession(settings)
        with httpx.Client(
            headers=selected.headers(),
            timeout=15,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            binding = connect(
                client,
                LocalConnectionStore(settings.state_dir),
                server_url=selected.origin,
                environment_id=settings.environment_id or "",
                project_id=project_id,
                folder=folder,
            )
        typer.echo(f"Computer authorized for project {binding.project_id}; folder {binding.root}.")
    except (ValueError, OSError, httpx.HTTPError):
        typer.echo(
            "Connection refused. Check sign-in, selected project, folder and runtime state.",
            err=True,
        )
        raise typer.Exit(1) from None


@app.command(name="disconnect")
def disconnect_computer(project_id: Annotated[int | None, typer.Option()] = None) -> None:
    """Revoke this computer's connection, retaining local identity if the server is unavailable."""
    import httpx

    from stackos.local_runtime.connection import (
        DisconnectPersistenceError,
        LocalConnectionStore,
        disconnect,
    )

    from .server_session import ServerSession

    try:
        settings = get_settings()
        if settings.process_role != "runtime":
            raise ValueError("select the computer's runtime environment file")
        selected = ServerSession(settings)
        store = LocalConnectionStore(settings.state_dir)
        binding = store.resolve(project_id=project_id)
        saved = selected.load()
        if binding and any(
            getattr(binding, key) != getattr(saved, key)
            for key in ("server_url", "environment_id", "user_id")
        ):
            raise ValueError("connection belongs to another identity")
        with httpx.Client(
            headers=selected.headers(),
            timeout=15,
            follow_redirects=False,
            trust_env=False,
        ) as client:
            disconnect(client, store, project_id=project_id)
        typer.echo("Computer authorization revoked.")
    except DisconnectPersistenceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None
    except (ValueError, OSError, httpx.HTTPError):
        typer.echo(
            "Disconnection not confirmed; check server authorization and local binding state.",
            err=True,
        )
        raise typer.Exit(1) from None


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
    if settings.process_role != "runtime":
        ensure_seed_file(settings.seed_path)
    ensure_token(settings.token_path)
    files = "auth.token" if settings.process_role == "runtime" else "seed + auth.token"
    typer.echo(f"init: state dir at {settings.state_dir}; {files} present (mode 0600).")


@app.command()
def migrate() -> None:
    """Run alembic migrations forward to head."""
    from stackos.db.migrate import upgrade_to_head

    settings = get_settings()
    if settings.process_role == "runtime":
        typer.echo(
            "migrate: not applicable for process_role='runtime' "
            "(connected local runtime has no application database).",
            err=True,
        )
        raise typer.Exit(code=2)
    result = upgrade_to_head(settings)
    if result.stamped_existing_schema:
        typer.echo("migrate: stamped existing create_all schema at alembic head.")
    target = "Postgres" if settings.process_role == "server" else str(settings.db_path)
    typer.echo(f"migrate: alembic upgraded to head ({target}).")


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
    launchd: Annotated[
        bool,
        typer.Option("--launchd", help="Also install the launchd plist (macOS)."),
    ] = False,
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

    selectors = [skills_only, mcp_only, plugins_only, browser_launcher_only]
    if sum(1 for s in selectors if s) > 1:
        typer.echo(
            "error: --skills-only, --mcp-only, --plugins-only, and --browser-launcher-only "
            "are mutually exclusive.",
            err=True,
        )
        raise typer.Exit(code=2)
    if force and not launchd:
        typer.echo("error: --force is only valid with --launchd.", err=True)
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
    do_skills = skills_only or not (mcp_only or plugins_only or browser_launcher_only)
    do_mcp = mcp_only or not (skills_only or plugins_only or browser_launcher_only)
    do_plugins = plugins_only or not (skills_only or mcp_only or browser_launcher_only)
    do_browser_launcher = browser_launcher_only or not (skills_only or mcp_only or plugins_only)

    mode = installer.detect_mode()
    typer.echo(f"==> Install mode: {mode}")

    settings = get_settings()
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
        maintenance = (
            prepare_for_upgrade(settings, runtime_identity())
            if settings.process_role == "standalone"
            else None
        )
        if maintenance:
            typer.echo(
                f"==> Managed upgrade: {maintenance['status']}; run `stackos restart` after "
                "install, then inspect maintenance.upgradeStatus if held."
            )
    settings.ensure_dirs()
    from stackos.auth import ensure_token
    from stackos.crypto.seed import ensure_seed_file

    if settings.process_role != "runtime":
        ensure_seed_file(settings.seed_path)
    ensure_token(settings.token_path)
    typer.echo(f"==> Bootstrap state ready: {settings.state_dir}")

    if settings.process_role == "runtime":
        # Keep native subscription/tool setup local and intact. Connected app
        # repair owns only service wiring and its StackOS MCP registration.
        do_skills = do_plugins = do_browser_launcher = False

    if settings.process_role != "runtime" and not (
        skills_only or mcp_only or plugins_only or browser_launcher_only
    ):
        from stackos.db.migrate import upgrade_to_head

        migration_result = upgrade_to_head(settings)
        if migration_result.stamped_existing_schema:
            typer.echo("==> Database schema stamped at alembic head")
        db_target = "Postgres" if settings.process_role == "server" else str(settings.db_path)
        typer.echo(f"==> Database schema ready: {db_target}")
        browser_ok, browser_message = installer.ensure_gstack_runtime(
            data_dir=Path(settings.data_dir)
        )
        typer.echo(f"==> Browser runtime: {browser_message}")
        if not browser_ok:
            raise typer.Exit(code=1)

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

    if do_mcp:
        if mcp_host is not None:
            from stackos.host_mcp import register_host
            from stackos.host_mcp.service import host_installation_ok

            host_result = register_host(mcp_host, home=home, profile=mcp_profile)
            ok = host_installation_ok(host_result)
            messages = [host_result.message]
            if host_result.repair and host_result.blocking:
                messages.append(host_result.repair)
        else:
            ok, messages = installer.repair_mcp_hosts(home=home)
        for msg in messages:
            typer.echo(f"==> {msg}")
        if not ok:
            raise typer.Exit(code=1)

    if launchd:
        ok, message = launchd_service._install_launchd_autostart(
            settings,
            home=_doctor_home(),
            force=force,
            host=settings.host,
            port=settings.port,
            log_level=settings.log_level,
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
    if settings.process_role != "standalone":
        guidance = (
            "connected local runtime has no application database or encryption seed."
            if settings.process_role == "runtime"
            else "server mode uses PostgreSQL rather than a local SQLite db_path; "
            "run server seed rotation via explicit Postgres maintenance."
        )
        typer.echo(
            f"rotate-seed: unsupported for process_role={settings.process_role!r} ({guidance})",
            err=True,
        )
        raise typer.Exit(code=2)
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
    from stackos.security_files import write_private_text

    settings = get_settings()
    settings.ensure_dirs()
    new_token = secrets.token_hex(32)
    token_path = settings.token_path
    write_private_text(token_path, new_token + "\n")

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
