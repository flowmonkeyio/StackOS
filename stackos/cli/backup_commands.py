"""Thin local backup/recovery adapters; private key input stays on this host."""

from __future__ import annotations

import json
import sys
from importlib import import_module
from pathlib import Path
from typing import Annotated, Any

import typer

from stackos.config import get_settings

from .app import app, backups_app

_LAZY_EXPORTS: dict[str, tuple[str, str | None]] = {
    "ValidationError": ("pydantic", "ValidationError"),
    "backups": ("stackos.backups", None),
    "service": ("stackos.backups.service", None),
}


def __getattr__(name: str) -> Any:
    try:
        module_name, attr_name = _LAZY_EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc
    module = import_module(module_name)
    value = module if attr_name is None else getattr(module, attr_name)
    globals()[name] = value
    return value


def _backups() -> Any:
    return sys.modules[__name__].backups


def _service() -> Any:
    return sys.modules[__name__].service


def _validation_error() -> Any:
    return sys.modules[__name__].ValidationError


def _emit(value: dict[str, Any]) -> None:
    typer.echo(json.dumps(value, indent=2, default=str))


def _fail(exc: Exception) -> None:
    if isinstance(exc, _backups().BackupError):
        typer.echo(f"backup: {exc.code}: {exc.message}", err=True)
        typer.echo(exc.next_action, err=True)
    else:
        typer.echo("backup: invalid or inaccessible local backup configuration.", err=True)
        typer.echo("Check the paths, policy limits, and X25519 public key file.", err=True)
    raise typer.Exit(code=1)


def _public_key(path: Path) -> str:
    # Only public PEM travels through this adapter. The service validates type.
    if path.stat().st_size > 4096:
        raise ValueError("public key file is too large")
    return path.read_text(encoding="utf-8")


@app.command()
def backup(
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="New encrypted archive path.")
    ] = None,
    public_key_file: Annotated[
        Path | None, typer.Option("--public-key-file", help="Recipient X25519 public PEM.")
    ] = None,
) -> None:
    """Encrypt StackOS state and every explicitly enrolled external folder."""
    backups_mod = _backups()
    try:
        _emit(
            backups_mod.create_backup(
                get_settings(),
                output=output,
                recipient_public_key=_public_key(public_key_file) if public_key_file else None,
            )
        )
    except (backups_mod.BackupError, OSError, ValueError) as exc:
        _fail(exc)


@backups_app.command("keygen")
def keygen(
    private_key_file: Annotated[Path, typer.Option(help="New independent private PEM path.")],
    public_key_file: Annotated[Path, typer.Option(help="New recipient public PEM path.")],
    first_time: Annotated[
        bool, typer.Option(help="Refuse any existing recovery recipient.")
    ] = False,
    destination: Annotated[Path | None, typer.Option(help="Planned backup destination.")] = None,
    protected_path: Annotated[
        list[Path] | None,
        typer.Option(help="Reserve additional native key storage before writing."),
    ] = None,
) -> None:
    """Generate a recovery key pair; store the private file separately/off-device."""
    backups_mod = _backups()
    try:
        _emit(
            backups_mod.generate_recovery_key(
                get_settings(),
                private_key_file,
                public_key_file,
                first_time=first_time,
                destination=destination,
                protected_paths=protected_path or [],
            )
        )
    except (backups_mod.BackupError, OSError, ValueError) as exc:
        _fail(exc)


@backups_app.command("custody")
def custody(
    protected_path: Annotated[
        list[Path], typer.Option(help="Private key file or native custody directory.")
    ],
    reserve: Annotated[
        bool, typer.Option(help="Persist exclusions before native key storage writes.")
    ] = False,
    first_time: Annotated[
        bool, typer.Option(help="Refuse any existing recovery recipient.")
    ] = False,
    destination: Annotated[Path | None, typer.Option()] = None,
    expected_recipient: Annotated[
        str | None, typer.Option(help="Expected recipient fingerprint.")
    ] = None,
) -> None:
    """Check custody without writes, or reserve it durably with --reserve."""
    backups_mod = _backups()
    try:
        _emit(
            _service().recovery_key_custody(
                get_settings(),
                protected_path,
                reserve=reserve,
                first_time=first_time,
                destination=destination,
                expected_recipient=expected_recipient,
            )
        )
    except (backups_mod.BackupError, OSError, ValueError) as exc:
        _fail(exc)


@backups_app.command("initialize")
def initialize(
    public_key_file: Annotated[Path, typer.Option(help="Generated recipient public PEM.")],
    private_key_file: Annotated[Path, typer.Option(help="Saved portable recovery PEM.")],
    protected_key_file: Annotated[
        Path, typer.Option(help="Durable native protected recovery copy.")
    ],
    destination: Annotated[Path | None, typer.Option()] = None,
) -> None:
    """Enable a first-time setup while preserving existing targets and schedule choices."""
    backups_mod = _backups()
    try:
        settings = get_settings()
        _service().initialize_backups(
            settings,
            _public_key(public_key_file),
            private_key_path=private_key_file,
            protected_key_path=protected_key_file,
            destination=destination,
        )
        _emit(backups_mod.backup_status(settings))
    except (backups_mod.BackupError, OSError, ValueError) as exc:
        _fail(exc)


@backups_app.command("export")
def export_archive(
    output: Annotated[Path, typer.Option(help="New copy of the last verified archive.")],
) -> None:
    """Export the latest successful backup after verifying its saved checksum and size."""
    backups_mod = _backups()
    try:
        _emit(_service().export_latest_backup(get_settings(), output))
    except (backups_mod.BackupError, OSError, ValueError) as exc:
        _fail(exc)


@backups_app.command("export-key")
def export_key(
    private_key_file: Annotated[
        Path, typer.Option(help="Existing matching recovery PEM on this host.")
    ],
    output: Annotated[Path, typer.Option(help="New portable recovery PEM copy.")],
    expected_recipient: Annotated[
        str | None, typer.Option(help="Expected recipient fingerprint.")
    ] = None,
) -> None:
    """Export the configured recovery key without regenerating or rotating it."""
    backups_mod = _backups()
    try:
        _emit(
            _service().export_recovery_key(
                get_settings(), private_key_file, output, expected_recipient=expected_recipient
            )
        )
    except (backups_mod.BackupError, OSError, ValueError) as exc:
        _fail(exc)


@backups_app.command("configure")
def configure(
    enabled: Annotated[bool | None, typer.Option("--enabled/--disabled")] = None,
    public_key_file: Annotated[Path | None, typer.Option()] = None,
    destination: Annotated[Path | None, typer.Option()] = None,
    interval_hours: Annotated[int | None, typer.Option(min=1, max=168)] = None,
    keep_last: Annotated[int | None, typer.Option(min=1, max=365)] = None,
    target_id: Annotated[
        str | None, typer.Option(help="Stable external-folder ID to add/update.")
    ] = None,
    target_path: Annotated[
        Path | None, typer.Option(help="Entire external folder to include.")
    ] = None,
    target_label: Annotated[str | None, typer.Option()] = None,
    target_lock: Annotated[
        Path | None, typer.Option(help="Existing persistent writer lock.")
    ] = None,
) -> None:
    """Patch local policy. Automatic backups remain off until --enabled."""
    backups_mod = _backups()
    try:
        settings = get_settings()
        fields: dict[str, Any] = {}
        target = None
        for name, value in (
            ("enabled", enabled),
            ("destination", destination),
            ("interval_hours", interval_hours),
            ("keep_last", keep_last),
        ):
            if value is not None:
                fields[name] = value
        if public_key_file is not None:
            fields["recipient_public_key"] = _public_key(public_key_file)
        if any(value is not None for value in (target_id, target_path, target_label, target_lock)):
            if target_id is None or target_path is None:
                raise ValueError("target-id and target-path are required together")
            target = backups_mod.BackupTarget(
                id=target_id,
                label=target_label or target_id,
                path=target_path,
                lock_file=target_lock,
            )
        backups_mod.update_policy(settings, fields, upsert_target=target)
        _emit(backups_mod.backup_status(settings))
    except (backups_mod.BackupError, OSError, ValueError, _validation_error()) as exc:
        _fail(exc)


@backups_app.command("status")
def status() -> None:
    """Show safe coverage, opt-in state, and the latest backup outcomes."""
    backups_mod = _backups()
    try:
        _emit(backups_mod.backup_status(get_settings()))
    except (backups_mod.BackupError, OSError, ValueError) as exc:
        _fail(exc)


@app.command()
def restore(
    file: Annotated[Path, typer.Argument(help="Encrypted StackOS archive.")],
    private_key_file: Annotated[Path, typer.Option(help="Recovery private PEM file on this host.")],
    output_dir: Annotated[
        Path, typer.Option(help="New, inert recovery directory; never live state.")
    ],
) -> None:
    """Authenticate and verify a backup into a new directory without activating it."""
    backups_mod = _backups()
    try:
        _emit(backups_mod.restore_backup(get_settings(), file, private_key_file, output_dir))
    except (backups_mod.BackupError, OSError, ValueError) as exc:
        _fail(exc)
