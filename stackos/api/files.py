"""Managed project file download and upload REST routes."""

from __future__ import annotations

import time
from contextlib import suppress
from typing import Any, cast

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from stackos.api.deps import get_execution_context
from stackos.artifacts.files import (
    FileSource,
    UploadTooLargeError,
    resolve_file,
    safe_download_headers,
    sanitize_download_media_type,
    upload_project_file,
)
from stackos.execution_context import ExecutionContext, bind_execution_context
from stackos.logging import get_logger
from stackos.repositories.base import RepositoryError
from stackos.repositories.resources import ArtifactOut

router = APIRouter(prefix="/api/v1/projects/{project_id}/files", tags=["files"])


class FileUploadOut(BaseModel):
    """Concrete wire contract for a published project artifact upload."""

    artifact: ArtifactOut
    artifact_id: int
    project_id: int
    uri: str
    download_uri: str
    filename: str
    content_type: str
    bytes: int
    sha256: str
    idempotency_key: str | None = None
    request_sha256: str
    replayed: bool


class ProjectFileUploadEnvelopeOut(BaseModel):
    """Concrete OpenAPI envelope for ``POST /api/v1/projects/{project_id}/files/upload``."""

    data: FileUploadOut
    run_id: int | None = None
    project_id: int


@router.get("/{source}/{file_id}")
async def download_project_file(
    request: Request,
    project_id: int,
    source: FileSource,
    file_id: int,
    ctx: ExecutionContext = Depends(get_execution_context),
) -> FileResponse:
    started = time.perf_counter()
    file_log = get_logger("stackos.files")
    artifact_id = file_id if source == "artifact" else None
    scoped_ctx = ctx.with_scope(project_id=project_id)
    try:
        stored = resolve_file(
            scoped_ctx,
            request.app.state.settings,
            project_id=project_id,
            source=source,
            file_id=file_id,
        )
        size_bytes = stored.path.stat().st_size
    except Exception as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        file_log.warning(
            "files.download.rejected",
            project_id=project_id,
            source=source,
            record_id=file_id,
            artifact_id=artifact_id,
            size_bytes=None,
            duration_ms=duration_ms,
            error_type=type(exc).__name__,
        )
        if isinstance(exc, RepositoryError):
            with suppress(AttributeError, TypeError):
                cast(Any, exc)._operation_dispatch_logged = True
        raise
    bound_ctx = scoped_ctx.without_session()

    def _log_download_completed() -> None:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        with bind_execution_context(bound_ctx):
            file_log.info(
                "files.download.completed",
                project_id=project_id,
                source=source,
                record_id=file_id,
                artifact_id=artifact_id,
                size_bytes=size_bytes,
                duration_ms=elapsed_ms,
            )

    return FileResponse(
        stored.path,
        media_type=sanitize_download_media_type(stored.content_type),
        headers=safe_download_headers(filename=stored.path.name),
        background=BackgroundTask(_log_download_completed),
    )


@router.post(
    "/upload",
    response_model=ProjectFileUploadEnvelopeOut,
)
async def upload_project_file_route(
    request: Request,
    project_id: int,
    ctx: ExecutionContext = Depends(get_execution_context),
) -> JSONResponse:
    started = time.perf_counter()
    file_log = get_logger("stackos.files")
    scoped_ctx = ctx.with_scope(project_id=project_id)
    try:
        payload, replayed = await upload_project_file(
            request,
            session=scoped_ctx,
            settings=request.app.state.settings,
            project_id=project_id,
        )
    except UploadTooLargeError as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        file_log.warning(
            "files.upload.rejected",
            project_id=project_id,
            artifact_id=None,
            size_bytes=None,
            duration_ms=duration_ms,
            error_type=type(exc).__name__,
        )
        raise HTTPException(
            413,
            {"code": "payload_too_large", "detail": exc.detail, "max_bytes": exc.max_bytes},
        ) from None
    except Exception as exc:
        duration_ms = int((time.perf_counter() - started) * 1000)
        file_log.warning(
            "files.upload.rejected",
            project_id=project_id,
            artifact_id=None,
            size_bytes=None,
            duration_ms=duration_ms,
            error_type=type(exc).__name__,
        )
        if isinstance(exc, RepositoryError):
            with suppress(AttributeError, TypeError):
                cast(Any, exc)._operation_dispatch_logged = True
        raise
    duration_ms = int((time.perf_counter() - started) * 1000)
    artifact_data = payload.get("data") if isinstance(payload, dict) else None
    artifact_id = artifact_data.get("artifact_id") if isinstance(artifact_data, dict) else None
    size_bytes = artifact_data.get("bytes") if isinstance(artifact_data, dict) else None
    file_log.info(
        "files.upload.completed",
        project_id=project_id,
        artifact_id=artifact_id,
        size_bytes=size_bytes,
        replayed=replayed,
        duration_ms=duration_ms,
    )
    headers = {"Cache-Control": "no-store"}
    if replayed:
        headers["X-Idempotency-Replay"] = "true"
    return JSONResponse(status_code=200, content=payload, headers=headers)


__all__ = ["FileUploadOut", "ProjectFileUploadEnvelopeOut", "router"]
