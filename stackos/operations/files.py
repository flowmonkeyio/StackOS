"""Explicit downloads and uploads of files owned by Artifact and ActionCall rows."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationInfo, field_validator

from stackos.api.files import FileUploadOut
from stackos.artifacts.files import (
    resolve_file,
    validate_upload_json_object,
    validate_upload_mime_type,
)
from stackos.mcp.context import MCPContext, context_target
from stackos.mcp.contract import MCPInput, WriteEnvelope
from stackos.mcp.streaming import ProgressEmitter
from stackos.operations._helpers import operation_spec
from stackos.operations.access_policy import ServerAccessPolicy
from stackos.operations.spec import OperationExample, OperationResponsePolicy, OperationSpec
from stackos.repositories.base import ValidationError

_MAX_DB_INT32 = 2**31 - 1


class ArtifactDownloadInput(MCPInput):
    project_id: int
    artifact_id: int = Field(gt=0)
    destination_path: str | None = Field(
        default=None,
        description=(
            "Optional absolute NEW local file path. The native MCP bridge writes it; "
            "the server never does. Omit for an authenticated download URI."
        ),
    )


class ActionOutputDownloadInput(MCPInput):
    project_id: int
    action_call_id: int = Field(gt=0)
    destination_path: str | None = Field(
        default=None,
        description="Optional absolute NEW local file path, written only by the native MCP bridge.",
    )


class ArtifactUploadInput(MCPInput):
    project_id: int = Field(gt=0, le=_MAX_DB_INT32)
    source_path: str | None = Field(
        default=None,
        description=(
            "Absolute path to an existing regular local file. Read only by the local "
            "native MCP bridge; the server never opens client filesystem paths."
        ),
    )
    kind: str = Field(default="file", min_length=1, max_length=80)
    name: str | None = Field(default=None, max_length=300)
    mime_type: str | None = Field(default=None, max_length=160)
    status: Literal["draft", "approved", "superseded", "archived"] = "draft"
    plugin_slug: str | None = None
    resource_record_id: int | None = Field(default=None, gt=0, le=_MAX_DB_INT32)
    metadata_json: dict[str, Any] | None = None
    provenance_json: dict[str, Any] | None = None
    expected_bytes: int | None = Field(default=None, ge=0, le=_MAX_DB_INT32)
    expected_sha256: str | None = Field(default=None, min_length=64, max_length=64)

    @field_validator("mime_type")
    @classmethod
    def _validate_mime_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return validate_upload_mime_type(value)
        except ValidationError as exc:
            raise ValueError(exc.detail) from None

    @field_validator("metadata_json", "provenance_json")
    @classmethod
    def _validate_json_fields(
        cls, value: dict[str, Any] | None, info: ValidationInfo
    ) -> dict[str, Any] | None:
        if value is None:
            return None
        try:
            return validate_upload_json_object(value, field=info.field_name or "json")
        except ValidationError as exc:
            raise ValueError(exc.detail) from None

    @field_validator("run_token")
    @classmethod
    def _reject_blank_run_token(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("run_token must be a non-empty string")
        return value

    @field_validator("idempotency_key")
    @classmethod
    def _validate_idempotency_key(cls, value: str | None) -> str | None:
        if value is not None and (not value.strip() or len(value) > 120):
            raise ValueError("idempotency_key must be a non-empty string of at most 120 characters")
        return value


class FileDownloadOut(BaseModel):
    """Authenticated download descriptor for one managed file."""

    project_id: int
    download_uri: str
    filename: str
    content_type: str
    bytes: int
    sha256: str
    local_path: str | None = None


async def download(
    inp: ArtifactDownloadInput | ActionOutputDownloadInput,
    ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> dict[str, Any]:
    if inp.destination_path is not None:
        raise ValidationError(
            "destination_path requires the local native MCP bridge; "
            "omit it for an authenticated download URI"
        )
    return resolve_file(
        context_target(ctx),
        ctx.extras["settings"],
        project_id=inp.project_id,
        source="artifact" if isinstance(inp, ArtifactDownloadInput) else "action-output",
        file_id=inp.artifact_id if isinstance(inp, ArtifactDownloadInput) else inp.action_call_id,
    ).descriptor()


async def upload(
    inp: ArtifactUploadInput,
    _ctx: MCPContext,
    _emitter: ProgressEmitter,
) -> WriteEnvelope[FileUploadOut]:
    upload_uri = f"/api/v1/projects/{inp.project_id}/files/upload"
    if inp.source_path is not None:
        raise ValidationError(
            "source_path requires the local native MCP bridge; the server never reads "
            f"client filesystem paths. Upload file bytes via POST {upload_uri} "
            "(multipart/form-data).",
            data={
                "upload_uri": upload_uri,
                "method": "POST",
                "content_type": "multipart/form-data",
            },
        )
    raise ValidationError(
        f"artifact.upload requires multipart/form-data bytes via POST {upload_uri} "
        "or source_path through the local native MCP bridge.",
        data={
            "upload_uri": upload_uri,
            "method": "POST",
            "content_type": "multipart/form-data",
        },
    )


def operation_specs() -> list[OperationSpec]:
    return [
        *[
            operation_spec(
                name=name,
                summary="Download one authorized managed file explicitly.",
                input_model=model,
                output_model=FileDownloadOut,
                handler=download,
                purpose=(
                    "Use the native MCP bridge with destination_path to get a real local file, "
                    "or omit it for an authenticated server download URI. "
                    "Never treat a server file path as local."
                ),
                grant_policy="direct-read",
                mutating=False,
                browser_safe=True,
                category="resources",
                response_policy=OperationResponsePolicy(
                    default_mode="raw",
                    allowed_modes=("raw",),
                    raw_only_reason=(
                        "Download identity, checksum and materialization outcome must remain "
                        "visible."
                    ),
                ),
                examples=(
                    OperationExample(
                        title="Explicit local download",
                        arguments={
                            "project_id": 1,
                            field: 1,
                            "destination_path": "/absolute/new-result.bin",
                        },
                    ),
                ),
                returns=(
                    "Authenticated relative download URI, exact byte size and SHA-256. "
                    "The native bridge adds local_path only after verifying the downloaded bytes. "
                    "Existing local files are never overwritten.",
                ),
                server_access=ServerAccessPolicy(mode="project_scoped", forbid_repo_root=True),
            )
            for name, model, field in (
                ("artifact.download", ArtifactDownloadInput, "artifact_id"),
                ("actionCall.download", ActionOutputDownloadInput, "action_call_id"),
            )
        ],
        operation_spec(
            name="artifact.upload",
            summary="Upload one local file into managed project artifact storage.",
            input_model=ArtifactUploadInput,
            output_model=WriteEnvelope[FileUploadOut],
            handler=upload,
            purpose=(
                "Use the native MCP bridge with source_path to upload an existing regular "
                "local file into managed project artifact storage, or POST multipart/form-data "
                "directly to /api/v1/projects/{project_id}/files/upload. The server never reads "
                "client filesystem paths."
            ),
            when_to_use=("You need to upload a local file as a durable managed project artifact.",),
            prerequisites=(
                "Workflow calls require a started run plan, one running step, and an explicit "
                "mcp_tool_grants entry for artifact.upload with run_token.",
                "Direct multipart uploads to /api/v1/projects/{project_id}/files/upload require "
                "a verified server owner session (Origin + CSRF) or standalone daemon-admin token.",
            ),
            grant_policy="run-plan-step-grant",
            mutating=True,
            browser_safe=False,
            secret_policy="no-secret-output",
            category="resources",
            idempotency_policy="handler",
            response_policy=OperationResponsePolicy(
                default_mode="raw",
                allowed_modes=("raw",),
                ack_safe=False,
                raw_only_reason=(
                    "Upload artifact identity, download URI, byte size, SHA-256, and "
                    "idempotency replay status must remain visible."
                ),
            ),
            examples=(
                OperationExample(
                    title="Upload a local file via the native MCP bridge",
                    arguments={
                        "project_id": 1,
                        "source_path": "/absolute/existing-file.pdf",
                        "kind": "document",
                        "idempotency_key": "upload-receipt-2026-01",
                    },
                ),
            ),
            returns=(
                "WriteEnvelope with artifact metadata, artifact_id, uri, authenticated "
                "download_uri, exact bytes, sha256, request_sha256, and replayed flag.",
            ),
            server_access=ServerAccessPolicy(mode="project_scoped", forbid_repo_root=True),
        ),
    ]
