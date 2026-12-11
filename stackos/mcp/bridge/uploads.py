"""Explicit host-side local file streaming uploads for artifact.upload."""

from __future__ import annotations

import errno
import hashlib
import json
import math
import mimetypes
import os
import re
import stat
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from httpx import HTTPError

from stackos.logging import request_id_var

from .diagnostics import scrub_bridge_trace_id

UPLOAD_TOOLS: frozenset[str] = frozenset({"artifact.upload"})
DEFAULT_MAX_UPLOAD_BYTES = 50 * 1024 * 1024
_MAX_DB_INT32 = 2**31 - 1
_CHUNK_SIZE = 1024 * 1024
_MAX_JSON_DEPTH = 32
_SHA256_RE = re.compile(r"[0-9a-f]{64}", re.ASCII)
_MIME_TYPE_RE = re.compile(
    r"[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,95}",
    re.ASCII,
)
_UPLOAD_FORM_FIELDS: frozenset[str] = frozenset(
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
_ALLOWED_ARGUMENT_KEYS: frozenset[str] = _UPLOAD_FORM_FIELDS | frozenset(
    {"project_id", "response_mode", "expected_etag"}
)
_SAFE_ARTIFACT_FIELDS: frozenset[str] = frozenset(
    {
        "id",
        "project_id",
        "plugin_id",
        "plugin_slug",
        "resource_record_id",
        "kind",
        "uri",
        "status",
        "name",
        "mime_type",
        "size_bytes",
        "superseded_by_artifact_id",
        "metadata_json",
        "provenance_json",
        "created_at",
        "updated_at",
    }
)


class LocalUploadError(ValueError):
    """Sanitized failure for host-side local file uploads without automatic retry."""

    def __init__(
        self,
        message: str,
        *,
        reason: str,
        stage: str,
        http_status: int | None = None,
        side_effect_uncertain: bool = False,
        max_bytes: int | None = None,
        repair_hint: str | None = None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.stage = stage
        self.http_status = http_status
        self.side_effect_uncertain = side_effect_uncertain
        self.max_bytes = max_bytes
        self.repair_hint = repair_hint

    def to_error_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "code": "local_upload_failed",
            "reason": self.reason,
            "stage": self.stage,
            "message": str(self),
            "automatic_retry": False,
            "side_effect_uncertain": self.side_effect_uncertain,
        }
        if self.http_status is not None:
            payload["http_status"] = self.http_status
        if self.max_bytes is not None:
            payload["max_bytes"] = self.max_bytes
        if self.repair_hint:
            payload["repair"] = {"hint": self.repair_hint}
        return payload


def _file_identity(info: os.stat_result) -> tuple[int, int, int, int]:
    return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns)


def _has_control_chars(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _reject_non_finite_json(token: str) -> Any:
    raise ValueError(f"non-finite JSON constant: {token}")


def _validate_mime_type(raw_mime: str) -> str:
    candidate = raw_mime.strip().lower()
    if (
        not candidate
        or len(candidate) > 160
        or not candidate.isascii()
        or _has_control_chars(candidate)
        or _MIME_TYPE_RE.fullmatch(candidate) is None
    ):
        raise LocalUploadError(
            "mime_type must be a valid ASCII type/subtype media type of at most 160 characters.",
            reason="invalid_argument",
            stage="local_validation",
            repair_hint="Supply a valid ASCII media type such as application/pdf or text/plain.",
        )
    return candidate


def _encode_json_object(value: Any, *, field: str) -> str:
    if not isinstance(value, dict):
        raise LocalUploadError(
            f"{field} must be a JSON object.",
            reason="invalid_argument",
            stage="local_validation",
        )
    if field == "metadata_json" and ("path" in value or "absolute_path" in value):
        raise LocalUploadError(
            "metadata_json must not include path or absolute_path.",
            reason="invalid_argument",
            stage="local_validation",
        )
    stack: list[tuple[Any, int]] = [(value, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > _MAX_JSON_DEPTH:
            raise LocalUploadError(
                f"{field} exceeds maximum JSON nesting depth of {_MAX_JSON_DEPTH}.",
                reason="invalid_argument",
                stage="local_validation",
            )
        if isinstance(current, dict):
            for key, child in current.items():
                if not isinstance(key, str):
                    raise LocalUploadError(
                        f"{field} object keys must be strings.",
                        reason="invalid_argument",
                        stage="local_validation",
                    )
                if isinstance(child, dict | list):
                    stack.append((child, depth + 1))
                elif isinstance(child, float) and not math.isfinite(child):
                    raise LocalUploadError(
                        f"{field} must not contain non-finite numbers.",
                        reason="invalid_argument",
                        stage="local_validation",
                    )
        elif isinstance(current, list):
            for child in current:
                if isinstance(child, dict | list):
                    stack.append((child, depth + 1))
                elif isinstance(child, float) and not math.isfinite(child):
                    raise LocalUploadError(
                        f"{field} must not contain non-finite numbers.",
                        reason="invalid_argument",
                        stage="local_validation",
                    )
    try:
        encoded = json.dumps(value, allow_nan=False, ensure_ascii=False)
        encoded.encode("utf-8")
    except (TypeError, ValueError, UnicodeEncodeError):
        raise LocalUploadError(
            f"{field} must be valid UTF-8 JSON.",
            reason="invalid_argument",
            stage="local_validation",
        ) from None
    return encoded


def _sanitize_upload_filename(raw_name: str) -> str:
    cleaned = "".join(ch for ch in raw_name if ord(ch) >= 32 and ord(ch) != 127).strip()
    if cleaned in {"", ".", ".."}:
        return "upload.bin"
    return cleaned[:300]


def _prepare_upload_headers(headers: dict[str, str]) -> dict[str, str]:
    sanitized: dict[str, str] = {}
    seen_lower: dict[str, str] = {}
    for key, value in headers.items():
        lower = key.lower()
        if lower in {"content-type", "content-length", "accept"}:
            continue
        if lower in seen_lower:
            del sanitized[seen_lower[lower]]
        seen_lower[lower] = key
        sanitized[key] = value
    fallback_trace = scrub_bridge_trace_id(request_id_var.get(), headers)
    if "x-request-id" in seen_lower:
        raw_req_id = sanitized[seen_lower["x-request-id"]]
        scrubbed_req_id = scrub_bridge_trace_id(raw_req_id, headers)
        sanitized[seen_lower["x-request-id"]] = (
            scrubbed_req_id if scrubbed_req_id == raw_req_id else fallback_trace
        )
    else:
        sanitized["X-Request-Id"] = fallback_trace
    if "x-trace-id" in seen_lower:
        raw_trace_id = sanitized[seen_lower["x-trace-id"]]
        scrubbed_trace_id = scrub_bridge_trace_id(raw_trace_id, headers)
        sanitized[seen_lower["x-trace-id"]] = (
            scrubbed_trace_id if scrubbed_trace_id == raw_trace_id else fallback_trace
        )
    else:
        sanitized["X-Trace-Id"] = fallback_trace
    sanitized["Accept"] = "application/json"
    return sanitized


def _extract_http_error(response: Any) -> LocalUploadError:
    status_code = response.status_code
    if 300 <= status_code < 400:
        return LocalUploadError(
            f"Upload redirect was refused (HTTP {status_code}).",
            reason="redirect_refused",
            stage="http_upload",
            http_status=status_code,
            side_effect_uncertain=False,
            repair_hint=(
                "Confirm the selected StackOS server URL directly; redirects are never followed."
            ),
        )
    max_bytes: int | None = None
    if status_code == 413:
        try:
            body = response.json()
        except ValueError:
            body = None
        if isinstance(body, dict):
            detail = body.get("detail")
            candidate = (
                detail.get("max_bytes") if isinstance(detail, dict) else body.get("max_bytes")
            )
            if type(candidate) is int and candidate > 0:
                max_bytes = candidate
        return LocalUploadError(
            "Uploaded file exceeds the server's maximum allowed size.",
            reason="file_too_large",
            stage="http_upload",
            http_status=status_code,
            side_effect_uncertain=False,
            max_bytes=max_bytes,
            repair_hint="Reduce the file size or raise STACKOS_MAX_UPLOAD_BYTES on the server.",
        )
    if status_code in {401, 403}:
        return LocalUploadError(
            f"Authorized file upload was denied (HTTP {status_code}).",
            reason="upload_unauthorized",
            stage="http_upload",
            http_status=status_code,
            side_effect_uncertain=False,
            repair_hint=(
                "Confirm server session authentication, project ownership, and an active "
                "run-plan step grant for artifact.upload before retrying explicitly."
            ),
        )
    if status_code == 404:
        return LocalUploadError(
            "Upload target project or linked resource record was not found.",
            reason="project_or_target_not_found",
            stage="http_upload",
            http_status=status_code,
            side_effect_uncertain=False,
            repair_hint=(
                "Verify the project_id and optional resource_record_id exist in this project."
            ),
        )
    if status_code == 409:
        return LocalUploadError(
            "Upload idempotency_key conflicts with a different prior upload.",
            reason="idempotency_conflict",
            stage="http_upload",
            http_status=status_code,
            side_effect_uncertain=False,
            repair_hint=(
                "Use a new idempotency_key for different file content or metadata, "
                "or inspect the previously created artifact."
            ),
        )
    if status_code == 422:
        return LocalUploadError(
            "Server rejected the upload arguments or integrity checks (HTTP 422).",
            reason="upload_validation_failed",
            stage="http_upload",
            http_status=status_code,
            side_effect_uncertain=False,
            repair_hint=(
                "Check artifact metadata, mime_type, and file integrity before retrying explicitly."
            ),
        )
    if 400 <= status_code < 500:
        return LocalUploadError(
            f"Authorized file upload failed (HTTP {status_code}).",
            reason="upload_rejected",
            stage="http_upload",
            http_status=status_code,
            side_effect_uncertain=False,
            repair_hint="Inspect upload arguments and server access before retrying explicitly.",
        )
    return LocalUploadError(
        f"Server returned HTTP {status_code} during upload; upload was not retried automatically.",
        reason="server_upload_error",
        stage="http_upload",
        http_status=status_code,
        side_effect_uncertain=True,
        repair_hint=(
            "Do not assume failure rolled back. Inspect existing artifacts or retry explicitly "
            "with the same idempotency_key."
        ),
    )


def _validate_and_sanitize_response(
    response_text: str,
    *,
    project_id: int,
    actual_bytes: int,
    actual_sha256: str,
    require_run_id: bool,
) -> dict[str, Any]:
    def _invalid(detail: str) -> LocalUploadError:
        return LocalUploadError(
            detail,
            reason="invalid_upload_response",
            stage="response_validation",
            side_effect_uncertain=True,
            repair_hint=(
                "Verify whether the artifact was created via artifact.query before retrying "
                "explicitly with the same idempotency_key."
            ),
        )

    try:
        envelope = json.loads(response_text, parse_constant=_reject_non_finite_json)
    except (ValueError, RecursionError):
        raise _invalid("Server returned an invalid JSON upload response.") from None
    if not isinstance(envelope, dict):
        raise _invalid("Server upload response must be a JSON object.")
    if type(envelope.get("project_id")) is not int or envelope["project_id"] != project_id:
        raise _invalid("Server upload response project_id does not match request.")
    run_id = envelope.get("run_id")
    if run_id is not None and (type(run_id) is not int or run_id <= 0):
        raise _invalid("Server upload response returned an invalid run_id.")
    if require_run_id and run_id is None:
        raise _invalid("Server upload response omitted run_id for a run-scoped upload.")

    data = envelope.get("data")
    if not isinstance(data, dict):
        raise _invalid("Server upload response is missing its data payload.")
    if type(data.get("project_id")) is not int or data["project_id"] != project_id:
        raise _invalid("Server upload data project_id does not match request.")
    artifact_id = data.get("artifact_id")
    if type(artifact_id) is not int or artifact_id <= 0:
        raise _invalid("Server upload response did not return a valid artifact_id.")
    if type(data.get("bytes")) is not int or data["bytes"] != actual_bytes:
        raise _invalid("Server upload response byte count does not match local file.")
    if not isinstance(data.get("sha256"), str) or data["sha256"] != actual_sha256:
        raise _invalid("Server upload response SHA-256 does not match local file.")
    expected_download_uri = f"/api/v1/projects/{project_id}/files/artifact/{artifact_id}"
    if data.get("download_uri") != expected_download_uri:
        raise _invalid("Server upload response download_uri does not match artifact identity.")
    uri = data.get("uri")
    if not isinstance(uri, str) or not uri.startswith("/generated-assets/"):
        raise _invalid("Server upload response returned an invalid managed artifact URI.")
    replayed = data.get("replayed")
    if type(replayed) is not bool:
        raise _invalid("Server upload response returned an invalid replayed flag.")
    filename = data.get("filename")
    content_type = data.get("content_type")
    if (
        not isinstance(filename, str)
        or not filename
        or not isinstance(content_type, str)
        or not content_type
    ):
        raise _invalid("Server upload response returned invalid file metadata.")
    idempotency_key = data.get("idempotency_key")
    if idempotency_key is not None and not isinstance(idempotency_key, str):
        raise _invalid("Server upload response returned an invalid idempotency_key.")
    request_sha256 = data.get("request_sha256")
    if request_sha256 is not None and (
        not isinstance(request_sha256, str) or _SHA256_RE.fullmatch(request_sha256) is None
    ):
        raise _invalid("Server upload response returned an invalid request_sha256.")

    artifact = data.get("artifact")
    if (
        not isinstance(artifact, dict)
        or type(artifact.get("id")) is not int
        or artifact.get("id") != artifact_id
        or type(artifact.get("project_id")) is not int
        or artifact.get("project_id") != project_id
        or artifact.get("uri") != uri
        or (
            "size_bytes" in artifact
            and (
                type(artifact.get("size_bytes")) is not int
                or artifact.get("size_bytes") != actual_bytes
            )
        )
    ):
        raise _invalid("Server upload response artifact metadata does not match artifact identity.")

    sanitized_artifact: dict[str, Any] = {
        key: value for key, value in artifact.items() if key in _SAFE_ARTIFACT_FIELDS
    }
    if isinstance(sanitized_artifact.get("metadata_json"), dict):
        sanitized_artifact["metadata_json"] = {
            key: value
            for key, value in sanitized_artifact["metadata_json"].items()
            if key not in {"path", "absolute_path"}
        }

    return {
        "data": {
            "artifact": sanitized_artifact,
            "artifact_id": artifact_id,
            "project_id": project_id,
            "uri": uri,
            "download_uri": expected_download_uri,
            "filename": filename,
            "content_type": content_type,
            "bytes": actual_bytes,
            "sha256": actual_sha256,
            "idempotency_key": idempotency_key,
            "request_sha256": request_sha256,
            "replayed": replayed,
        },
        "run_id": run_id,
        "project_id": project_id,
    }


def materialize_upload(
    client: Any,
    *,
    server_url: str,
    headers: dict[str, str],
    tool_name: str,
    arguments: dict[str, Any],
    source_path: str,
    max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
) -> dict[str, Any]:
    """Stream one existing regular local file to the selected StackOS server without retries."""
    if tool_name not in UPLOAD_TOOLS:
        raise LocalUploadError(
            f"Unsupported upload tool {tool_name!r}.",
            reason="invalid_argument",
            stage="local_validation",
        )
    if (
        type(max_upload_bytes) is not int
        or max_upload_bytes <= 0
        or max_upload_bytes > _MAX_DB_INT32
    ):
        raise LocalUploadError(
            "max_upload_bytes must be a positive integer within supported bounds.",
            reason="invalid_argument",
            stage="local_validation",
        )
    if (
        not isinstance(source_path, str)
        or not source_path
        or "\x00" in source_path
        or os.path.basename(source_path) in {"", ".", ".."}
    ):
        raise LocalUploadError(
            "source_path must be an absolute path to an existing regular local file.",
            reason="invalid_source_path",
            stage="local_validation",
            repair_hint="Provide an absolute path to an existing regular local file.",
        )
    source = Path(source_path)
    if not source.is_absolute() or source.name in {"", ".", ".."}:
        raise LocalUploadError(
            "source_path must be an absolute path to an existing regular local file.",
            reason="invalid_source_path",
            stage="local_validation",
            repair_hint="Provide an absolute path to an existing regular local file.",
        )

    origin = urlsplit(server_url)
    if (
        origin.scheme not in {"http", "https"}
        or not origin.netloc
        or origin.username
        or origin.password
    ):
        raise LocalUploadError(
            "A selected StackOS server origin is required for file uploads.",
            reason="invalid_server_url",
            stage="local_validation",
        )

    cleaned_args = {key: value for key, value in arguments.items() if key != "source_path"}
    unknown_keys = set(cleaned_args) - _ALLOWED_ARGUMENT_KEYS
    if unknown_keys:
        raise LocalUploadError(
            f"Unsupported upload argument(s): {', '.join(sorted(unknown_keys))}.",
            reason="invalid_argument",
            stage="local_validation",
        )
    if cleaned_args.get("expected_etag") is not None:
        raise LocalUploadError(
            "artifact.upload does not accept expected_etag.",
            reason="invalid_argument",
            stage="local_validation",
        )
    response_mode = cleaned_args.get("response_mode")
    if response_mode is not None and response_mode not in {"raw", "standard", "verbose"}:
        raise LocalUploadError(
            "artifact.upload is raw-only and does not support compact or ack response_mode.",
            reason="invalid_argument",
            stage="local_validation",
            repair_hint="Omit response_mode or pass response_mode='raw'.",
        )

    project_id = cleaned_args.get("project_id")
    if type(project_id) is not int or project_id <= 0 or project_id > _MAX_DB_INT32:
        raise LocalUploadError(
            "upload requires a valid positive integer project_id.",
            reason="invalid_argument",
            stage="local_validation",
        )

    form_fields: dict[str, str] = {}
    for str_field in ("kind", "name", "status", "plugin_slug"):
        val = cleaned_args.get(str_field)
        if val is not None:
            if not isinstance(val, str) or _has_control_chars(val):
                raise LocalUploadError(
                    f"{str_field} must be a valid string without control characters.",
                    reason="invalid_argument",
                    stage="local_validation",
                )
            try:
                val.encode("utf-8")
            except UnicodeEncodeError:
                raise LocalUploadError(
                    f"{str_field} must contain valid UTF-8 text.",
                    reason="invalid_argument",
                    stage="local_validation",
                ) from None
            form_fields[str_field] = val

    explicit_mime: str | None = None
    if cleaned_args.get("mime_type") is not None:
        raw_mime = cleaned_args["mime_type"]
        if not isinstance(raw_mime, str):
            raise LocalUploadError(
                "mime_type must be a string.",
                reason="invalid_argument",
                stage="local_validation",
            )
        explicit_mime = _validate_mime_type(raw_mime)
        form_fields["mime_type"] = explicit_mime

    if cleaned_args.get("resource_record_id") is not None:
        rec_id = cleaned_args["resource_record_id"]
        if type(rec_id) is not int or rec_id <= 0 or rec_id > _MAX_DB_INT32:
            raise LocalUploadError(
                "resource_record_id must be a positive integer.",
                reason="invalid_argument",
                stage="local_validation",
            )
        form_fields["resource_record_id"] = str(rec_id)

    if cleaned_args.get("idempotency_key") is not None:
        idem = cleaned_args["idempotency_key"]
        if (
            not isinstance(idem, str)
            or not idem.strip()
            or len(idem) > 120
            or _has_control_chars(idem)
        ):
            raise LocalUploadError(
                "idempotency_key must be a non-empty string of at most 120 characters.",
                reason="invalid_argument",
                stage="local_validation",
            )
        try:
            idem.encode("utf-8")
        except UnicodeEncodeError:
            raise LocalUploadError(
                "idempotency_key must contain valid UTF-8 text.",
                reason="invalid_argument",
                stage="local_validation",
            ) from None
        form_fields["idempotency_key"] = idem

    if cleaned_args.get("run_token") is not None:
        token = cleaned_args["run_token"]
        if not isinstance(token, str) or not token.strip() or _has_control_chars(token):
            raise LocalUploadError(
                "run_token must be a non-empty string.",
                reason="invalid_argument",
                stage="local_validation",
            )
        try:
            token.encode("utf-8")
        except UnicodeEncodeError:
            raise LocalUploadError(
                "run_token must contain valid UTF-8 text.",
                reason="invalid_argument",
                stage="local_validation",
            ) from None
        form_fields["run_token"] = token

    if cleaned_args.get("metadata_json") is not None:
        form_fields["metadata_json"] = _encode_json_object(
            cleaned_args["metadata_json"], field="metadata_json"
        )
    if cleaned_args.get("provenance_json") is not None:
        form_fields["provenance_json"] = _encode_json_object(
            cleaned_args["provenance_json"], field="provenance_json"
        )

    caller_expected_bytes: int | None = None
    if cleaned_args.get("expected_bytes") is not None:
        raw_expected_bytes = cleaned_args["expected_bytes"]
        if (
            type(raw_expected_bytes) is not int
            or raw_expected_bytes < 0
            or raw_expected_bytes > _MAX_DB_INT32
        ):
            raise LocalUploadError(
                "expected_bytes must be a non-negative integer.",
                reason="invalid_argument",
                stage="local_validation",
            )
        caller_expected_bytes = raw_expected_bytes

    caller_expected_sha256: str | None = None
    if cleaned_args.get("expected_sha256") is not None:
        raw_expected_sha = cleaned_args["expected_sha256"]
        if not isinstance(raw_expected_sha, str):
            raise LocalUploadError(
                "expected_sha256 must be a 64-character hex digest.",
                reason="invalid_argument",
                stage="local_validation",
            )
        normalized_sha = raw_expected_sha.strip().lower()
        if _SHA256_RE.fullmatch(normalized_sha) is None:
            raise LocalUploadError(
                "expected_sha256 must be a 64-character hex digest.",
                reason="invalid_argument",
                stage="local_validation",
            )
        caller_expected_sha256 = normalized_sha

    upload_filename = _sanitize_upload_filename(source.name)
    guessed_mime = mimetypes.guess_type(upload_filename)[0]
    if explicit_mime is not None:
        part_content_type = explicit_mime
    elif (
        guessed_mime is not None
        and guessed_mime.isascii()
        and _MIME_TYPE_RE.fullmatch(guessed_mime.lower()) is not None
    ):
        part_content_type = guessed_mime.lower()
    else:
        part_content_type = "application/octet-stream"

    upload_url = f"{origin.scheme}://{origin.netloc}/api/v1/projects/{project_id}/files/upload"
    upload_headers = _prepare_upload_headers(headers)

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(source_path, flags)
    except FileNotFoundError:
        raise LocalUploadError(
            "source_path does not exist.",
            reason="source_not_found",
            stage="local_validation",
            repair_hint="Provide an absolute path to an existing regular local file.",
        ) from None
    except PermissionError:
        raise LocalUploadError(
            "source_path is not readable.",
            reason="source_unreadable",
            stage="local_validation",
            repair_hint="Check local read permissions for the file and retry explicitly.",
        ) from None
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise LocalUploadError(
                "source_path must not be a symbolic link.",
                reason="symlink_not_allowed",
                stage="local_validation",
                repair_hint="Provide the real regular file path rather than a leaf symlink.",
            ) from None
        if exc.errno in {errno.EISDIR, errno.ENOTDIR, errno.ENXIO, errno.EOPNOTSUPP}:
            raise LocalUploadError(
                "source_path must refer to a regular local file.",
                reason="not_regular_file",
                stage="local_validation",
                repair_hint=(
                    "Provide an absolute path to a regular file, not a directory, FIFO, or device."
                ),
            ) from None
        raise LocalUploadError(
            "Could not open source_path.",
            reason="source_open_failed",
            stage="local_validation",
            repair_hint="Confirm the local file exists and is readable, then retry explicitly.",
        ) from None

    try:
        try:
            before = os.fstat(fd)
        except OSError:
            raise LocalUploadError(
                "Could not inspect source_path.",
                reason="source_open_failed",
                stage="local_validation",
            ) from None
        if not stat.S_ISREG(before.st_mode):
            raise LocalUploadError(
                "source_path must refer to a regular local file.",
                reason="not_regular_file",
                stage="local_validation",
                repair_hint=(
                    "Provide an absolute path to a regular file, not a directory, FIFO, or device."
                ),
            )
        if before.st_size < 0 or before.st_size > max_upload_bytes:
            raise LocalUploadError(
                f"Local file exceeds maximum allowed upload size of {max_upload_bytes} bytes.",
                reason="file_too_large",
                stage="local_validation",
                max_bytes=max_upload_bytes,
                repair_hint="Choose a smaller file within the allowed upload size cap.",
            )
        before_identity = _file_identity(before)

        hasher = hashlib.sha256()
        actual_bytes = 0
        try:
            while True:
                chunk = os.read(fd, _CHUNK_SIZE)
                if not chunk:
                    break
                actual_bytes += len(chunk)
                if actual_bytes > max_upload_bytes:
                    raise LocalUploadError(
                        (
                            "Local file exceeds maximum allowed upload size of "
                            f"{max_upload_bytes} bytes."
                        ),
                        reason="file_too_large",
                        stage="local_validation",
                        max_bytes=max_upload_bytes,
                        repair_hint="Choose a smaller file within the allowed upload size cap.",
                    )
                hasher.update(chunk)
            mid = os.fstat(fd)
        except LocalUploadError:
            raise
        except OSError:
            raise LocalUploadError(
                "Failed while reading source_path.",
                reason="source_read_failed",
                stage="local_validation",
            ) from None

        if (
            not stat.S_ISREG(mid.st_mode)
            or _file_identity(mid) != before_identity
            or actual_bytes != before.st_size
        ):
            raise LocalUploadError(
                "source_path changed while reading before upload.",
                reason="source_file_changed",
                stage="local_validation",
                side_effect_uncertain=False,
                repair_hint=(
                    "Wait until local writes finish, then retry artifact.upload explicitly."
                ),
            )

        actual_sha256 = hasher.hexdigest()
        if caller_expected_bytes is not None and caller_expected_bytes != actual_bytes:
            raise LocalUploadError(
                "Local file size does not match expected_bytes.",
                reason="checksum_or_size_mismatch",
                stage="local_validation",
            )
        if caller_expected_sha256 is not None and caller_expected_sha256 != actual_sha256:
            raise LocalUploadError(
                "Local file checksum does not match expected_sha256.",
                reason="checksum_or_size_mismatch",
                stage="local_validation",
            )

        form_fields["expected_bytes"] = str(actual_bytes)
        form_fields["expected_sha256"] = actual_sha256

        try:
            os.lseek(fd, 0, os.SEEK_SET)
        except OSError:
            raise LocalUploadError(
                "Could not rewind source_path file descriptor for streaming.",
                reason="source_read_failed",
                stage="local_validation",
            ) from None

        with os.fdopen(fd, "rb", closefd=False) as stream:
            try:
                response = client.post(
                    upload_url,
                    headers=upload_headers,
                    data=form_fields,
                    files={"file": (upload_filename, stream, part_content_type)},
                    follow_redirects=False,
                )
            except HTTPError:
                raise LocalUploadError(
                    "Upload transport failed; the upload was not retried automatically.",
                    reason="upload_transport_error",
                    stage="http_upload",
                    side_effect_uncertain=True,
                    repair_hint=(
                        "Check server reachability and whether the artifact was created "
                        "(e.g., via artifact.query), or retry explicitly with the same "
                        "idempotency_key."
                    ),
                ) from None

        try:
            after = os.fstat(fd)
        except OSError:
            raise LocalUploadError(
                "Could not verify source_path stability after upload.",
                reason="source_file_changed_during_upload",
                stage="post_upload_check",
                side_effect_uncertain=True,
                repair_hint="Inspect server artifacts before retrying explicitly.",
            ) from None
        if not stat.S_ISREG(after.st_mode) or _file_identity(after) != before_identity:
            raise LocalUploadError(
                "source_path changed while uploading.",
                reason="source_file_changed_during_upload",
                stage="post_upload_check",
                side_effect_uncertain=True,
                repair_hint=(
                    "Confirm whether an artifact was recorded on the server, wait for local "
                    "writes to settle, and retry explicitly with a new idempotency_key if needed."
                ),
            )
    finally:
        os.close(fd)

    if response.status_code != 200:
        raise _extract_http_error(response)

    return _validate_and_sanitize_response(
        response.text,
        project_id=project_id,
        actual_bytes=actual_bytes,
        actual_sha256=actual_sha256,
        require_run_id="run_token" in form_fields,
    )
