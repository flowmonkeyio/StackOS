"""Compatibility re-export for ``stackos.local_runtime.server_session``.

The canonical implementation lives in ``stackos.local_runtime.server_session``
so ``local_runtime`` no longer depends on ``stackos.cli``. At runtime this
module aliases itself in ``sys.modules`` to the canonical module so existing
monkeypatches against ``stackos.cli.server_session`` transparently target the
canonical symbols.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import stackos.local_runtime.server_session as _impl
from stackos.local_runtime.server_session import (
    ABORT_REQUEST_TIMEOUT,
    ARTIFACT_FILE_PATH_RE,
    BOARD_OPERATION_NAMES,
    CONTENT_PATH,
    DATA_REQUEST_TIMEOUT,
    FILE_REQUEST_TIMEOUT,
    MAX_ARTIFACT_FILE_BYTES,
    RUN_PLAN_ABORT_PATH,
    SCHEDULE_PATHS,
    TRACKER_REJECT_TASK_PATH,
    WORK_OPERATION_PATHS,
    DownloadedFile,
    NativeSession,
    ServerSession,
    SessionFailure,
    catalogue_content_arguments,
    catalogue_schedule_arguments,
    catalogue_schedule_spec,
    catalogue_work_arguments,
    catalogue_work_operation_arguments,
    parse_catalogue_artifact_file_path,
)

__all__ = [
    "ABORT_REQUEST_TIMEOUT",
    "ARTIFACT_FILE_PATH_RE",
    "BOARD_OPERATION_NAMES",
    "CONTENT_PATH",
    "DATA_REQUEST_TIMEOUT",
    "FILE_REQUEST_TIMEOUT",
    "MAX_ARTIFACT_FILE_BYTES",
    "RUN_PLAN_ABORT_PATH",
    "SCHEDULE_PATHS",
    "TRACKER_REJECT_TASK_PATH",
    "WORK_OPERATION_PATHS",
    "DownloadedFile",
    "NativeSession",
    "ServerSession",
    "SessionFailure",
    "catalogue_content_arguments",
    "catalogue_schedule_arguments",
    "catalogue_schedule_spec",
    "catalogue_work_arguments",
    "catalogue_work_operation_arguments",
    "parse_catalogue_artifact_file_path",
]

if not TYPE_CHECKING:
    sys.modules[__name__] = _impl
