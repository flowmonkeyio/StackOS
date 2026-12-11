"""structlog configuration for the daemon.

JSON output for the file sink (machine-grep friendly), pretty console output
when stderr is a TTY (developer ergonomics). Request, run and project IDs are
contextvars that run-plan/tool execution can set so downstream log lines
inherit them without explicit threading.
"""

from __future__ import annotations

import contextvars
import fcntl
import json
import logging
import os
import stat
import sys
import time
from io import TextIOWrapper
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, cast

import structlog

# Contextvars exposed to the rest of the codebase. Run execution binds these
# around work so everything logged inside inherits.
run_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("run_id", default=None)
project_id_var: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "project_id", default=None
)
request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id", default=None
)

_LOG_FILE_BYTES = 10 * 1024 * 1024  # 10 MB
_LOG_FILE_BACKUPS = 5

_configured = False


def _open_private_log(path: Path, *, nonblock: bool = True) -> int:
    flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW
    if nonblock:
        flags |= os.O_NONBLOCK
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise OSError("Log target must be a private regular file.")
        os.fchmod(fd, 0o600)
    except BaseException:
        os.close(fd)
        raise
    return fd


class _PrivateRotatingFileHandler(RotatingFileHandler):
    """RotatingFileHandler enforcing 0o600, O_NOFOLLOW, and private regular-file ownership."""

    def _open(self) -> TextIOWrapper:
        fd = _open_private_log(Path(self.baseFilename), nonblock=False)
        try:
            return cast(
                TextIOWrapper,
                os.fdopen(
                    fd,
                    self.mode,
                    encoding=self.encoding,
                    errors=self.errors,
                ),
            )
        except BaseException:
            os.close(fd)
            raise


def append_json_log(log_path: Path, event: dict[str, Any]) -> None:
    """Persist one pre-sanitized event with the shared 10 MiB / five-backup policy.

    Bridge processes cannot share the daemon's open RotatingFileHandler safely.
    A short interprocess lock serializes rotation and append; reopen each time
    so another process's rollover cannot strand writes in an old inode. Raise
    failures to the caller rather than logging raw exceptions or losing them.
    """
    data = (json.dumps(event, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")
    if len(data) > _LOG_FILE_BYTES:
        raise ValueError("Log event exceeds the retention bound.")
    log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_fd = _open_private_log(log_path.with_name(log_path.name + ".lock"))
    try:
        deadline = time.monotonic() + 0.25
        while True:
            try:
                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("Log lock unavailable.") from None
                time.sleep(0.01)
        fd = _open_private_log(log_path)
        try:
            if os.fstat(fd).st_size + len(data) > _LOG_FILE_BYTES:
                for index in range(_LOG_FILE_BACKUPS, 0, -1):
                    source = log_path if index == 1 else Path(f"{log_path}.{index - 1}")
                    if source.exists() or source.is_symlink():
                        source.replace(Path(f"{log_path}.{index}"))
                os.close(fd)
                fd = -1
                fd = _open_private_log(log_path)
            with os.fdopen(fd, "ab", closefd=False) as stream:
                stream.write(data)
                stream.flush()
                os.fsync(fd)
        finally:
            if fd >= 0:
                os.close(fd)
        directory_fd = os.open(log_path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    finally:
        os.close(lock_fd)


def _inject_contextvars(
    _logger: object,
    _name: str,
    event_dict: structlog.types.EventDict,
) -> structlog.types.EventDict:
    """Add request/trace, execution context, run and project correlation when active.

    Attaches nothing when invoked outside an active request or execution context.
    """
    ec_mod = sys.modules.get("stackos.execution_context")
    exec_ctx = ec_mod.execution_context_var.get() if ec_mod is not None else None
    mcp_mod = sys.modules.get("stackos.mcp.context")
    mcp_ctx = mcp_mod.mcp_context_var.get() if mcp_mod is not None else None
    if exec_ctx is None and mcp_ctx is not None:
        exec_ctx = getattr(mcp_ctx, "execution_context", None)

    rid = run_id_var.get()
    if rid is None and exec_ctx is not None and exec_ctx.run_id is not None:
        rid = str(exec_ctx.run_id)
    elif rid is None and mcp_ctx is not None and mcp_ctx.run_id is not None:
        rid = str(mcp_ctx.run_id)
    if rid is not None:
        event_dict.setdefault("run_id", rid)

    pid = project_id_var.get()
    if pid is None and exec_ctx is not None and exec_ctx.project_id is not None:
        pid = exec_ctx.project_id
    elif pid is None and mcp_ctx is not None and type(mcp_ctx.project_id) is int:
        pid = mcp_ctx.project_id
    if pid is not None:
        event_dict.setdefault("project_id", pid)

    request_id = request_id_var.get()
    trace_id: str | None = None
    if exec_ctx is not None:
        trace_id = exec_ctx.trace_id
    elif mcp_ctx is not None:
        trace_id = mcp_ctx.trace_id
    if request_id is None:
        request_id = trace_id
    if trace_id is None:
        trace_id = request_id
    if request_id is not None:
        event_dict["request_id"] = request_id
    if trace_id is not None:
        event_dict["trace_id"] = trace_id

    if exec_ctx is not None:
        actor = exec_ctx.actor
        event_dict.setdefault("actor_kind", actor.kind)
        if actor.environment_id is not None:
            event_dict.setdefault("environment_id", actor.environment_id)
        if actor.user_id is not None:
            event_dict.setdefault("user_id", actor.user_id)
        if actor.connection_id is not None:
            event_dict.setdefault("connection_id", actor.connection_id)
        if actor.webhook_provider is not None:
            event_dict.setdefault("webhook_provider", actor.webhook_provider)
        event_dict.setdefault("surface", exec_ctx.surface)
    elif mcp_ctx is not None:
        principal = getattr(mcp_ctx, "principal", None)
        if principal is not None:
            event_dict.setdefault("environment_id", principal.environment_id)
            event_dict.setdefault("user_id", principal.user_id)
        extras = getattr(mcp_ctx, "extras", None)
        surface = extras.get("surface") if isinstance(extras, dict) else None
        if isinstance(surface, str):
            event_dict.setdefault("surface", surface)

    return event_dict


def _sanitize_exception_info(
    _logger: object,
    _name: str,
    event_dict: structlog.types.EventDict,
) -> structlog.types.EventDict:
    """Strip raw tracebacks and exception text; preserve only bounded ``error_type``."""
    exc_info = event_dict.pop("exc_info", None)
    event_dict.pop("exception", None)
    event_dict.pop("stack", None)
    event_dict.pop("stack_info", None)

    if exc_info:
        exc: BaseException | None = None
        exc_type_name: str | None = None
        if isinstance(exc_info, BaseException):
            exc = exc_info
        elif isinstance(exc_info, tuple) and len(exc_info) >= 2:
            if isinstance(exc_info[1], BaseException):
                exc = exc_info[1]
            elif isinstance(exc_info[0], type) and issubclass(exc_info[0], BaseException):
                exc_type_name = exc_info[0].__name__
        elif exc_info is True:
            current_type, current_exc, _ = sys.exc_info()
            if isinstance(current_exc, BaseException):
                exc = current_exc
            elif isinstance(current_type, type) and issubclass(current_type, BaseException):
                exc_type_name = current_type.__name__
        if exc is not None:
            event_dict.setdefault("error_type", type(exc).__name__)
        elif exc_type_name is not None:
            event_dict.setdefault("error_type", exc_type_name)

    record = event_dict.get("_record")
    record_msg = getattr(record, "msg", None)
    if isinstance(record_msg, BaseException):
        exc_name = type(record_msg).__name__
        event_dict.setdefault("error_type", exc_name)
        event_dict["event"] = exc_name

    if isinstance(event_dict.get("event"), BaseException):
        exc_name = type(event_dict["event"]).__name__
        event_dict.setdefault("error_type", exc_name)
        event_dict["event"] = exc_name

    for key in list(event_dict.keys()):
        if key == "_record":
            continue
        value = event_dict[key]
        if isinstance(value, BaseException):
            exc_name = type(value).__name__
            event_dict.setdefault("error_type", exc_name)
            event_dict[key] = exc_name

    return event_dict


def configure_logging(*, log_path: Path, level: str = "INFO") -> None:
    """Configure structlog + stdlib logging once.

    Idempotent: re-invoking is a no-op so tests that build multiple apps in
    the same process do not stack handlers.
    """
    global _configured
    if _configured:
        return

    log_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    level_num = logging.getLevelNamesMapping().get(str(level).upper(), logging.INFO)

    foreign_pre_chain: list[structlog.types.Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _inject_contextvars,
    ]

    file_handler = _PrivateRotatingFileHandler(
        log_path,
        maxBytes=_LOG_FILE_BYTES,
        backupCount=_LOG_FILE_BACKUPS,
        encoding="utf-8",
    )
    # File renderer: pure single-line JSONL, no colours, no raw tracebacks.
    file_formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=foreign_pre_chain,
        processors=[
            _sanitize_exception_info,
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.JSONRenderer(sort_keys=True),
        ],
    )
    file_handler.setFormatter(file_formatter)

    handlers: list[logging.Handler] = [file_handler]
    if sys.stderr.isatty():
        console_handler = logging.StreamHandler(sys.stderr)
        console_formatter = structlog.stdlib.ProcessorFormatter(
            foreign_pre_chain=foreign_pre_chain,
            processors=[
                _sanitize_exception_info,
                structlog.stdlib.ProcessorFormatter.remove_processors_meta,
                structlog.dev.ConsoleRenderer(colors=True),
            ],
        )
        console_handler.setFormatter(console_formatter)
        handlers.append(console_handler)

    root = logging.getLogger()
    # Wipe pre-existing handlers — uvicorn's reloader can leave duplicates
    # across reloads.
    for h in list(root.handlers):
        root.removeHandler(h)
    for h in handlers:
        root.addHandler(h)
    root.setLevel(level_num)
    # Prevent httpx/httpcore from logging outbound URLs (which may carry query tokens/codes
    # or 1s runtime poll chatter) into the structured log sink at INFO/DEBUG.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("apscheduler").setLevel(logging.WARNING)
    # Route uvicorn error/lifecycle logs through root's ProcessorFormatter + sanitizer
    # and silence uvicorn.access so OAuth/callback query strings can never be logged.
    for uvicorn_name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(uvicorn_name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
    uvicorn_access = logging.getLogger("uvicorn.access")
    uvicorn_access.handlers.clear()
    uvicorn_access.propagate = False
    uvicorn_access.setLevel(logging.CRITICAL)

    structlog.configure(
        processors=[
            *foreign_pre_chain,
            _sanitize_exception_info,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level_num),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=False,
    )

    _configured = True


def get_logger(name: str | None = None) -> structlog.stdlib.BoundLogger:
    """Return a structlog bound logger; thin wrapper for import ergonomics."""
    return structlog.get_logger(name)
