"""Resolve existing managed files; references never grant filesystem access."""

from __future__ import annotations

import contextlib
import hashlib
import json
import math
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Any, Literal
from urllib.parse import unquote
from uuid import uuid4

from fastapi import HTTPException, Request
from python_multipart.exceptions import MultipartParseError
from python_multipart.multipart import MultipartParser, parse_options_header
from sqlmodel import Session

from stackos.artifacts import redact_secrets
from stackos.artifacts.download_headers import (
    _MIME_TYPE_RE,
    _has_control_chars,
)
from stackos.artifacts.download_headers import (
    UNSAFE_DOWNLOAD_CONTENT_TYPES as UNSAFE_DOWNLOAD_CONTENT_TYPES,
)
from stackos.artifacts.download_headers import (
    safe_download_headers as safe_download_headers,
)
from stackos.artifacts.download_headers import (
    sanitize_download_disposition as sanitize_download_disposition,
)
from stackos.artifacts.download_headers import (
    sanitize_download_media_type as sanitize_download_media_type,
)
from stackos.auth import check_server_origin
from stackos.config import Settings
from stackos.db.models import ActionCall, Artifact
from stackos.execution_context import ExecutionContext, resolve_session_and_context
from stackos.mcp.context import build_context
from stackos.mcp.errors import ToolNotGrantedError
from stackos.mcp.permissions import check_call_grant
from stackos.repositories.base import NotFoundError, ValidationError
from stackos.repositories.project_access import (
    authorize_project_refs,
    require_project,
    user_principal,
)
from stackos.repositories.projects import ProjectRepository
from stackos.repositories.resources import ArtifactRepository

FileSource = Literal["artifact", "action-output"]
PRIVATE_STAGING_ROOTS = frozenset({"imap-transfers", "stripe-invoice-transfers"})
MAX_UPLOAD_METADATA_BYTES = 64 * 1024
MAX_UPLOAD_PART_COUNT = 32
MAX_UPLOAD_HEADER_COUNT = 8
MAX_UPLOAD_HEADER_SIZE = 4096
MAX_UPLOAD_JSON_DEPTH = 32
_MAX_DB_INT32 = 2**31 - 1
_MAX_CONTENT_LENGTH_HEADER_LEN = 64
_MAX_CONTENT_LENGTH_DIGITS = 32
_MAX_MULTIPART_OVERHEAD_BYTES = 64 * 1024
_ALLOWED_UPLOAD_FIELDS = frozenset(
    {
        "kind",
        "name",
        "mime_type",
        "status",
        "plugin_slug",
        "resource_record_id",
        "metadata_json",
        "provenance_json",
        "expected_bytes",
        "expected_sha256",
        "idempotency_key",
        "run_token",
    }
)
_SAFE_EXTENSION_RE = re.compile(r"[A-Za-z0-9]{1,16}", re.ASCII)
_SHA256_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)


class UploadTooLargeError(Exception):
    """Raised when streamed file bytes or upload metadata exceed the configured cap."""

    def __init__(self, detail: str, *, max_bytes: int) -> None:
        super().__init__(detail)
        self.detail = detail
        self.max_bytes = max_bytes


def generated_output_path(
    root: Path,
    relative: Path,
    *,
    session: Session | ExecutionContext | None,
    project_id: int,
) -> Path:
    """Give existing writers the same private namespace their readers require."""
    # Online project identity is durable, including in an internal background
    # producer session. A present user principal is still checked by require_project.
    project = require_project(session, project_id) if session is not None else None
    online = project is not None and project.environment_id is not None
    if online:
        relative = Path("projects") / str(project_id) / relative
    return generated_file_path(
        root,
        "/generated-assets/" + relative.as_posix(),
        project_id=project_id if online else None,
    )


def generated_file_path(root: Path, uri: str, *, project_id: int | None = None) -> Path:
    """Reject aliases and staging before opening; online paths are project-namespaced.

    A caller-created Artifact row cannot adopt another project's file or an
    arbitrary server file. Legacy standalone paths retain local compatibility.
    """
    prefix = "/generated-assets/"
    if not uri.startswith(prefix):
        raise ValidationError("file is not managed by StackOS; use its owning local tool")
    relative = uri[len(prefix) :]
    parts = relative.split("/")
    if (
        not relative
        or any(p in {"", ".", ".."} for p in parts)
        or any(p.casefold() in PRIVATE_STAGING_ROOTS for p in parts)
        or any(c in relative for c in ("%", "\\", "\x00", "?", "#"))
    ):
        raise ValidationError("file reference is not an allowed generated asset")
    if project_id is not None and not (
        parts[:2] == ["projects", str(project_id)]
        or parts[:2] == ["action-outputs", f"project-{project_id}"]
    ):
        raise NotFoundError("project file not found")
    root = root.resolve()
    path = root.joinpath(*parts)
    # No filesystem alias may substitute another project's file or private staging.
    if any(parent.is_symlink() for parent in (path, *path.parents) if parent != root):
        raise ValidationError("file aliases are not downloadable")
    try:
        path.resolve().relative_to(root)
    except ValueError:
        raise ValidationError("artifact path escaped generated assets") from None
    return path


@dataclass(frozen=True)
class StoredFile:
    path: Path
    project_id: int
    source: FileSource
    file_id: int
    content_type: str

    def descriptor(self) -> dict[str, Any]:
        digest = hashlib.sha256()
        size = 0
        with self.path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                size += len(chunk)
                digest.update(chunk)
        return {
            "project_id": self.project_id,
            "download_uri": (
                f"/api/v1/projects/{self.project_id}/files/{self.source}/{self.file_id}"
            ),
            "filename": self.path.name,
            "content_type": self.content_type,
            "bytes": size,
            "sha256": digest.hexdigest(),
        }


def resolve_file(
    session_or_ctx: Session | ExecutionContext,
    settings: Settings,
    *,
    project_id: int,
    source: FileSource,
    file_id: int,
) -> StoredFile:
    session, ctx = resolve_session_and_context(session_or_ctx)
    target: Session | ExecutionContext = ctx if ctx is not None else session
    require_project(target, project_id)
    if source == "artifact":
        artifact = ArtifactRepository(target).get(file_id)
        if artifact.project_id != project_id:
            raise NotFoundError("project file not found")
        uri = artifact.uri
        row = session.get(Artifact, file_id)
        assert row is not None  # The repository just authorized this persisted row.
        metadata = row.metadata_json or {}
        content_type = artifact.mime_type or "application/octet-stream"
    else:
        call = session.get(ActionCall, file_id)
        if call is None or call.project_id != project_id:
            raise NotFoundError("project file not found")
        response = call.response_json or {}
        pointer = response.get("file")
        if response.get("output_mode") != "file" or not isinstance(pointer, dict):
            raise NotFoundError("action output file not found")
        metadata = pointer
        output_uri = metadata.get("uri")
        if not isinstance(output_uri, str):
            # Standalone legacy output pointers may have a local path. Never
            # open custom output-policy directories through the server API.
            raw_path = metadata.get("path")
            if not isinstance(raw_path, str):
                raise ValidationError("output is local-only and cannot be downloaded")
            try:
                relative = Path(raw_path).relative_to(settings.generated_assets_dir.resolve())
            except (TypeError, ValueError):
                raise ValidationError("output is local-only and cannot be downloaded") from None
            output_uri = "/generated-assets/" + relative.as_posix()
        uri = output_uri
        content_type = "application/json"
    path = generated_file_path(
        settings.generated_assets_dir,
        uri,
        project_id=project_id if settings.process_role == "server" else None,
    )
    metadata_path = metadata.get("absolute_path") or metadata.get("path")
    if isinstance(metadata_path, str) and Path(metadata_path).resolve() != path:
        raise ValidationError("file metadata path does not match generated asset URI")
    if not path.is_file():
        raise NotFoundError("project file not found")
    return StoredFile(path, project_id, source, file_id, content_type)


def sanitize_upload_filename(raw_filename: str | None) -> tuple[str | None, str]:
    """Return ``(safe_display_name, safe_extension)`` free of traversal or control chars."""
    if raw_filename is None:
        return None, ""
    if "\x00" in raw_filename:
        raise ValidationError("upload filename must not contain NUL bytes")
    basename = raw_filename.replace("\\", "/").split("/")[-1]
    cleaned = "".join(ch for ch in basename if ord(ch) >= 32 and ord(ch) != 127).strip()
    if cleaned in {"", ".", ".."}:
        return None, ""
    safe_ext = ""
    if "." in cleaned:
        stem, _, raw_ext = cleaned.rpartition(".")
        if stem and _SAFE_EXTENSION_RE.fullmatch(raw_ext):
            safe_ext = "." + raw_ext.lower()
    return cleaned[:300], safe_ext


def _unlink_quietly(path: Path | None) -> None:
    if path is None:
        return
    with contextlib.suppress(FileNotFoundError):
        path.unlink()


def _prepare_uploads_dir(asset_root: Path, target_dir: Path) -> None:
    root = asset_root.resolve()
    try:
        relative = target_dir.relative_to(root)
    except ValueError:
        raise ValidationError("upload directory escaped generated assets") from None
    current = root
    for part in relative.parts:
        current = current / part
        if current.is_symlink():
            raise ValidationError("upload directory cannot traverse symlinks")
        if not current.exists():
            current.mkdir(mode=0o700)
            os.chmod(current, 0o700)
        elif not current.is_dir():
            raise ValidationError("upload directory path is not a directory")


def _parse_multipart_boundary(content_type: str) -> bytes:
    try:
        raw_ct = content_type.encode("latin-1", errors="strict")
    except UnicodeEncodeError:
        raise ValidationError("invalid Content-Type header") from None
    media_type, options = parse_options_header(raw_ct)
    if media_type.lower() != b"multipart/form-data":
        raise ValidationError("Content-Type must be multipart/form-data")
    boundary = options.get(b"boundary", b"").strip()
    if (
        not boundary
        or len(boundary) > 70
        or any(bad in boundary for bad in (b"\r", b"\n", b"\x00"))
    ):
        raise ValidationError("multipart Content-Type requires a valid boundary")
    return boundary


def _decode_disposition_filename(options: dict[bytes, bytes]) -> str | None:
    if b"filename" in options:
        return options[b"filename"].decode("utf-8", errors="replace")
    ext_value = options.get(b"filename*")
    if ext_value is None:
        return None
    decoded = ext_value.decode("latin-1", errors="replace")
    if "''" in decoded:
        charset, _, encoded = decoded.partition("''")
        encoding = charset.split("'", 1)[0].strip() or "utf-8"
        try:
            return unquote(encoded, encoding=encoding, errors="replace")
        except LookupError:
            return unquote(encoded, encoding="utf-8", errors="replace")
    return decoded


def validate_upload_mime_type(raw_mime: str) -> str:
    """Validate and normalize an explicit ASCII RFC 6838 type/subtype media type."""
    if not isinstance(raw_mime, str):
        raise ValidationError("mime_type must be a valid ASCII media type")
    candidate = raw_mime.strip().lower()
    if (
        not candidate
        or len(candidate) > 160
        or not candidate.isascii()
        or _has_control_chars(candidate)
        or _MIME_TYPE_RE.fullmatch(candidate) is None
    ):
        raise ValidationError(
            "mime_type must be a valid ASCII type/subtype media type of at most 160 characters"
        )
    return candidate


def _sanitize_part_mime_type(raw_ct: bytes | None) -> str:
    if not raw_ct:
        return "application/octet-stream"
    media_type, _ = parse_options_header(raw_ct)
    candidate = media_type.decode("latin-1", errors="ignore").strip().lower()
    if candidate.isascii() and _MIME_TYPE_RE.fullmatch(candidate) and len(candidate) <= 160:
        return candidate
    return "application/octet-stream"


def _parse_non_negative_int(value: str, *, field: str, max_value: int = _MAX_DB_INT32) -> int:
    stripped = value.strip()
    if not stripped or not stripped.isascii() or not stripped.isdigit():
        raise ValidationError(f"{field} must be a non-negative integer")
    normalized = stripped.lstrip("0") or "0"
    if len(normalized) > len(str(max_value)):
        raise ValidationError(f"{field} is out of supported integer range")
    parsed = int(normalized)
    if parsed > max_value:
        raise ValidationError(f"{field} is out of supported integer range")
    return parsed


def _parse_positive_int(value: str, *, field: str, max_value: int = _MAX_DB_INT32) -> int:
    parsed = _parse_non_negative_int(value, field=field, max_value=max_value)
    if parsed <= 0:
        raise ValidationError(f"{field} must be a positive integer")
    return parsed


def _parse_content_length(value: str) -> int:
    """Parse an HTTP Content-Length header without database int4 field limits."""
    if len(value) > _MAX_CONTENT_LENGTH_HEADER_LEN:
        raise ValidationError("Content-Length header is too long")
    stripped = value.strip(" \t")
    if not stripped or not stripped.isascii() or not stripped.isdigit():
        raise ValidationError("Content-Length must be a non-negative integer")
    if len(stripped) > _MAX_CONTENT_LENGTH_DIGITS:
        raise ValidationError("Content-Length header is too long")
    return int(stripped)


def _reject_non_finite_json(token: str) -> Any:
    raise ValueError(f"non-finite JSON constant: {token}")


def _validate_utf8_text(value: str, *, field: str) -> None:
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValidationError(f"{field} must contain valid UTF-8 strings") from None


def validate_upload_json_object(value: Any, *, field: str) -> dict[str, Any]:
    """Validate JSON object depth, finite numbers, and UTF-8 serialization safety."""
    if not isinstance(value, dict):
        raise ValidationError(f"{field} must be a JSON object")
    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > MAX_UPLOAD_JSON_DEPTH:
            raise ValidationError(
                f"{field} exceeds maximum JSON nesting depth of {MAX_UPLOAD_JSON_DEPTH}"
            )
        if isinstance(current, dict):
            for key, child in current.items():
                if not isinstance(key, str):
                    raise ValidationError(f"{field} object keys must be strings")
                _validate_utf8_text(key, field=field)
                if isinstance(child, dict | list):
                    stack.append((child, depth + 1))
                elif child is None or isinstance(child, bool | int):
                    continue
                elif isinstance(child, float):
                    if not math.isfinite(child):
                        raise ValidationError(f"{field} must not contain non-finite numbers")
                elif isinstance(child, str):
                    _validate_utf8_text(child, field=field)
                else:
                    raise ValidationError(f"{field} must contain only JSON values")
        elif isinstance(current, list):
            for child in current:
                if isinstance(child, dict | list):
                    stack.append((child, depth + 1))
                elif child is None or isinstance(child, bool | int):
                    continue
                elif isinstance(child, float):
                    if not math.isfinite(child):
                        raise ValidationError(f"{field} must not contain non-finite numbers")
                elif isinstance(child, str):
                    _validate_utf8_text(child, field=field)
                else:
                    raise ValidationError(f"{field} must contain only JSON values")
    try:
        json.dumps(value, allow_nan=False, ensure_ascii=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError):
        raise ValidationError(f"{field} must be valid UTF-8 JSON") from None
    return value


def _parse_json_object(value: str, *, field: str) -> dict[str, Any]:
    try:
        parsed = json.loads(value, parse_constant=_reject_non_finite_json)
    except RecursionError:
        raise ValidationError(
            f"{field} exceeds maximum JSON nesting depth of {MAX_UPLOAD_JSON_DEPTH}"
        ) from None
    except ValueError:
        raise ValidationError(f"{field} must be valid JSON") from None
    return validate_upload_json_object(parsed, field=field)


def _authorize_upload_caller(
    request: Request,
    session_or_ctx: Session | ExecutionContext,
    settings: Settings,
    project_id: int,
) -> tuple[str, str]:
    session, ctx = resolve_session_and_context(session_or_ctx)
    target: Session | ExecutionContext = ctx if ctx is not None else session
    if type(project_id) is not int or project_id <= 0 or project_id > _MAX_DB_INT32:
        raise ValidationError("project_id must be a valid positive integer")
    auth_scope = getattr(request.state, "auth_scope", None)
    principal = getattr(request.state, "principal", None)
    runtime_conn_id = getattr(request.state, "local_runtime_connection_id", None)
    if runtime_conn_id is not None or auth_scope == "local-runtime":
        raise HTTPException(403, {"code": "runtime_scope_denied"})
    if settings.process_role == "server":
        check_server_origin(request, settings, required=True)
        session_principal = user_principal(target)
        if (
            auth_scope != "verified-user"
            or principal is None
            or session_principal != principal
            or principal.environment_id != settings.environment_id
            or runtime_conn_id is not None
        ):
            raise ToolNotGrantedError("server file upload requires a verified owner session")
        ProjectRepository(target).require_available(project_id)
        return f"server-user:{principal.environment_id}:{principal.user_id}", auth_scope
    if auth_scope != "daemon-admin" or principal is not None or runtime_conn_id is not None:
        raise ToolNotGrantedError("standalone file upload requires daemon-admin authority")
    ProjectRepository(target).require_available(project_id)
    return "local-user:operator", auth_scope


def _authorize_upload_run_token(
    *,
    session: Session | ExecutionContext,
    settings: Settings,
    project_id: int,
    run_token: str,
    auth_scope: str,
    idempotency_key: str | None,
    plugin_slug: str | None,
) -> int:
    # Reject empty/whitespace explicitly so resolve_run_token("") never falls back to __system__.
    if not isinstance(run_token, str) or not run_token.strip():
        raise ValidationError("run_token must be a non-empty string")
    ctx = build_context(
        {
            "project_id": project_id,
            "run_token": run_token,
            "idempotency_key": idempotency_key,
        },
        session,
    )
    ctx.extras["surface"] = "rest"
    ctx.extras["auth_scope"] = auth_scope
    ctx.extras["settings"] = settings
    if ctx.run is not None:
        authorize_project_refs(session, {"project_id": project_id}, run=ctx.run)
    grant_args: dict[str, Any] = {"project_id": project_id}
    if plugin_slug is not None:
        grant_args["plugin_slug"] = plugin_slug
    check_call_grant("artifact.upload", ctx, grant_args)
    if ctx.run_id is None:
        raise ToolNotGrantedError("artifact.upload with run_token requires a bound run")
    return ctx.run_id


@dataclass
class _StreamedUpload:
    temp_path: Path
    file_bytes: int
    file_sha256: str
    file_filename: str | None
    file_content_type: bytes | None
    fields: dict[str, str]


async def _stream_multipart_upload(
    request: Request,
    *,
    asset_root: Path,
    uploads_dir: Path,
    max_upload_bytes: int,
) -> _StreamedUpload:
    boundary = _parse_multipart_boundary(request.headers.get("content-type", ""))
    max_wire_bytes = max_upload_bytes + MAX_UPLOAD_METADATA_BYTES + _MAX_MULTIPART_OVERHEAD_BYTES
    raw_content_length = request.headers.get("content-length")
    if raw_content_length is not None:
        cl_value = _parse_content_length(raw_content_length)
        if cl_value > max_wire_bytes:
            raise UploadTooLargeError(
                f"upload exceeds maximum allowed size of {max_upload_bytes} bytes",
                max_bytes=max_upload_bytes,
            )

    part_count = 0
    metadata_bytes = 0
    file_bytes = 0
    file_seen = False
    file_filename: str | None = None
    file_content_type: bytes | None = None
    file_hasher = hashlib.sha256()
    file_sha256 = ""
    temp_path: Path | None = None
    file_stream: IO[bytes] | None = None
    ended = False
    fields: dict[str, str] = {}

    part_headers: dict[str, bytes] = {}
    header_field = bytearray()
    header_value = bytearray()
    current_is_file = False
    current_field_name: str | None = None
    current_text = bytearray()

    def on_part_begin() -> None:
        nonlocal part_count, current_is_file, current_field_name
        part_count += 1
        if part_count > MAX_UPLOAD_PART_COUNT:
            raise ValidationError(
                f"multipart upload exceeds maximum of {MAX_UPLOAD_PART_COUNT} parts"
            )
        part_headers.clear()
        header_field.clear()
        header_value.clear()
        current_text.clear()
        current_is_file = False
        current_field_name = None

    def on_header_field(data: bytes, start: int, end: int) -> None:
        header_field.extend(data[start:end])

    def on_header_value(data: bytes, start: int, end: int) -> None:
        header_value.extend(data[start:end])

    def on_header_end() -> None:
        key = bytes(header_field).decode("latin-1").strip().lower()
        if key in {"content-disposition", "content-type"} and key in part_headers:
            raise ValidationError(f"duplicate {key} header in multipart part")
        part_headers[key] = bytes(header_value).strip()
        header_field.clear()
        header_value.clear()

    def on_headers_finished() -> None:
        nonlocal file_seen, current_is_file, current_field_name
        nonlocal file_filename, file_content_type, temp_path, file_stream
        raw_disp = part_headers.get("content-disposition")
        if not raw_disp:
            raise ValidationError("multipart part missing Content-Disposition header")
        disposition, options = parse_options_header(raw_disp)
        if disposition.lower() != b"form-data":
            raise ValidationError("multipart part must use form-data disposition")
        raw_name = options.get(b"name")
        if not raw_name:
            raise ValidationError("multipart part missing field name")
        try:
            field_name = raw_name.decode("utf-8")
        except UnicodeDecodeError:
            raise ValidationError("multipart field name must be valid UTF-8") from None
        if field_name == "file":
            if file_seen:
                raise ValidationError("only one 'file' part is allowed")
            file_seen = True
            current_is_file = True
            file_filename = _decode_disposition_filename(options)
            file_content_type = part_headers.get("content-type")
            _prepare_uploads_dir(asset_root, uploads_dir)
            fd, created = tempfile.mkstemp(prefix=".stackos-upload-", dir=uploads_dir)
            temp_path = Path(created)
            try:
                os.fchmod(fd, 0o600)
                file_stream = os.fdopen(fd, "wb")
            except BaseException:
                os.close(fd)
                raise
            return
        if field_name not in _ALLOWED_UPLOAD_FIELDS:
            raise ValidationError(f"unsupported upload field {field_name!r}")
        if b"filename" in options or b"filename*" in options:
            raise ValidationError(f"field {field_name!r} does not accept file content")
        if field_name in fields:
            raise ValidationError(f"duplicate upload field {field_name!r}")
        current_is_file = False
        current_field_name = field_name

    def on_part_data(data: bytes, start: int, end: int) -> None:
        nonlocal file_bytes, metadata_bytes
        chunk_len = end - start
        if chunk_len <= 0:
            return
        if current_is_file:
            file_bytes += chunk_len
            if file_bytes > max_upload_bytes:
                raise UploadTooLargeError(
                    f"upload exceeds maximum allowed size of {max_upload_bytes} bytes",
                    max_bytes=max_upload_bytes,
                )
            assert file_stream is not None
            view = memoryview(data)[start:end]
            file_stream.write(view)
            file_hasher.update(view)
            return
        metadata_bytes += chunk_len
        if metadata_bytes > MAX_UPLOAD_METADATA_BYTES:
            raise UploadTooLargeError(
                f"upload metadata exceeds maximum of {MAX_UPLOAD_METADATA_BYTES} bytes",
                max_bytes=MAX_UPLOAD_METADATA_BYTES,
            )
        current_text.extend(data[start:end])

    def on_part_end() -> None:
        nonlocal file_stream, file_sha256
        if current_is_file:
            assert file_stream is not None
            file_stream.flush()
            os.fsync(file_stream.fileno())
            file_stream.close()
            file_stream = None
            file_sha256 = file_hasher.hexdigest()
            return
        assert current_field_name is not None
        try:
            fields[current_field_name] = bytes(current_text).decode("utf-8")
        except UnicodeDecodeError:
            raise ValidationError(f"field {current_field_name!r} must be valid UTF-8") from None
        current_text.clear()

    def on_end() -> None:
        nonlocal ended
        ended = True

    parser = MultipartParser(
        boundary,
        callbacks={
            "on_part_begin": on_part_begin,
            "on_header_field": on_header_field,
            "on_header_value": on_header_value,
            "on_header_end": on_header_end,
            "on_headers_finished": on_headers_finished,
            "on_part_data": on_part_data,
            "on_part_end": on_part_end,
            "on_end": on_end,
        },
        max_size=float("inf"),
        max_header_count=MAX_UPLOAD_HEADER_COUNT,
        max_header_size=MAX_UPLOAD_HEADER_SIZE,
    )

    wire_bytes = 0
    try:
        async for chunk in request.stream():
            if not chunk:
                continue
            wire_bytes += len(chunk)
            if wire_bytes > max_wire_bytes:
                raise UploadTooLargeError(
                    f"upload exceeds maximum allowed size of {max_upload_bytes} bytes",
                    max_bytes=max_upload_bytes,
                )
            try:
                parser.write(chunk)
            except MultipartParseError as exc:
                raise ValidationError("malformed multipart upload payload") from exc
        parser.finalize()
        if not ended:
            raise ValidationError("incomplete multipart upload payload")
        if not file_seen or temp_path is None:
            raise ValidationError("multipart upload requires a 'file' part")
        return _StreamedUpload(
            temp_path=temp_path,
            file_bytes=file_bytes,
            file_sha256=file_sha256,
            file_filename=file_filename,
            file_content_type=file_content_type,
            fields=fields,
        )
    except BaseException:
        if file_stream is not None:
            try:
                file_stream.close()
            finally:
                file_stream = None
        _unlink_quietly(temp_path)
        raise


async def upload_project_file(
    request: Request,
    *,
    session: Session | ExecutionContext,
    settings: Settings,
    project_id: int,
) -> tuple[dict[str, Any], bool]:
    """Stream, verify, publish, and atomically register one uploaded project artifact."""
    db_session, ctx = resolve_session_and_context(session)
    target: Session | ExecutionContext = ctx if ctx is not None else db_session
    actor, auth_scope = _authorize_upload_caller(request, target, settings, project_id)
    placeholder = generated_output_path(
        settings.generated_assets_dir,
        Path("uploads") / uuid4().hex,
        session=target,
        project_id=project_id,
    )
    uploads_dir = placeholder.parent

    streamed = await _stream_multipart_upload(
        request,
        asset_root=settings.generated_assets_dir,
        uploads_dir=uploads_dir,
        max_upload_bytes=settings.max_upload_bytes,
    )

    published_path: Path | None = None
    committed_new_file = False
    try:
        try:
            fields = streamed.fields
            if "expected_bytes" in fields:
                expected_bytes = _parse_non_negative_int(
                    fields["expected_bytes"], field="expected_bytes"
                )
                if expected_bytes != streamed.file_bytes:
                    raise ValidationError(
                        "uploaded byte count does not match expected_bytes",
                        data={
                            "expected_bytes": expected_bytes,
                            "actual_bytes": streamed.file_bytes,
                        },
                    )
            if "expected_sha256" in fields:
                expected_sha256 = fields["expected_sha256"].strip().lower()
                if not _SHA256_RE.fullmatch(expected_sha256):
                    raise ValidationError("expected_sha256 must be a 64-character hex digest")
                if expected_sha256 != streamed.file_sha256:
                    raise ValidationError(
                        "uploaded checksum does not match expected_sha256",
                        data={
                            "expected_sha256": expected_sha256,
                            "actual_sha256": streamed.file_sha256,
                        },
                    )

            kind = fields.get("kind", "file").strip()
            if not kind or len(kind) > 80 or _has_control_chars(kind):
                raise ValidationError("kind must be a non-empty string of at most 80 characters")

            status = fields.get("status", "draft").strip().lower()
            if status not in {"draft", "approved", "superseded", "archived"}:
                raise ValidationError(
                    "artifact status must be draft, approved, superseded, or archived",
                    data={"status": status},
                )

            safe_display_name, safe_ext = sanitize_upload_filename(streamed.file_filename)
            if "name" in fields:
                raw_name = fields["name"]
                if _has_control_chars(raw_name) or len(raw_name) > 300:
                    raise ValidationError(
                        "name must be at most 300 characters without control chars"
                    )
                effective_name: str | None = raw_name if raw_name != "" else None
            else:
                effective_name = safe_display_name

            if "mime_type" in fields:
                effective_mime_type = validate_upload_mime_type(fields["mime_type"])
            else:
                effective_mime_type = _sanitize_part_mime_type(streamed.file_content_type)

            plugin_slug: str | None = None
            if "plugin_slug" in fields:
                plugin_slug = fields["plugin_slug"].strip()
                if not plugin_slug or _has_control_chars(plugin_slug):
                    raise ValidationError("plugin_slug must be a non-empty string")

            resource_record_id: int | None = None
            if "resource_record_id" in fields:
                resource_record_id = _parse_positive_int(
                    fields["resource_record_id"], field="resource_record_id"
                )

            idempotency_key: str | None = None
            if "idempotency_key" in fields:
                idempotency_key = fields["idempotency_key"]
                if (
                    not idempotency_key.strip()
                    or len(idempotency_key) > 120
                    or _has_control_chars(idempotency_key)
                ):
                    raise ValidationError(
                        "idempotency_key must be a non-empty string of at most 120 characters"
                    )

            clean_caller_metadata: dict[str, Any] | None = None
            if "metadata_json" in fields:
                raw_metadata = _parse_json_object(fields["metadata_json"], field="metadata_json")
                if "path" in raw_metadata or "absolute_path" in raw_metadata:
                    raise ValidationError("metadata_json must not include path or absolute_path")
                clean_caller_metadata = redact_secrets(raw_metadata)

            clean_caller_provenance: dict[str, Any] | None = None
            if "provenance_json" in fields:
                raw_provenance = _parse_json_object(
                    fields["provenance_json"], field="provenance_json"
                )
                clean_caller_provenance = redact_secrets(raw_provenance)

            run_token: str | None = None
            run_id: int | None = None
            if "run_token" in fields:
                run_token = fields["run_token"]
                run_id = _authorize_upload_run_token(
                    session=target,
                    settings=settings,
                    project_id=project_id,
                    run_token=run_token,
                    auth_scope=auth_scope,
                    idempotency_key=idempotency_key,
                    plugin_slug=plugin_slug,
                )

            final_path = generated_output_path(
                settings.generated_assets_dir,
                Path("uploads") / f"{uuid4().hex}{safe_ext}",
                session=target,
                project_id=project_id,
            )
            asset_root = settings.generated_assets_dir.resolve()
            uri = "/generated-assets/" + final_path.relative_to(asset_root).as_posix()
            if len(uri) > 2048:
                raise ValidationError("generated artifact URI exceeds 2048 characters")

            artifact_metadata: dict[str, Any] = {
                **(clean_caller_metadata or {}),
                "sha256": streamed.file_sha256,
                "bytes": streamed.file_bytes,
                "content_type": effective_mime_type,
            }
            artifact_provenance: dict[str, Any] = {
                key: value
                for key, value in (clean_caller_provenance or {}).items()
                if key not in {"actor", "run_id", "source"}
            }
            artifact_provenance["actor"] = actor
            artifact_provenance["source"] = "artifact.upload"
            if run_id is not None:
                artifact_provenance["run_id"] = run_id

            intent = {
                "project_id": project_id,
                "actor": actor,
                "run_id": run_id,
                "sha256": streamed.file_sha256,
                "bytes": streamed.file_bytes,
                "kind": kind,
                "status": status,
                "name": effective_name,
                "mime_type": effective_mime_type,
                "plugin_slug": plugin_slug,
                "resource_record_id": resource_record_id,
                "metadata_json": clean_caller_metadata,
                "provenance_json": clean_caller_provenance,
                "extension": safe_ext,
            }
            request_sha256 = hashlib.sha256(
                json.dumps(intent, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode(
                    "utf-8"
                )
            ).hexdigest()

            # Atomic no-clobber publication; temp_path is unlinked immediately in finally
            # so published_path has st_nlink == 1 when custody is recorded.
            os.link(streamed.temp_path, final_path)
            published_path = final_path
        finally:
            _unlink_quietly(streamed.temp_path)

        authorize_in_tx = None
        if run_token is not None:
            bound_token = run_token

            def _recheck_run_token() -> int:
                return _authorize_upload_run_token(
                    session=target,
                    settings=settings,
                    project_id=project_id,
                    run_token=bound_token,
                    auth_scope=auth_scope,
                    idempotency_key=idempotency_key,
                    plugin_slug=plugin_slug,
                )

            authorize_in_tx = _recheck_run_token

        payload, replayed = ArtifactRepository(target).create_uploaded_file(
            asset_root=settings.generated_assets_dir,
            path=published_path,
            project_id=project_id,
            kind=kind,
            uri=uri,
            size_bytes=streamed.file_bytes,
            sha256=streamed.file_sha256,
            request_sha256=request_sha256,
            plugin_slug=plugin_slug,
            resource_record_id=resource_record_id,
            status=status,
            name=effective_name,
            mime_type=effective_mime_type,
            metadata_json=artifact_metadata,
            provenance_json=artifact_provenance,
            idempotency_key=idempotency_key,
            run_id=run_id,
            authorize_in_tx=authorize_in_tx,
        )
        committed_new_file = not replayed
        return payload, replayed
    finally:
        if not committed_new_file and published_path is not None:
            _unlink_quietly(published_path)
