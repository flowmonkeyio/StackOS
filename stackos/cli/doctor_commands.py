"""Doctor diagnostics and install-health checks."""

from __future__ import annotations

import hashlib
import json
import stat
from collections import Counter
from contextlib import suppress
from pathlib import Path
from typing import Annotated, Any, Literal

import typer

from stackos import __milestone__, __version__
from stackos.browser.runtime import (
    BROWSER_PROVIDER,
    gstack_executable_path,
)
from stackos.config import Settings, get_settings, get_state_dir
from stackos.install import _codex_mcp_line_is_bridge as _install_codex_mcp_line_is_bridge
from stackos.install import verify_gstack_runtime
from stackos.integrations.telegram_tdlib.runtime import (
    TelegramTdlibRuntimeError,
    tdlib_runtime_root,
    verify_tdlib_runtime,
)

from . import daemon_processes, launchd
from .app import _exit, app
from .paths import _doctor_home


def _file_mode_or_none(path: Path) -> int | None:
    """Return the file's permission bits or None if it does not exist."""
    if not path.exists():
        return None
    return stat.S_IMODE(path.stat().st_mode)


def _check_credentials_decrypt(
    settings: Settings,
    db_present: bool,
) -> tuple[bool, list[dict[str, object]]]:
    """Return ``(all_ok, [issues])`` for every daemon-encrypted row.

    Issues identify a provider credential, payload-secret, or shared Telegram
    application row plus its
    kind, project, and safe error. Returns ``(True, [])`` when there are zero
    rows or when the DB does not exist yet.
    """
    if not db_present:
        return True, []
    try:
        from sqlmodel import Session, select

        from stackos.auth_providers.repository.telegram_application import (
            TelegramApplicationRepository,
        )
        from stackos.crypto.aes_gcm import (
            CryptoError,
            configure_seed_path,
        )
        from stackos.db.connection import make_engine
        from stackos.db.models import (
            Credential,
            IntegrationCredential,
            PayloadSecret,
            TelegramApplication,
        )
        from stackos.repositories.base import ConflictError
        from stackos.repositories.projects import IntegrationCredentialRepository
        from stackos.repositories.secrets import PayloadSecretRepository

        if settings.process_role != "standalone":
            return True, []
        configure_seed_path(settings.seed_path)
        engine = make_engine(settings.db_path)
        issues: list[dict[str, object]] = []
        try:
            with Session(engine) as session:
                rows = session.exec(select(IntegrationCredential)).all()
                account_by_backing = {
                    account.integration_credential_id: account
                    for account in session.exec(select(Credential)).all()
                    if account.integration_credential_id is not None
                }
                repo = IntegrationCredentialRepository(session)
                for credential_row in rows:
                    if credential_row.id is None:
                        continue
                    try:
                        repo.get_decrypted(credential_row.id)
                    except CryptoError as exc:
                        account = account_by_backing.get(credential_row.id)
                        issues.append(
                            {
                                "credential_id": credential_row.id,
                                "credential_ref": (
                                    account.credential_ref if account is not None else None
                                ),
                                "provider_key": (
                                    account.provider_key if account is not None else None
                                ),
                                "error": str(exc.detail),
                            }
                        )
                payload_repo = PayloadSecretRepository(session)
                for payload_row in session.exec(select(PayloadSecret)).all():
                    if payload_row.id is None:
                        continue
                    try:
                        payload_repo.resolve(
                            project_id=payload_row.project_id,
                            secret_ref=payload_row.secret_ref,
                        )
                    except CryptoError as exc:
                        issues.append(
                            {
                                "payload_secret_id": payload_row.id,
                                "kind": f"payload-secret:{payload_row.value_type}",
                                "project_id": payload_row.project_id,
                                "error": str(exc.detail),
                            }
                        )
                if session.get(TelegramApplication, 1) is not None:
                    try:
                        TelegramApplicationRepository(session).get()
                    except (CryptoError, ConflictError) as exc:
                        issues.append(
                            {
                                "kind": "telegram-application",
                                "error": str(exc.detail),
                            }
                        )
        finally:
            engine.dispose()
    except Exception as exc:  # pragma: no cover — defensive
        return False, [{"error": f"doctor probe failed: {exc}"}]
    return len(issues) == 0, issues


def _check_alembic_at_head(settings: Settings, db_present: bool) -> tuple[bool, str | None]:
    """Confirm ``alembic_version`` row matches the expected head.

    Returns ``(ok, version_or_None)``. A missing DB (fresh install) is
    treated as a non-failure — ``code=4`` only fires when the DB exists
    AND the version table is missing or stale.
    """
    if not db_present:
        return True, None
    try:
        from alembic.script import ScriptDirectory

        from stackos.db.migrate import alembic_config, current_alembic_version

        current = current_alembic_version(settings)
        script = ScriptDirectory.from_config(alembic_config(settings))
        head = script.get_current_head()
        return current == head, current
    except Exception:  # pragma: no cover — defensive
        return False, None


def _check_scheduler_jobs(settings: Settings) -> tuple[bool, int]:
    """Lightweight liveness check for APScheduler.

    The daemon owns the scheduler instance, so the doctor falls back to checking
    that the daemon is up. When it is, we trust the lifespan registered the
    expected operations jobs.
    """
    daemon_up = daemon_processes._tcp_can_connect(settings.host, settings.port)
    return daemon_up, 4 if daemon_up else 0


def _check_browser_runtime() -> tuple[bool, dict[str, object]]:
    """Return gstack distribution readiness without paths or upstream state."""
    path = gstack_executable_path()
    runtime_ok, runtime_reason = verify_gstack_runtime()
    ok = runtime_ok
    return ok, {
        "provider": BROWSER_PROVIDER,
        "package_installed": runtime_ok,
        "browser_downloaded": ok,
        "browser_path_present": bool(path),
        "repair": (
            None
            if ok
            else f"{runtime_reason} Run `stackos install` or repair the packaged StackOS app."
        ),
    }


def _check_telegram_tdlib_runtime(settings: Settings) -> tuple[bool, dict[str, object]]:
    """Return optional managed TDLib readiness without native paths or secrets."""
    try:
        runtime = verify_tdlib_runtime(runtime_root=tdlib_runtime_root(settings.data_dir))
    except TelegramTdlibRuntimeError as exc:
        return False, {
            "provider": "telegram",
            "runtime": "tdlib",
            "library_verified": False,
            "tdlib_version": None,
            "library_sha256": None,
            "repair": str(exc),
        }
    return True, {
        "provider": "telegram",
        "runtime": "tdlib",
        "library_verified": True,
        "tdlib_version": runtime.tdlib_version,
        "library_sha256": runtime.library_sha256,
        "repair": None,
    }


def _check_browser_launcher(home: Path, settings: Settings) -> tuple[bool, dict[str, object]]:
    """Inspect the managed global browser shim without returning its target or context."""
    from stackos import install as installer

    status, message = installer.inspect_browser_launcher(settings=settings, home=home)
    ready = status == "current"
    return ready, {
        "status": status,
        "repair": None if ready else message,
    }


def _count_traversable_named(
    root: object, filename: str, *, exclude_dirs: frozenset[str] = frozenset()
) -> int:
    """Count files named ``filename`` under an importlib.resources Traversable."""
    count = 0
    try:
        children = list(root.iterdir())  # type: ignore[attr-defined]
    except Exception:
        return 0
    for child in children:
        name = getattr(child, "name", "")
        if name in {".DS_Store", "__pycache__"}:
            continue
        try:
            if child.is_dir():  # type: ignore[attr-defined]
                if name in exclude_dirs:
                    continue
                count += _count_traversable_named(child, filename, exclude_dirs=exclude_dirs)
            elif name == filename:
                count += 1
        except Exception:
            continue
    return count


def _count_expected_plugins(source: object) -> int:
    if isinstance(source, Path):
        return sum(1 for p in source.rglob("plugin.json") if p.parent.name == ".codex-plugin")

    count = 0

    def walk(node: object, *, in_codex_plugin: bool = False) -> None:
        nonlocal count
        try:
            children = list(node.iterdir())  # type: ignore[attr-defined]
        except Exception:
            return
        for child in children:
            name = getattr(child, "name", "")
            try:
                if child.is_dir():  # type: ignore[attr-defined]
                    walk(child, in_codex_plugin=name == ".codex-plugin")
                elif name == "plugin.json" and in_codex_plugin:
                    count += 1
            except Exception:
                continue

    walk(source)
    return count


def _expected_asset_count(kind: Literal["skills", "plugins"]) -> int | None:
    """Return source asset count for doctor install checks."""
    try:
        from stackos import install as installer

        source = installer._resolve_source(kind)  # type: ignore[attr-defined]
    except Exception:
        return None
    if kind == "plugins":
        return _count_expected_plugins(source)
    filename = "SKILL.md"
    if isinstance(source, Path):
        return sum(1 for _ in source.rglob(filename))
    return _count_traversable_named(source, filename, exclude_dirs=frozenset())


def _installed_asset_count(home: Path, runtime: Literal["codex", "claude"], kind: str) -> int:
    """Count installed skills for one runtime target."""
    filename = "SKILL.md"
    target = home / f".{runtime}" / kind / "stackos"
    if not target.is_dir():
        return 0
    return sum(1 for _ in target.rglob(filename))


def _installed_plugin_count(home: Path) -> int:
    target = home / ".codex" / "plugins" / "stackos" / ".codex-plugin" / "plugin.json"
    return 1 if target.is_file() else 0


def _plugin_marketplace_has_stackos(home: Path) -> bool:
    target = home / ".agents" / "plugins" / "marketplace.json"
    if not target.exists():
        return False
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except Exception:
        return False
    plugins = payload.get("plugins") if isinstance(payload, dict) else None
    if not isinstance(plugins, list):
        return False
    return any(
        isinstance(p, dict)
        and p.get("name") == "stackos"
        and (p.get("source") or {}).get("path") == "./.codex/plugins/stackos"
        for p in plugins
    )


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _stackos_plugin_skill_source() -> dict[str, object]:
    rel_parts = ("stackos", "skills", "stackos", "SKILL.md")
    rel_path = "/".join(rel_parts)
    try:
        from stackos import install as installer

        source = installer._resolve_source("plugins")  # type: ignore[attr-defined]
        if isinstance(source, Path):
            path = source.joinpath(*rel_parts)
            if not path.is_file():
                return {"available": False, "relpath": rel_path, "error": "missing source skill"}
            return {
                "available": True,
                "relpath": rel_path,
                "path": str(path),
                "sha256": _sha256(path.read_bytes()),
            }

        node: Any = source
        for part in rel_parts:
            node = node.joinpath(part)
        if not node.is_file():
            return {"available": False, "relpath": rel_path, "error": "missing bundled skill"}
        return {
            "available": True,
            "relpath": rel_path,
            "path": rel_path,
            "sha256": _sha256(node.read_bytes()),
        }
    except Exception as exc:
        return {"available": False, "relpath": rel_path, "error": str(exc)}


def _installed_skill_info(path: Path, expected_sha256: str | None) -> dict[str, object]:
    if not path.is_file():
        return {"path": str(path), "exists": False, "ok": False}
    digest = _sha256(path.read_bytes())
    return {
        "path": str(path),
        "exists": True,
        "sha256": digest,
        "ok": expected_sha256 is not None and digest == expected_sha256,
    }


def _check_stackos_plugin_skill_sync(home: Path) -> tuple[bool, dict[str, object]]:
    """Compare managed StackOS plugin skill copies with the canonical source."""
    source = _stackos_plugin_skill_source()
    expected = source.get("sha256") if source.get("available") else None
    expected_hash = expected if isinstance(expected, str) else None
    installed = _installed_skill_info(
        home / ".codex" / "plugins" / "stackos" / "skills" / "stackos" / "SKILL.md",
        expected_hash,
    )

    caches: list[dict[str, object]] = []
    cache_root = home / ".codex" / "plugins" / "cache" / "local-stackos" / "stackos"
    if cache_root.is_dir():
        for version_dir in sorted(cache_root.iterdir()):
            if not (version_dir / ".codex-plugin" / "plugin.json").is_file():
                continue
            caches.append(
                _installed_skill_info(
                    version_dir / "skills" / "stackos" / "SKILL.md",
                    expected_hash,
                )
            )

    ok = (
        bool(source.get("available"))
        and bool(installed.get("ok"))
        and all(bool(row.get("ok")) for row in caches)
    )
    return ok, {
        "source": source,
        "installed": installed,
        "cache_count": len(caches),
        "caches": caches,
        "repair": "run `stackos install` or `make install` to refresh managed plugin assets",
    }


def _check_installed_assets(home: Path) -> tuple[dict[str, bool], dict[str, object]]:
    """Return install mirror checks for plugin-first assets."""
    expected_skills = _expected_asset_count("skills")
    expected_plugins = _expected_asset_count("plugins")
    skill_current, skill_info = _check_stackos_plugin_skill_sync(home)
    checks: dict[str, bool] = {}
    details: dict[str, object] = {
        "expected_skills": expected_skills,
        "expected_plugins": expected_plugins,
    }
    for runtime in ("codex", "claude"):
        skills_count = _installed_asset_count(home, runtime, "skills")
        skills_installed = expected_skills is not None and skills_count == expected_skills
        details[f"{runtime}_skills_count"] = skills_count
        details[f"{runtime}_skills_installed"] = skills_installed
        checks[f"{runtime}_skills_installed"] = skills_installed
    plugins_count = _installed_plugin_count(home)
    checks["plugins_installed"] = expected_plugins is not None and plugins_count == expected_plugins
    checks["plugin_marketplace_registered"] = _plugin_marketplace_has_stackos(home)
    checks["stackos_plugin_skill_current"] = skill_current
    details["plugins_count"] = plugins_count
    details["stackos_plugin_skill"] = skill_info
    return checks, details


def _codex_mcp_line_is_bridge(line: str) -> bool:
    return _install_codex_mcp_line_is_bridge(line)


def _redact_secretish_mcp_text(value: str) -> str:
    lowered = value.lower()
    if any(
        marker in lowered for marker in ("bearer", "authorization", "token=", "api_key", "--bearer")
    ):
        return "<redacted: secret-like MCP entry>"
    return value


def _check_codex_mcp_registered() -> tuple[bool, dict[str, object]]:
    """Best-effort read-only check for Codex MCP registration."""
    from stackos.host_mcp import inspect_host

    result = inspect_host("codex", home=_doctor_home())
    return result.ok and result.available, result.to_info()


def _check_claude_mcp_registered(home: Path) -> tuple[bool, dict[str, object]]:
    """Inspect Claude Code's MCP registry through the shared Claude contract."""

    from stackos.host_mcp import inspect_host

    result = inspect_host("claude-code", home=home)
    return result.ok and result.available, result.to_info()


def _check_mcp_hosts(
    home: Path, *, include_models: bool = True
) -> tuple[bool, list[dict[str, object]]]:
    """Inspect all known host MCP registrations through the shared lifecycle service."""
    from stackos.host_mcp import inspect_all
    from stackos.host_mcp.service import host_installation_ok

    aggregate = inspect_all(home=home, include_models=include_models)
    return aggregate.ok, [
        {**result.to_info(), "installation_ok": host_installation_ok(result)}
        for result in aggregate.results
    ]


@app.command(name="mcp-host-status")
def mcp_host_status(
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit the safe machine-readable host connection status."),
    ] = False,
    host: Annotated[
        str | None,
        typer.Option("--host", help="Inspect one AI-tool host key."),
    ] = None,
    profile: Annotated[
        str | None,
        typer.Option("--profile", help="Inspect one existing Hermes profile."),
    ] = None,
    include_models: Annotated[
        bool,
        typer.Option("--include-models/--no-include-models", help="Inspect native model choices."),
    ] = True,
) -> None:
    """Inspect only supported AI-tool connections, without running full doctor."""

    if profile is not None and host != "hermes":
        typer.echo("error: --profile is valid only with --host hermes.", err=True)
        raise typer.Exit(code=2)
    if host is None:
        ok, hosts = _check_mcp_hosts(_doctor_home(), include_models=include_models)
    else:
        from stackos.host_mcp import inspect_host

        result = inspect_host(
            host, home=_doctor_home(), profile=profile, include_models=include_models
        )
        ok = not result.blocking
        hosts = [result.to_info()]
    payload = {
        "ok": ok,
        "status": "ready" if ok else "needs_attention",
        "hosts": hosts,
    }
    if json_output:
        typer.echo(json.dumps(payload))
    else:
        for host_info in hosts:
            typer.echo(f"{host_info['host_key']}: {host_info['message']}")
    if not ok:
        raise typer.Exit(code=9)


def _check_launchd_plist(home: Path) -> tuple[bool, dict[str, object]]:
    """Optional launchd plist presence check; launchd itself is not required."""
    target = launchd._launchd_plist_path(home)
    return target.exists(), {"target": str(target), "exists": target.exists()}


def _manifest_credential_provider_keys() -> list[str]:
    """Return credential-bearing provider keys from manifests without DB writes."""
    from stackos.plugins.manifest import BUILTIN_PLUGIN_MANIFESTS

    return sorted(
        {
            provider.key
            for manifest in BUILTIN_PLUGIN_MANIFESTS
            for provider in manifest.providers
            if provider.auth_type not in {"none", "local"}
        }
    )


def _check_provider_readiness(
    settings: Settings,
    db_present: bool,
) -> tuple[bool, dict[str, object]]:
    """Summarize safe provider credential readiness without testing secrets."""
    connections_url = f"http://{settings.host}:{settings.port}/projects/{{project_id}}/connections"
    repair = (
        "open the StackOS Connections page for the project, add provider credentials, "
        "then let agents use readiness.check, connection.list, and account.test"
    )
    if not db_present:
        return True, {
            "status": "db_missing",
            "providers_count": 0,
            "configured_count": 0,
            "connected_count": 0,
            "setup_required_count": 0,
            "connected_provider_keys": [],
            "missing_provider_keys": [],
            "connections_url": connections_url,
            "repair": "run `stackos install` or `make install`, then start StackOS",
        }

    try:
        from sqlmodel import Session, col, select

        from stackos.db.connection import make_engine
        from stackos.db.models import Credential, Provider

        if settings.process_role != "standalone":
            return False, {
                "status": "unsupported_role",
                "providers_count": 0,
                "configured_count": 0,
                "connected_count": 0,
                "setup_required_count": 0,
                "connected_provider_keys": [],
                "missing_provider_keys": [],
                "connections_url": connections_url,
                "repair": "provider readiness inspection uses local SQLite only in standalone mode",
            }
        engine = make_engine(settings.db_path)
        try:
            with Session(engine) as session:
                provider_rows = list(
                    session.exec(
                        select(Provider)
                        .where(col(Provider.auth_type).not_in(["none", "local"]))
                        .order_by(col(Provider.key).asc())
                    ).all()
                )
                credentials = list(
                    session.exec(
                        select(Credential)
                        .where(col(Credential.revoked_at).is_(None))
                        .order_by(col(Credential.provider_key).asc())
                    ).all()
                )
        finally:
            engine.dispose()
    except Exception as exc:  # pragma: no cover - defensive local diagnostics
        return False, {
            "status": "unavailable",
            "error": f"{type(exc).__name__}: {exc}",
            "providers_count": 0,
            "configured_count": 0,
            "connected_count": 0,
            "setup_required_count": 0,
            "connected_provider_keys": [],
            "missing_provider_keys": [],
            "connections_url": connections_url,
            "repair": "run `stackos install` or `make install` to repair local provider metadata",
        }

    provider_keys = sorted(
        {provider.key for provider in provider_rows} | set(_manifest_credential_provider_keys())
    )
    connected_provider_keys = sorted(
        {credential.provider_key for credential in credentials if credential.status == "connected"}
    )
    configured_provider_keys = sorted({credential.provider_key for credential in credentials})
    missing_provider_keys = [
        provider_key
        for provider_key in provider_keys
        if provider_key not in connected_provider_keys
    ]
    status_counts = Counter(credential.status for credential in credentials)
    if not provider_keys:
        status = "no_providers"
    elif not connected_provider_keys:
        status = "needs_connections"
    elif missing_provider_keys:
        status = "partial"
    else:
        status = "ready"
    return True, {
        "status": status,
        "providers_count": len(provider_keys),
        "configured_count": len(configured_provider_keys),
        "connected_count": len(connected_provider_keys),
        "setup_required_count": len(missing_provider_keys),
        "connected_provider_keys": connected_provider_keys,
        "configured_provider_keys": configured_provider_keys,
        "missing_provider_keys": missing_provider_keys,
        "credential_status_counts": dict(sorted(status_counts.items())),
        "connections_url": connections_url,
        "repair": None if status == "ready" else repair,
    }


@app.command()
def doctor(
    json_output: Annotated[bool, typer.Option("--json", help="Emit JSON")] = False,
    bridge_attempt: Annotated[
        str | None,
        typer.Option(
            "--bridge-attempt",
            help="Read retained evidence for one bridge attempt only; no health probes.",
        ),
    ] = None,
    installation: Annotated[
        bool,
        typer.Option(
            "--installation",
            help="Use installation readiness for the exit code; retain strict diagnostics.",
        ),
    ] = False,
) -> None:
    """Diagnose the local StackOS install.

    Exit codes:
      0 all green
      1 daemon down
      4 alembic head mismatch
      7 auth token missing or wrong mode
      8 seed file missing or wrong mode
      9 installed StackOS plugin/skill assets missing or stale

    The DB-not-yet-created case is a *warning*, not a failure — first install
    has no DB until `make migrate` runs.
    """
    if bridge_attempt is not None:
        if installation:
            typer.echo("--installation cannot be combined with --bridge-attempt", err=True)
            raise typer.Exit(code=2)
        from stackos.mcp.bridge.diagnostics import bridge_diagnostic_snapshot

        try:
            snapshot = bridge_diagnostic_snapshot(
                get_state_dir() / "mcp-bridge.log", bridge_attempt
            )
        except ValueError as exc:
            typer.echo(str(exc), err=True)
            raise typer.Exit(code=2) from None
        if json_output:
            typer.echo(json.dumps({"info": {"bridge_diagnostics": snapshot}}))
        else:
            typer.echo(f"Bridge evidence: {snapshot['evidence_status']}")
            typer.echo(f"Last confirmed stage: {snapshot['last_confirmed_stage'] or 'unavailable'}")
            typer.echo(f"Awaiting evidence: {snapshot['awaiting_evidence']}")
            typer.echo(
                f"Milliseconds since observation: {snapshot['elapsed_since_observation_ms']}"
            )
            typer.echo(
                "Host execution outcome unresolved; process termination unobserved. "
                "Reconcile before retry."
            )
        return
    _run_doctor(json_output=json_output, installation=installation)


def _run_doctor(*, json_output: bool = False, installation: bool = False) -> None:
    """Render the same diagnosis; installation uses its distinct host policy."""
    settings = get_settings()

    if settings.process_role == "runtime":
        import httpx

        from stackos.local_runtime.service import connection_health

        state = "needs_attention"
        observed: dict[str, Any] = {}
        with suppress(ValueError, OSError, httpx.HTTPError):
            _, observed = connection_health(settings)
            state = observed["connection_state"]
        daemon_up = daemon_processes._daemon_health_ok(settings.host, settings.port)
        checks = {
            "daemon_up": daemon_up,
            "connection_configuration_valid": state != "needs_attention",
        }
        code = 0 if all(checks.values()) else 1
        payload = {
            "ok": code == 0,
            "code": code,
            "checks": checks,
            "info": {
                "process_role": "runtime",
                "environment_id": settings.environment_id,
                "server_url": settings.server_url,
                "connection_state": state,
                "connection_count": observed.get("connection_count", 0),
                "connections": observed.get("connections", []),
                "application_database": False,
                "workflow_scheduler": False,
            },
        }
        typer.echo(
            json.dumps(payload)
            if json_output
            else (
                f"stackos doctor: {'OK' if code == 0 else 'ISSUES'}; "
                f"runtime={daemon_up}; connection={state}. "
                "Connect this computer to an owned project before native work."
            )
        )
        _exit(code)
        return

    if settings.process_role == "server":
        daemon_up = daemon_processes._tcp_can_connect(settings.host, settings.port)
        seed_mode = _file_mode_or_none(settings.seed_path)
        seed_ok = seed_mode == 0o600
        token_mode = _file_mode_or_none(settings.token_path)
        token_ok = token_mode == 0o600
        database_configured = settings.database_url is not None
        checks = {
            "daemon_up": daemon_up,
            "seed_file_present": seed_mode is not None,
            "seed_file_mode_0600": seed_ok,
            "auth_token_present": token_mode is not None,
            "auth_token_mode_0600": token_ok,
            "database_url_configured": database_configured,
        }
        code = (
            0
            if all(checks.values())
            else (5 if not (seed_ok and token_ok) else (2 if not database_configured else 1))
        )
        payload = {
            "ok": code == 0,
            "code": code,
            "checks": checks,
            "info": {
                "process_role": "server",
                "environment_id": settings.environment_id,
                "server_url": settings.server_url,
                "database_backend": "postgresql",
                "seed_mode": oct(seed_mode) if seed_mode is not None else None,
                "token_mode": oct(token_mode) if token_mode is not None else None,
                "guidance": (
                    "Server mode uses PostgreSQL (not local SQLite db_path). "
                    "Use `stackos migrate` and `stackos serve` with your server env file."
                ),
            },
        }
        typer.echo(
            json.dumps(payload)
            if json_output
            else (
                f"stackos doctor: {'OK' if code == 0 else 'ISSUES'}; "
                f"role=server; environment={settings.environment_id}; "
                f"daemon_up={daemon_up}; database=postgresql "
                "(local SQLite db_path checks skipped for server role)."
            )
        )
        _exit(code)
        return

    daemon_up = daemon_processes._tcp_can_connect(settings.host, settings.port)

    seed_mode = _file_mode_or_none(settings.seed_path)
    seed_ok = seed_mode == 0o600

    token_mode = _file_mode_or_none(settings.token_path)
    token_ok = token_mode == 0o600

    db_present = settings.db_path.exists()

    # Walk every daemon-encrypted row and confirm it decrypts cleanly.
    # A failure here usually means the seed file was rotated outside the CLI or
    # restored from a backup that doesn't match the DB. Surface it
    # as an issue list rather than crashing doctor.
    credentials_ok, credential_issues = _check_credentials_decrypt(settings, db_present)

    # Alembic-head and scheduler-job probes.
    alembic_ok, alembic_version = _check_alembic_at_head(settings, db_present)
    scheduler_ok, scheduler_job_count = _check_scheduler_jobs(settings)
    browser_ok, browser_info = _check_browser_runtime()
    telegram_tdlib_ok, telegram_tdlib_info = _check_telegram_tdlib_runtime(settings)
    home = _doctor_home()
    browser_launcher_ok, browser_launcher_info = _check_browser_launcher(home, settings)
    install_checks, install_info = _check_installed_assets(home)
    mcp_registration_ready, mcp_host_infos = _check_mcp_hosts(home)
    mcp_host_by_key = {str(info["host_key"]): info for info in mcp_host_infos}
    codex_mcp_info = mcp_host_by_key.get("codex", {"available": False})
    claude_mcp_info = mcp_host_by_key.get("claude-code", {"available": False})
    codex_mcp_ok = bool(codex_mcp_info.get("ok") and codex_mcp_info.get("available"))
    claude_mcp_ok = bool(claude_mcp_info.get("ok") and claude_mcp_info.get("available"))
    launchd_ok, launchd_info = _check_launchd_plist(home)
    provider_readiness_ok, provider_readiness_info = _check_provider_readiness(settings, db_present)
    checks = {
        "daemon_up": daemon_up,
        "seed_file_present": seed_mode is not None,
        "seed_file_mode_0600": seed_ok,
        "auth_token_present": token_mode is not None,
        "auth_token_mode_0600": token_ok,
        "db_file_present": db_present,
        "credentials_decrypt": credentials_ok,
        "alembic_at_head": alembic_ok,
        "scheduler_jobs_healthy": scheduler_ok,
        "browser_runtime_ready": browser_ok,
        "telegram_tdlib_runtime_ready": telegram_tdlib_ok,
        "browser_launcher_ready": browser_launcher_ok,
        "codex_mcp_registered": codex_mcp_ok,
        "claude_mcp_registered": claude_mcp_ok,
        "mcp_registration_ready": mcp_registration_ready,
        **{
            f"mcp_host_{str(info['host_key']).replace('-', '_')}_ready": bool(
                info.get("ok") or info.get("advisory")
            )
            for info in mcp_host_infos
        },
        "launchd_plist_present": launchd_ok,
        "provider_readiness_available": provider_readiness_ok,
        **install_checks,
    }
    info = {
        "host": settings.host,
        "port": settings.port,
        "data_dir": str(settings.data_dir),
        "state_dir": str(settings.state_dir),
        "seed_mode": oct(seed_mode) if seed_mode is not None else None,
        "token_mode": oct(token_mode) if token_mode is not None else None,
        "version": __version__,
        "milestone": __milestone__,
        "credential_issues": credential_issues,
        "alembic_version": alembic_version,
        "scheduler_job_count": scheduler_job_count,
        "browser_runtime": browser_info,
        "telegram_tdlib_runtime": telegram_tdlib_info,
        "browser_launcher": browser_launcher_info,
        "home_dir": str(home),
        "install_checks": install_info,
        "codex_mcp": codex_mcp_info,
        "claude_mcp": claude_mcp_info,
        "mcp_hosts": mcp_host_infos,
        "launchd": launchd_info,
        "provider_readiness": provider_readiness_info,
    }

    # Compute exit code with the highest-priority failure winning so a single
    # `doctor` invocation gives the operator the most actionable signal.
    # Credential decrypt failures imply seed mismatch (operator restored a
    # DB without the seed, or seed was overwritten); we surface that as
    # the same exit-code 8 as a missing seed since the remediation is
    # identical (find the right seed or rotate).
    def exit_code(hosts_ready: bool) -> int:
        if seed_mode is None or not seed_ok or not credentials_ok:
            return 8
        if token_mode is None or not token_ok:
            return 7
        if not alembic_ok:
            return 4
        if (
            not all(install_checks.values())
            or not browser_ok
            or not browser_launcher_ok
            or not hosts_ready
        ):
            return 9
        return 0 if daemon_up else 1

    code = exit_code(mcp_registration_ready)
    installation_code = exit_code(
        bool(mcp_host_infos) and all(host.get("installation_ok") is True for host in mcp_host_infos)
    )

    if json_output:
        typer.echo(
            json.dumps(
                {
                    "ok": code == 0,
                    "code": code,
                    "checks": checks,
                    "info": info,
                    "installation": {"ok": installation_code == 0, "code": installation_code},
                }
            )
        )
    else:
        status = "OK" if code == 0 else "ISSUES"
        typer.echo(f"stackos doctor: {status} (exit code {code})")
        for name, val in checks.items():
            mark = "  ok " if val else " FAIL"
            typer.echo(f"  [{mark}] {name}: {val}")
        if not db_present:
            typer.echo("  note: DB not yet created — run `make migrate` after first install.")
        if credential_issues:
            typer.echo(
                f"  note: {len(credential_issues)} credential row(s) failed to decrypt — "
                "see --json output for details."
            )
        if not all(install_checks.values()):
            skill_info = install_info.get("stackos_plugin_skill")
            repair = (
                skill_info.get("repair")
                if isinstance(skill_info, dict) and isinstance(skill_info.get("repair"), str)
                else "run `stackos install` or `make install` to refresh managed assets"
            )
            typer.echo(f"  note: installed StackOS plugin or skill assets are stale — {repair}.")
        if not browser_ok:
            repair = browser_info.get("repair")
            typer.echo(f"  note: browser runtime is not ready — {repair}.")
        if not telegram_tdlib_ok:
            typer.echo(
                f"  note: Telegram TDLib runtime is not ready — {telegram_tdlib_info.get('repair')}"
            )
        if not browser_launcher_ok:
            typer.echo(
                "  note: global browser launcher is not ready — "
                f"{browser_launcher_info.get('repair')}."
            )
        for host in mcp_host_infos:
            if host.get("advisory"):
                typer.echo(f"  note: {host.get('message')}")
            elif not host.get("ok"):
                typer.echo(
                    f"  note: {host.get('host_key')} MCP registration needs repair — "
                    f"{host.get('repair')}."
                )
            elif host.get("needs_restart"):
                typer.echo(f"  note: {host.get('message')}")
        provider_status = provider_readiness_info.get("status")
        if not provider_readiness_ok:
            typer.echo(
                "  note: provider readiness could not be inspected — "
                f"{provider_readiness_info.get('repair')}."
            )
        elif provider_status in {"needs_connections", "partial"}:
            typer.echo(
                "  note: provider credentials need setup — "
                f"{provider_readiness_info.get('repair')}."
            )

    if installation and not json_output and code != installation_code:
        typer.echo("  note: optional host attention does not prevent StackOS installation.")
    _exit(installation_code if installation else code)
