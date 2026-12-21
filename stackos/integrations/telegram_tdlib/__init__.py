"""Private TDLib runtime primitives used by the Telegram integration owner."""

from __future__ import annotations

from importlib import import_module
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from stackos.integrations.telegram_tdlib.runtime import (
        TDLIB_SOURCE_COMMIT,
        TelegramTdlibRuntime,
        TelegramTdlibRuntimeError,
        load_managed_tdlib,
        tdlib_library_path,
        tdlib_runtime_root,
        verify_tdlib_runtime,
    )
    from stackos.integrations.telegram_tdlib.service import (
        TelegramTdlibMessageReceiptTimeout,
        TelegramTdlibService,
        TelegramTdlibServiceError,
    )
    from stackos.integrations.telegram_tdlib.sessions import (
        TelegramTdlibSessionRegistration,
        TelegramTdlibSessionRegistry,
    )

_LAZY_EXPORTS: dict[str, str] = {
    "TDLIB_SOURCE_COMMIT": "stackos.integrations.telegram_tdlib.runtime",
    "TelegramTdlibRuntime": "stackos.integrations.telegram_tdlib.runtime",
    "TelegramTdlibRuntimeError": "stackos.integrations.telegram_tdlib.runtime",
    "load_managed_tdlib": "stackos.integrations.telegram_tdlib.runtime",
    "tdlib_library_path": "stackos.integrations.telegram_tdlib.runtime",
    "tdlib_runtime_root": "stackos.integrations.telegram_tdlib.runtime",
    "verify_tdlib_runtime": "stackos.integrations.telegram_tdlib.runtime",
    "TelegramTdlibMessageReceiptTimeout": "stackos.integrations.telegram_tdlib.service",
    "TelegramTdlibService": "stackos.integrations.telegram_tdlib.service",
    "TelegramTdlibServiceError": "stackos.integrations.telegram_tdlib.service",
    "TelegramTdlibSessionRegistration": "stackos.integrations.telegram_tdlib.sessions",
    "TelegramTdlibSessionRegistry": "stackos.integrations.telegram_tdlib.sessions",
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
    "TDLIB_SOURCE_COMMIT",
    "TelegramTdlibMessageReceiptTimeout",
    "TelegramTdlibRuntime",
    "TelegramTdlibRuntimeError",
    "TelegramTdlibService",
    "TelegramTdlibServiceError",
    "TelegramTdlibSessionRegistration",
    "TelegramTdlibSessionRegistry",
    "load_managed_tdlib",
    "tdlib_library_path",
    "tdlib_runtime_root",
    "verify_tdlib_runtime",
]
