"""Unit tests for host-side local file streaming upload in the native MCP bridge."""

from __future__ import annotations

import hashlib
import io
import json
import os
from pathlib import Path
from typing import Any

import httpx
import pytest

from stackos.cli import daemon_commands
from stackos.config import Settings
from stackos.mcp.bridge.proxy import AgentBridgeProxy
from stackos.mcp.bridge.uploads import (
    DEFAULT_MAX_UPLOAD_BYTES,
    UPLOAD_TOOLS,
    LocalUploadError,
    materialize_upload,
)


def _ok_upload_response(
    *,
    project_id: int,
    data: bytes,
    artifact_id: int = 42,
    filename: str = "abcd1234.bin",
    content_type: str = "application/octet-stream",
    uri: str | None = None,
    download_uri: str | None = None,
    run_id: int | None = None,
    idempotency_key: str | None = None,
    replayed: bool = False,
    extra_artifact: dict[str, Any] | None = None,
    extra_data: dict[str, Any] | None = None,
    extra_envelope: dict[str, Any] | None = None,
) -> dict[str, Any]:
    sha256 = hashlib.sha256(data).hexdigest()
    artifact_uri = (
        uri if uri is not None else f"/generated-assets/projects/{project_id}/uploads/{filename}"
    )
    artifact = {
        "id": artifact_id,
        "project_id": project_id,
        "plugin_id": None,
        "plugin_slug": None,
        "resource_record_id": None,
        "kind": "file",
        "uri": artifact_uri,
        "status": "draft",
        "name": filename,
        "mime_type": content_type,
        "size_bytes": len(data),
        "superseded_by_artifact_id": None,
        "metadata_json": {"sha256": sha256, "bytes": len(data), "content_type": content_type},
        "provenance_json": {"actor": "local-user:operator", "source": "artifact.upload"},
        "created_at": "2026-12-08T00:00:00Z",
        "updated_at": "2026-12-08T00:00:00Z",
        **(extra_artifact or {}),
    }
    payload_data: dict[str, Any] = {
        "artifact": artifact,
        "artifact_id": artifact_id,
        "project_id": project_id,
        "uri": artifact_uri,
        "download_uri": (
            download_uri
            if download_uri is not None
            else f"/api/v1/projects/{project_id}/files/artifact/{artifact_id}"
        ),
        "filename": filename,
        "content_type": content_type,
        "bytes": len(data),
        "sha256": sha256,
        "idempotency_key": idempotency_key,
        "request_sha256": "a" * 64,
        "replayed": replayed,
        **(extra_data or {}),
    }
    return {
        "data": payload_data,
        "run_id": run_id,
        "project_id": project_id,
        **(extra_envelope or {}),
    }


def test_upload_happy_path_strips_source_path_and_content_type_and_sanitizes_output(
    tmp_path: Path,
) -> None:
    assert "artifact.upload" in UPLOAD_TOOLS
    assert DEFAULT_MAX_UPLOAD_BYTES == 50 * 1024 * 1024

    secret_dir = tmp_path / "private-client-folder"
    secret_dir.mkdir()
    source = secret_dir / "invoice.pdf"
    payload = b"%PDF-1.7\n" + bytes(range(256)) * 4
    source.write_bytes(payload)
    expected_sha = hashlib.sha256(payload).hexdigest()

    captured: list[tuple[httpx.Request, bytes]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        raw_body = request.read()
        captured.append((request, raw_body))
        assert request.method == "POST"
        assert str(request.url) == "https://selected.test/api/v1/projects/7/files/upload"
        assert request.headers["accept"] == "application/json"
        assert request.headers["content-type"].startswith("multipart/form-data; boundary=")
        assert "application/json" not in request.headers["content-type"].lower()
        assert request.headers["cookie"] == "stackos_session=opaque"
        assert request.headers["origin"] == "https://selected.test"
        assert request.headers["x-csrf-token"] == "csrf-123"
        assert request.headers["x-stackos-csrf"] == "legacy-csrf"
        assert b"source_path" not in raw_body
        assert str(secret_dir).encode() not in raw_body
        assert str(source).encode() not in raw_body
        assert b'name="file"; filename="invoice.pdf"' in raw_body
        assert f'name="expected_bytes"\r\n\r\n{len(payload)}'.encode() in raw_body
        assert f'name="expected_sha256"\r\n\r\n{expected_sha}'.encode() in raw_body
        assert b'name="run_token"\r\n\r\ntok-run-9' in raw_body
        assert b'name="idempotency_key"\r\n\r\nidem-1' in raw_body
        assert b'name="kind"\r\n\r\ndocument' in raw_body
        assert b'name="resource_record_id"\r\n\r\n19' in raw_body
        assert b'name="response_mode"' not in raw_body
        assert b'name="project_id"' not in raw_body
        return httpx.Response(
            200,
            json=_ok_upload_response(
                project_id=7,
                data=payload,
                artifact_id=91,
                filename="stored.pdf",
                content_type="application/pdf",
                run_id=9,
                idempotency_key="idem-1",
                extra_artifact={
                    "managed_file_json": {"root": "/server/internal", "inode": 123},
                    "metadata_json": {
                        "sha256": expected_sha,
                        "bytes": len(payload),
                        "path": "/server/leak/file.pdf",
                        "absolute_path": "/server/leak/file.pdf",
                        "tag": "q1",
                    },
                },
                extra_data={"internal_server_note": "should-not-leak"},
                extra_envelope={"internal_debug": "should-not-leak"},
            ),
        )

    original_headers = {
        "Content-Type": "application/json",
        "content-type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Cookie": "stackos_session=opaque",
        "Origin": "https://selected.test",
        "X-CSRF-Token": "csrf-123",
        "X-StackOS-CSRF": "legacy-csrf",
    }
    headers_snapshot = dict(original_headers)

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = materialize_upload(
            client,
            server_url="https://selected.test/mcp",
            headers=original_headers,
            tool_name="artifact.upload",
            arguments={
                "project_id": 7,
                "source_path": str(source),  # stripped defensively even if still present
                "kind": "document",
                "name": "Q1 Invoice",
                "mime_type": "APPLICATION/PDF",
                "status": "approved",
                "plugin_slug": "core",
                "resource_record_id": 19,
                "metadata_json": {"tag": "q1"},
                "provenance_json": {"note": "client"},
                "idempotency_key": "idem-1",
                "run_token": "tok-run-9",
                "response_mode": "raw",
            },
            source_path=str(source),
        )

    assert len(captured) == 1
    assert original_headers == headers_snapshot
    assert result["project_id"] == 7
    assert result["run_id"] == 9
    assert "internal_debug" not in result
    assert "source_path" not in json.dumps(result)
    assert str(source) not in json.dumps(result)
    assert result["data"]["artifact_id"] == 91
    assert result["data"]["bytes"] == len(payload)
    assert result["data"]["sha256"] == expected_sha
    assert result["data"]["download_uri"] == "/api/v1/projects/7/files/artifact/91"
    assert result["data"]["replayed"] is False
    assert "internal_server_note" not in result["data"]
    assert "managed_file_json" not in result["data"]["artifact"]
    assert "path" not in result["data"]["artifact"]["metadata_json"]
    assert "absolute_path" not in result["data"]["artifact"]["metadata_json"]
    assert result["data"]["artifact"]["metadata_json"]["tag"] == "q1"


def test_upload_allows_empty_file_and_parent_directory_symlink(tmp_path: Path) -> None:
    real_dir = tmp_path / "private-target"
    real_dir.mkdir()
    link_dir = tmp_path / "symlink-parent"
    link_dir.symlink_to(real_dir)

    empty = real_dir / "empty.txt"
    empty.write_bytes(b"")
    via_parent_symlink = link_dir / "empty.txt"

    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = request.read()
        assert b'name="expected_bytes"\r\n\r\n0' in body
        assert f'name="expected_sha256"\r\n\r\n{hashlib.sha256(b"").hexdigest()}'.encode() in body
        return httpx.Response(200, json=_ok_upload_response(project_id=3, data=b""))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = materialize_upload(
            client,
            server_url="http://127.0.0.1:5180/mcp",
            headers={"Authorization": "Bearer tok", "Content-Type": "application/json"},
            tool_name="artifact.upload",
            arguments={"project_id": 3},
            source_path=str(via_parent_symlink),
        )

    assert calls == 1
    assert result["data"]["bytes"] == 0
    assert result["data"]["sha256"] == hashlib.sha256(b"").hexdigest()


@pytest.mark.parametrize(
    ("case", "expected_reason"),
    [
        ("relative", "invalid_source_path"),
        ("empty", "invalid_source_path"),
        ("nul", "invalid_source_path"),
        ("root", "invalid_source_path"),
        ("missing", "source_not_found"),
        ("leaf-symlink", "symlink_not_allowed"),
        ("broken-symlink", "symlink_not_allowed"),
        ("directory", "not_regular_file"),
        ("fifo", "not_regular_file"),
        ("oversized", "file_too_large"),
    ],
)
def test_upload_rejects_unsafe_or_oversized_local_paths_without_http(
    tmp_path: Path, case: str, expected_reason: str
) -> None:
    regular = tmp_path / "target.bin"
    regular.write_bytes(b"0123456789abcdef")

    if case == "relative":
        source_path = "relative/target.bin"
    elif case == "empty":
        source_path = ""
    elif case == "nul":
        source_path = str(tmp_path / "bad\x00name.bin")
    elif case == "root":
        source_path = "/"
    elif case == "missing":
        source_path = str(tmp_path / "does-not-exist.bin")
    elif case == "leaf-symlink":
        link = tmp_path / "leaf-link.bin"
        link.symlink_to(regular)
        source_path = str(link)
    elif case == "broken-symlink":
        link = tmp_path / "broken-link.bin"
        link.symlink_to(tmp_path / "absent.bin")
        source_path = str(link)
    elif case == "directory":
        subdir = tmp_path / "subdir"
        subdir.mkdir()
        source_path = str(subdir)
    elif case == "fifo":
        fifo = tmp_path / "named-pipe"
        os.mkfifo(fifo)
        source_path = str(fifo)
    elif case == "oversized":
        source_path = str(regular)
    else:
        raise AssertionError(case)

    calls = 0

    def respond(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={})

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as client,
        pytest.raises(LocalUploadError) as exc_info,
    ):
        materialize_upload(
            client,
            server_url="https://selected.test/mcp",
            headers={"Authorization": "Bearer tok"},
            tool_name="artifact.upload",
            arguments={"project_id": 1},
            source_path=source_path,
            max_upload_bytes=8 if case == "oversized" else 1024,
        )

    assert calls == 0
    err = exc_info.value
    assert err.reason == expected_reason
    assert err.side_effect_uncertain is False
    payload = err.to_error_payload()
    assert payload["code"] == "local_upload_failed"
    assert payload["automatic_retry"] is False
    assert str(tmp_path) not in json.dumps(payload)


def test_upload_rejects_char_device_without_http() -> None:
    if not Path("/dev/null").exists():
        pytest.skip("/dev/null unavailable")
    calls = 0

    def respond(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={})

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as client,
        pytest.raises(LocalUploadError) as exc_info,
    ):
        materialize_upload(
            client,
            server_url="https://selected.test/mcp",
            headers={"Authorization": "Bearer tok"},
            tool_name="artifact.upload",
            arguments={"project_id": 1},
            source_path="/dev/null",
        )

    assert calls == 0
    assert exc_info.value.reason == "not_regular_file"


def test_upload_opens_once_seeks_same_fd_and_rejects_pre_send_toctou(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import stackos.mcp.bridge.uploads as uploads_mod

    source = tmp_path / "mutating.bin"
    source.write_bytes(b"initial-bytes")

    real_open = os.open
    real_read = os.read
    real_lseek = os.lseek
    open_calls: list[tuple[str, int]] = []
    lseek_calls: list[tuple[int, int, int]] = []
    mutated = False

    def spy_open(path: str, flags: int, *args: Any, **kwargs: Any) -> int:
        open_calls.append((path, flags))
        return real_open(path, flags, *args, **kwargs)

    def mutating_read(fd: int, n: int) -> bytes:
        nonlocal mutated
        chunk = real_read(fd, n)
        if not mutated and chunk:
            mutated = True
            source.write_bytes(b"initial-bytes-extended")
        return chunk

    def spy_lseek(fd: int, pos: int, how: int) -> int:
        lseek_calls.append((fd, pos, how))
        return real_lseek(fd, pos, how)

    monkeypatch.setattr(uploads_mod.os, "open", spy_open)
    monkeypatch.setattr(uploads_mod.os, "read", mutating_read)
    monkeypatch.setattr(uploads_mod.os, "lseek", spy_lseek)

    http_calls = 0

    def respond(_request: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={})

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as client,
        pytest.raises(LocalUploadError) as exc_info,
    ):
        materialize_upload(
            client,
            server_url="https://selected.test/mcp",
            headers={"Authorization": "Bearer tok"},
            tool_name="artifact.upload",
            arguments={"project_id": 1},
            source_path=str(source),
        )

    assert len(open_calls) == 1
    expected_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    assert open_calls[0][1] == expected_flags
    assert http_calls == 0
    assert lseek_calls == []
    assert exc_info.value.reason == "source_file_changed"
    assert exc_info.value.side_effect_uncertain is False


def test_upload_rejects_post_send_fstat_toctou(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import stackos.mcp.bridge.uploads as uploads_mod

    source = tmp_path / "post-race.bin"
    original = b"stable-before-post"
    source.write_bytes(original)

    real_open = os.open
    real_lseek = os.lseek
    opened_fds: list[int] = []
    seeked_fds: list[int] = []

    def spy_open(path: str, flags: int, *args: Any, **kwargs: Any) -> int:
        fd = real_open(path, flags, *args, **kwargs)
        opened_fds.append(fd)
        return fd

    def spy_lseek(fd: int, pos: int, how: int) -> int:
        seeked_fds.append(fd)
        return real_lseek(fd, pos, how)

    monkeypatch.setattr(uploads_mod.os, "open", spy_open)
    monkeypatch.setattr(uploads_mod.os, "lseek", spy_lseek)

    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        request.read()
        # Mutate the same inode in place during the upload request.
        with source.open("r+b") as handle:
            handle.seek(0)
            handle.write(b"changed-in-place-and-grown!!")
            handle.flush()
        st = source.stat()
        os.utime(source, ns=(st.st_atime_ns, st.st_mtime_ns + 2_000_000_000))
        return httpx.Response(200, json=_ok_upload_response(project_id=1, data=original))

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as client,
        pytest.raises(LocalUploadError) as exc_info,
    ):
        materialize_upload(
            client,
            server_url="https://selected.test/mcp",
            headers={"Authorization": "Bearer tok"},
            tool_name="artifact.upload",
            arguments={"project_id": 1},
            source_path=str(source),
        )

    assert len(opened_fds) == 1
    assert seeked_fds == opened_fds
    assert calls == 1
    assert exc_info.value.reason == "source_file_changed_during_upload"
    assert exc_info.value.side_effect_uncertain is True


@pytest.mark.parametrize(
    ("status_code", "body", "expected_reason", "uncertain"),
    [
        (302, None, "redirect_refused", False),
        (307, None, "redirect_refused", False),
        (401, {"detail": "unauthorized"}, "upload_unauthorized", False),
        (403, {"detail": "forbidden"}, "upload_unauthorized", False),
        (404, {"detail": "not found"}, "project_or_target_not_found", False),
        (409, {"detail": "conflict"}, "idempotency_conflict", False),
        (
            413,
            {"detail": {"code": "payload_too_large", "max_bytes": 1024}},
            "file_too_large",
            False,
        ),
        (422, {"detail": "invalid"}, "upload_validation_failed", False),
        (500, {"detail": "boom"}, "server_upload_error", True),
        (503, {"detail": "unavailable"}, "server_upload_error", True),
    ],
)
def test_upload_maps_http_errors_without_automatic_retry_or_redirect(
    tmp_path: Path,
    status_code: int,
    body: dict[str, Any] | None,
    expected_reason: str,
    uncertain: bool,
) -> None:
    source = tmp_path / "payload.bin"
    source.write_bytes(b"abc")
    calls = 0

    def respond(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if 300 <= status_code < 400:
            return httpx.Response(status_code, headers={"location": "https://evil.invalid/steal"})
        return httpx.Response(status_code, json=body)

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as client,
        pytest.raises(LocalUploadError) as exc_info,
    ):
        materialize_upload(
            client,
            server_url="https://selected.test/mcp",
            headers={"Authorization": "Bearer tok"},
            tool_name="artifact.upload",
            arguments={"project_id": 1},
            source_path=str(source),
        )

    assert calls == 1
    err = exc_info.value
    assert err.reason == expected_reason
    assert err.http_status == status_code
    assert err.side_effect_uncertain is uncertain
    if status_code == 413:
        assert err.max_bytes == 1024


def test_upload_network_error_never_retries(tmp_path: Path) -> None:
    source = tmp_path / "payload.bin"
    source.write_bytes(b"abc")
    calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("timed out", request=request)

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as client,
        pytest.raises(LocalUploadError) as exc_info,
    ):
        materialize_upload(
            client,
            server_url="https://selected.test/mcp",
            headers={"Authorization": "Bearer tok"},
            tool_name="artifact.upload",
            arguments={"project_id": 1},
            source_path=str(source),
        )

    assert calls == 1
    assert exc_info.value.reason == "upload_transport_error"
    assert exc_info.value.side_effect_uncertain is True


@pytest.mark.parametrize(
    "tamper",
    [
        "wrong-project",
        "wrong-data-project",
        "wrong-sha256",
        "wrong-bytes",
        "wrong-download-uri",
        "wrong-uri",
        "wrong-artifact-project",
        "bool-artifact-id",
        "missing-run-id-for-token",
        "non-json",
        "nan-json",
    ],
)
def test_upload_validates_response_project_checksum_size_and_shape(
    tmp_path: Path, tamper: str
) -> None:
    source = tmp_path / "verify.bin"
    data = b"verified-bytes"
    source.write_bytes(data)

    def respond(_request: httpx.Request) -> httpx.Response:
        if tamper == "non-json":
            return httpx.Response(200, text="<html>not json</html>")
        if tamper == "nan-json":
            return httpx.Response(200, text='{"project_id": 1, "data": {"x": NaN}}')
        payload = _ok_upload_response(project_id=5, data=data, run_id=12)
        if tamper == "wrong-project":
            payload["project_id"] = 999
        elif tamper == "wrong-data-project":
            payload["data"]["project_id"] = 999
        elif tamper == "wrong-sha256":
            payload["data"]["sha256"] = "0" * 64
        elif tamper == "wrong-bytes":
            payload["data"]["bytes"] = len(data) + 1
        elif tamper == "wrong-download-uri":
            payload["data"]["download_uri"] = "https://evil.invalid/download"
        elif tamper == "wrong-uri":
            payload["data"]["uri"] = "/etc/passwd"
        elif tamper == "wrong-artifact-project":
            payload["data"]["artifact"]["project_id"] = 999
        elif tamper == "bool-artifact-id":
            payload["data"]["artifact_id"] = 1
            payload["data"]["download_uri"] = "/api/v1/projects/5/files/artifact/1"
            payload["data"]["artifact"]["id"] = True
        elif tamper == "missing-run-id-for-token":
            payload["run_id"] = None
        return httpx.Response(200, json=payload)

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as client,
        pytest.raises(LocalUploadError) as exc_info,
    ):
        materialize_upload(
            client,
            server_url="https://selected.test/mcp",
            headers={"Authorization": "Bearer tok"},
            tool_name="artifact.upload",
            arguments={"project_id": 5, "run_token": "tok-12"},
            source_path=str(source),
        )

    assert exc_info.value.reason == "invalid_upload_response"
    assert exc_info.value.side_effect_uncertain is True


@pytest.mark.parametrize(
    ("bad_server_url", "bad_args", "expected_reason"),
    [
        ("https://user:pass@selected.test/mcp", {"project_id": 1}, "invalid_server_url"),
        ("ftp://selected.test/mcp", {"project_id": 1}, "invalid_server_url"),
        ("https://selected.test/mcp", {"project_id": 0}, "invalid_argument"),
        ("https://selected.test/mcp", {"project_id": True}, "invalid_argument"),
        (
            "https://selected.test/mcp",
            {"project_id": 1, "expected_bytes": True},
            "invalid_argument",
        ),
        ("https://selected.test/mcp", {"project_id": 1, "unknown": 1}, "invalid_argument"),
        (
            "https://selected.test/mcp",
            {"project_id": 1, "response_mode": "compact"},
            "invalid_argument",
        ),
        (
            "https://selected.test/mcp",
            {"project_id": 1, "response_mode": "ack"},
            "invalid_argument",
        ),
        (
            "https://selected.test/mcp",
            {"project_id": 1, "expected_etag": "etag"},
            "invalid_argument",
        ),
        (
            "https://selected.test/mcp",
            {"project_id": 1, "mime_type": "text/plain\r\nX-Evil: 1"},
            "invalid_argument",
        ),
        (
            "https://selected.test/mcp",
            {"project_id": 1, "metadata_json": {"path": "/etc/passwd"}},
            "invalid_argument",
        ),
        (
            "https://selected.test/mcp",
            {"project_id": 1, "expected_bytes": 999},
            "checksum_or_size_mismatch",
        ),
        (
            "https://selected.test/mcp",
            {"project_id": 1, "expected_sha256": "0" * 64},
            "checksum_or_size_mismatch",
        ),
    ],
)
def test_upload_argument_and_origin_validation_rejects_before_http(
    tmp_path: Path, bad_server_url: str, bad_args: dict[str, Any], expected_reason: str
) -> None:
    source = tmp_path / "valid.bin"
    source.write_bytes(b"hello")
    calls = 0

    def respond(_request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, json={})

    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as client,
        pytest.raises(LocalUploadError) as exc_info,
    ):
        materialize_upload(
            client,
            server_url=bad_server_url,
            headers={"Authorization": "Bearer tok"},
            tool_name="artifact.upload",
            arguments=bad_args,
            source_path=str(source),
        )

    assert calls == 0
    assert exc_info.value.reason == expected_reason


def test_upload_streams_multi_chunk_binary_file(tmp_path: Path) -> None:
    source = tmp_path / "large.bin"
    payload = (bytes(range(256)) * 4096) + b"tail-bytes"  # > 1 MiB across multiple chunks
    source.write_bytes(payload)
    expected_sha = hashlib.sha256(payload).hexdigest()

    def respond(request: httpx.Request) -> httpx.Response:
        body = request.read()
        assert payload in body
        assert f'name="expected_bytes"\r\n\r\n{len(payload)}'.encode() in body
        assert f'name="expected_sha256"\r\n\r\n{expected_sha}'.encode() in body
        return httpx.Response(200, json=_ok_upload_response(project_id=2, data=payload))

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        result = materialize_upload(
            client,
            server_url="http://127.0.0.1:5180/mcp",
            headers={"Authorization": "Bearer tok", "CONTENT-TYPE": "application/json"},
            tool_name="artifact.upload",
            arguments={"project_id": 2},
            source_path=str(source),
        )

    assert result["data"]["bytes"] == len(payload)
    assert result["data"]["sha256"] == expected_sha


def test_proxy_intercepts_artifact_upload_before_mcp_refreshes_headers_and_enforces_scope(
    tmp_path: Path,
) -> None:
    source = tmp_path / "doc.txt"
    payload = b"bridge-streamed-content"
    source.write_bytes(payload)

    refreshed_count = 0
    seen_urls: list[str] = []

    def headers_provider() -> dict[str, str]:
        nonlocal refreshed_count
        refreshed_count += 1
        return {
            "Cookie": f"stackos_session=fresh-{refreshed_count}",
            "Origin": "http://127.0.0.1:18510",
            "X-CSRF-Token": f"csrf-{refreshed_count}",
        }

    def respond(request: httpx.Request) -> httpx.Response:
        seen_urls.append(str(request.url))
        if request.url.path == "/api/v1/projects/12/files/upload":
            body = request.read()
            assert request.headers["cookie"] == f"stackos_session=fresh-{refreshed_count}"
            assert request.headers["origin"] == "http://127.0.0.1:18510"
            assert request.headers["x-csrf-token"] == f"csrf-{refreshed_count}"
            assert request.headers["accept"] == "application/json"
            assert request.headers["content-type"].startswith("multipart/form-data; boundary=")
            assert b"source_path" not in body
            assert b'name="run_token"\r\n\r\nrun-tok-55' in body
            return httpx.Response(
                200,
                json=_ok_upload_response(project_id=12, data=payload, artifact_id=77, run_id=55),
            )
        if request.url.path == "/mcp":
            assert request.headers["content-type"] == "application/json"
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 99, "result": {"ok": True}})
        raise AssertionError(f"unexpected path: {request.url}")

    proxy = AgentBridgeProxy(
        url="http://127.0.0.1:18510/mcp",
        headers={
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
        connected_project_id=12,
        headers_provider=headers_provider,
    )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        # 1. Successful intercept omits project_id -> proxy injects connected_project_id=12.
        upload_req = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {
                    "name": "artifact.upload",
                    "arguments": {
                        "source_path": str(source),
                        "run_token": "run-tok-55",
                        "kind": "document",
                    },
                },
            }
        )
        upload_out = json.loads(proxy.request_daemon(client, upload_req))["result"]
        assert upload_out["isError"] is False
        assert upload_out["structuredContent"]["project_id"] == 12
        assert upload_out["structuredContent"]["data"]["artifact_id"] == 77
        assert seen_urls == ["http://127.0.0.1:18510/api/v1/projects/12/files/upload"]

        # 2. Cross-project request rejected BEFORE file open or HTTP call.
        cross_req = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "artifact.upload",
                    "arguments": {
                        "project_id": 99,
                        "source_path": str(source),
                        "run_token": "run-tok-55",
                    },
                },
            }
        )
        cross_out = json.loads(proxy.request_daemon(client, cross_req))["result"]
        assert cross_out["isError"] is True
        assert cross_out["structuredContent"]["code"] == "local_upload_failed"
        assert cross_out["structuredContent"]["reason"] == "project_scope_mismatch"
        assert len(seen_urls) == 1

        # 3. Non-string source_path rejected locally before /mcp.
        bad_type_req = json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {
                    "name": "artifact.upload",
                    "arguments": {"source_path": 12345},
                },
            }
        )
        bad_type_out = json.loads(proxy.request_daemon(client, bad_type_req))["result"]
        assert bad_type_out["isError"] is True
        assert bad_type_out["structuredContent"]["code"] == "local_upload_failed"
        assert bad_type_out["structuredContent"]["reason"] == "invalid_source_path"
        assert len(seen_urls) == 1

        # 4. Subsequent JSON-RPC /mcp call still has Content-Type: application/json intact.
        ping_out = json.loads(
            proxy.request_daemon(client, '{"jsonrpc":"2.0","id":99,"method":"ping"}')
        )
        assert ping_out["result"] == {"ok": True}
        assert seen_urls[-1] == "http://127.0.0.1:18510/mcp"


def test_proxy_headers_provider_failure_aborts_before_file_open_or_upload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import stackos.mcp.bridge.uploads as uploads_mod

    source = tmp_path / "doc.txt"
    source.write_bytes(b"data")
    opened = False
    http_calls = 0

    def fail_open(*_args: Any, **_kwargs: Any) -> int:
        nonlocal opened
        opened = True
        raise AssertionError("os.open must not run when headers_provider fails")

    def respond(_request: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        return httpx.Response(200, json={})

    monkeypatch.setattr(uploads_mod.os, "open", fail_open)

    def expired_headers() -> dict[str, str]:
        raise ValueError("server session expired or unavailable; sign in explicitly")

    proxy = AgentBridgeProxy(
        url="http://127.0.0.1:18510/mcp",
        headers={"Content-Type": "application/json"},
        connected_project_id=12,
        headers_provider=expired_headers,
    )
    req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "artifact.upload",
                "arguments": {"source_path": str(source), "run_token": "tok"},
            },
        }
    )
    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as client,
        pytest.raises(ValueError, match="expired"),
    ):
        proxy.request_daemon(client, req)
    assert opened is False
    assert http_calls == 0


def _launch_real_bridge_proxy(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    max_upload_bytes: int,
) -> AgentBridgeProxy:
    settings = Settings(
        data_dir=tmp_path / "data",
        state_dir=tmp_path / "state",
        max_upload_bytes=max_upload_bytes,
    )
    settings.ensure_dirs()
    settings.token_path.write_text("launcher-bearer-token", encoding="utf-8")
    settings.token_path.chmod(0o600)

    captured: list[AgentBridgeProxy] = []
    real_proxy_cls = AgentBridgeProxy

    def capture_proxy(*args: Any, **kwargs: Any) -> AgentBridgeProxy:
        instance = real_proxy_cls(*args, **kwargs)
        captured.append(instance)
        return instance

    monkeypatch.setattr(daemon_commands, "get_settings", lambda: settings)
    monkeypatch.setattr(daemon_commands, "_mcp_bridge_workspace_hints", lambda *a, **k: {})
    monkeypatch.setattr(daemon_commands, "AgentBridgeProxy", capture_proxy)
    monkeypatch.setattr("sys.stdin", io.StringIO(""))
    monkeypatch.setattr("sys.stdout", io.StringIO())
    monkeypatch.setattr("sys.stderr", io.StringIO())

    daemon_commands.mcp_bridge()
    assert len(captured) == 1
    return captured[0]


def test_mcp_bridge_launcher_honors_raised_max_upload_bytes_and_preserves_server_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raised_cap = 100 * 1024 * 1024
    proxy = _launch_real_bridge_proxy(tmp_path, monkeypatch, max_upload_bytes=raised_cap)
    assert proxy.max_upload_bytes == raised_cap

    # Sparse file 1 byte above the 50 MiB default cap; permitted by raised_cap.
    above_default_size = DEFAULT_MAX_UPLOAD_BYTES + 1
    sparse_file = tmp_path / "above-default.bin"
    with sparse_file.open("wb") as handle:
        handle.truncate(above_default_size)

    expected_sha = hashlib.sha256()
    zero_block = b"\x00" * (1024 * 1024)
    for _ in range(50):
        expected_sha.update(zero_block)
    expected_sha.update(b"\x00")
    digest = expected_sha.hexdigest()

    seen_calls = 0

    def respond_ok(request: httpx.Request) -> httpx.Response:
        nonlocal seen_calls
        seen_calls += 1
        assert request.method == "POST"
        assert request.url.path == "/api/v1/projects/4/files/upload"
        assert request.headers["authorization"] == "Bearer launcher-bearer-token"
        assert request.headers["accept"] == "application/json"
        assert request.headers["content-type"].startswith("multipart/form-data; boundary=")
        # Drain streamed multipart body without retaining it in RAM.
        total = 0
        for chunk in request.stream:
            total += len(chunk)
        assert total > above_default_size
        return httpx.Response(
            200,
            json={
                "data": {
                    "artifact": {
                        "id": 88,
                        "project_id": 4,
                        "plugin_id": None,
                        "plugin_slug": None,
                        "resource_record_id": None,
                        "kind": "file",
                        "uri": "/generated-assets/uploads/large.bin",
                        "status": "draft",
                        "name": "above-default.bin",
                        "mime_type": "application/octet-stream",
                        "size_bytes": above_default_size,
                        "superseded_by_artifact_id": None,
                        "metadata_json": {"sha256": digest, "bytes": above_default_size},
                        "provenance_json": {"actor": "local-user:operator"},
                        "created_at": "2026-12-08T00:00:00Z",
                        "updated_at": "2026-12-08T00:00:00Z",
                    },
                    "artifact_id": 88,
                    "project_id": 4,
                    "uri": "/generated-assets/uploads/large.bin",
                    "download_uri": "/api/v1/projects/4/files/artifact/88",
                    "filename": "large.bin",
                    "content_type": "application/octet-stream",
                    "bytes": above_default_size,
                    "sha256": digest,
                    "idempotency_key": None,
                    "request_sha256": "b" * 64,
                    "replayed": False,
                },
                "run_id": 11,
                "project_id": 4,
            },
        )

    req = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "artifact.upload",
                "arguments": {
                    "project_id": 4,
                    "source_path": str(sparse_file),
                    "run_token": "tok-11",
                },
            },
        }
    )
    with httpx.Client(transport=httpx.MockTransport(respond_ok)) as client:
        out = json.loads(proxy.request_daemon(client, req))["result"]
    assert seen_calls == 1
    assert out["isError"] is False, out
    assert out["structuredContent"]["data"]["bytes"] == above_default_size
    assert out["structuredContent"]["data"]["sha256"] == digest

    # Server-side 413 enforcement still surfaces cleanly without automatic retry.
    server_reject_calls = 0

    def respond_413(_request: httpx.Request) -> httpx.Response:
        nonlocal server_reject_calls
        server_reject_calls += 1
        return httpx.Response(
            413,
            json={"detail": {"code": "payload_too_large", "max_bytes": DEFAULT_MAX_UPLOAD_BYTES}},
        )

    with httpx.Client(transport=httpx.MockTransport(respond_413)) as client:
        rejected = json.loads(proxy.request_daemon(client, req))["result"]
    assert server_reject_calls == 1
    assert rejected["isError"] is True
    assert rejected["structuredContent"]["code"] == "local_upload_failed"
    assert rejected["structuredContent"]["reason"] == "file_too_large"
    assert rejected["structuredContent"]["http_status"] == 413
    assert rejected["structuredContent"]["max_bytes"] == DEFAULT_MAX_UPLOAD_BYTES
    assert rejected["structuredContent"]["automatic_retry"] is False


def test_mcp_bridge_launcher_honors_lowered_max_upload_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proxy = _launch_real_bridge_proxy(tmp_path, monkeypatch, max_upload_bytes=16)
    assert proxy.max_upload_bytes == 16

    too_big = tmp_path / "seventeen.bin"
    too_big.write_bytes(b"0123456789abcdefX")
    fits = tmp_path / "sixteen.bin"
    fits.write_bytes(b"0123456789abcdef")

    http_calls = 0

    def respond(request: httpx.Request) -> httpx.Response:
        nonlocal http_calls
        http_calls += 1
        request.read()
        return httpx.Response(
            200,
            json=_ok_upload_response(project_id=4, data=b"0123456789abcdef", run_id=12),
        )

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        denied = json.loads(
            proxy.request_daemon(
                client,
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "tools/call",
                        "params": {
                            "name": "artifact.upload",
                            "arguments": {
                                "project_id": 4,
                                "source_path": str(too_big),
                                "run_token": "tok-12",
                            },
                        },
                    }
                ),
            )
        )["result"]
        assert http_calls == 0
        assert denied["isError"] is True
        assert denied["structuredContent"]["code"] == "local_upload_failed"
        assert denied["structuredContent"]["reason"] == "file_too_large"
        assert denied["structuredContent"]["max_bytes"] == 16
        assert denied["structuredContent"]["automatic_retry"] is False
        assert denied["structuredContent"]["side_effect_uncertain"] is False

        allowed = json.loads(
            proxy.request_daemon(
                client,
                json.dumps(
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {
                            "name": "artifact.upload",
                            "arguments": {
                                "project_id": 4,
                                "source_path": str(fits),
                                "run_token": "tok-12",
                            },
                        },
                    }
                ),
            )
        )["result"]
        assert http_calls == 1
        assert allowed["isError"] is False, allowed
        assert allowed["structuredContent"]["data"]["bytes"] == 16
