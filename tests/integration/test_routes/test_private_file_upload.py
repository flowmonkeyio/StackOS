"""Server/standalone authorized multipart file upload, custody, idempotency, and grants."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import stat
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import text
from sqlmodel import Session, select
from starlette.requests import Request

from stackos.artifacts.files import (
    _MAX_MULTIPART_OVERHEAD_BYTES,
    MAX_UPLOAD_METADATA_BYTES,
    UploadTooLargeError,
    _stream_multipart_upload,
)
from stackos.auth import derive_ui_token
from stackos.config import Settings
from stackos.db.models import Artifact, IdempotencyKey, Project, UserSession
from stackos.operations.files import ArtifactUploadInput
from stackos.project_cleanup import ProjectCleanupService
from stackos.repositories.base import ValidationError
from stackos.repositories.resources import ArtifactRepository, ResourceRepository
from stackos.repositories.run_plans import RunPlanRepository
from tests.unit.test_server_auth import online as online_fixture
from tests.unit.test_server_auth import sign_in

online = online_fixture


def _seed_online_project(client, settings, owner_user_id: str) -> int:
    with Session(client.app.state.engine) as session:
        project = Project(
            slug="upload-" + uuid4().hex,
            name="Upload project",
            domain="upload.test",
            locale="en",
            owner_user_id=owner_user_id,
            environment_id=settings.environment_id,
        )
        session.add(project)
        session.commit()
        session.refresh(project)
        assert project.id is not None
        return project.id


def _create_resource_record(engine, project_id: int) -> int:
    with Session(engine) as session:
        record = (
            ResourceRepository(session)
            .upsert_record(
                project_id=project_id,
                plugin_slug="core",
                resource_key="learning",
                data_json={"body": "Upload linkage fixture"},
            )
            .data
        )
        return record.id


def _start_run_plan_step(
    engine,
    project_id: int,
    *,
    tools: list[str],
    claim: bool = True,
) -> tuple[int, str]:
    with Session(engine) as session:
        plans = RunPlanRepository(session)
        plan = plans.create(
            project_id=project_id,
            run_plan_json={
                "schema_version": "stackos.run-plan.v1",
                "key": "upload-grant-" + uuid4().hex[:8],
                "title": "Upload Grant Fixture",
                "grants": {"step_tools": {"upload": tools}},
                "steps": [{"id": "upload", "title": "Upload"}],
            },
        ).data
        started = plans.start(plan.id, project_id=project_id).data
        if claim:
            plans.claim_step(run_plan_id=plan.id, run_id=started.run_id, step_id="upload")
        assert started.run_id is not None and started.run_token is not None
        return started.run_id, started.run_token


def _uploads_files(settings: Settings, project_id: int, *, server: bool) -> list[Path]:
    base = (
        settings.generated_assets_dir / "projects" / str(project_id) / "uploads"
        if server
        else settings.generated_assets_dir / "uploads"
    )
    if not base.exists():
        return []
    return sorted(p for p in base.rglob("*") if p.is_file() or p.is_symlink())


def _raw_multipart_body(
    boundary: str,
    parts: list[tuple[list[tuple[str, str]], bytes]],
    *,
    close: bool = True,
) -> bytes:
    chunks: list[bytes] = []
    for headers, body in parts:
        chunks.append(f"--{boundary}\r\n".encode())
        for name, value in headers:
            chunks.append(f"{name}: {value}\r\n".encode())
        chunks.append(b"\r\n")
        chunks.append(body)
        chunks.append(b"\r\n")
    if close:
        chunks.append(f"--{boundary}--\r\n".encode())
    return b"".join(chunks)


def test_settings_max_upload_bytes_defaults_and_validation() -> None:
    default = Settings()
    assert default.max_upload_bytes == 50 * 1024 * 1024
    assert Settings(max_upload_bytes=1024).max_upload_bytes == 1024
    with pytest.raises(PydanticValidationError):
        Settings(max_upload_bytes=0)
    with pytest.raises(PydanticValidationError):
        Settings(max_upload_bytes=-5)


def test_custody_guard_rejects_foreign_projects_namespace(tmp_path: Path) -> None:
    asset_root = tmp_path / "generated-assets"
    foreign = asset_root / "projects" / "2" / "uploads" / "abc.bin"
    foreign.parent.mkdir(parents=True)
    foreign.write_bytes(b"hello")
    with pytest.raises(ValidationError, match="another project root"):
        ArtifactRepository._generated_file_custody(
            asset_root=asset_root,
            path=foreign,
            project_id=1,
            uri="/generated-assets/projects/2/uploads/abc.bin",
        )
    own = asset_root / "projects" / "1" / "uploads" / "abc.bin"
    own.parent.mkdir(parents=True)
    own.write_bytes(b"hello")
    custody = ArtifactRepository._generated_file_custody(
        asset_root=asset_root,
        path=own,
        project_id=1,
        uri="/generated-assets/projects/1/uploads/abc.bin",
    )
    assert custody["path"] == "projects/1/uploads/abc.bin"


def test_server_upload_happy_path_round_trip_and_custody(online) -> None:
    client, settings, state = online
    project_id = _seed_online_project(client, settings, state["user_id"])
    record_id = _create_resource_record(client.app.state.engine, project_id)
    login = sign_in(client)
    client.headers["X-CSRF-Token"] = login["csrf_token"]

    payload = bytes(range(256)) * 5
    sha = hashlib.sha256(payload).hexdigest()
    response = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("receipt.PDF", payload, "application/pdf; charset=binary")},
        data={
            "kind": "document",
            "status": "approved",
            "plugin_slug": "core",
            "resource_record_id": str(record_id),
            "expected_bytes": str(len(payload)),
            "expected_sha256": sha.upper(),
            "metadata_json": json.dumps({"tag": "q1", "api_key": "super-secret"}),
            "provenance_json": json.dumps({"actor": "spoofed", "run_id": 99999, "note": "manual"}),
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    assert str(settings.generated_assets_dir) not in response.text
    body = response.json()
    assert body["project_id"] == project_id
    assert body["run_id"] is None
    data = body["data"]
    assert data["replayed"] is False
    assert data["bytes"] == len(payload)
    assert data["sha256"] == sha
    assert data["content_type"] == "application/pdf"
    assert data["uri"].startswith(f"/generated-assets/projects/{project_id}/uploads/")
    assert data["uri"].endswith(".pdf")
    assert (
        data["download_uri"]
        == f"/api/v1/projects/{project_id}/files/artifact/{data['artifact_id']}"
    )

    artifact = data["artifact"]
    assert artifact["name"] == "receipt.PDF"
    assert artifact["kind"] == "document"
    assert artifact["status"] == "approved"
    assert artifact["plugin_slug"] == "core"
    assert artifact["resource_record_id"] == record_id
    assert "path" not in artifact["metadata_json"]
    assert "absolute_path" not in artifact["metadata_json"]
    assert artifact["metadata_json"]["tag"] == "q1"
    assert artifact["metadata_json"]["api_key"] != "super-secret"
    assert artifact["provenance_json"]["actor"] == (
        f"server-user:{settings.environment_id}:{state['user_id']}"
    )
    assert "run_id" not in artifact["provenance_json"]
    assert artifact["provenance_json"]["note"] == "manual"

    files = _uploads_files(settings, project_id, server=True)
    assert len(files) == 1
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    assert files[0].read_bytes() == payload
    with Session(client.app.state.engine) as session:
        row = session.get(Artifact, data["artifact_id"])
        assert row is not None
        assert row.managed_file_json is not None
        assert row.managed_file_json["path"].startswith(f"projects/{project_id}/uploads/")
        assert "path" not in (row.metadata_json or {})
        assert "absolute_path" not in (row.metadata_json or {})

    # Direct GET download round-trip + artifact.download round-trip
    downloaded = client.get(data["download_uri"])
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.content == payload
    assert downloaded.headers["cache-control"] == "no-store"
    assert downloaded.headers["x-content-type-options"] == "nosniff"
    op_dl = client.post(
        "/api/v1/operations/artifact.download/call",
        json={"arguments": {"project_id": project_id, "artifact_id": data["artifact_id"]}},
    )
    assert op_dl.status_code == 200, op_dl.text
    assert op_dl.json()["sha256"] == sha
    assert op_dl.json()["bytes"] == len(payload)

    # Empty 0-byte file also works cleanly
    empty_sha = hashlib.sha256(b"").hexdigest()
    empty_resp = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("empty.txt", b"", "text/plain")},
        data={"expected_bytes": "0", "expected_sha256": empty_sha},
    )
    assert empty_resp.status_code == 200, empty_resp.text
    assert empty_resp.json()["data"]["bytes"] == 0
    assert empty_resp.json()["data"]["sha256"] == empty_sha


def test_standalone_upload_and_authority_matrix(api, project_id: int, tmp_path: Path) -> None:
    settings = api.app.state.settings
    payload = b"standalone payload bytes"
    sha = hashlib.sha256(payload).hexdigest()

    # Standalone daemon-admin without run_token succeeds with actor local-user:operator
    resp = api.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("hello.txt", payload, "text/plain")},
        data={"expected_bytes": str(len(payload)), "expected_sha256": sha},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["run_id"] is None
    assert body["project_id"] == project_id
    assert body["data"]["artifact"]["provenance_json"]["actor"] == "local-user:operator"
    assert body["data"]["uri"].startswith("/generated-assets/uploads/")
    assert "path" not in body["data"]["artifact"]["metadata_json"]
    assert "absolute_path" not in body["data"]["artifact"]["metadata_json"]

    # GET download round-trip
    dl = api.get(body["data"]["download_uri"])
    assert dl.status_code == 200
    assert dl.content == payload

    # Standalone UI token is rejected 403 on upload route and direct operation call
    token = settings.token_path.read_text(encoding="utf-8").strip()
    ui_token = derive_ui_token(token)
    ui_resp = api.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("denied.txt", b"x", "text/plain")},
        headers={"Authorization": f"Bearer {ui_token}"},
    )
    assert ui_resp.status_code == 403, ui_resp.text

    ui_op = api.post(
        "/api/v1/operations/artifact.upload/call",
        json={"arguments": {"project_id": project_id}},
        headers={"Authorization": f"Bearer {ui_token}"},
    )
    assert ui_op.status_code == 403, ui_op.text

    # Unauthenticated request rejected 401
    unauth = api.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("denied.txt", b"x", "text/plain")},
        headers={"Authorization": ""},
    )
    assert unauth.status_code == 401

    # Direct JSON artifact.upload without run_token rejected 403 (not in _SYSTEM_TOOLS)
    direct_no_run = api.post(
        "/api/v1/operations/artifact.upload/call",
        json={"arguments": {"project_id": project_id}},
    )
    assert direct_no_run.status_code == 403, direct_no_run.text

    # Granted run_token reaches 422 guidance handler in standalone without opening source_path
    secret_local = tmp_path / "never-read.txt"
    secret_local.write_text("do-not-read-on-server", encoding="utf-8")
    run_id, run_token = _start_run_plan_step(
        api.app.state.engine, project_id, tools=["artifact.upload"]
    )
    direct_granted = api.post(
        "/api/v1/operations/artifact.upload/call",
        json={
            "arguments": {
                "project_id": project_id,
                "run_token": run_token,
                "source_path": str(secret_local),
            }
        },
    )
    assert direct_granted.status_code == 422, direct_granted.text
    assert f"/api/v1/projects/{project_id}/files/upload" in direct_granted.text
    assert "do-not-read-on-server" not in direct_granted.text

    # Multipart upload with granted run_token binds run_id
    with_run = api.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("step.bin", b"step-data", "application/octet-stream")},
        data={"run_token": run_token, "idempotency_key": "step-upload-1"},
    )
    assert with_run.status_code == 200, with_run.text
    assert with_run.json()["run_id"] == run_id
    assert with_run.json()["data"]["artifact"]["provenance_json"]["run_id"] == run_id
    with Session(api.app.state.engine) as session:
        idem = session.exec(
            select(IdempotencyKey).where(
                IdempotencyKey.project_id == project_id,
                IdempotencyKey.tool_name == "artifact.upload",
                IdempotencyKey.idempotency_key == "step-upload-1",
            )
        ).one()
        assert idem.run_id == run_id

    # Empty/whitespace run_token explicitly rejected (never falls back to __system__)
    for blank in ("", "   ", "\t\n"):
        blank_resp = api.post(
            f"/api/v1/projects/{project_id}/files/upload",
            files={"file": ("blank.bin", b"data", "application/octet-stream")},
            data={"run_token": blank},
        )
        assert blank_resp.status_code == 422, blank_resp.text


def test_server_four_authority_matrix_and_run_token_grants(online, tmp_path: Path) -> None:
    client, settings, state = online
    owner_user = state["user_id"]
    foreign_user = str(uuid4())
    own_project = _seed_online_project(client, settings, owner_user)
    own_other_project = _seed_online_project(client, settings, owner_user)
    foreign_project = _seed_online_project(client, settings, foreign_user)

    # Unauthenticated -> 401
    assert (
        client.post(
            f"/api/v1/projects/{own_project}/files/upload",
            files={"file": ("a.bin", b"x")},
        ).status_code
        == 401
    )

    # Standalone daemon bearer token rejected on server -> 401
    daemon_token = settings.token_path.read_text(encoding="utf-8").strip()
    assert (
        client.post(
            f"/api/v1/projects/{own_project}/files/upload",
            files={"file": ("a.bin", b"x")},
            headers={"Authorization": f"Bearer {daemon_token}"},
        ).status_code
        == 401
    )

    login = sign_in(client)
    csrf = login["csrf_token"]
    client.headers["X-CSRF-Token"] = csrf

    # Wrong Origin -> 403 origin_failed
    bad_origin = client.post(
        f"/api/v1/projects/{own_project}/files/upload",
        files={"file": ("a.bin", b"x")},
        headers={"Origin": "http://127.0.0.1:9999"},
    )
    assert bad_origin.status_code == 403
    assert bad_origin.json()["detail"]["code"] == "origin_failed"

    # Missing/wrong CSRF -> 403 csrf_failed
    bad_csrf = client.post(
        f"/api/v1/projects/{own_project}/files/upload",
        files={"file": ("a.bin", b"x")},
        headers={"X-CSRF-Token": "wrong-csrf"},
    )
    assert bad_csrf.status_code == 403
    assert bad_csrf.json()["detail"]["code"] == "csrf_failed"

    # Bound-computer runtime credential rejected 403 runtime_scope_denied (even with cookie+CSRF)
    issued = client.post(
        "/api/v1/operations/localRuntime.authorize/call",
        json={"arguments": {"project_id": own_project, "response_mode": "raw"}},
    )
    assert issued.status_code == 200, issued.text
    runtime_bearer = "Bearer " + issued.json()["credential"]
    rt_upload = client.post(
        f"/api/v1/projects/{own_project}/files/upload",
        files={"file": ("a.bin", b"x")},
        headers={"Authorization": runtime_bearer},
    )
    assert rt_upload.status_code == 403, rt_upload.text
    assert rt_upload.json()["detail"]["code"] == "runtime_scope_denied"
    rt_op = client.post(
        "/api/v1/operations/artifact.upload/call",
        json={"arguments": {"project_id": own_project}},
        headers={"Authorization": runtime_bearer},
    )
    assert rt_op.status_code == 403, rt_op.text
    assert rt_op.json()["detail"]["code"] == "runtime_scope_denied"

    # Empty/whitespace run_token explicitly rejected 422
    for blank in ("", "   "):
        blank_resp = client.post(
            f"/api/v1/projects/{own_project}/files/upload",
            files={"file": ("a.bin", b"x")},
            data={"run_token": blank},
        )
        assert blank_resp.status_code == 422, blank_resp.text

    # Unknown run_token -> 403
    unknown_rt = client.post(
        f"/api/v1/projects/{own_project}/files/upload",
        files={"file": ("a.bin", b"x")},
        data={"run_token": "unknown-run-token"},
    )
    assert unknown_rt.status_code == 403, unknown_rt.text

    # Ungranted step (only grants artifact.create, not artifact.upload) -> 403
    _, ungranted_token = _start_run_plan_step(
        client.app.state.engine, own_project, tools=["artifact.create"]
    )
    ungranted_resp = client.post(
        f"/api/v1/projects/{own_project}/files/upload",
        files={"file": ("a.bin", b"x")},
        data={"run_token": ungranted_token},
    )
    assert ungranted_resp.status_code == 403, ungranted_resp.text

    # Started plan with no running step -> 403
    _, unclaimed_token = _start_run_plan_step(
        client.app.state.engine, own_project, tools=["artifact.upload"], claim=False
    )
    unclaimed_resp = client.post(
        f"/api/v1/projects/{own_project}/files/upload",
        files={"file": ("a.bin", b"x")},
        data={"run_token": unclaimed_token},
    )
    assert unclaimed_resp.status_code == 403, unclaimed_resp.text

    # Foreign and mismatched-project run_tokens -> indistinguishable 404
    _, other_own_token = _start_run_plan_step(
        client.app.state.engine, own_other_project, tools=["artifact.upload"]
    )
    _, foreign_run_token = _start_run_plan_step(
        client.app.state.engine, foreign_project, tools=["artifact.upload"]
    )
    mismatched_resp = client.post(
        f"/api/v1/projects/{own_project}/files/upload",
        files={"file": ("a.bin", b"x")},
        data={"run_token": other_own_token},
    )
    foreign_run_resp = client.post(
        f"/api/v1/projects/{own_project}/files/upload",
        files={"file": ("a.bin", b"x")},
        data={"run_token": foreign_run_token},
    )
    assert mismatched_resp.status_code == 404
    assert foreign_run_resp.status_code == 404
    assert mismatched_resp.json() == foreign_run_resp.json()

    # Granted run_token succeeds and binds run_id
    run_id, granted_token = _start_run_plan_step(
        client.app.state.engine, own_project, tools=["artifact.upload"]
    )
    granted_upload = client.post(
        f"/api/v1/projects/{own_project}/files/upload",
        files={"file": ("granted.bin", b"granted-bytes")},
        data={"run_token": granted_token},
    )
    assert granted_upload.status_code == 200, granted_upload.text
    assert granted_upload.json()["run_id"] == run_id
    assert granted_upload.json()["data"]["artifact"]["provenance_json"]["run_id"] == run_id

    # Direct JSON /api/v1/operations/artifact.upload/call in server mode:
    # ungranted -> 403; granted -> 422 guidance without touching source_path
    assert (
        client.post(
            "/api/v1/operations/artifact.upload/call",
            json={"arguments": {"project_id": own_project}},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/operations/artifact.upload/call",
            json={"arguments": {"project_id": own_project, "run_token": ungranted_token}},
        ).status_code
        == 403
    )
    local_file = tmp_path / "client-secret.txt"
    local_file.write_text("client-only-secret", encoding="utf-8")
    guidance = client.post(
        "/api/v1/operations/artifact.upload/call",
        json={
            "arguments": {
                "project_id": own_project,
                "run_token": granted_token,
                "source_path": str(local_file),
            }
        },
    )
    assert guidance.status_code == 422, guidance.text
    assert f"/api/v1/projects/{own_project}/files/upload" in guidance.text
    assert "client-only-secret" not in guidance.text

    # Unavailable project (incomplete cleanup fence) -> 409 with zero files written
    with Session(client.app.state.engine) as session:
        proj = session.get(Project, own_project)
        assert proj is not None
        proj.cleanup_json = {"operation_id": "cleanup-fence", "status": "incomplete"}
        session.add(proj)
        session.commit()
    fenced_resp = client.post(
        f"/api/v1/projects/{own_project}/files/upload",
        files={"file": ("fenced.bin", b"no-write")},
    )
    assert fenced_resp.status_code == 409, fenced_resp.text
    with Session(client.app.state.engine) as session:
        proj = session.get(Project, own_project)
        assert proj is not None
        proj.cleanup_json = None
        session.add(proj)
        session.commit()

    # Recovery session is rejected 403
    with Session(client.app.state.engine) as session:
        for row in session.exec(select(UserSession).where(UserSession.user_id == owner_user)).all():
            row.recovery = True
            session.add(row)
        session.commit()
    assert (
        client.post(
            f"/api/v1/projects/{own_project}/files/upload",
            files={"file": ("a.bin", b"x")},
        ).status_code
        == 403
    )


def test_stream_cap_metadata_cap_and_bounds_cleanup(online) -> None:
    client, settings, state = online
    capped = settings.model_copy(update={"max_upload_bytes": 128})
    client.app.state.settings = capped
    project_id = _seed_online_project(client, capped, state["user_id"])
    login = sign_in(client)
    client.headers["X-CSRF-Token"] = login["csrf_token"]

    # Exact cap succeeds
    ok = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("exact.bin", b"a" * 128)},
    )
    assert ok.status_code == 200, ok.text
    assert len(_uploads_files(capped, project_id, server=True)) == 1

    # 129 bytes triggers 413 early abort with zero extra/temp files left
    too_big = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("over.bin", b"b" * 129)},
    )
    assert too_big.status_code == 413, too_big.text
    assert len(_uploads_files(capped, project_id, server=True)) == 1

    # Chunked streaming without Content-Length exceeding 128 bytes aborts with 413
    boundary = "streamcapboundary"
    stream_body = _raw_multipart_body(
        boundary,
        [
            (
                [("Content-Disposition", 'form-data; name="file"; filename="stream.bin"')],
                b"c" * 300,
            )
        ],
    )

    def chunks():
        for idx in range(0, len(stream_body), 32):
            yield stream_body[idx : idx + 32]

    streamed_over = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        content=chunks(),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    assert streamed_over.status_code == 413, streamed_over.text
    assert len(_uploads_files(capped, project_id, server=True)) == 1

    # 64 KiB metadata cap rejected with 413 and zero orphan files
    meta_over = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("ok.bin", b"small")},
        data={"metadata_json": json.dumps({"pad": "x" * (65 * 1024)})},
    )
    assert meta_over.status_code == 413, meta_over.text
    assert len(_uploads_files(capped, project_id, server=True)) == 1

    # Bounded part count (> 32 parts) rejected 422
    many_parts = [
        ([("Content-Disposition", 'form-data; name="file"; filename="f.bin"')], b"ok"),
        *[([("Content-Disposition", f'form-data; name="extra_{i}"')], b"v") for i in range(33)],
    ]
    many_resp = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        content=_raw_multipart_body("manyparts", many_parts),
        headers={"Content-Type": "multipart/form-data; boundary=manyparts"},
    )
    assert many_resp.status_code == 422, many_resp.text
    assert len(_uploads_files(capped, project_id, server=True)) == 1

    # Bounded header count (> 8 headers on one part) rejected 422
    many_headers = [
        ("Content-Disposition", 'form-data; name="file"; filename="h.bin"'),
        *[(f"X-Custom-{i}", "value") for i in range(9)],
    ]
    header_resp = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        content=_raw_multipart_body("manyheaders", [(many_headers, b"ok")]),
        headers={"Content-Type": "multipart/form-data; boundary=manyheaders"},
    )
    assert header_resp.status_code == 422, header_resp.text
    assert len(_uploads_files(capped, project_id, server=True)) == 1

    # Incomplete/truncated multipart stream rejected 422 and temp file cleaned up
    truncated = _raw_multipart_body(
        "trunc",
        [([("Content-Disposition", 'form-data; name="file"; filename="t.bin"')], b"partial")],
        close=False,
    )
    trunc_resp = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        content=truncated,
        headers={"Content-Type": "multipart/form-data; boundary=trunc"},
    )
    assert trunc_resp.status_code == 422, trunc_resp.text
    assert len(_uploads_files(capped, project_id, server=True)) == 1

    # Non-multipart Content-Type rejected 422
    wrong_ct = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        json={"source_path": "/etc/passwd"},
    )
    assert wrong_ct.status_code == 422, wrong_ct.text


def test_checksum_bytes_lengths_and_client_path_rejections(online) -> None:
    client, settings, state = online
    project_id = _seed_online_project(client, settings, state["user_id"])
    login = sign_in(client)
    client.headers["X-CSRF-Token"] = login["csrf_token"]
    payload = b"verify-me"

    # expected_bytes mismatch -> 422
    bad_bytes = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("v.bin", payload)},
        data={"expected_bytes": str(len(payload) + 1)},
    )
    assert bad_bytes.status_code == 422, bad_bytes.text

    # expected_sha256 mismatch -> 422
    bad_sha = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("v.bin", payload)},
        data={"expected_sha256": "0" * 64},
    )
    assert bad_sha.status_code == 422, bad_sha.text

    # Client path fields & metadata_json path keys rejected 422
    for field in ("source_path", "path", "absolute_path", "uri"):
        resp = client.post(
            f"/api/v1/projects/{project_id}/files/upload",
            files={"file": ("v.bin", payload)},
            data={field: "/etc/passwd"},
        )
        assert resp.status_code == 422, (field, resp.text)

    for forbidden_key in ("path", "absolute_path"):
        resp = client.post(
            f"/api/v1/projects/{project_id}/files/upload",
            files={"file": ("v.bin", payload)},
            data={"metadata_json": json.dumps({forbidden_key: "/etc/passwd"})},
        )
        assert resp.status_code == 422, (forbidden_key, resp.text)

    # DB column length validations -> 422
    for field, value in (
        ("idempotency_key", "k" * 121),
        ("kind", "k" * 81),
        ("name", "n" * 301),
        ("mime_type", "text/" + "a" * 156),
    ):
        resp = client.post(
            f"/api/v1/projects/{project_id}/files/upload",
            files={"file": ("v.bin", payload)},
            data={field: value},
        )
        assert resp.status_code == 422, (field, resp.text)

    # Zero files or artifacts persisted across all rejected uploads
    assert _uploads_files(settings, project_id, server=True) == []
    with Session(client.app.state.engine) as session:
        assert session.exec(select(Artifact).where(Artifact.project_id == project_id)).all() == []


def test_db_commit_failure_rolls_back_and_cleans_published_file(online, monkeypatch) -> None:
    client, settings, state = online
    project_id = _seed_online_project(client, settings, state["user_id"])
    login = sign_in(client)
    client.headers["X-CSRF-Token"] = login["csrf_token"]

    original_create = ArtifactRepository.create_generated_file

    def fail_commit(self, *args, **kwargs):
        env = original_create(self, *args, **kwargs)
        original_session_commit = self._s.commit

        def broken_commit():
            self._s.commit = original_session_commit
            raise RuntimeError("simulated db commit failure")

        self._s.commit = broken_commit
        return env

    monkeypatch.setattr(ArtifactRepository, "create_generated_file", fail_commit)
    with pytest.raises(RuntimeError, match="simulated db commit failure"):
        client.post(
            f"/api/v1/projects/{project_id}/files/upload",
            files={"file": ("rollback.bin", b"must-not-linger")},
            data={"idempotency_key": "rollback-key"},
        )

    assert _uploads_files(settings, project_id, server=True) == []
    with Session(client.app.state.engine) as session:
        assert session.exec(select(Artifact).where(Artifact.project_id == project_id)).all() == []
        assert (
            session.exec(
                select(IdempotencyKey).where(
                    IdempotencyKey.project_id == project_id,
                    IdempotencyKey.tool_name == "artifact.upload",
                )
            ).all()
            == []
        )


def test_idempotency_replay_and_409_conflict_cleanup(online) -> None:
    client, settings, state = online
    project_id = _seed_online_project(client, settings, state["user_id"])
    login = sign_in(client)
    client.headers["X-CSRF-Token"] = login["csrf_token"]

    payload = b"idempotent content bytes"
    first = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("doc.txt", payload, "text/plain")},
        data={"kind": "document", "idempotency_key": "idem-1"},
    )
    assert first.status_code == 200, first.text
    first_data = first.json()["data"]
    assert first_data["replayed"] is False
    assert "x-idempotency-replay" not in first.headers
    files_after_first = _uploads_files(settings, project_id, server=True)
    assert len(files_after_first) == 1

    # Exact replay -> 200, replayed=True, same artifact_id, staged duplicate unlinked
    replay = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("doc.txt", payload, "text/plain")},
        data={"kind": "document", "idempotency_key": "idem-1"},
    )
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("x-idempotency-replay") == "true"
    replay_data = replay.json()["data"]
    assert replay_data["replayed"] is True
    assert replay_data["artifact_id"] == first_data["artifact_id"]
    assert replay_data["uri"] == first_data["uri"]
    assert replay_data["download_uri"] == first_data["download_uri"]
    assert _uploads_files(settings, project_id, server=True) == files_after_first

    # Same key + different bytes -> 409 conflict & staged file unlinked
    diff_bytes = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("doc.txt", b"different bytes", "text/plain")},
        data={"kind": "document", "idempotency_key": "idem-1"},
    )
    assert diff_bytes.status_code == 409, diff_bytes.text
    assert _uploads_files(settings, project_id, server=True) == files_after_first

    # Same key + same bytes + different metadata -> 409 conflict & staged file unlinked
    diff_meta = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("doc.txt", payload, "text/plain")},
        data={"kind": "receipt", "idempotency_key": "idem-1"},
    )
    assert diff_meta.status_code == 409, diff_meta.text
    assert _uploads_files(settings, project_id, server=True) == files_after_first
    assert files_after_first[0].read_bytes() == payload
    with Session(client.app.state.engine) as session:
        assert (
            len(session.exec(select(Artifact).where(Artifact.project_id == project_id)).all()) == 1
        )


@pytest.mark.parametrize(
    ("raw_name", "expected_ext", "expected_display"),
    [
        ("../../etc/passwd", "", "passwd"),
        ("..\\..\\windows\\receipt.PDF", ".pdf", "receipt.PDF"),
        ("nested/dir/archive.tar.gz", ".gz", "archive.tar.gz"),
        ("a/b/.hidden", "", ".hidden"),
        ("evil.php;1", "", "evil.php;1"),
        ("a/b/..", "", None),
    ],
)
def test_traversal_filename_sanitization(
    online, raw_name: str, expected_ext: str, expected_display: str | None
) -> None:
    client, settings, state = online
    project_id = _seed_online_project(client, settings, state["user_id"])
    login = sign_in(client)
    client.headers["X-CSRF-Token"] = login["csrf_token"]

    resp = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": (raw_name, b"safe-bytes", "application/octet-stream")},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    uri = data["uri"]
    assert uri.startswith(f"/generated-assets/projects/{project_id}/uploads/")
    assert ".." not in uri and "\\" not in uri and ";" not in uri
    filename = data["filename"]
    assert filename.endswith(expected_ext)
    stem = filename.removesuffix(expected_ext) if expected_ext else filename
    assert len(stem) == 32 and all(ch in "0123456789abcdef" for ch in stem)
    assert data["artifact"]["name"] == expected_display


def test_foreign_and_missing_404_indistinguishability(online) -> None:
    client, settings, state = online
    owner_user = state["user_id"]
    foreign_user = str(uuid4())
    own_project = _seed_online_project(client, settings, owner_user)
    own_other_project = _seed_online_project(client, settings, owner_user)
    foreign_project = _seed_online_project(client, settings, foreign_user)
    other_own_record = _create_resource_record(client.app.state.engine, own_other_project)
    foreign_record = _create_resource_record(client.app.state.engine, foreign_project)

    login = sign_in(client)
    client.headers["X-CSRF-Token"] = login["csrf_token"]

    # Foreign project vs missing project -> identical 404
    foreign_proj_resp = client.post(
        f"/api/v1/projects/{foreign_project}/files/upload",
        files={"file": ("f.bin", b"x")},
    )
    missing_proj_resp = client.post(
        "/api/v1/projects/999999/files/upload",
        files={"file": ("f.bin", b"x")},
    )
    assert foreign_proj_resp.status_code == 404
    assert missing_proj_resp.status_code == 404
    assert foreign_proj_resp.json() == missing_proj_resp.json()

    # Missing vs foreign-project vs other-owned-project resource_record_id -> identical 404
    missing_rec_resp = client.post(
        f"/api/v1/projects/{own_project}/files/upload",
        files={"file": ("f.bin", b"x")},
        data={"resource_record_id": "999999"},
    )
    foreign_rec_resp = client.post(
        f"/api/v1/projects/{own_project}/files/upload",
        files={"file": ("f.bin", b"x")},
        data={"resource_record_id": str(foreign_record)},
    )
    other_own_rec_resp = client.post(
        f"/api/v1/projects/{own_project}/files/upload",
        files={"file": ("f.bin", b"x")},
        data={"resource_record_id": str(other_own_record)},
    )
    assert missing_rec_resp.status_code == 404
    assert foreign_rec_resp.status_code == 404
    assert other_own_rec_resp.status_code == 404
    assert missing_rec_resp.json() == foreign_rec_resp.json() == other_own_rec_resp.json()
    assert _uploads_files(settings, own_project, server=True) == []

    # Foreign user cannot download an uploaded artifact -> 404
    uploaded = client.post(
        f"/api/v1/projects/{own_project}/files/upload",
        files={"file": ("private.bin", b"secret-content")},
    )
    assert uploaded.status_code == 200
    download_uri = uploaded.json()["data"]["download_uri"]
    state["user_id"] = foreign_user
    sign_in(client)
    assert client.get(download_uri).status_code == 404


def test_project_delete_cleans_uploaded_files_and_records(api, project_id: int) -> None:
    settings = api.app.state.settings
    resp = api.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("cleanup.bin", b"cleanup-bytes")},
        data={"idempotency_key": "cleanup-idem"},
    )
    assert resp.status_code == 200, resp.text
    uploaded_files = _uploads_files(settings, project_id, server=False)
    assert len(uploaded_files) == 1
    stored_file = uploaded_files[0]
    assert stored_file.exists()

    with Session(api.app.state.engine) as session:
        project = session.get(Project, project_id)
        assert project is not None
        result = asyncio.run(
            ProjectCleanupService(session, settings).delete(
                project_id,
                confirmation={
                    "permanent": True,
                    "project_id": project_id,
                    "project_slug": project.slug,
                },
            )
        )
        assert result.status == "deleted", result
        assert session.exec(select(Artifact).where(Artifact.project_id == project_id)).all() == []
        assert (
            session.exec(
                select(IdempotencyKey).where(IdempotencyKey.project_id == project_id)
            ).all()
            == []
        )
    assert not stored_file.exists()


def test_explicit_mime_type_validation_and_download_roundtrip(online) -> None:
    client, settings, state = online
    project_id = _seed_online_project(client, settings, state["user_id"])
    login = sign_in(client)
    client.headers["X-CSRF-Token"] = login["csrf_token"]

    # Invalid / non-ASCII / parameterized explicit MIME values must fail 422 before persistence
    for bad_mime in (
        "\u2603/test",
        "text/plain; charset=\u2603",
        "not-a-mime",
        "text/",
        "/plain",
        "text/plain; charset=utf-8",
        "application/pdf\r\nX-Inject: 1",
    ):
        resp = client.post(
            f"/api/v1/projects/{project_id}/files/upload",
            files={"file": ("ok.bin", b"mime-test-bytes")},
            data={"mime_type": bad_mime, "idempotency_key": f"bad-mime-{uuid4().hex[:8]}"},
        )
        assert resp.status_code == 422, (bad_mime, resp.text)

    assert _uploads_files(settings, project_id, server=True) == []
    with Session(client.app.state.engine) as session:
        assert session.exec(select(Artifact).where(Artifact.project_id == project_id)).all() == []
        assert (
            session.exec(
                select(IdempotencyKey).where(
                    IdempotencyKey.project_id == project_id,
                    IdempotencyKey.tool_name == "artifact.upload",
                )
            ).all()
            == []
        )

    # Valid explicit MIME values normalize cleanly and round-trip through GET + artifact.download
    for raw_mime, normalized_mime in (
        ("Application/PDF", "application/pdf"),
        ("image/svg+xml", "image/svg+xml"),
    ):
        payload = f"payload-for-{normalized_mime}".encode()
        uploaded = client.post(
            f"/api/v1/projects/{project_id}/files/upload",
            files={"file": ("valid.bin", payload)},
            data={"mime_type": raw_mime},
        )
        assert uploaded.status_code == 200, (raw_mime, uploaded.text)
        data = uploaded.json()["data"]
        assert data["content_type"] == normalized_mime
        assert data["artifact"]["mime_type"] == normalized_mime
        dl = client.get(data["download_uri"])
        assert dl.status_code == 200, dl.text
        assert dl.content == payload
        if normalized_mime == "image/svg+xml":
            assert dl.headers["content-type"].startswith("application/octet-stream")
            assert dl.headers.get("content-security-policy") == "sandbox"
        else:
            assert dl.headers["content-type"].startswith(normalized_mime)
        op_dl = client.post(
            "/api/v1/operations/artifact.download/call",
            json={"arguments": {"project_id": project_id, "artifact_id": data["artifact_id"]}},
        )
        assert op_dl.status_code == 200, op_dl.text
        assert op_dl.json()["content_type"] == normalized_mime


def test_malformed_numeric_and_deep_json_metadata_returns_422_without_mutation(online) -> None:
    client, settings, state = online
    owner_user = state["user_id"]
    foreign_user = str(uuid4())
    project_id = _seed_online_project(client, settings, owner_user)
    foreign_project = _seed_online_project(client, settings, foreign_user)
    foreign_record = _create_resource_record(client.app.state.engine, foreign_project)
    login = sign_in(client)
    client.headers["X-CSRF-Token"] = login["csrf_token"]

    deep_1100 = '{"a":' + ("[" * 1100) + ("]" * 1100) + "}"
    deep_33 = '{"a":' + ("[" * 33) + ("]" * 33) + "}"
    int4_max = 2**31 - 1
    int4_overflow = 2**31
    for label, form_data in (
        ("expected_bytes_5000_digits", {"expected_bytes": "9" * 5000}),
        ("expected_bytes_gt_int4", {"expected_bytes": str(int4_overflow)}),
        ("expected_bytes_gt_int64", {"expected_bytes": str(2**63)}),
        ("resource_record_id_gt_int4", {"resource_record_id": str(int4_overflow)}),
        ("resource_record_id_max_int64", {"resource_record_id": str(2**63 - 1)}),
        ("resource_record_id_gt_int64", {"resource_record_id": str(2**63)}),
        ("resource_record_id_5000_digits", {"resource_record_id": "9" * 5000}),
        ("metadata_json_depth_1100", {"metadata_json": deep_1100}),
        ("metadata_json_depth_33", {"metadata_json": deep_33}),
        ("provenance_json_depth_1100", {"provenance_json": deep_1100}),
        ("provenance_json_depth_33", {"provenance_json": deep_33}),
        ("metadata_json_nan", {"metadata_json": '{"x": NaN}'}),
        ("provenance_json_infinity", {"provenance_json": '{"x": Infinity}'}),
        ("metadata_json_exp_pos_inf", {"metadata_json": '{"x": 1e999}'}),
        ("metadata_json_exp_neg_inf", {"metadata_json": '{"x": -1e999}'}),
        ("metadata_json_nested_exp_inf", {"metadata_json": '{"a": [{"b": 1e309}]}'}),
        ("provenance_json_exp_pos_inf", {"provenance_json": '{"x": 1e999}'}),
        ("provenance_json_exp_neg_inf", {"provenance_json": '{"a": [-1e500]}'}),
        ("metadata_json_lone_surrogate_val", {"metadata_json": '{"x": "\\ud800"}'}),
        ("metadata_json_lone_surrogate_key", {"metadata_json": '{"\\ud800": "x"}'}),
        ("metadata_json_nested_surrogate", {"metadata_json": '{"a": [{"\\udfff": "\\udc00"}]}'}),
        ("provenance_json_lone_surrogate_val", {"provenance_json": '{"x": "\\ud800"}'}),
        ("provenance_json_lone_surrogate_key", {"provenance_json": '{"\\ud83d": 1}'}),
        ("provenance_json_nested_surrogate", {"provenance_json": '{"a": ["\\udfff"]}'}),
    ):
        resp = client.post(
            f"/api/v1/projects/{project_id}/files/upload",
            files={"file": ("bad-meta.bin", b"payload")},
            data=form_data,
        )
        assert resp.status_code == 422, (label, resp.status_code, resp.text)
        body = resp.json()
        assert body["code"] == -32602

    # Representable max int4 expected_bytes parses and reports byte-count mismatch (422)
    mismatch_int4 = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("bad-bytes.bin", b"payload")},
        data={"expected_bytes": str(int4_max)},
    )
    assert mismatch_int4.status_code == 422, mismatch_int4.text
    assert "expected_bytes" in mismatch_int4.text

    # Out-of-range project_id in URL path fails 422 rather than PostgreSQL int4 overflow
    for bad_project_id in (int4_overflow, 2**63 - 1, 2**63):
        overflow_proj = client.post(
            f"/api/v1/projects/{bad_project_id}/files/upload",
            files={"file": ("bad-proj.bin", b"payload")},
        )
        assert overflow_proj.status_code == 422, (bad_project_id, overflow_proj.text)

    # Zero artifacts, receipts, or files created across all invalid cases
    assert _uploads_files(settings, project_id, server=True) == []
    with Session(client.app.state.engine) as session:
        assert session.exec(select(Artifact).where(Artifact.project_id == project_id)).all() == []
        assert (
            session.exec(
                select(IdempotencyKey).where(
                    IdempotencyKey.project_id == project_id,
                    IdempotencyKey.tool_name == "artifact.upload",
                )
            ).all()
            == []
        )

    # Representable max int4 missing project_id and resource_record_id stay indistinguishable 404
    missing_proj = client.post(
        f"/api/v1/projects/{int4_max}/files/upload",
        files={"file": ("ok.bin", b"payload")},
    )
    foreign_proj_resp = client.post(
        f"/api/v1/projects/{foreign_project}/files/upload",
        files={"file": ("ok.bin", b"payload")},
    )
    assert missing_proj.status_code == 404
    assert foreign_proj_resp.status_code == 404
    assert missing_proj.json() == foreign_proj_resp.json()

    max_missing = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("ok.bin", b"payload")},
        data={"resource_record_id": str(int4_max)},
    )
    foreign_rec = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("ok.bin", b"payload")},
        data={"resource_record_id": str(foreign_record)},
    )
    assert max_missing.status_code == 404
    assert foreign_rec.status_code == 404
    assert max_missing.json() == foreign_rec.json()
    assert _uploads_files(settings, project_id, server=True) == []

    # Input schema and Settings enforce the same PostgreSQL int4 + JSON safety contract
    for bad_input in (
        {"project_id": int4_overflow},
        {"project_id": project_id, "resource_record_id": int4_overflow},
        {"project_id": project_id, "expected_bytes": int4_overflow},
        {"project_id": project_id, "metadata_json": {"x": float("inf")}},
        {"project_id": project_id, "provenance_json": {"x": "\ud800"}},
    ):
        with pytest.raises(PydanticValidationError):
            ArtifactUploadInput.model_validate(bad_input)
    ok_inp = ArtifactUploadInput.model_validate(
        {
            "project_id": int4_max,
            "resource_record_id": int4_max,
            "expected_bytes": int4_max,
            "metadata_json": {"score": 3.14, "label": "café 🚀"},
            "provenance_json": {"origin": "日本語"},
        }
    )
    assert ok_inp.project_id == int4_max
    with pytest.raises(PydanticValidationError):
        Settings(max_upload_bytes=int4_overflow)

    # Valid finite numbers, Unicode, valid surrogate-pair escape, and bounded nesting round-trip
    valid_meta_raw = (
        '{"nested":'
        + ("[" * 10)
        + "1"
        + ("]" * 10)
        + ',"score":3.14,"small":-1e-100,"big":1e100,"label":"caf\\u00e9 日本語 \\ud83d\\ude80"}'
    )
    valid_prov_raw = '{"reviewer":"日本語","emoji":"\\ud83d\\ude80","ratio":0.5}'
    idem_valid = "valid-json-roundtrip-" + uuid4().hex[:8]
    ok = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("ok.bin", b"payload")},
        data={
            "metadata_json": valid_meta_raw,
            "provenance_json": valid_prov_raw,
            "idempotency_key": idem_valid,
        },
    )
    assert ok.status_code == 200, ok.text
    ok_data = ok.json()["data"]
    assert ok_data["artifact"]["metadata_json"]["score"] == 3.14
    assert ok_data["artifact"]["metadata_json"]["label"] == "café 日本語 🚀"
    assert ok_data["artifact"]["provenance_json"]["emoji"] == "🚀"
    assert ok_data["artifact"]["provenance_json"]["ratio"] == 0.5

    # Replay, artifact metadata read, and file download all succeed with exact data
    replay = client.post(
        f"/api/v1/projects/{project_id}/files/upload",
        files={"file": ("ok.bin", b"payload")},
        data={
            "metadata_json": valid_meta_raw,
            "provenance_json": valid_prov_raw,
            "idempotency_key": idem_valid,
        },
    )
    assert replay.status_code == 200, replay.text
    assert replay.headers.get("x-idempotency-replay") == "true"
    assert replay.json()["data"]["replayed"] is True
    assert replay.json()["data"]["artifact_id"] == ok_data["artifact_id"]

    meta_read = client.get(f"/api/v1/artifacts/{ok_data['artifact_id']}")
    assert meta_read.status_code == 200, meta_read.text
    meta_body = meta_read.json()
    assert meta_body["metadata_json"]["label"] == "café 日本語 🚀"
    assert meta_body["metadata_json"]["score"] == 3.14
    assert meta_body["provenance_json"]["reviewer"] == "日本語"
    assert meta_body["provenance_json"]["emoji"] == "🚀"

    dl = client.get(ok_data["download_uri"])
    assert dl.status_code == 200, dl.text
    assert dl.content == b"payload"


def test_direct_repository_rejects_out_of_range_ids_and_unsafe_json(api, project_id: int) -> None:
    settings = api.app.state.settings
    uploads_dir = settings.generated_assets_dir.resolve() / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    staged = uploads_dir / f"{uuid4().hex}.bin"
    payload = b"repo-guard-bytes"
    staged.write_bytes(payload)
    os.chmod(staged, 0o600)
    uri = (
        "/generated-assets/"
        + staged.relative_to(settings.generated_assets_dir.resolve()).as_posix()
    )
    sha = hashlib.sha256(payload).hexdigest()
    int4_overflow = 2**31
    try:
        with Session(api.app.state.engine) as session:
            repo = ArtifactRepository(session)
            for kwargs in (
                {"project_id": int4_overflow},
                {"resource_record_id": int4_overflow},
                {"size_bytes": int4_overflow},
                {"metadata_json": {"bad": float("inf")}},
                {"metadata_json": {"bad": "\ud800"}},
                {"provenance_json": {"\udc00": "bad"}},
                {"provenance_json": {"bad": float("nan")}},
            ):
                call_kwargs = {
                    "asset_root": settings.generated_assets_dir,
                    "path": staged,
                    "project_id": project_id,
                    "kind": "file",
                    "uri": uri,
                    "size_bytes": len(payload),
                    "sha256": sha,
                    "request_sha256": sha,
                    **kwargs,
                }
                with pytest.raises(ValidationError):
                    repo.create_uploaded_file(**call_kwargs)
            assert (
                session.exec(select(Artifact).where(Artifact.project_id == project_id)).all() == []
            )
    finally:
        if staged.exists():
            staged.unlink()


def test_content_length_wire_allowance_and_malformed_header_bounds(tmp_path: Path) -> None:
    max_file_bytes = 2**31 - 1
    assert Settings(max_upload_bytes=max_file_bytes).max_upload_bytes == max_file_bytes
    max_wire_bytes = max_file_bytes + MAX_UPLOAD_METADATA_BYTES + _MAX_MULTIPART_OVERHEAD_BYTES
    assert max_wire_bytes == 2147614719

    boundary = "stackos-r4-boundary"
    tiny_body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="tiny.bin"\r\n'
        "Content-Type: application/octet-stream\r\n"
        "\r\n"
        "ok\r\n"
        f"--{boundary}--\r\n"
    ).encode()
    asset_root = tmp_path / "assets"
    uploads_dir = asset_root / "uploads"
    uploads_dir.mkdir(parents=True)

    def _make_request(content_length: str) -> tuple[Request, list[bool]]:
        stream_read: list[bool] = []
        sent = False

        async def _receive() -> dict[str, object]:
            nonlocal sent
            stream_read.append(True)
            if not sent:
                sent = True
                return {"type": "http.request", "body": tiny_body, "more_body": False}
            return {"type": "http.request", "body": b"", "more_body": False}

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "http",
            "path": "/api/v1/projects/1/files/upload",
            "raw_path": b"/api/v1/projects/1/files/upload",
            "query_string": b"",
            "headers": [
                (b"content-type", f"multipart/form-data; boundary={boundary}".encode("latin-1")),
                (b"content-length", content_length.encode("latin-1")),
            ],
        }
        return Request(scope, _receive), stream_read

    # Permitted multipart overhead above int4 max (up to max_wire_bytes) enters streaming cleanly
    for allowed_cl in (str(max_file_bytes + 100), str(max_wire_bytes)):
        req, stream_read = _make_request(allowed_cl)
        streamed = asyncio.run(
            _stream_multipart_upload(
                req,
                asset_root=asset_root,
                uploads_dir=uploads_dir,
                max_upload_bytes=max_file_bytes,
            )
        )
        try:
            assert stream_read, allowed_cl
            assert streamed.file_bytes == 2
            assert streamed.temp_path.read_bytes() == b"ok"
        finally:
            if streamed.temp_path.exists():
                streamed.temp_path.unlink()

    # Valid Content-Length exceeding max_wire_bytes rejects via UploadTooLargeError (413) early
    for oversized_cl in (str(max_wire_bytes + 1), str(2**63)):
        req, stream_read = _make_request(oversized_cl)
        with pytest.raises(UploadTooLargeError) as exc_info:
            asyncio.run(
                _stream_multipart_upload(
                    req,
                    asset_root=asset_root,
                    uploads_dir=uploads_dir,
                    max_upload_bytes=max_file_bytes,
                )
            )
        assert exc_info.value.max_bytes == max_file_bytes
        assert stream_read == [], oversized_cl

    # Malformed and numerically abusive Content-Length headers reject via ValidationError (422)
    for bad_cl in (
        "",
        "   ",
        "-1",
        "+10",
        "abc",
        "10, 10",
        "12.5",
        "9" * 5000,
        "0" * 5000 + "1",
        " " * 100 + "10",
    ):
        req, stream_read = _make_request(bad_cl)
        with pytest.raises(ValidationError):
            asyncio.run(
                _stream_multipart_upload(
                    req,
                    asset_root=asset_root,
                    uploads_dir=uploads_dir,
                    max_upload_bytes=max_file_bytes,
                )
            )
        assert stream_read == [], bad_cl

    assert list(uploads_dir.iterdir()) == []


def test_content_length_http_route_maps_max_cap_413_and_malformed_422(
    api, project_id: int, monkeypatch
) -> None:
    max_file_bytes = 2**31 - 1
    max_wire_bytes = max_file_bytes + MAX_UPLOAD_METADATA_BYTES + _MAX_MULTIPART_OVERHEAD_BYTES
    monkeypatch.setattr(api.app.state.settings, "max_upload_bytes", max_file_bytes)

    boundary = "stackos-r4-http"
    tiny_body = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="tiny.bin"\r\n'
        "Content-Type: application/octet-stream\r\n"
        "\r\n"
        "ok\r\n"
        f"--{boundary}--\r\n"
    ).encode()

    async def _send_with_cl(content_length: str) -> httpx.Response:
        async def _body_gen():
            yield tiny_body

        headers = {
            **dict(api.headers),
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": content_length,
        }
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api.app),
            base_url=str(api.base_url),
        ) as async_client:
            return await async_client.post(
                f"/api/v1/projects/{project_id}/files/upload",
                headers=headers,
                content=_body_gen(),
            )

    over = asyncio.run(_send_with_cl(str(max_wire_bytes + 1)))
    assert over.status_code == 413, over.text
    assert over.json()["detail"]["code"] == "payload_too_large"
    assert over.json()["detail"]["max_bytes"] == max_file_bytes

    for bad_cl in ("-1", "abc", "9" * 5000):
        bad = asyncio.run(_send_with_cl(bad_cl))
        assert bad.status_code == 422, (bad_cl, bad.status_code, bad.text)
        assert bad.json()["code"] == -32602

    assert _uploads_files(api.app.state.settings, project_id, server=False) == []

    allowed = asyncio.run(_send_with_cl(str(max_wire_bytes)))
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["data"]["bytes"] == 2
    assert len(_uploads_files(api.app.state.settings, project_id, server=False)) == 1


def test_concurrent_identical_uploads_serialize_cleanly(api, project_id: int) -> None:
    settings = api.app.state.settings
    payload = b"concurrent-sqlite-payload"
    sha = hashlib.sha256(payload).hexdigest()
    idem = "concurrent-sqlite-" + uuid4().hex[:8]
    uploads_dir = settings.generated_assets_dir.resolve() / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    request_sha = hashlib.sha256(f"{project_id}:{sha}:{idem}".encode()).hexdigest()

    staged_paths: list[Path] = []
    for _ in range(2):
        staged = uploads_dir / f"{uuid4().hex}.bin"
        staged.write_bytes(payload)
        os.chmod(staged, 0o600)
        staged_paths.append(staged)

    barrier = threading.Barrier(2)

    def _run_worker(path: Path) -> tuple[dict, bool]:
        uri = (
            "/generated-assets/"
            + path.relative_to(settings.generated_assets_dir.resolve()).as_posix()
        )
        committed = False
        try:
            with Session(api.app.state.engine) as session:
                barrier.wait(timeout=10)
                result, replayed = ArtifactRepository(session).create_uploaded_file(
                    asset_root=settings.generated_assets_dir,
                    path=path,
                    project_id=project_id,
                    kind="file",
                    uri=uri,
                    size_bytes=len(payload),
                    sha256=sha,
                    request_sha256=request_sha,
                    mime_type="application/octet-stream",
                    idempotency_key=idem,
                )
                committed = not replayed
                return result, replayed
        finally:
            if not committed and path.exists():
                path.unlink()

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(_run_worker, staged_paths))

    assert sum(1 for _, replayed in outcomes if not replayed) == 1
    assert sum(1 for _, replayed in outcomes if replayed) == 1
    assert outcomes[0][0]["data"]["artifact_id"] == outcomes[1][0]["data"]["artifact_id"]
    assert len(_uploads_files(settings, project_id, server=False)) == 1
    with Session(api.app.state.engine) as session:
        assert (
            len(session.exec(select(Artifact).where(Artifact.project_id == project_id)).all()) == 1
        )
        assert (
            len(
                session.exec(
                    select(IdempotencyKey).where(
                        IdempotencyKey.project_id == project_id,
                        IdempotencyKey.tool_name == "artifact.upload",
                        IdempotencyKey.idempotency_key == idem,
                    )
                ).all()
            )
            == 1
        )


def test_real_supabase_postgres_file_upload(monkeypatch, tmp_path: Path) -> None:
    """Real Auth and PostgreSQL upload, concurrency, rollback, conflict, download, and denial."""
    env_file = os.environ.get("STACKOS_TEST_POSTGRES_ENV_FILE")
    if not env_file:
        pytest.skip("requires explicit disposable STACKOS_TEST_POSTGRES_ENV_FILE")

    from stackos.auth import UserPrincipal
    from stackos.config import get_settings
    from stackos.db.connection import make_settings_engine

    monkeypatch.setenv("STACKOS_ENV_FILE", env_file)
    selected = get_settings()
    assert selected.process_role == "server"
    assert selected.supabase_url is not None and selected.supabase_url.startswith(
        "http://127.0.0.1:"
    )
    assert selected.supabase_service_role_key is not None
    users = [f"{uuid4().hex}@example.test" for _ in range(2)]
    password, ids = uuid4().hex, []
    key = selected.supabase_service_role_key.get_secret_value()
    headers = {"apikey": key, "Authorization": "Bearer " + key}
    server_log = (tmp_path / "server.log").open("wb")
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "stackos.server:create_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(selected.port),
        ],
        stdout=server_log,
        stderr=subprocess.STDOUT,
    )
    engine = make_settings_engine(selected)
    suffix = uuid4().hex[:12]
    trigger_fn = f"fail_upload_receipt_{suffix}"
    trigger_name = f"trg_fail_upload_receipt_{suffix}"
    rollback_idem = f"pg-rollback-{suffix}"
    try:
        with httpx.Client(base_url=selected.supabase_url + "/auth/v1", headers=headers) as auth:
            for email in users:
                created_user = auth.post(
                    "/admin/users",
                    json={"email": email, "password": password, "email_confirm": True},
                )
                assert created_user.status_code == 200
                ids.append(created_user.json()["id"])
        with httpx.Client(base_url=selected.server_url, timeout=15) as client:
            deadline = time.monotonic() + 15
            while True:
                try:
                    if client.get("/api/v1/health").status_code == 200:
                        break
                except httpx.ConnectError:
                    pass
                assert process.poll() is None and time.monotonic() < deadline
                time.sleep(0.1)
            client.headers["Origin"] = selected.server_url or ""

            def login(email: str) -> None:
                res = client.post("/api/v1/auth/login", json={"email": email, "password": password})
                assert res.status_code == 200, res.text
                client.headers["X-CSRF-Token"] = res.json()["csrf_token"]

            login(users[0])
            proj_resp = client.post(
                "/api/v1/projects",
                json={
                    "slug": "pg-upload-" + uuid4().hex[:8],
                    "name": "PG Upload",
                    "domain": "pg-upload.test",
                    "locale": "en",
                },
            )
            assert proj_resp.status_code == 201, proj_resp.text
            project_id = int(proj_resp.json()["data"]["id"])

            payload = b"real-postgres-upload-bytes"
            sha = hashlib.sha256(payload).hexdigest()
            idem = "pg-idem-" + uuid4().hex[:8]
            first = client.post(
                f"/api/v1/projects/{project_id}/files/upload",
                files={"file": ("pg.bin", payload, "application/octet-stream")},
                data={
                    "expected_bytes": str(len(payload)),
                    "expected_sha256": sha,
                    "idempotency_key": idem,
                },
            )
            assert first.status_code == 200, first.text
            first_data = first.json()["data"]
            assert first_data["replayed"] is False
            assert first_data["sha256"] == sha

            replay = client.post(
                f"/api/v1/projects/{project_id}/files/upload",
                files={"file": ("pg.bin", payload, "application/octet-stream")},
                data={
                    "expected_bytes": str(len(payload)),
                    "expected_sha256": sha,
                    "idempotency_key": idem,
                },
            )
            assert replay.status_code == 200, replay.text
            assert replay.json()["data"]["replayed"] is True
            assert replay.json()["data"]["artifact_id"] == first_data["artifact_id"]

            conflict = client.post(
                f"/api/v1/projects/{project_id}/files/upload",
                files={"file": ("pg.bin", b"other-bytes", "application/octet-stream")},
                data={"idempotency_key": idem},
            )
            assert conflict.status_code == 409, conflict.text

            downloaded = client.get(first_data["download_uri"])
            assert downloaded.status_code == 200
            assert downloaded.content == payload

            # 1. Simultaneous identical uploads over HTTP against the live server
            concurrent_payload = b"real-postgres-concurrent-http-bytes"
            concurrent_sha = hashlib.sha256(concurrent_payload).hexdigest()
            concurrent_idem = f"pg-http-concurrent-{suffix}"
            files_before_http = _uploads_files(selected, project_id, server=True)
            with Session(engine) as db_session:
                artifacts_before_http = len(
                    db_session.exec(select(Artifact).where(Artifact.project_id == project_id)).all()
                )
            http_workers = 3
            http_barrier = threading.Barrier(http_workers)

            def _http_worker(_idx: int) -> httpx.Response:
                with httpx.Client(
                    base_url=selected.server_url,
                    cookies=client.cookies,
                    headers=dict(client.headers),
                    timeout=15,
                ) as worker:
                    http_barrier.wait(timeout=10)
                    return worker.post(
                        f"/api/v1/projects/{project_id}/files/upload",
                        files={
                            "file": (
                                "concurrent.bin",
                                concurrent_payload,
                                "application/octet-stream",
                            )
                        },
                        data={
                            "expected_bytes": str(len(concurrent_payload)),
                            "expected_sha256": concurrent_sha,
                            "idempotency_key": concurrent_idem,
                        },
                    )

            with ThreadPoolExecutor(max_workers=http_workers) as pool:
                http_results = list(pool.map(_http_worker, range(http_workers)))
            assert all(r.status_code == 200 for r in http_results), [
                (r.status_code, r.text) for r in http_results
            ]
            http_datas = [r.json()["data"] for r in http_results]
            assert sum(1 for d in http_datas if d["replayed"] is False) == 1
            assert sum(1 for d in http_datas if d["replayed"] is True) == http_workers - 1
            assert len({d["artifact_id"] for d in http_datas}) == 1
            assert len(_uploads_files(selected, project_id, server=True)) == (
                len(files_before_http) + 1
            )
            with Session(engine) as db_session:
                assert (
                    len(
                        db_session.exec(
                            select(Artifact).where(Artifact.project_id == project_id)
                        ).all()
                    )
                    == artifacts_before_http + 1
                )
                assert (
                    len(
                        db_session.exec(
                            select(IdempotencyKey).where(
                                IdempotencyKey.project_id == project_id,
                                IdempotencyKey.tool_name == "artifact.upload",
                                IdempotencyKey.idempotency_key == concurrent_idem,
                            )
                        ).all()
                    )
                    == 1
                )

            # 2. Overlapping two-connection PostgreSQL row-lock serialization proof
            db_payload = b"real-postgres-direct-concurrent-bytes"
            db_sha = hashlib.sha256(db_payload).hexdigest()
            db_idem = f"pg-db-concurrent-{suffix}"
            db_req_sha = hashlib.sha256(f"{project_id}:{db_sha}:{db_idem}".encode()).hexdigest()
            pg_uploads_dir = (
                selected.generated_assets_dir.resolve() / "projects" / str(project_id) / "uploads"
            )
            pg_uploads_dir.mkdir(parents=True, exist_ok=True)
            files_before_db = _uploads_files(selected, project_id, server=True)
            with Session(engine) as db_session:
                artifacts_before_db = len(
                    db_session.exec(select(Artifact).where(Artifact.project_id == project_id)).all()
                )
            db_staged: list[Path] = []
            for _ in range(2):
                staged = pg_uploads_dir / f"{uuid4().hex}.bin"
                staged.write_bytes(db_payload)
                os.chmod(staged, 0o600)
                db_staged.append(staged)
            db_barrier = threading.Barrier(2)

            def _pg_worker(path: Path) -> tuple[dict, bool]:
                uri = (
                    "/generated-assets/"
                    + path.relative_to(selected.generated_assets_dir.resolve()).as_posix()
                )
                committed = False
                try:
                    with Session(engine) as db_session:
                        db_session.info["user_principal"] = UserPrincipal(
                            ids[0], selected.environment_id or ""
                        )
                        db_session.info["server_environment_id"] = selected.environment_id
                        db_barrier.wait(timeout=10)
                        res_payload, was_replayed = ArtifactRepository(
                            db_session
                        ).create_uploaded_file(
                            asset_root=selected.generated_assets_dir,
                            path=path,
                            project_id=project_id,
                            kind="file",
                            uri=uri,
                            size_bytes=len(db_payload),
                            sha256=db_sha,
                            request_sha256=db_req_sha,
                            mime_type="application/octet-stream",
                            idempotency_key=db_idem,
                        )
                        committed = not was_replayed
                        return res_payload, was_replayed
                finally:
                    if not committed and path.exists():
                        path.unlink()

            with ThreadPoolExecutor(max_workers=2) as pool:
                db_outcomes = list(pool.map(_pg_worker, db_staged))
            assert sum(1 for _, rep in db_outcomes if not rep) == 1
            assert sum(1 for _, rep in db_outcomes if rep) == 1
            assert (
                db_outcomes[0][0]["data"]["artifact_id"]
                == (db_outcomes[1][0]["data"]["artifact_id"])
            )
            assert len(_uploads_files(selected, project_id, server=True)) == (
                len(files_before_db) + 1
            )
            with Session(engine) as db_session:
                assert (
                    len(
                        db_session.exec(
                            select(Artifact).where(Artifact.project_id == project_id)
                        ).all()
                    )
                    == artifacts_before_db + 1
                )
                assert (
                    len(
                        db_session.exec(
                            select(IdempotencyKey).where(
                                IdempotencyKey.project_id == project_id,
                                IdempotencyKey.tool_name == "artifact.upload",
                                IdempotencyKey.idempotency_key == db_idem,
                            )
                        ).all()
                    )
                    == 1
                )

            # 3. Interrupted receipt commit on real PostgreSQL rolls back with zero orphans
            files_before_rollback = _uploads_files(selected, project_id, server=True)
            with Session(engine) as db_session:
                artifacts_before_rollback = len(
                    db_session.exec(select(Artifact).where(Artifact.project_id == project_id)).all()
                )
                db_session.exec(
                    text(
                        f"CREATE OR REPLACE FUNCTION {trigger_fn}() RETURNS trigger AS $$ "
                        f"BEGIN IF NEW.idempotency_key = '{rollback_idem}' THEN "
                        "RAISE EXCEPTION 'simulated pg receipt failure'; END IF; "
                        "RETURN NEW; END; $$ LANGUAGE plpgsql"
                    )
                )
                db_session.exec(
                    text(
                        f"CREATE TRIGGER {trigger_name} BEFORE INSERT ON idempotency_keys "
                        f"FOR EACH ROW EXECUTE FUNCTION {trigger_fn}()"
                    )
                )
                db_session.commit()

            try:
                failed = client.post(
                    f"/api/v1/projects/{project_id}/files/upload",
                    files={"file": ("rollback.bin", b"must-roll-back", "application/octet-stream")},
                    data={"idempotency_key": rollback_idem},
                )
                assert failed.status_code == 500, failed.text
            finally:
                with Session(engine) as db_session:
                    db_session.exec(
                        text(f"DROP TRIGGER IF EXISTS {trigger_name} ON idempotency_keys")
                    )
                    db_session.exec(text(f"DROP FUNCTION IF EXISTS {trigger_fn}()"))
                    db_session.commit()

            assert _uploads_files(selected, project_id, server=True) == files_before_rollback
            with Session(engine) as db_session:
                assert (
                    len(
                        db_session.exec(
                            select(Artifact).where(Artifact.project_id == project_id)
                        ).all()
                    )
                    == artifacts_before_rollback
                )
                assert (
                    db_session.exec(
                        select(IdempotencyKey).where(
                            IdempotencyKey.project_id == project_id,
                            IdempotencyKey.tool_name == "artifact.upload",
                            IdempotencyKey.idempotency_key == rollback_idem,
                        )
                    ).all()
                    == []
                )

            # Retry after removing the failure succeeds cleanly as a fresh upload
            recovered = client.post(
                f"/api/v1/projects/{project_id}/files/upload",
                files={"file": ("rollback.bin", b"must-roll-back", "application/octet-stream")},
                data={"idempotency_key": rollback_idem},
            )
            assert recovered.status_code == 200, recovered.text
            assert recovered.json()["data"]["replayed"] is False

            # 4. PostgreSQL int4 ID boundaries and JSON scalar serialization safety
            files_before_bounds = _uploads_files(selected, project_id, server=True)
            with Session(engine) as db_session:
                artifacts_before_bounds = len(
                    db_session.exec(select(Artifact).where(Artifact.project_id == project_id)).all()
                )
            int4_max = 2**31 - 1
            int4_overflow = 2**31
            assert (
                client.post(
                    f"/api/v1/projects/{project_id}/files/upload",
                    files={"file": ("int4.bin", b"x")},
                    data={"resource_record_id": str(int4_max)},
                ).status_code
                == 404
            )
            assert (
                client.post(
                    f"/api/v1/projects/{project_id}/files/upload",
                    files={"file": ("int4.bin", b"x")},
                    data={"resource_record_id": str(int4_overflow)},
                ).status_code
                == 422
            )
            assert (
                client.post(
                    f"/api/v1/projects/{int4_max}/files/upload",
                    files={"file": ("int4.bin", b"x")},
                ).status_code
                == 404
            )
            assert (
                client.post(
                    f"/api/v1/projects/{int4_overflow}/files/upload",
                    files={"file": ("int4.bin", b"x")},
                ).status_code
                == 422
            )
            for bad_json_data in (
                {"metadata_json": '{"x": "\\ud800"}'},
                {"metadata_json": '{"x": 1e999}'},
                {"provenance_json": '{"x": "\\ud800"}'},
                {"provenance_json": '{"x": -1e999}'},
            ):
                assert (
                    client.post(
                        f"/api/v1/projects/{project_id}/files/upload",
                        files={"file": ("bad-json.bin", b"x")},
                        data=bad_json_data,
                    ).status_code
                    == 422
                )
            assert _uploads_files(selected, project_id, server=True) == files_before_bounds
            with Session(engine) as db_session:
                assert (
                    len(
                        db_session.exec(
                            select(Artifact).where(Artifact.project_id == project_id)
                        ).all()
                    )
                    == artifacts_before_bounds
                )
            unicode_ok = client.post(
                f"/api/v1/projects/{project_id}/files/upload",
                files={"file": ("unicode.bin", b"ok-bytes")},
                data={
                    "metadata_json": '{"label":"café 🚀","score":3.14}',
                    "provenance_json": '{"note":"日本語"}',
                },
            )
            assert unicode_ok.status_code == 200, unicode_ok.text
            unicode_art_id = unicode_ok.json()["data"]["artifact_id"]
            assert client.get(f"/api/v1/artifacts/{unicode_art_id}").status_code == 200

            login(users[1])
            assert (
                client.post(
                    f"/api/v1/projects/{project_id}/files/upload",
                    files={"file": ("foreign.bin", b"no")},
                ).status_code
                == 404
            )
            assert client.get(first_data["download_uri"]).status_code == 404
    finally:
        with contextlib.suppress(Exception), Session(engine) as db_session:
            db_session.exec(text(f"DROP TRIGGER IF EXISTS {trigger_name} ON idempotency_keys"))
            db_session.exec(text(f"DROP FUNCTION IF EXISTS {trigger_fn}()"))
            db_session.commit()
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)
        server_log.close()
        engine.dispose()
        with httpx.Client(base_url=selected.supabase_url + "/auth/v1", headers=headers) as auth:
            for user_id in ids:
                assert auth.delete("/admin/users/" + user_id).status_code == 200
