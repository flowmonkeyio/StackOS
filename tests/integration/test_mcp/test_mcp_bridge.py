"""End-to-end MCP bridge integration tests for host-side artifact.upload round-trips."""

from __future__ import annotations

import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
from sqlmodel import Session, select

from stackos.db.models import Artifact, IdempotencyKey, Project, RunPlanStepStatus
from stackos.mcp.bridge.proxy import AgentBridgeProxy
from stackos.repositories.run_plans import RunPlanRepository
from tests.integration.test_mcp.conftest import MCPClient
from tests.unit.test_server_auth import online as online_fixture
from tests.unit.test_server_auth import sign_in

online = online_fixture


def _rpc_call(
    proxy: AgentBridgeProxy,
    client: Any,
    *,
    request_id: int,
    name: str,
    arguments: dict[str, Any],
) -> dict[str, Any]:
    payload = {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    raw = proxy.handle(client, payload=payload, line=json.dumps(payload), request_id=request_id)
    return json.loads(raw)["result"]


def _toolbox_call(
    proxy: AgentBridgeProxy,
    client: Any,
    *,
    request_id: int,
    tool_name: str,
    arguments: dict[str, Any],
    run_id: int | None = None,
) -> dict[str, Any]:
    params_args: dict[str, Any] = {"tool_name": tool_name, "arguments": arguments}
    if run_id is not None:
        params_args["run_id"] = run_id
    return _rpc_call(
        proxy,
        client,
        request_id=request_id,
        name="toolbox.call",
        arguments=params_args,
    )


def _init_proxy(proxy: AgentBridgeProxy, client: Any) -> None:
    init_body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "bridge-upload-test", "version": "1"},
            },
        }
    )
    proxy.request_daemon(client, init_body)


def _start_step(
    engine: Any,
    project_id: int,
    *,
    tools: list[str],
    step_id: str = "upload",
) -> tuple[int, int, str]:
    with Session(engine) as session:
        plans = RunPlanRepository(session)
        plan = plans.create(
            project_id=project_id,
            run_plan_json={
                "schema_version": "stackos.run-plan.v1",
                "key": "bridge-upload-" + uuid4().hex[:8],
                "title": "Bridge Upload Fixture",
                "grants": {"step_tools": {step_id: tools}},
                "steps": [{"id": step_id, "title": "Upload step"}],
            },
        ).data
        started = plans.start(plan.id, project_id=project_id).data
        plans.claim_step(run_plan_id=plan.id, run_id=started.run_id, step_id=step_id)
        assert started.run_id is not None and started.run_token is not None
        return plan.id, started.run_id, started.run_token


def _finish_step(engine: Any, *, run_plan_id: int, run_id: int, step_id: str = "upload") -> None:
    with Session(engine) as session:
        RunPlanRepository(session).record_step(
            run_plan_id=run_plan_id,
            run_id=run_id,
            step_id=step_id,
            status=RunPlanStepStatus.SUCCESS,
            result_json={"ok": True},
        )


def test_standalone_bridge_upload_download_delete_round_trip(
    mcp_client: MCPClient,
    seeded_project: dict[str, Any],
    tmp_path: Path,
) -> None:
    project_id = seeded_project["data"]["id"]
    project_slug = seeded_project["data"]["slug"]
    client = mcp_client.test_client
    settings = client.app.state.settings  # type: ignore[union-attr]
    engine = client.app.state.engine  # type: ignore[union-attr]

    proxy = AgentBridgeProxy(
        url="http://127.0.0.1:5180/mcp",
        headers={
            "Authorization": f"Bearer {mcp_client.auth_token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
    )
    _init_proxy(proxy, client)

    # Start global session scoped explicitly to project_id.
    started_session = _rpc_call(
        proxy,
        client,
        request_id=1,
        name="workspace.startSession",
        arguments={"global_session": True, "project_id": project_id},
    )
    assert not started_session.get("isError"), started_session

    # Prepare local source file inside a private client directory.
    client_dir = tmp_path / "host-private-workspace"
    client_dir.mkdir()
    source = client_dir / "deliverable.bin"
    payload = bytes(range(256)) * 7 + b"\nroundtrip-eof"
    source.write_bytes(payload)
    expected_sha = hashlib.sha256(payload).hexdigest()

    # 1. Direct tools/call is hidden behind toolbox.call; toolbox.describe denies without a run.
    desc_denied = _rpc_call(
        proxy,
        client,
        request_id=11,
        name="toolbox.describe",
        arguments={"tool_names": ["artifact.upload"]},
    )
    assert not desc_denied.get("isError"), desc_denied
    assert "artifact.upload" in desc_denied["structuredContent"]["denied_tool_names"]
    assert (
        desc_denied["structuredContent"]["tool_statuses"][0]["reason_code"]
        == "run_plan_step_grant_required"
    )

    direct = _rpc_call(
        proxy,
        client,
        request_id=2,
        name="artifact.upload",
        arguments={"project_id": project_id, "source_path": str(source)},
    )
    assert direct["isError"] is True
    assert "hidden behind toolbox.call" in direct["structuredContent"]["message"]

    # 2. Ungranted toolbox.call without run_id is refused before opening file or uploading.
    no_run = _toolbox_call(
        proxy,
        client,
        request_id=3,
        tool_name="artifact.upload",
        arguments={"project_id": project_id, "source_path": str(source)},
    )
    assert no_run["isError"] is True
    assert no_run["structuredContent"]["data"]["reason"] == "run_context_unavailable"

    # 3. Active step without artifact.upload grant is refused.
    wrong_plan_id, wrong_run_id, _ = _start_step(engine, project_id, tools=["artifact.create"])
    not_granted = _toolbox_call(
        proxy,
        client,
        request_id=4,
        tool_name="artifact.upload",
        run_id=wrong_run_id,
        arguments={"project_id": project_id, "source_path": str(source)},
    )
    assert not_granted["isError"] is True
    assert not_granted["structuredContent"]["data"]["reason"] == "not_granted_to_active_step"
    _finish_step(engine, run_plan_id=wrong_plan_id, run_id=wrong_run_id)

    # 4. Active step granting artifact.upload unlocks toolbox.describe and succeeds end-to-end.
    plan_id, run_id, _ = _start_step(engine, project_id, tools=["artifact.upload"])
    desc_allowed = _rpc_call(
        proxy,
        client,
        request_id=12,
        name="toolbox.describe",
        arguments={
            "project_id": project_id,
            "run_id": run_id,
            "tool_names": ["artifact.upload"],
        },
    )
    assert not desc_allowed.get("isError"), desc_allowed
    assert desc_allowed["structuredContent"]["denied_tool_names"] == []
    assert desc_allowed["structuredContent"]["tool_statuses"][0]["allowed"] is True
    assert (
        desc_allowed["structuredContent"]["tool_statuses"][0]["reason_code"]
        == "active_step_granted"
    )
    uploaded = _toolbox_call(
        proxy,
        client,
        request_id=5,
        tool_name="artifact.upload",
        run_id=run_id,
        arguments={
            "project_id": project_id,
            "source_path": str(source),
            "kind": "export",
            "status": "approved",
            "metadata_json": {"tag": "release", "api_key": "super-secret-value"},
            "provenance_json": {"actor": "spoofed", "note": "bridge-proof"},
            "idempotency_key": "bridge-rt-idem-1",
        },
    )
    assert not uploaded.get("isError"), uploaded
    envelope = uploaded["structuredContent"]
    assert envelope["project_id"] == project_id
    assert envelope["run_id"] == run_id
    data = envelope["data"]
    artifact_id = data["artifact_id"]
    assert data["bytes"] == len(payload)
    assert data["sha256"] == expected_sha
    assert data["replayed"] is False
    assert data["download_uri"] == f"/api/v1/projects/{project_id}/files/artifact/{artifact_id}"
    assert data["uri"].startswith("/generated-assets/uploads/")
    assert data["uri"].endswith(".bin")
    assert str(client_dir) not in json.dumps(envelope)
    assert str(source) not in json.dumps(envelope)
    assert "super-secret-value" not in json.dumps(envelope)
    assert "managed_file_json" not in data["artifact"]
    assert data["artifact"]["provenance_json"]["actor"] == "local-user:operator"
    assert data["artifact"]["provenance_json"]["run_id"] == run_id
    assert data["artifact"]["provenance_json"]["source"] == "artifact.upload"

    uploads_dir = settings.generated_assets_dir / "uploads"
    stored_files = [p for p in uploads_dir.rglob("*") if p.is_file()]
    assert len(stored_files) == 1
    stored_file = stored_files[0]
    assert stored_file.read_bytes() == payload
    assert stat.S_IMODE(stored_file.stat().st_mode) == 0o600

    # 5. Exact idempotency replay returns same artifact_id with replayed=True and no duplicate file.
    replayed = _toolbox_call(
        proxy,
        client,
        request_id=6,
        tool_name="artifact.upload",
        run_id=run_id,
        arguments={
            "project_id": project_id,
            "source_path": str(source),
            "kind": "export",
            "status": "approved",
            "metadata_json": {"tag": "release", "api_key": "super-secret-value"},
            "provenance_json": {"actor": "spoofed", "note": "bridge-proof"},
            "idempotency_key": "bridge-rt-idem-1",
        },
    )
    assert not replayed.get("isError"), replayed
    assert replayed["structuredContent"]["data"]["artifact_id"] == artifact_id
    assert replayed["structuredContent"]["data"]["replayed"] is True
    assert len([p for p in uploads_dir.rglob("*") if p.is_file()]) == 1

    # 6. Conflicting content under the same idempotency_key returns local_upload_failed 409.
    other = client_dir / "other.bin"
    other.write_bytes(b"different-content")
    conflict = _toolbox_call(
        proxy,
        client,
        request_id=7,
        tool_name="artifact.upload",
        run_id=run_id,
        arguments={
            "project_id": project_id,
            "source_path": str(other),
            "idempotency_key": "bridge-rt-idem-1",
        },
    )
    assert conflict["isError"] is True
    assert conflict["structuredContent"]["code"] == "local_upload_failed"
    assert conflict["structuredContent"]["reason"] == "idempotency_conflict"
    assert conflict["structuredContent"]["http_status"] == 409
    assert conflict["structuredContent"]["automatic_retry"] is False

    # 7. Calling artifact.upload without source_path forwards to /mcp for multipart guidance.
    no_source = _toolbox_call(
        proxy,
        client,
        request_id=8,
        tool_name="artifact.upload",
        run_id=run_id,
        arguments={"project_id": project_id},
    )
    assert no_source["isError"] is True
    assert f"/api/v1/projects/{project_id}/files/upload" in json.dumps(no_source)

    # 8. Download round-trip via artifact.download produces byte-identical local file.
    downloaded_path = tmp_path / "downloaded-deliverable.bin"
    downloaded = _toolbox_call(
        proxy,
        client,
        request_id=9,
        tool_name="artifact.download",
        arguments={
            "project_id": project_id,
            "artifact_id": artifact_id,
            "destination_path": str(downloaded_path),
        },
    )
    assert not downloaded.get("isError"), downloaded
    dl_pointer = downloaded["structuredContent"]
    assert dl_pointer["local_path"] == str(downloaded_path)
    assert dl_pointer["sha256"] == expected_sha
    assert dl_pointer["bytes"] == len(payload)
    assert downloaded_path.read_bytes() == payload

    # 9. Finish active run, then permanent project.delete removes managed file & DB rows
    # while preserving host local source & downloaded files.
    _finish_step(engine, run_plan_id=plan_id, run_id=run_id)
    deleted = _toolbox_call(
        proxy,
        client,
        request_id=10,
        tool_name="project.delete",
        arguments={
            "project_id": project_id,
            "confirmation": {
                "permanent": True,
                "project_id": project_id,
                "project_slug": project_slug,
            },
        },
    )
    assert not deleted.get("isError"), deleted
    del_data = deleted["structuredContent"].get("data", deleted["structuredContent"])
    assert del_data["status"] == "deleted", deleted
    assert not stored_file.exists()
    assert source.read_bytes() == payload
    assert downloaded_path.read_bytes() == payload
    with Session(engine) as session:
        assert session.exec(select(Artifact).where(Artifact.project_id == project_id)).all() == []
        assert (
            session.exec(
                select(IdempotencyKey).where(IdempotencyKey.project_id == project_id)
            ).all()
            == []
        )


def test_server_mode_bridge_upload_download_round_trip_and_guards(
    online: tuple[Any, Any, dict[str, Any]],
    tmp_path: Path,
) -> None:
    auth_client, settings, state = online
    engine = auth_client.app.state.engine
    with Session(engine) as session:
        project = Project(
            slug="srv-bridge-" + uuid4().hex[:8],
            name="Server Bridge Project",
            domain="srv-bridge.test",
            locale="en",
            owner_user_id=state["user_id"],
            environment_id=settings.environment_id,
        )
        session.add(project)
        session.commit()
        session.refresh(project)
        assert project.id is not None
        project_id = project.id

    login = sign_in(auth_client)
    cookie_header = "; ".join(f"{name}={val}" for name, val in auth_client.cookies.items())
    csrf_token = login["csrf_token"]
    header_refreshes = 0

    def headers_provider() -> dict[str, str]:
        nonlocal header_refreshes
        header_refreshes += 1
        return {
            "Origin": settings.server_url,
            "Cookie": cookie_header,
            "X-CSRF-Token": csrf_token,
        }

    # Use a fresh httpx client sharing the live ASGI transport with NO ambient cookies
    # or CSRF headers so only headers_provider authenticates every bridge call.
    with httpx.Client(
        transport=auth_client._transport,
        base_url=settings.server_url,
    ) as bridge_client:
        proxy = AgentBridgeProxy(
            url=settings.server_url + "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                "Content-Type": "application/json",
            },
            connected_project_id=project_id,
            headers_provider=headers_provider,
            max_upload_bytes=1024 * 1024,
        )
        _init_proxy(proxy, bridge_client)

        plan_id, run_id, _ = _start_step(engine, project_id, tools=["artifact.upload"])

        # File accessed through a parent-directory symlink (mirrors macOS /tmp -> /private/tmp).
        real_dir = tmp_path / "real-host-dir"
        real_dir.mkdir()
        link_dir = tmp_path / "alias-parent-dir"
        link_dir.symlink_to(real_dir)
        real_file = real_dir / "receipt.pdf"
        payload = b"%PDF-1.7\nserver-mode-bridge-upload-bytes\n" + bytes(range(128))
        real_file.write_bytes(payload)
        expected_sha = hashlib.sha256(payload).hexdigest()
        via_parent_symlink = link_dir / "receipt.pdf"

        # Leaf symlink must be refused locally with zero files stored on server.
        leaf_symlink = real_dir / "leaf-link.pdf"
        leaf_symlink.symlink_to(real_file)
        sym_res = _toolbox_call(
            proxy,
            bridge_client,
            request_id=1,
            tool_name="artifact.upload",
            run_id=run_id,
            arguments={"source_path": str(leaf_symlink)},
        )
        assert sym_res["isError"] is True
        assert sym_res["structuredContent"]["code"] == "local_upload_failed"
        assert sym_res["structuredContent"]["reason"] == "symlink_not_allowed"

        # Cross-project call on connected proxy is refused before upload.
        cross = _toolbox_call(
            proxy,
            bridge_client,
            request_id=2,
            tool_name="artifact.upload",
            run_id=run_id,
            arguments={"project_id": project_id + 999, "source_path": str(via_parent_symlink)},
        )
        assert cross["isError"] is True
        assert "cross-project" in cross["structuredContent"]["message"].lower()

        # Granted upload omits project_id and run_token -> bridge injects both.
        before_refreshes = header_refreshes
        uploaded = _toolbox_call(
            proxy,
            bridge_client,
            request_id=3,
            tool_name="artifact.upload",
            run_id=run_id,
            arguments={
                "source_path": str(via_parent_symlink),
                "kind": "document",
                "mime_type": "application/pdf",
                "idempotency_key": "srv-bridge-idem-1",
            },
        )
        assert not uploaded.get("isError"), uploaded
        assert header_refreshes > before_refreshes
        envelope = uploaded["structuredContent"]
        assert envelope["project_id"] == project_id
        assert envelope["run_id"] == run_id
        data = envelope["data"]
        artifact_id = data["artifact_id"]
        assert data["bytes"] == len(payload)
        assert data["sha256"] == expected_sha
        assert data["uri"].startswith(f"/generated-assets/projects/{project_id}/uploads/")
        assert data["uri"].endswith(".pdf")
        assert data["artifact"]["provenance_json"]["actor"] == (
            f"server-user:{settings.environment_id}:{state['user_id']}"
        )
        assert str(real_dir) not in json.dumps(envelope)
        assert str(link_dir) not in json.dumps(envelope)

        # Round-trip download via bridge artifact.download produces byte-identical file.
        downloaded_path = tmp_path / "server-downloaded.pdf"
        downloaded = _toolbox_call(
            proxy,
            bridge_client,
            request_id=4,
            tool_name="artifact.download",
            arguments={
                "artifact_id": artifact_id,
                "destination_path": str(downloaded_path),
            },
        )
        assert not downloaded.get("isError"), downloaded
        assert downloaded["structuredContent"]["local_path"] == str(downloaded_path)
        assert downloaded_path.read_bytes() == payload

        _finish_step(engine, run_plan_id=plan_id, run_id=run_id)

    # Foreign server user cannot download the uploaded artifact.
    state["user_id"] = str(uuid4())
    sign_in(auth_client)
    assert auth_client.get(data["download_uri"]).status_code == 404


def test_bridge_upload_intercepts_before_mcp_and_blocks_local_failures_without_http(
    mcp_client: MCPClient,
    seeded_project: dict[str, Any],
    tmp_path: Path,
) -> None:
    project_id = seeded_project["data"]["id"]
    client = mcp_client.test_client
    engine = client.app.state.engine  # type: ignore[union-attr]

    proxy = AgentBridgeProxy(
        url="http://127.0.0.1:5180/mcp",
        headers={
            "Authorization": f"Bearer {mcp_client.auth_token}",
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        },
        max_upload_bytes=32,
    )
    _init_proxy(proxy, client)
    started = _rpc_call(
        proxy,
        client,
        request_id=1,
        name="workspace.startSession",
        arguments={"global_session": True, "project_id": project_id},
    )
    assert not started.get("isError"), started
    plan_id, run_id, _ = _start_step(engine, project_id, tools=["artifact.upload"])

    mcp_tool_calls: list[str] = []
    upload_posts: list[str] = []
    original_post = client.post

    def spying_post(url: Any, *args: Any, **kwargs: Any) -> Any:
        url_str = str(url)
        if url_str.endswith("/mcp"):
            content = kwargs.get("content")
            if isinstance(content, str):
                parsed = json.loads(content)
                if parsed.get("method") == "tools/call":
                    tool_name = parsed.get("params", {}).get("name")
                    if isinstance(tool_name, str):
                        mcp_tool_calls.append(tool_name)
        elif "/files/upload" in url_str:
            upload_posts.append(url_str)
        return original_post(url, *args, **kwargs)

    client.post = spying_post  # type: ignore[method-assign]
    try:
        # 1. Valid upload hits /files/upload once and NEVER posts artifact.upload to /mcp.
        good = tmp_path / "ok.txt"
        good.write_bytes(b"small-ok")
        res = _toolbox_call(
            proxy,
            client,
            request_id=2,
            tool_name="artifact.upload",
            run_id=run_id,
            arguments={"project_id": project_id, "source_path": str(good)},
        )
        assert not res.get("isError"), res
        assert "artifact.upload" not in mcp_tool_calls
        assert len(upload_posts) == 1

        # 2. Local failures (missing, oversized, fifo, compact mode) make ZERO upload POSTs.
        fifo = tmp_path / "pipe"
        os.mkfifo(fifo)
        oversized = tmp_path / "too-big.bin"
        oversized.write_bytes(b"x" * 64)

        for req_id, args, expected_reason in (
            (
                3,
                {"project_id": project_id, "source_path": str(tmp_path / "nope.bin")},
                "source_not_found",
            ),
            (4, {"project_id": project_id, "source_path": str(oversized)}, "file_too_large"),
            (5, {"project_id": project_id, "source_path": str(fifo)}, "not_regular_file"),
            (
                6,
                {"project_id": project_id, "source_path": str(good), "response_mode": "compact"},
                "invalid_argument",
            ),
        ):
            failed = _toolbox_call(
                proxy,
                client,
                request_id=req_id,
                tool_name="artifact.upload",
                run_id=run_id,
                arguments=args,
            )
            assert failed["isError"] is True
            assert failed["structuredContent"]["code"] == "local_upload_failed"
            assert failed["structuredContent"]["reason"] == expected_reason
            assert failed["structuredContent"]["automatic_retry"] is False
            assert failed["structuredContent"]["side_effect_uncertain"] is False

        assert "artifact.upload" not in mcp_tool_calls
        assert len(upload_posts) == 1
    finally:
        client.post = original_post  # type: ignore[method-assign]
        _finish_step(engine, run_plan_id=plan_id, run_id=run_id)
