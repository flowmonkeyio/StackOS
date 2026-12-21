"""Generic local encrypted backup and inert-recovery lifecycle services."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

from .models import BackupError, BackupPolicy, BackupTarget

if TYPE_CHECKING:
    from .recovery import restore_backup
    from .service import (
        backup_status,
        create_backup,
        generate_recovery_key,
        load_policy,
        run_due_backup,
        save_policy,
        update_policy,
    )

_LAZY_EXPORTS: dict[str, str] = {
    "restore_backup": "stackos.backups.recovery",
    "backup_status": "stackos.backups.service",
    "create_backup": "stackos.backups.service",
    "generate_recovery_key": "stackos.backups.service",
    "load_policy": "stackos.backups.service",
    "run_due_backup": "stackos.backups.service",
    "save_policy": "stackos.backups.service",
    "update_policy": "stackos.backups.service",
}


def __getattr__(name: str) -> Any:
    try:
        module_name = _LAZY_EXPORTS[name]
    except KeyError as exc:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}") from exc
    value = getattr(import_module(module_name), name)
    globals()[name] = value
    return value


__all__ = [
    "BackupError",
    "BackupPolicy",
    "BackupTarget",
    "backup_status",
    "create_backup",
    "generate_recovery_key",
    "load_policy",
    "restore_backup",
    "run_due_backup",
    "save_policy",
    "update_policy",
]
