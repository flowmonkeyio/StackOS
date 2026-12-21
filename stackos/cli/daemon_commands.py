"""Daemon, autostart, and MCP bridge CLI commands."""

from __future__ import annotations

import errno
import json
import logging
import os
import shutil
import socket
import subprocess
import sys
import time
from contextlib import ExitStack, suppress
from importlib import import_module
from pathlib import Path
from typing import Annotated, Any

import typer

from stackos.config import Settings, get_settings

from . import daemon_processes, launchd
from .app import app, autostart_app
from .constants import _LOOPBACK_HOSTS
from .paths import _doctor_home

_LAZY_EXPORTS: dict[str, str] = {
    "AgentBridgeProxy": "stackos.mcp.bridge",
    "BridgeLifecycle": "stackos.mcp.bridge.diagnostics",
    "WORKSPACE_ROOT_ENV": "stackos.host_mcp.bridge",
    "bounded_stdio_response": "stackos.mcp.bridge.protocol",
    "bridge_attempt_id": "stackos.mcp.bridge.diagnostics",
    "bridge_error": "stackos.mcp.bridge",
    "bridge_failure_response": "stackos.mcp.bridge.diagnostics",
    "emit_bridge_diagnostic": "stackos.mcp.bridge.diagnostics",
    "emit_bridge_startup_completed": "stackos.mcp.bridge.diagnostics",
    "is_usable_workspace_root": "stackos.workspace_identity",
    "normalize_path": "stackos.workspace_identity",
    "path_fingerprint": "stackos.workspace_identity",
}


def __getattr__(name: str) -> Any:
    try:
        module_name = _LAZY_EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


def _sym(name: str) -> Any:
    return getattr(sys.modules[__name__], name)


@app.command()
def serve(
    host: Annotated[
        str,
        typer.Option("--host", help="Loopback address to bind"),
    ] = "127.0.0.1",
    port: Annotated[int, typer.Option("--port", help="TCP port")] = 5180,
    log_level: Annotated[
        str,
        typer.Option("--log-level", help="Log level (DEBUG/INFO/WARNING/ERROR)"),
    ] = "INFO",
) -> None:
    """Run the daemon foreground.

    Refuses non-loopback hosts at parse time so `0.0.0.0` exits with code 1
    and a one-line explanation rather than uvicorn binding publicly.
    """
    if host not in _LOOPBACK_HOSTS:
        # Try one more parse for edge cases like 0:0:0:0:0:0:0:1.
        import ipaddress

        ok = False
        try:
            addr = ipaddress.ip_address(host)
            ok = addr.is_loopback
        except ValueError:
            ok = False
        if not ok:
            # Use exit code 1 for unsafe host misuse, distinct from
            # typer.BadParameter's default 2.
            typer.echo(
                f"error: --host {host!r} is not a loopback address; refusing to bind. "
                "Use 127.0.0.1, ::1, or localhost.",
                err=True,
            )
            raise typer.Exit(code=1)

    # Override settings with CLI flags by stuffing into env *before* importing
    # uvicorn — pydantic-settings will read these.
    env_overrides = ("STACKOS_HOST", "STACKOS_PORT", "STACKOS_LOG_LEVEL")
    previous_env = {key: os.environ.get(key) for key in env_overrides}
    os.environ["STACKOS_HOST"] = host
    os.environ["STACKOS_PORT"] = str(port)
    os.environ["STACKOS_LOG_LEVEL"] = log_level.upper()

    try:
        # Late-import uvicorn so `--help` is fast and the heavy import only
        # happens on actual serve.
        import uvicorn

        config = uvicorn.Config(
            "stackos.server:create_app",
            host=host,
            port=port,
            factory=True,
            log_level=log_level.lower(),
            reload=False,
            # OAuth callbacks carry one-time values in the query string.
            # RequestTimingMiddleware provides path-only request diagnostics.
            access_log=False,
        )
        # Own the actual listener before app startup can recover durable work or
        # overwrite the incumbent PID. Binding alone is not exclusive while
        # SO_REUSEADDR sockets have not yet begun listening.
        with ExitStack() as reservations:
            try:
                sockets = []
                addresses = dict.fromkeys(
                    (address[0], address[4])
                    for address in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
                )
                for family, address in addresses:
                    try:
                        sock = socket.create_server(address, family=family, backlog=config.backlog)
                    except OSError as exc:
                        if host == "localhost" and exc.errno in {
                            errno.EADDRNOTAVAIL,
                            errno.EAFNOSUPPORT,
                            errno.EPROTONOSUPPORT,
                        }:
                            continue
                        raise
                    reservations.enter_context(sock)
                    sockets.append(sock)
                if not sockets:
                    raise OSError("no available loopback address")
            except OSError as exc:
                typer.echo(f"error: cannot listen on {host}:{port}: {exc}", err=True)
                raise typer.Exit(code=3) from exc
            settings = get_settings()
            settings.ensure_dirs()
            daemon_processes._write_pid_file(settings.pid_path, os.getpid())
            try:
                server = uvicorn.Server(config)
                logging.getLogger("uvicorn.error").info(
                    "Uvicorn listening on %s (Press CTRL+C to quit)",
                    [sock.getsockname() for sock in sockets],
                )
                with suppress(KeyboardInterrupt):
                    server.run(sockets=sockets)
                if not server.started:
                    raise typer.Exit(code=3)
            finally:
                daemon_processes._remove_pid_file(settings.pid_path, os.getpid())
    finally:
        for key, value in previous_env.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _autostart_bridge_daemon(settings: Settings, host: str, port: int) -> tuple[bool, str]:
    """Start the singleton daemon for plugin clients when it is not running."""
    log_path = settings.state_dir / "mcp-bridge-autostart.log"
    ok, message = daemon_processes._spawn_detached_daemon(
        settings,
        host,
        port,
        log_level=settings.log_level,
        log_path=log_path,
        cwd=Path.home(),
    )
    if ok and message.startswith("started daemon"):
        message = "auto-" + message
    return ok, message


def _git_output(cwd: Path, args: list[str]) -> str | None:
    git = shutil.which("git")
    if git is None:
        return None
    try:
        result = subprocess.run(
            [git, *args],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    value = result.stdout.strip()
    return value or None


def _usable_workspace_root(path: Path) -> Path | None:
    resolved = _sym("normalize_path")(path)
    if not resolved or not _sym("is_usable_workspace_root")(resolved):
        return None
    return Path(resolved)


def _mcp_bridge_workspace_hints(
    cwd: Path,
    *,
    workspace_root: Path | None = None,
) -> dict[str, Any]:
    # Host hints can name generated scratch directories. Only an explicit
    # StackOS root establishes deliberate workspace intent.
    env_workspace_root = os.environ.get(_sym("WORKSPACE_ROOT_ENV"))
    candidate = (
        workspace_root
        or (Path(env_workspace_root) if env_workspace_root else None)
        or Path(os.environ.get("CLAUDE_PROJECT_DIR") or cwd)
    )
    resolved_root = _usable_workspace_root(candidate)
    if resolved_root is None:
        return {}
    remote = _git_output(resolved_root, ["config", "--get", "remote.origin.url"])
    fingerprint = _sym("path_fingerprint")(resolved_root)
    if fingerprint is None:
        return {}
    hints = {
        "cwd": str(resolved_root),
        "repo_fingerprint": fingerprint,
        "deliberate_workspace_root": bool(workspace_root or env_workspace_root),
    }
    if remote:
        hints["git_remote_url"] = remote
    return hints


def _abort_restart_after_launchd_bootout(launchd_plist: Path, message: str) -> None:
    restore_ok, restore_message = launchd._launchd_bootstrap(launchd_plist)
    typer.echo(message, err=True)
    if restore_ok:
        typer.echo(
            f"restart: restored launchd job after failed restart; {restore_message}",
            err=True,
        )
    else:
        typer.echo(
            f"restart: failed to restore launchd job after failed restart; {restore_message}",
            err=True,
        )
    raise typer.Exit(code=1)


def _launchd_plist_for_requested_context(
    settings: Settings,
    *,
    host: str,
    port: int,
) -> Path | None:
    """Return launchd's plist only when it owns this exact daemon context."""
    ownership = launchd._launchd_context_ownership(
        _doctor_home(),
        settings=settings,
        host=host,
        port=port,
    )
    if ownership.plist_path is None:
        return None
    if ownership.persisted is None:
        typer.echo(
            "error: installed launchd daemon context is malformed or incomplete; "
            "repair it with `stackos autostart install --force` before lifecycle control.",
            err=True,
        )
        raise typer.Exit(code=1)
    if ownership.matches:
        return ownership.plist_path
    if ownership.persisted.port == port:
        typer.echo(
            "error: installed launchd daemon context does not match the requested daemon "
            "context on this port; refusing before process discovery. Use its matching "
            "data/state/host settings or choose a different port.",
            err=True,
        )
        raise typer.Exit(code=1)
    return None


@app.command()
def start(
    host: Annotated[
        str | None,
        typer.Option("--host", help="Daemon host; defaults to configured loopback host."),
    ] = None,
    port: Annotated[
        int | None,
        typer.Option("--port", help="Daemon port; defaults to configured daemon port."),
    ] = None,
    log_level: Annotated[
        str | None,
        typer.Option("--log-level", help="Log level for the daemon."),
    ] = None,
    timeout: Annotated[
        float,
        typer.Option("--timeout", help="Seconds to wait for readiness."),
    ] = 20.0,
) -> None:
    """Start the local singleton daemon in the background if needed."""
    settings = get_settings()
    settings.ensure_dirs()
    daemon_host = host or settings.host
    daemon_port = port or settings.port
    daemon_log_level = (log_level or settings.log_level).upper()

    if not daemon_processes._is_loopback_host(daemon_host):
        typer.echo(
            f"error: --host {daemon_host!r} is not a loopback address; refusing to start.",
            err=True,
        )
        raise typer.Exit(code=1)

    daemon_pids, blocker_pids = daemon_processes._discover_daemon_processes(settings, daemon_port)
    if blocker_pids:
        typer.echo(
            "error: port "
            f"{daemon_port} is held by non-StackOS process pid(s): "
            f"{', '.join(str(pid) for pid in blocker_pids)}",
            err=True,
        )
        raise typer.Exit(code=1)

    if daemon_processes._daemon_health_ok(daemon_host, daemon_port, timeout=0.25):
        typer.echo(f"start: daemon already running; url=http://{daemon_host}:{daemon_port}")
        return

    if daemon_pids or daemon_processes._tcp_can_connect(daemon_host, daemon_port, timeout=0.25):
        typer.echo(
            "error: daemon process or port is present but health is not ready; "
            "run `stackos restart`.",
            err=True,
        )
        raise typer.Exit(code=1)

    ok, message = daemon_processes._spawn_detached_daemon(
        settings,
        daemon_host,
        daemon_port,
        log_level=daemon_log_level,
        log_path=settings.log_path,
        cwd=Path.cwd(),
        ready_timeout=timeout,
    )
    if not ok:
        typer.echo(f"start: {message}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"start: {message}")


@app.command()
def stop(
    host: Annotated[
        str | None,
        typer.Option("--host", help="Daemon host; defaults to configured loopback host."),
    ] = None,
    port: Annotated[
        int | None,
        typer.Option("--port", help="Daemon port; defaults to configured daemon port."),
    ] = None,
    timeout: Annotated[
        float,
        typer.Option("--timeout", help="Seconds to wait for stop readiness."),
    ] = 20.0,
    force: Annotated[
        bool,
        typer.Option("--force", help="SIGKILL the daemon if SIGTERM does not stop it."),
    ] = False,
) -> None:
    """Stop the local singleton daemon if it is running."""
    settings = get_settings()
    settings.ensure_dirs()
    daemon_host = host or settings.host
    daemon_port = port or settings.port

    if not daemon_processes._is_loopback_host(daemon_host):
        typer.echo(
            f"error: --host {daemon_host!r} is not a loopback address; refusing to stop.",
            err=True,
        )
        raise typer.Exit(code=1)

    launchd_plist = _launchd_plist_for_requested_context(
        settings,
        host=daemon_host,
        port=daemon_port,
    )
    loaded_launchd_plist = (
        launchd._loaded_launchd_plist(_doctor_home()) if launchd_plist is not None else None
    )
    if loaded_launchd_plist is not None:
        ok, message = launchd._launchd_bootout(loaded_launchd_plist, wait_timeout=timeout)
        if not ok:
            typer.echo(f"stop: launchd bootout failed: {message}", err=True)
            raise typer.Exit(code=1)
        detail = f"; {message}" if message else ""
        typer.echo(f"stop: unloaded launchd job{detail}")

    daemon_pids, blocker_pids = daemon_processes._discover_daemon_processes(settings, daemon_port)
    if blocker_pids:
        typer.echo(
            "error: port "
            f"{daemon_port} is held by non-StackOS process pid(s): "
            f"{', '.join(str(pid) for pid in blocker_pids)}",
            err=True,
        )
        raise typer.Exit(code=1)

    if not daemon_pids:
        if daemon_processes._tcp_can_connect(daemon_host, daemon_port, timeout=0.25):
            typer.echo(
                "error: daemon port is reachable, but no StackOS daemon PID could be identified.",
                err=True,
            )
            raise typer.Exit(code=1)
        typer.echo("stop: no running daemon found")
        return

    ok, message = daemon_processes._terminate_daemon_processes(
        daemon_pids,
        timeout=timeout,
        force=force,
    )
    if not ok:
        typer.echo(f"stop: {message}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"stop: {message}")


@app.command()
def restart(
    host: Annotated[
        str | None,
        typer.Option("--host", help="Daemon host; defaults to configured loopback host."),
    ] = None,
    port: Annotated[
        int | None,
        typer.Option("--port", help="Daemon port; defaults to configured daemon port."),
    ] = None,
    log_level: Annotated[
        str | None,
        typer.Option("--log-level", help="Log level for the restarted daemon."),
    ] = None,
    timeout: Annotated[
        float,
        typer.Option("--timeout", help="Seconds to wait for stop/start readiness."),
    ] = 20.0,
    force: Annotated[
        bool,
        typer.Option("--force", help="SIGKILL the old daemon if SIGTERM does not stop it."),
    ] = False,
) -> None:
    """Restart the local singleton daemon in the background."""
    settings = get_settings()
    settings.ensure_dirs()
    daemon_host = host or settings.host
    daemon_port = port or settings.port
    daemon_log_level = (log_level or settings.log_level).upper()

    if not daemon_processes._is_loopback_host(daemon_host):
        typer.echo(
            f"error: --host {daemon_host!r} is not a loopback address; refusing to start.",
            err=True,
        )
        raise typer.Exit(code=1)

    launchd_plist = _launchd_plist_for_requested_context(
        settings,
        host=daemon_host,
        port=daemon_port,
    )
    restart_via_launchd = launchd_plist is not None
    launchd_loaded, _launchd_message = (
        launchd._launchd_loaded() if restart_via_launchd else (False, "")
    )

    daemon_pids, blocker_pids = daemon_processes._discover_daemon_processes(settings, daemon_port)
    if blocker_pids:
        typer.echo(
            "error: port "
            f"{daemon_port} is held by non-StackOS process pid(s): "
            f"{', '.join(str(pid) for pid in blocker_pids)}",
            err=True,
        )
        raise typer.Exit(code=1)

    from stackos.operations.maintenance import runtime_identity

    from .upgrade_commands import finish_pending_upgrade, prepare_for_upgrade

    requested_settings = settings.model_copy(update={"host": daemon_host, "port": daemon_port})
    maintenance = prepare_for_upgrade(requested_settings, runtime_identity(), only_if_changed=True)
    if maintenance:
        typer.echo(
            f"restart: managed upgrade {maintenance.get('upgrade_id', maintenance['status'])}; "
            "failed restart leaves checkpoints fenced for repair/retry."
        )

    if launchd_plist is not None and launchd_loaded:
        ok, message = launchd._launchd_bootout(launchd_plist, wait_timeout=timeout)
        if not ok:
            typer.echo(f"restart: launchd bootout failed: {message}", err=True)
            raise typer.Exit(code=1)
        detail = f"; {message}" if message else ""
        typer.echo(f"restart: unloaded launchd job{detail}")
        daemon_pids, blocker_pids = daemon_processes._discover_daemon_processes(
            settings, daemon_port
        )

    if blocker_pids:
        message = (
            "error: port "
            f"{daemon_port} is held by non-StackOS process pid(s): "
            f"{', '.join(str(pid) for pid in blocker_pids)}"
        )
        if restart_via_launchd:
            assert launchd_plist is not None
            _abort_restart_after_launchd_bootout(launchd_plist, message)
        typer.echo(message, err=True)
        raise typer.Exit(code=1)

    if daemon_pids:
        ok, message = daemon_processes._terminate_daemon_processes(
            daemon_pids,
            timeout=timeout,
            force=force,
        )
        if not ok:
            error_message = f"restart: {message}"
            if restart_via_launchd:
                assert launchd_plist is not None
                _abort_restart_after_launchd_bootout(launchd_plist, error_message)
            typer.echo(error_message, err=True)
            raise typer.Exit(code=1)
        typer.echo(f"restart: {message}")
    elif daemon_processes._tcp_can_connect(daemon_host, daemon_port, timeout=0.25):
        message = "error: daemon port is reachable, but no StackOS daemon PID could be identified."
        if restart_via_launchd:
            assert launchd_plist is not None
            _abort_restart_after_launchd_bootout(launchd_plist, message)
        typer.echo(message, err=True)
        raise typer.Exit(code=1)
    else:
        if not restart_via_launchd:
            typer.echo("restart: no running daemon found")

    def _emit_fenced_upgrade_hint() -> None:
        if (
            maintenance
            and maintenance.get("fenced")
            and (upgrade_id := maintenance.get("upgrade_id"))
        ):
            typer.echo(
                f"restart: managed upgrade {upgrade_id} remains fenced; once the daemon is "
                f"healthy, run `stackos finish-upgrade --upgrade-id {upgrade_id}` instead of "
                "deleting state.",
                err=True,
            )

    if restart_via_launchd:
        assert launchd_plist is not None
        ok, message = launchd._launchd_bootstrap(launchd_plist)
        if not ok:
            typer.echo(f"restart: launchd bootstrap failed: {message}", err=True)
            _emit_fenced_upgrade_hint()
            raise typer.Exit(code=1)

        probe_checks = 0

        def _check_launchd_early_exit() -> str | None:
            nonlocal probe_checks
            probe_checks += 1
            if probe_checks < 2 and probe_checks % 2 != 0:
                return None
            summary = launchd._launchd_runtime_summary()
            if not summary.get("loaded"):
                return None
            state = summary.get("state")
            runs = summary.get("runs")
            last_exit = summary.get("last_exit_code")
            if (
                state != "running"
                and isinstance(runs, int)
                and runs >= 1
                and last_exit not in (None, "0", "(never exited)")
                and not daemon_processes._tcp_can_connect(daemon_host, daemon_port, timeout=0.1)
            ):
                return (
                    f"launchd job exited before readiness (state={state or 'exited'}, "
                    f"last_exit_code={last_exit}, runs={runs})"
                )
            return None

        outcome = daemon_processes._wait_for_daemon_with_diagnostics(
            daemon_host,
            daemon_port,
            timeout=timeout,
            abort_check=_check_launchd_early_exit,
        )
        if not outcome.ok:
            if outcome.early_exit_reason:
                typer.echo(
                    f"restart: launchd job loaded but daemon exited before becoming ready; "
                    f"{outcome.early_exit_reason}",
                    err=True,
                )
            else:
                summary = launchd._launchd_runtime_summary()
                if (
                    summary.get("loaded")
                    and summary.get("state") != "running"
                    and summary.get("last_exit_code") not in (None, "0", "(never exited)")
                ):
                    typer.echo(
                        "restart: launchd job loaded but daemon exited before becoming ready; "
                        f"launchd job exited before readiness "
                        f"(state={summary.get('state') or 'exited'}, "
                        f"last_exit_code={summary.get('last_exit_code')}, "
                        f"runs={summary.get('runs')})",
                        err=True,
                    )
                else:
                    probe_detail = daemon_processes._describe_readiness_failure(
                        outcome,
                        host=daemon_host,
                        port=daemon_port,
                    )
                    ld_parts: list[str] = []
                    if summary.get("loaded"):
                        for key in ("state", "pid", "runs", "last_exit_code"):
                            val = summary.get(key)
                            if val is not None:
                                ld_parts.append(f"{key}={val}")
                    ld_suffix = f" ({', '.join(ld_parts)})" if ld_parts else ""
                    typer.echo(
                        f"restart: launchd job loaded but daemon did not become ready "
                        f"({probe_detail}){ld_suffix}; {message}",
                        err=True,
                    )
            _emit_fenced_upgrade_hint()
            raise typer.Exit(code=1)
        typer.echo(f"restart: {message}; url=http://{daemon_host}:{daemon_port}")
        if maintenance and maintenance.get("fenced"):
            finish_pending_upgrade(requested_settings, upgrade_id=maintenance["upgrade_id"])
        return

    ok, message = daemon_processes._spawn_detached_daemon(
        settings,
        daemon_host,
        daemon_port,
        log_level=daemon_log_level,
        log_path=settings.log_path,
        cwd=Path.cwd(),
        ready_timeout=timeout,
    )
    if not ok:
        typer.echo(f"restart: {message}", err=True)
        _emit_fenced_upgrade_hint()
        raise typer.Exit(code=1)
    typer.echo(f"restart: {message}")
    if maintenance and maintenance.get("fenced"):
        finish_pending_upgrade(requested_settings, upgrade_id=maintenance["upgrade_id"])


@autostart_app.command(name="install")
def autostart_install(
    host: Annotated[
        str | None,
        typer.Option("--host", help="Daemon host for the launchd job."),
    ] = None,
    port: Annotated[
        int | None,
        typer.Option("--port", help="Daemon port for the launchd job."),
    ] = None,
    log_level: Annotated[
        str | None,
        typer.Option("--log-level", help="Daemon log level for the launchd job."),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="Overwrite an existing differing plist."),
    ] = False,
) -> None:
    """Install or refresh the macOS launchd autostart job."""
    settings = get_settings()
    settings.ensure_dirs()
    daemon_host = host or settings.host
    daemon_port = port or settings.port
    daemon_log_level = (log_level or settings.log_level).upper()
    home = _doctor_home()
    if not daemon_processes._is_loopback_host(daemon_host):
        typer.echo(
            f"autostart: refusing non-loopback daemon host {daemon_host!r}.",
            err=True,
        )
        raise typer.Exit(code=1)
    from stackos.operations.maintenance import runtime_identity

    from .upgrade_commands import prepare_for_upgrade

    if issue := launchd._launchd_install_context_error(
        settings, home=home, host=daemon_host, port=daemon_port
    ):
        typer.echo(f"autostart: {issue}", err=True)
        raise typer.Exit(code=1)
    requested_settings = settings.model_copy(update={"host": daemon_host, "port": daemon_port})
    maintenance = prepare_for_upgrade(requested_settings, runtime_identity())
    ok, message = launchd._install_launchd_autostart(
        settings,
        home=home,
        force=force,
        host=daemon_host,
        port=daemon_port,
        log_level=daemon_log_level,
    )
    if not ok:
        typer.echo(f"autostart: {message}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"autostart: {message}")
    if maintenance and maintenance.get("fenced"):
        typer.echo(
            "autostart: managed upgrade prepared; run `stackos restart` for target postflight."
        )


@autostart_app.command(name="uninstall")
def autostart_uninstall() -> None:
    """Remove the launchd autostart job and plist."""
    ok, message = launchd._uninstall_launchd_autostart(home=_doctor_home())
    if not ok:
        typer.echo(f"autostart: {message}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"autostart: {message}")


@autostart_app.command(name="status")
def autostart_status(
    json_output: Annotated[bool, typer.Option("--json", help="Emit JSON")] = False,
) -> None:
    """Inspect launchd autostart plist and load state."""
    home = _doctor_home()
    plist_path = launchd._launchd_plist_path(home)
    loaded, message = launchd._launchd_loaded()
    runtime_summary = launchd._launchd_runtime_summary(message) if loaded else None
    payload = {
        "plist_path": str(plist_path),
        "plist_present": plist_path.exists(),
        "launchd_loaded": loaded,
        "launchctl_message": message,
        "runtime_summary": runtime_summary,
    }
    if json_output:
        typer.echo(json.dumps(payload, sort_keys=True))
        return
    typer.echo(f"autostart: plist_present={payload['plist_present']} path={plist_path}")
    typer.echo(f"autostart: launchd_loaded={loaded}")
    if message:
        typer.echo(f"autostart: launchctl={message}")


@app.command(name="mcp-bridge")
def mcp_bridge(
    host: Annotated[
        str | None,
        typer.Option("--host", help="Daemon host; defaults to configured loopback host."),
    ] = None,
    port: Annotated[
        int | None,
        typer.Option("--port", help="Daemon port; defaults to configured daemon port."),
    ] = None,
    data_dir: Annotated[
        Path | None,
        typer.Option("--data-dir", help="StackOS data dir for this bridge session."),
    ] = None,
    state_dir: Annotated[
        Path | None,
        typer.Option("--state-dir", help="StackOS state dir for this bridge session."),
    ] = None,
    runtime: Annotated[
        str,
        typer.Option("--runtime", help="Agent host runtime label for workspace sessions."),
    ] = "codex",
    workspace_root: Annotated[
        Path | None,
        typer.Option(
            "--workspace-root",
            help="Explicit directory to use as this bridge session's StackOS workspace.",
        ),
    ] = None,
) -> None:
    """Bridge plugin stdio MCP traffic to the singleton HTTP daemon.

    The plugin runs this command from the website repo, but all state and
    credentials stay in the daemon. The bridge reads the daemon token from
    the user's StackOS state dir rather than from project files.
    """
    bridge_started_at = started_at = time.monotonic()
    _bridge_attempt_id = _sym("bridge_attempt_id")
    _BridgeLifecycle = _sym("BridgeLifecycle")
    _AgentBridgeProxy = _sym("AgentBridgeProxy")
    _emit_bridge_diagnostic = _sym("emit_bridge_diagnostic")
    _emit_bridge_startup_completed = _sym("emit_bridge_startup_completed")
    _bounded_stdio_response = _sym("bounded_stdio_response")
    _bridge_error = _sym("bridge_error")
    _bridge_failure_response = _sym("bridge_failure_response")
    attempt_id = _bridge_attempt_id(os.environ.get("STACKOS_BRIDGE_ATTEMPT_ID"))
    import httpx

    if data_dir is not None:
        os.environ["STACKOS_DATA_DIR"] = str(data_dir)
    if state_dir is not None:
        os.environ["STACKOS_STATE_DIR"] = str(state_dir)
    lifecycle = _BridgeLifecycle(attempt_id, bridge_started_at)
    phase = "configuration"
    diagnostic_log_path: Path | None = None
    try:
        settings = get_settings()
        diagnostic_log_path = settings.bridge_log_path
        lifecycle.log_path = diagnostic_log_path
        lifecycle.stage(phase)
        phase = "state_setup"
        lifecycle.stage(phase)
        started_at = time.monotonic()
        settings.ensure_dirs()
        bridge_host = host or settings.host
        bridge_port = port or settings.port
        url = f"http://{bridge_host}:{bridge_port}/mcp"
        phase = "token_read"
        lifecycle.stage(phase)
        started_at = time.monotonic()
        token = settings.token_path.read_text(encoding="utf-8").strip()
        phase = "workspace_hints"
        lifecycle.stage(phase)
        started_at = time.monotonic()
        workspace_hints = _mcp_bridge_workspace_hints(Path.cwd(), workspace_root=workspace_root)
        proxy = _AgentBridgeProxy(
            url=url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            runtime=runtime or "codex",
            client_session_id=f"stackos-bridge:{attempt_id}",
            startup_timeout_seconds=settings.bridge_startup_timeout_seconds,
            diagnostic_log_path=diagnostic_log_path,
            attempt_id=attempt_id,
            **workspace_hints,
        )
    except Exception as exc:
        _emit_bridge_diagnostic(
            phase=phase,
            started_at=started_at,
            original=exc,
            log_path=diagnostic_log_path,
            attempt_id=attempt_id,
            bridge_started_at=bridge_started_at,
        )
        code = 7 if phase == "token_read" and isinstance(exc, FileNotFoundError) else 1
        raise typer.Exit(code=code) from None

    autostart_attempted = False
    startup_completed = False
    phase = "client"
    lifecycle.stage(phase)
    started_at = time.monotonic()
    try:
        # Tool responses can be long-running; connection and startup/control
        # requests still get a finite network inactivity timeout.
        with httpx.Client(
            timeout=httpx.Timeout(
                None,
                connect=settings.bridge_startup_timeout_seconds,
                pool=settings.bridge_startup_timeout_seconds,
            )
        ) as client:
            input_lines = iter(sys.stdin)
            while True:
                phase = "request_read"
                lifecycle.stage(phase)
                started_at = time.monotonic()
                raw = next(input_lines, None)
                if raw is None:
                    lifecycle.stage("stdin_eof")
                    break
                line = raw.strip()
                if not line:
                    continue

                request_id: object = None
                has_request_id = False
                try:
                    payload = json.loads(line)
                    if isinstance(payload, dict):
                        request_id = payload.get("id")
                        has_request_id = "id" in payload
                except json.JSONDecodeError as exc:
                    _emit_bridge_diagnostic(
                        phase="request",
                        started_at=time.monotonic(),
                        original=exc,
                        log_path=diagnostic_log_path,
                        attempt_id=attempt_id,
                        bridge_started_at=bridge_started_at,
                    )
                    phase = "response_write"
                    started_at = time.monotonic()
                    sys.stdout.write(
                        _bounded_stdio_response(
                            _bridge_error(None, -32700, f"Parse error: {exc.msg}"),
                            request_payload={},
                        )
                        + "\n"
                    )
                    sys.stdout.flush()
                    continue

                initialize_started_at = started_at = time.monotonic()
                method = payload.get("method") if isinstance(payload, dict) else None
                phase = "initialize" if method == "initialize" else "request"
                lifecycle.stage(phase)
                try:
                    out = proxy.handle(client, payload=payload, line=line, request_id=request_id)
                except Exception as original_exc:
                    retry_failure = None
                    recovery_failure = None
                    autostart = "skipped"
                    recovered = False
                    # Port liveness after an error does not prove the request
                    # was never applied. Only these single-request, nonmutating
                    # methods can replay after a connection-establishment error.
                    if (
                        isinstance(method, str)
                        and method in {"initialize", "ping"}
                        and has_request_id
                        and isinstance(original_exc, (httpx.ConnectError, httpx.ConnectTimeout))
                        and not autostart_attempted
                        and daemon_processes._is_loopback_host(bridge_host)
                    ):
                        try:
                            if not daemon_processes._tcp_can_connect(
                                bridge_host, bridge_port, timeout=0.25
                            ):
                                autostart_attempted = True
                                ok, _message = _autostart_bridge_daemon(
                                    settings, bridge_host, bridge_port
                                )
                                autostart = "succeeded" if ok else "failed"
                                if ok:
                                    try:
                                        out = proxy.handle(
                                            client,
                                            payload=payload,
                                            line=line,
                                            request_id=request_id,
                                        )
                                    except Exception as retry_exc:
                                        retry_failure = retry_exc
                                    else:
                                        recovered = True
                        except Exception as recovery_exc:
                            recovery_failure = recovery_exc
                            autostart = "error"
                    diagnostic = _emit_bridge_diagnostic(
                        phase=phase,
                        started_at=started_at,
                        original=original_exc,
                        retry=retry_failure,
                        recovery=recovery_failure,
                        autostart=autostart,
                        outcome="recovered" if recovered else "failed",
                        log_path=diagnostic_log_path,
                        attempt_id=attempt_id,
                        bridge_started_at=bridge_started_at,
                    )
                    if not recovered:
                        if not has_request_id:
                            continue
                        out = _bridge_failure_response(request_id, diagnostic)

                if out:
                    out = _bounded_stdio_response(
                        out,
                        request_payload=payload,
                        runtime=runtime,
                        tool_catalog=getattr(proxy, "tool_catalog", None),
                    )
                    phase = "response_write"
                    lifecycle.stage(phase)
                    started_at = time.monotonic()
                    sys.stdout.write(out)
                    if not out.endswith("\n"):
                        sys.stdout.write("\n")
                    sys.stdout.flush()
                    if (
                        method == "initialize"
                        and has_request_id
                        and not startup_completed
                        and "result" in json.loads(out)
                    ):
                        _emit_bridge_startup_completed(
                            bridge_started_at=bridge_started_at,
                            initialize_started_at=initialize_started_at,
                            response_write_started_at=started_at,
                            log_path=diagnostic_log_path,
                            attempt_id=attempt_id,
                        )
                        startup_completed = True
            phase = "client"
            started_at = time.monotonic()
    except Exception as exc:
        _emit_bridge_diagnostic(
            phase=phase,
            started_at=started_at,
            original=exc,
            log_path=diagnostic_log_path,
            attempt_id=attempt_id,
            bridge_started_at=bridge_started_at,
        )
        raise typer.Exit(code=1) from None
    finally:
        lifecycle.stage("cleanup_reached")
