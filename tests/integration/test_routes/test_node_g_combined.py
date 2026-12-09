"""Deterministic Node G combined integration suite.

Exercises the real in-process server ASGI app, Desktop Catalogue adapter,
ServerSession Cookie/CSRF/Origin custody, pinned LocalBinding, connected-runtime
mcp-bridge artifact.upload -> files/upload -> tracker.taskResults -> Desktop
Catalogue SHA-256 download, foreign-user & cross-project zero-mutation denials
across all five surfaces, reconnect-without-replay, and localRuntime.reconcile
receipt/repair-count retention without loopback TCP sockets or live Postgres.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlmodel import Session, select
from typer.testing import CliRunner

from stackos.api.deps import get_settings as api_get_settings
from stackos.cli import app as cli_app
from stackos.cli import daemon_commands
from stackos.cli.server_session import ServerSession
from stackos.db.models import Artifact
from stackos.host_mcp.result import AgentRunResult
from stackos.local_runtime.catalogue import mount_catalogue
from stackos.local_runtime.connection import (
    LocalBinding,
    LocalConnectionStore,
    UpstreamUnavailable,
    connect,
)
from stackos.local_runtime.worker import OutboundWorker
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.tracker import TrackerRepository

SERVER_ORIGIN = "http://127.0.0.1:18510"
CATALOGUE_ORIGIN = "http://127.0.0.1:19511"


class _InProcessServerTransport(httpx.BaseTransport):
    """Route sync httpx.Client calls directly into the real server ASGI app."""

    def __init__(self, inner: httpx.BaseTransport) -> None:
        self._inner = inner
        self.requests: list[tuple[str, str, int]] = []
        self.fault_hook: Callable[[httpx.Request], httpx.Response | None] | None = None

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if self.fault_hook is not None:
            injected = self.fault_hook(request)
            if injected is not None:
                self.requests.append((request.method, request.url.path, injected.status_code))
                return injected
        response = self._inner.handle_request(request)
        self.requests.append((request.method, request.url.path, response.status_code))
        return response

    def close(self) -> None:
        # Owned by the server TestClient fixture; keep alive across client calls.
        pass


def _uploads_files(settings: Any, project_id: int) -> list[tuple[str, bytes]]:
    base = settings.generated_assets_dir / "projects" / str(project_id) / "uploads"
    if not base.exists():
        return []
    return sorted(
        (str(path.relative_to(base)), path.read_bytes())
        for path in base.rglob("*")
        if path.is_file()
    )


def _start_upload_grant_run(engine: Any, project_id: int, *, tools: list[str]) -> tuple[int, str]:
    with Session(engine) as session:
        plans = RunPlanRepository(session)
        plan = plans.create(
            project_id=project_id,
            run_plan_json={
                "schema_version": "stackos.run-plan.v1",
                "key": "node-g-upload-" + uuid4().hex[:8],
                "title": "Node G Upload Grant",
                "grants": {"step_tools": {"upload": tools}},
                "steps": [{"id": "upload", "title": "Upload"}],
            },
        ).data
        started = plans.start(plan.id, project_id=project_id).data
        plans.claim_step(run_plan_id=plan.id, run_id=started.run_id, step_id="upload")
        assert started.run_id is not None and started.run_token is not None
        return started.run_id, started.run_token


@pytest.fixture
def node_g_env(api: TestClient, settings: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    server_settings = settings.model_copy(
        update={
            "process_role": "server",
            "environment_id": "node-g-test",
            "server_url": SERVER_ORIGIN,
            "supabase_url": "http://127.0.0.1:18521",
            "supabase_anon_key": SecretStr("synthetic-anon"),
        }
    )
    api.app.state.settings = server_settings
    api.app.dependency_overrides[api_get_settings] = lambda: server_settings
    api.base_url = httpx.URL(SERVER_ORIGIN)
    api.headers.clear()
    api.headers["Origin"] = SERVER_ORIGIN

    runtime_data = tmp_path / "runtime-data"
    runtime_state = tmp_path / "runtime-state"
    runtime_settings = settings.model_copy(
        update={
            "process_role": "runtime",
            "environment_id": "node-g-test",
            "server_url": SERVER_ORIGIN,
            "host": "127.0.0.1",
            "port": 19511,
            "data_dir": runtime_data,
            "state_dir": runtime_state,
        }
    )
    runtime_settings.ensure_dirs()

    users = {name: str(uuid4()) for name in ("u1", "u2")}

    def supabase_respond(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/user"):
            return httpx.Response(
                200,
                json={
                    "id": request.headers["authorization"].split()[-1],
                    "email_confirmed_at": "2026-11-10T00:00:00Z",
                },
            )
        user_key = json.loads(request.content)["email"].split("@")[0]
        return httpx.Response(
            200, json={"access_token": users[user_key], "refresh_token": "synthetic"}
        )

    original_async_client = httpx.AsyncClient
    monkeypatch.setattr(
        "stackos.auth.httpx.AsyncClient",
        lambda **kw: original_async_client(**kw, transport=httpx.MockTransport(supabase_respond)),
    )

    server_transport = _InProcessServerTransport(api._transport)
    original_sync_client = httpx.Client

    def routed_sync_client(*args: Any, **kwargs: Any) -> httpx.Client:
        if "transport" not in kwargs:
            kwargs["transport"] = server_transport
        return original_sync_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "Client", routed_sync_client)
    monkeypatch.setattr(daemon_commands, "get_settings", lambda: runtime_settings)
    monkeypatch.delenv("STACKOS_WORKSPACE_ROOT", raising=False)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)

    scheduled_jobs: list[tuple[Any, dict[str, Any]]] = []
    monkeypatch.setattr(
        api.app.state.scheduler,
        "add_job",
        lambda fn, **kw: scheduled_jobs.append((fn, kw)),
    )

    catalogue_app = FastAPI()
    mount_catalogue(catalogue_app, runtime_settings)

    def sign_in_runtime(user_name: str) -> str:
        session = ServerSession(runtime_settings)
        if session.path.exists():
            session.path.unlink()
        identity = session.login(f"{user_name}@example.test", "password-123")
        return str(identity["csrf_token"])

    def catalogue_headers(csrf: str) -> dict[str, str]:
        return {"Origin": CATALOGUE_ORIGIN, "X-CSRF-Token": csrf}

    def create_project(user_name: str, slug: str) -> int:
        with httpx.Client(base_url=SERVER_ORIGIN, follow_redirects=False) as client:
            login = client.post(
                "/api/v1/auth/login",
                headers={"Origin": SERVER_ORIGIN},
                json={"email": f"{user_name}@example.test", "password": "password-123"},
            )
            assert login.status_code == 200, login.text
            resp = client.post(
                "/api/v1/projects",
                headers={"Origin": SERVER_ORIGIN, "X-CSRF-Token": login.json()["csrf_token"]},
                json={"slug": slug, "name": slug, "domain": "example.test"},
            )
            assert resp.status_code == 201, resp.text
            return int(resp.json()["data"]["id"])

    def connect_folder(project_id: int, folder: Path) -> LocalBinding:
        session = ServerSession(runtime_settings)
        saved = session.load()
        headers = {
            "Origin": saved.server_url,
            "Cookie": saved.cookie.get_secret_value(),
            "X-CSRF-Token": saved.csrf_token.get_secret_value(),
        }
        store = LocalConnectionStore(runtime_settings.state_dir)
        with httpx.Client(
            base_url=SERVER_ORIGIN, headers=headers, follow_redirects=False
        ) as client:
            return connect(
                client,
                store,
                server_url=SERVER_ORIGIN,
                environment_id=runtime_settings.environment_id,
                project_id=project_id,
                folder=folder,
            )

    def run_mcp_bridge(folder: Path, messages: list[dict[str, Any]]) -> dict[Any, dict[str, Any]]:
        payload_text = "".join(json.dumps(message) + "\n" for message in messages)
        result = CliRunner().invoke(
            cli_app,
            ["mcp-bridge", "--workspace-root", str(folder)],
            input=payload_text,
        )
        assert result.exit_code == 0, result.output
        parsed: dict[Any, dict[str, Any]] = {}
        for line in result.stdout.splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            if "id" in item:
                parsed[item["id"]] = item
        return parsed

    with TestClient(catalogue_app, base_url=CATALOGUE_ORIGIN) as catalogue_client:
        yield {
            "api": api,
            "server_settings": server_settings,
            "runtime_settings": runtime_settings,
            "transport": server_transport,
            "catalogue": catalogue_client,
            "jobs": scheduled_jobs,
            "users": users,
            "sign_in_runtime": sign_in_runtime,
            "catalogue_headers": catalogue_headers,
            "create_project": create_project,
            "connect_folder": connect_folder,
            "run_mcp_bridge": run_mcp_bridge,
        }


def _wait_pending_invocation(
    transport_client: httpx.Client,
    binding: LocalBinding,
    future: Any,
    *,
    previous_id: str | None = None,
) -> dict[str, Any]:
    deadline = time.monotonic() + 10.0
    headers = {
        "Origin": SERVER_ORIGIN,
        "Authorization": f"Bearer {binding.credential.get_secret_value()}",
    }
    while True:
        resp = transport_client.post(
            f"{SERVER_ORIGIN}/api/v1/operations/localRuntime.status/call",
            headers=headers,
            json={
                "arguments": {
                    "project_id": binding.project_id,
                    "connection_id": binding.connection_id,
                }
            },
        )
        assert resp.status_code == 200, resp.text
        observed = resp.json()
        if (
            observed.get("last_known_state") == "pending"
            and observed.get("invocation_id") != previous_id
        ):
            return observed
        assert not future.done(), future.exception()
        assert time.monotonic() < deadline, observed
        time.sleep(0.01)


def test_connected_mcp_bridge_upload_to_task_results_and_catalogue_sha256_download(
    node_g_env: dict[str, Any], tmp_path: Path
) -> None:
    api: TestClient = node_g_env["api"]
    runtime_settings = node_g_env["runtime_settings"]
    catalogue: TestClient = node_g_env["catalogue"]
    jobs: list[tuple[Any, dict[str, Any]]] = node_g_env["jobs"]
    transport: _InProcessServerTransport = node_g_env["transport"]

    csrf = node_g_env["sign_in_runtime"]("u1")
    project_id = node_g_env["create_project"]("u1", "node-g-flow")
    folder = (tmp_path / "workspace-main").resolve()
    folder.mkdir()
    binding = node_g_env["connect_folder"](project_id, folder)
    store = LocalConnectionStore(runtime_settings.state_dir)

    # Create task via Desktop Catalogue and seed its ordinary ticket.
    created = catalogue.post(
        "/api/v1/operations/tracker.createTask/call",
        headers=node_g_env["catalogue_headers"](csrf),
        json={
            "arguments": {
                "project_id": project_id,
                "key": "node-g-task",
                "title": "Node G Combined Flow",
                "response_mode": "raw",
            }
        },
    )
    assert created.status_code == 200, created.text
    with Session(api.app.state.engine) as session:
        TrackerRepository(session).create_ticket(
            project_id=project_id,
            task_key="node-g-task",
            key="node-g-ticket",
            title="Deliver and upload proof",
        )

    # Separate started/claimed single-step run_plan granting ["artifact.upload"].
    upload_run_id, _ = _start_upload_grant_run(
        api.app.state.engine, project_id, tools=["artifact.upload"]
    )
    proof_file = folder / "delivery-proof.png"
    proof_bytes = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 3 + b"node-g-verified-bytes"
    proof_file.write_bytes(proof_bytes)
    expected_sha256 = hashlib.sha256(proof_bytes).hexdigest()

    uploaded_artifact: dict[str, Any] = {}
    runner_phases: list[str] = []

    def runner(command: dict[str, Any], _root: Path, _bound: LocalBinding) -> AgentRunResult:
        phase = command["scope"]["phase"]
        runner_phases.append(phase)
        if phase == "delivery":
            responses = node_g_env["run_mcp_bridge"](
                folder,
                [
                    {
                        "jsonrpc": "2.0",
                        "id": 1,
                        "method": "initialize",
                        "params": {
                            "protocolVersion": "2024-11-05",
                            "capabilities": {},
                            "clientInfo": {"name": "node-g-e2e", "version": "1"},
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 2,
                        "method": "tools/call",
                        "params": {"name": "workspace.startSession", "arguments": {}},
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 3,
                        "method": "tools/call",
                        "params": {
                            "name": "toolbox.call",
                            "arguments": {
                                "tool_name": "artifact.upload",
                                "run_id": upload_run_id,
                                "arguments": {
                                    "source_path": str(proof_file),
                                    "kind": "document",
                                    "name": "Delivery Proof.png",
                                    "mime_type": "image/png",
                                    "provenance_json": {"task_key": "node-g-task"},
                                    "idempotency_key": "node-g-upload-1",
                                    "response_mode": "raw",
                                },
                            },
                        },
                    },
                    {
                        "jsonrpc": "2.0",
                        "id": 4,
                        "method": "tools/call",
                        "params": {
                            "name": "toolbox.call",
                            "arguments": {
                                "tool_name": "artifact.upload",
                                "run_id": upload_run_id,
                                "arguments": {
                                    "run_id": upload_run_id,
                                    "source_path": str(proof_file),
                                    "kind": "document",
                                    "response_mode": "raw",
                                },
                            },
                        },
                    },
                ],
            )
            session_result = responses[2]["result"]
            assert session_result["isError"] is False
            assert session_result["structuredContent"]["project_id"] == project_id
            assert session_result["structuredContent"]["workspace_bound"] is True

            upload_result = responses[3]["result"]
            assert upload_result["isError"] is False, upload_result
            structured = upload_result["structuredContent"]
            assert structured["project_id"] == project_id
            assert structured["run_id"] == upload_run_id
            assert structured["data"]["sha256"] == expected_sha256
            assert structured["data"]["bytes"] == len(proof_bytes)
            assert structured["data"]["replayed"] is False
            assert str(proof_file) not in json.dumps(structured)
            uploaded_artifact.update(structured["data"])

            # Passing run_id inside arguments must be rejected locally by uploads.py:508.
            bad_inner = responses[4]["result"]
            assert bad_inner["isError"] is True
            assert bad_inner["structuredContent"]["code"] == "local_upload_failed"
            assert bad_inner["structuredContent"]["reason"] == "invalid_argument"

        return AgentRunResult(
            0,
            f"{phase}-session",
            {
                "status": "success",
                "summary": f"{phase} completed",
                "outputs": json.dumps({"commit_sha": "b" * 40}),
                "followups": [],
            },
        )

    with httpx.Client(follow_redirects=False, trust_env=False) as worker_client:
        worker = OutboundWorker(worker_client, store, runner, binding=binding)
        # Initial poll registers the computer as connected.
        assert worker.exchange_once()["state"] == "idle"

        # End-to-end AC-2 check: Desktop Catalogue preserves reviewed 422 literal from real server.
        missing_agent = catalogue.post(
            "/api/v1/operations/tracker.startDelivery/call",
            headers=node_g_env["catalogue_headers"](csrf),
            json={
                "arguments": {
                    "project_id": project_id,
                    "task_key": "node-g-task",
                    "connection_id": binding.connection_id,
                    "base_commit_sha": "a" * 40,
                    "response_mode": "raw",
                }
            },
        )
        assert missing_agent.status_code == 422, missing_agent.text
        assert (
            missing_agent.json()["detail"]
            == "Selected delivery_agent is missing or invalid; provide name and instructions."
        )
        assert jobs == []

        # Start connected delivery through Desktop Catalogue.
        started = catalogue.post(
            "/api/v1/operations/tracker.startDelivery/call",
            headers=node_g_env["catalogue_headers"](csrf),
            json={
                "arguments": {
                    "project_id": project_id,
                    "task_key": "node-g-task",
                    "connection_id": binding.connection_id,
                    "base_commit_sha": "a" * 40,
                    "delivery_agent": {
                        "name": "builder",
                        "instructions": "Build",
                        "model": "gpt-6.1-sol",
                    },
                    "review_agent": {
                        "name": "reviewer",
                        "instructions": "Review",
                        "model": "gpt-6.1-sol",
                    },
                    "response_mode": "raw",
                }
            },
        )
        assert started.status_code == 200, started.text
        assert len(jobs) == 1
        fn, job_kwargs = jobs[0]

        with ThreadPoolExecutor() as pool:
            future = pool.submit(fn, **job_kwargs["kwargs"])
            first_pending = _wait_pending_invocation(worker_client, binding, future)
            assert worker.exchange_once()["state"] == "completed"
            _wait_pending_invocation(
                worker_client,
                binding,
                future,
                previous_id=first_pending["invocation_id"],
            )
            assert worker.exchange_once()["state"] == "completed"
            future.result(timeout=10)

    assert runner_phases == ["delivery", "review"]
    artifact_id = uploaded_artifact["artifact_id"]
    assert (
        uploaded_artifact["download_uri"]
        == f"/api/v1/projects/{project_id}/files/artifact/{artifact_id}"
    )

    upload_posts = [
        req
        for req in transport.requests
        if req[0] == "POST" and req[1] == f"/api/v1/projects/{project_id}/files/upload"
    ]
    assert upload_posts == [("POST", f"/api/v1/projects/{project_id}/files/upload", 200)]

    with Session(api.app.state.engine) as session:
        snap = TrackerRepository(session).get(project_id=project_id, task_key="node-g-task")
        assert snap.tickets[0].status == "complete"
        assert snap.tasks[0].metadata_json["delivery"]["status"] == "complete"

    # Desktop Catalogue reads tracker.taskResults and sees the uploaded artifact.
    results = catalogue.post(
        "/api/v1/operations/tracker.taskResults/call",
        headers=node_g_env["catalogue_headers"](csrf),
        json={
            "arguments": {
                "project_id": project_id,
                "task_key": "node-g-task",
                "source_kind": "artifact",
                "response_mode": "raw",
            }
        },
    )
    assert results.status_code == 200, results.text
    items = results.json()["items"]
    assert [item["source_id"] for item in items] == [artifact_id]
    assert items[0]["data"]["provenance_json"]["task_key"] == "node-g-task"
    assert items[0]["data"]["provenance_json"]["run_id"] == upload_run_id

    # Desktop Catalogue downloads artifact bytes and verifies exact SHA-256 + security headers.
    downloaded = catalogue.get(
        f"/api/v1/projects/{project_id}/files/artifact/{artifact_id}",
        headers=node_g_env["catalogue_headers"](csrf),
    )
    assert downloaded.status_code == 200, downloaded.text
    assert downloaded.content == proof_bytes
    assert hashlib.sha256(downloaded.content).hexdigest() == expected_sha256
    assert downloaded.headers["content-type"] == "image/png"
    assert downloaded.headers["content-disposition"].startswith("attachment")
    assert downloaded.headers["x-content-type-options"] == "nosniff"
    assert downloaded.headers["cache-control"] == "no-store"
    assert downloaded.headers["referrer-policy"] == "no-referrer"


def test_foreign_user_and_cross_project_zero_mutation_denials_across_all_five_surfaces(
    node_g_env: dict[str, Any], tmp_path: Path
) -> None:
    api: TestClient = node_g_env["api"]
    server_settings = node_g_env["server_settings"]
    runtime_settings = node_g_env["runtime_settings"]
    catalogue: TestClient = node_g_env["catalogue"]
    jobs: list[tuple[Any, dict[str, Any]]] = node_g_env["jobs"]
    transport: _InProcessServerTransport = node_g_env["transport"]

    # Seed owner u1 with two owned projects (p1, p2) and foreign user u2 with p_foreign.
    csrf_u1 = node_g_env["sign_in_runtime"]("u1")
    p1 = node_g_env["create_project"]("u1", "owner-p1")
    p2 = node_g_env["create_project"]("u1", "owner-p2")
    _p_foreign = node_g_env["create_project"]("u2", "foreign-p3")

    folder1 = (tmp_path / "owner-p1-folder").resolve()
    folder1.mkdir()
    binding1 = node_g_env["connect_folder"](p1, folder1)
    store = LocalConnectionStore(runtime_settings.state_dir)

    with Session(api.app.state.engine) as session:
        repo = TrackerRepository(session)
        repo.create_task(project_id=p1, key="task-p1", title="P1 Task")
        repo.create_ticket(project_id=p1, task_key="task-p1", key="t1", title="T1")
        repo.create_task(project_id=p1, key="task-uncertain", title="P1 Uncertain")
        repo.create_ticket(project_id=p1, task_key="task-uncertain", key="tu", title="TU")
        repo.create_task(project_id=p2, key="task-p2", title="P2 Task")
        repo.create_ticket(project_id=p2, task_key="task-p2", key="t2", title="T2")

    run1_id, run1_token = _start_upload_grant_run(
        api.app.state.engine, p1, tools=["artifact.upload"]
    )
    _run2_id, _run2_token = _start_upload_grant_run(
        api.app.state.engine, p2, tools=["artifact.upload"]
    )

    secret_file = folder1 / "confidential.bin"
    secret_bytes = b"confidential-project-1-artifact-bytes"
    secret_file.write_bytes(secret_bytes)

    # Upload an owned artifact on p1 via connected mcp-bridge.
    bridge_out = node_g_env["run_mcp_bridge"](
        folder1,
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "node-g-authz", "version": "1"},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "toolbox.call",
                    "arguments": {
                        "tool_name": "artifact.upload",
                        "run_id": run1_id,
                        "arguments": {
                            "source_path": str(secret_file),
                            "kind": "document",
                            "name": "Confidential.bin",
                            "provenance_json": {"task_key": "task-p1"},
                            "idempotency_key": "p1-seed-upload",
                            "response_mode": "raw",
                        },
                    },
                },
            },
        ],
    )
    assert bridge_out[2]["result"]["isError"] is False, bridge_out[2]
    artifact1_id = bridge_out[2]["result"]["structuredContent"]["data"]["artifact_id"]

    # Put task-uncertain on p1 into needs_attention so localRuntime.reconcile has a live target.
    with httpx.Client(follow_redirects=False, trust_env=False) as worker_client:
        worker = OutboundWorker(
            worker_client,
            store,
            lambda *_a: (_ for _ in ()).throw(RuntimeError("synthetic local crash")),
            binding=binding1,
        )
        assert worker.exchange_once()["state"] == "idle"
        start_uncertain = catalogue.post(
            "/api/v1/operations/tracker.startDelivery/call",
            headers=node_g_env["catalogue_headers"](csrf_u1),
            json={
                "arguments": {
                    "project_id": p1,
                    "task_key": "task-uncertain",
                    "connection_id": binding1.connection_id,
                    "base_commit_sha": "a" * 40,
                    "delivery_agent": {
                        "name": "builder",
                        "instructions": "Build",
                        "model": "gpt-6.1-sol",
                    },
                    "review_agent": {
                        "name": "reviewer",
                        "instructions": "Review",
                        "model": "gpt-6.1-sol",
                    },
                    "response_mode": "raw",
                }
            },
        )
        assert start_uncertain.status_code == 200, start_uncertain.text
        fn, job_kwargs = jobs[-1]
        with ThreadPoolExecutor() as pool:
            future = pool.submit(fn, **job_kwargs["kwargs"])
            _wait_pending_invocation(worker_client, binding1, future)
            with pytest.raises(RuntimeError, match="synthetic local crash"):
                worker.exchange_once()
            future.result(timeout=10)

    # Fetch exact unresolved details for p1's needs_attention task.
    status_list = catalogue.post(
        "/api/v1/operations/localRuntime.list/call",
        headers=node_g_env["catalogue_headers"](csrf_u1),
        json={"arguments": {"project_id": p1, "response_mode": "raw"}},
    )
    assert status_list.status_code == 200, status_list.text
    unresolved = status_list.json()["items"][0]["unresolved_tasks"][0]
    assert unresolved["task_key"] == "task-uncertain"
    reconcile_args = {
        "project_id": p1,
        "connection_id": binding1.connection_id,
        "task_key": unresolved["task_key"],
        "handoff_id": unresolved["handoff_id"],
        "invocation_id": unresolved["invocation_id"],
        "confirmed_stopped": True,
        "outcome_note": "Unauthorized reconcile attempt",
        "response_mode": "raw",
    }

    def snapshot_state() -> dict[str, Any]:
        with Session(api.app.state.engine) as session:
            repo = TrackerRepository(session)
            return {
                "p1_task": repo.get(project_id=p1, task_key="task-p1").model_dump(mode="json"),
                "p1_uncertain": repo.get(project_id=p1, task_key="task-uncertain").model_dump(
                    mode="json"
                ),
                "p2_task": repo.get(project_id=p2, task_key="task-p2").model_dump(mode="json"),
                "p1_artifacts": [
                    a.id
                    for a in session.exec(select(Artifact).where(Artifact.project_id == p1)).all()
                ],
                "p2_artifacts": [
                    a.id
                    for a in session.exec(select(Artifact).where(Artifact.project_id == p2)).all()
                ],
                "p1_files": _uploads_files(server_settings, p1),
                "p2_files": _uploads_files(server_settings, p2),
                "jobs_count": len(jobs),
            }

    before = snapshot_state()

    # --- A. Cross-project denials (owner u1, wrong project scope/target) across all 5 surfaces ---
    # 1. tracker.startDelivery on p2 using p1's connection_id -> denied.
    cross_start = catalogue.post(
        "/api/v1/operations/tracker.startDelivery/call",
        headers=node_g_env["catalogue_headers"](csrf_u1),
        json={
            "arguments": {
                "project_id": p2,
                "task_key": "task-p2",
                "connection_id": binding1.connection_id,
                "base_commit_sha": "a" * 40,
                "delivery_agent": {
                    "name": "builder",
                    "instructions": "Build",
                    "model": "gpt-6.1-sol",
                },
                "review_agent": {
                    "name": "reviewer",
                    "instructions": "Review",
                    "model": "gpt-6.1-sol",
                },
                "response_mode": "raw",
            }
        },
    )
    assert cross_start.status_code == 404, cross_start.text

    # 2. artifact.upload cross-project via pinned mcp-bridge and direct upload with p1 token.
    upload_posts_before = sum(
        1 for m, path, _ in transport.requests if m == "POST" and path.endswith("/files/upload")
    )
    cross_bridge = node_g_env["run_mcp_bridge"](
        folder1,
        [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "node-g-cross", "version": "1"},
                },
            },
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {
                    "name": "toolbox.call",
                    "arguments": {
                        "tool_name": "artifact.upload",
                        "run_id": run1_id,
                        "arguments": {
                            "project_id": p2,
                            "source_path": str(secret_file),
                            "kind": "document",
                            "response_mode": "raw",
                        },
                    },
                },
            },
        ],
    )
    assert cross_bridge[2]["result"]["isError"] is True
    assert (
        sum(
            1 for m, path, _ in transport.requests if m == "POST" and path.endswith("/files/upload")
        )
        == upload_posts_before
    )

    u1_saved = ServerSession(runtime_settings).load()
    with httpx.Client(
        base_url=SERVER_ORIGIN,
        headers={
            "Origin": SERVER_ORIGIN,
            "Cookie": u1_saved.cookie.get_secret_value(),
            "X-CSRF-Token": u1_saved.csrf_token.get_secret_value(),
        },
        follow_redirects=False,
    ) as u1_direct:
        cross_upload_http = u1_direct.post(
            f"/api/v1/projects/{p2}/files/upload",
            files={"file": ("cross.bin", b"cross-project-bytes", "application/octet-stream")},
            data={"run_token": run1_token, "kind": "document"},
        )
        assert cross_upload_http.status_code == 404, cross_upload_http.text

    # 3. tracker.taskResults on p2 asking for p1's task_key -> 404.
    cross_results = catalogue.post(
        "/api/v1/operations/tracker.taskResults/call",
        headers=node_g_env["catalogue_headers"](csrf_u1),
        json={
            "arguments": {
                "project_id": p2,
                "task_key": "task-p1",
                "response_mode": "raw",
            }
        },
    )
    assert cross_results.status_code == 404, cross_results.text

    # 4. GET /api/v1/projects/{p2}/files/artifact/{artifact1_id} -> 404, zero bytes leaked.
    cross_download = catalogue.get(
        f"/api/v1/projects/{p2}/files/artifact/{artifact1_id}",
        headers=node_g_env["catalogue_headers"](csrf_u1),
    )
    assert cross_download.status_code == 404
    assert cross_download.json() == {"detail": {"code": "artifact_not_found"}}
    assert secret_bytes not in cross_download.content

    # 5. localRuntime.reconcile on p2 targeting p1's connection/handoff -> denied.
    cross_reconcile = catalogue.post(
        "/api/v1/operations/localRuntime.reconcile/call",
        headers=node_g_env["catalogue_headers"](csrf_u1),
        json={"arguments": reconcile_args | {"project_id": p2}},
    )
    assert cross_reconcile.status_code == 404, cross_reconcile.text

    # --- B. Foreign-user (u2) denials targeting u1's p1 across all 5 surfaces ---
    csrf_u2 = node_g_env["sign_in_runtime"]("u2")

    # 1. tracker.startDelivery as foreign user u2 -> 404.
    foreign_start = catalogue.post(
        "/api/v1/operations/tracker.startDelivery/call",
        headers=node_g_env["catalogue_headers"](csrf_u2),
        json={
            "arguments": {
                "project_id": p1,
                "task_key": "task-p1",
                "connection_id": binding1.connection_id,
                "base_commit_sha": "a" * 40,
                "delivery_agent": {
                    "name": "builder",
                    "instructions": "Build",
                    "model": "gpt-6.1-sol",
                },
                "review_agent": {
                    "name": "reviewer",
                    "instructions": "Review",
                    "model": "gpt-6.1-sol",
                },
                "response_mode": "raw",
            }
        },
    )
    assert foreign_start.status_code == 404, foreign_start.text

    # 2. artifact.upload as foreign user u2 (direct upload, with and without stolen token) -> 404.
    u2_saved = ServerSession(runtime_settings).load()
    with httpx.Client(
        base_url=SERVER_ORIGIN,
        headers={
            "Origin": SERVER_ORIGIN,
            "Cookie": u2_saved.cookie.get_secret_value(),
            "X-CSRF-Token": u2_saved.csrf_token.get_secret_value(),
        },
        follow_redirects=False,
    ) as u2_direct:
        for extra_data in ({}, {"run_token": run1_token}):
            foreign_upload = u2_direct.post(
                f"/api/v1/projects/{p1}/files/upload",
                files={"file": ("foreign.bin", b"foreign-bytes", "application/octet-stream")},
                data={"kind": "document", **extra_data},
            )
            assert foreign_upload.status_code == 404, foreign_upload.text

    # 3. tracker.taskResults as foreign user u2 -> 404.
    foreign_results = catalogue.post(
        "/api/v1/operations/tracker.taskResults/call",
        headers=node_g_env["catalogue_headers"](csrf_u2),
        json={
            "arguments": {
                "project_id": p1,
                "task_key": "task-p1",
                "response_mode": "raw",
            }
        },
    )
    assert foreign_results.status_code == 404, foreign_results.text

    # 4. GET /api/v1/projects/{p1}/files/artifact/{artifact1_id} as foreign user u2 -> 404.
    foreign_download = catalogue.get(
        f"/api/v1/projects/{p1}/files/artifact/{artifact1_id}",
        headers=node_g_env["catalogue_headers"](csrf_u2),
    )
    assert foreign_download.status_code == 404
    assert foreign_download.json() == {"detail": {"code": "artifact_not_found"}}
    assert secret_bytes not in foreign_download.content

    # 5. localRuntime.reconcile as foreign user u2 -> 404.
    foreign_reconcile = catalogue.post(
        "/api/v1/operations/localRuntime.reconcile/call",
        headers=node_g_env["catalogue_headers"](csrf_u2),
        json={"arguments": reconcile_args},
    )
    assert foreign_reconcile.status_code == 404, foreign_reconcile.text

    # Zero mutations across DB, artifacts, disk files, and scheduled jobs.
    assert snapshot_state() == before


@pytest.mark.parametrize("outage", ["503", "transport"])
def test_reconnect_without_replay_retains_pending_report_across_transient_outages(
    node_g_env: dict[str, Any], tmp_path: Path, outage: str
) -> None:
    api: TestClient = node_g_env["api"]
    runtime_settings = node_g_env["runtime_settings"]
    catalogue: TestClient = node_g_env["catalogue"]
    jobs: list[tuple[Any, dict[str, Any]]] = node_g_env["jobs"]
    transport: _InProcessServerTransport = node_g_env["transport"]

    csrf = node_g_env["sign_in_runtime"]("u1")
    project_id = node_g_env["create_project"]("u1", f"reconnect-{outage}")
    folder = (tmp_path / f"reconnect-{outage}-folder").resolve()
    folder.mkdir()
    binding = node_g_env["connect_folder"](project_id, folder)
    store = LocalConnectionStore(runtime_settings.state_dir)

    with Session(api.app.state.engine) as session:
        repo = TrackerRepository(session)
        repo.create_task(project_id=project_id, key="reconnect-task", title="Reconnect")
        repo.create_ticket(
            project_id=project_id,
            task_key="reconnect-task",
            key="reconnect-work",
            title="Reconnect work",
        )

    launches: list[str] = []

    def runner(command: dict[str, Any], _root: Path, _bound: LocalBinding) -> AgentRunResult:
        phase = command["scope"]["phase"]
        launches.append(phase)
        return AgentRunResult(
            0,
            f"{phase}-session",
            {
                "status": "success",
                "summary": f"{phase} ok",
                "outputs": json.dumps({"commit_sha": "b" * 40}),
                "followups": [],
            },
        )

    failed_once = False

    def inject_once(request: httpx.Request) -> httpx.Response | None:
        nonlocal failed_once
        if request.url.path.endswith("localRuntime.report/call") and not failed_once:
            failed_once = True
            if outage == "503":
                return httpx.Response(503, json={"detail": "temporarily unavailable"})
            raise httpx.ReadError("synthetic transport drop", request=request)
        return None

    with httpx.Client(follow_redirects=False, trust_env=False) as worker_client:
        worker = OutboundWorker(worker_client, store, runner, binding=binding)
        assert worker.exchange_once()["state"] == "idle"

        started = catalogue.post(
            "/api/v1/operations/tracker.startDelivery/call",
            headers=node_g_env["catalogue_headers"](csrf),
            json={
                "arguments": {
                    "project_id": project_id,
                    "task_key": "reconnect-task",
                    "connection_id": binding.connection_id,
                    "base_commit_sha": "a" * 40,
                    "delivery_agent": {
                        "name": "builder",
                        "instructions": "Build",
                        "model": "gpt-6.1-sol",
                    },
                    "review_agent": {
                        "name": "reviewer",
                        "instructions": "Review",
                        "model": "gpt-6.1-sol",
                    },
                    "response_mode": "raw",
                }
            },
        )
        assert started.status_code == 200, started.text
        fn, job_kwargs = jobs[-1]

        with ThreadPoolExecutor() as pool:
            future = pool.submit(fn, **job_kwargs["kwargs"])
            delivery_pending = _wait_pending_invocation(worker_client, binding, future)
            transport.fault_hook = inject_once
            expected_exc = UpstreamUnavailable if outage == "503" else httpx.ReadError
            with pytest.raises(expected_exc):
                worker.exchange_once()
            transport.fault_hook = None

            # Pending report is retained unacknowledged and runner launched only once.
            assert failed_once is True
            assert launches == ["delivery"]
            assert worker._report is not None
            assert worker._acknowledged is False

            # Reconnect retry sends the exact retained report without a second delivery launch.
            retried = worker.exchange_once()
            assert retried["state"] == "completed"
            assert launches == ["delivery"]
            assert worker._acknowledged is True

            # Independent review runs next and completes the ticket.
            _wait_pending_invocation(
                worker_client,
                binding,
                future,
                previous_id=delivery_pending["invocation_id"],
            )
            assert worker.exchange_once()["state"] == "completed"
            future.result(timeout=10)

    assert launches == ["delivery", "review"]
    with Session(api.app.state.engine) as session:
        snap = TrackerRepository(session).get(project_id=project_id, task_key="reconnect-task")
        assert snap.tickets[0].status == "complete"
        assert snap.tasks[0].metadata_json["delivery"]["status"] == "complete"


def test_reconcile_after_needs_attention_preserves_retained_receipts_and_repair_count(
    node_g_env: dict[str, Any], tmp_path: Path
) -> None:
    api: TestClient = node_g_env["api"]
    runtime_settings = node_g_env["runtime_settings"]
    catalogue: TestClient = node_g_env["catalogue"]
    jobs: list[tuple[Any, dict[str, Any]]] = node_g_env["jobs"]

    csrf = node_g_env["sign_in_runtime"]("u1")
    project_id = node_g_env["create_project"]("u1", "reconcile-retain")
    folder = (tmp_path / "reconcile-folder").resolve()
    folder.mkdir()
    binding = node_g_env["connect_folder"](project_id, folder)
    store = LocalConnectionStore(runtime_settings.state_dir)

    with Session(api.app.state.engine) as session:
        repo = TrackerRepository(session)
        repo.create_task(project_id=project_id, key="repair-then-lost", title="Repair then lost")
        repo.create_ticket(
            project_id=project_id,
            task_key="repair-then-lost",
            key="work-1",
            title="Work 1",
        )
        repo.create_task(project_id=project_id, key="next-task", title="Next task")
        repo.create_ticket(
            project_id=project_id,
            task_key="next-task",
            key="work-2",
            title="Work 2",
        )

    step_index = 0

    def runner(command: dict[str, Any], _root: Path, _bound: LocalBinding) -> AgentRunResult:
        nonlocal step_index
        step_index += 1
        phase = command["scope"]["phase"]
        if step_index == 1:
            assert phase == "delivery"
            return AgentRunResult(
                0,
                "delivery-session",
                {
                    "status": "success",
                    "summary": "Initial candidate ready",
                    "outputs": json.dumps({"commit_sha": "b" * 40}),
                    "followups": [],
                },
            )
        if step_index == 2:
            assert phase == "review"
            return AgentRunResult(
                0,
                "review-session",
                {
                    "status": "repair",
                    "summary": "Scoped repair required",
                    "outputs": json.dumps({"commit_sha": "b" * 40, "findings": ["fix edge case"]}),
                    "followups": [],
                },
            )
        # Attempt 2 repair delivery fails locally -> OutboundWorker reports state="unknown".
        assert phase == "delivery"
        raise RuntimeError("local runner lost during repair attempt")

    start_args = {
        "project_id": project_id,
        "task_key": "repair-then-lost",
        "connection_id": binding.connection_id,
        "base_commit_sha": "a" * 40,
        "delivery_agent": {"name": "builder", "instructions": "Build", "model": "gpt-6.1-sol"},
        "review_agent": {"name": "reviewer", "instructions": "Review", "model": "gpt-6.1-sol"},
        "response_mode": "raw",
    }

    with httpx.Client(follow_redirects=False, trust_env=False) as worker_client:
        worker = OutboundWorker(worker_client, store, runner, binding=binding)
        assert worker.exchange_once()["state"] == "idle"

        started = catalogue.post(
            "/api/v1/operations/tracker.startDelivery/call",
            headers=node_g_env["catalogue_headers"](csrf),
            json={"arguments": start_args},
        )
        assert started.status_code == 200, started.text
        fn, job_kwargs = jobs[-1]

        with ThreadPoolExecutor() as pool:
            future = pool.submit(fn, **job_kwargs["kwargs"])
            inv1 = _wait_pending_invocation(worker_client, binding, future)
            assert worker.exchange_once()["state"] == "completed"
            inv2 = _wait_pending_invocation(
                worker_client, binding, future, previous_id=inv1["invocation_id"]
            )
            assert worker.exchange_once()["state"] == "completed"
            _wait_pending_invocation(
                worker_client, binding, future, previous_id=inv2["invocation_id"]
            )
            with pytest.raises(RuntimeError, match="local runner lost during repair attempt"):
                worker.exchange_once()
            future.result(timeout=10)

        # Connection is now fenced in needs_attention with the unresolved repair invocation.
        listed = catalogue.post(
            "/api/v1/operations/localRuntime.list/call",
            headers=node_g_env["catalogue_headers"](csrf),
            json={"arguments": {"project_id": project_id, "response_mode": "raw"}},
        )
        assert listed.status_code == 200, listed.text
        conn_item = listed.json()["items"][0]
        assert conn_item["connection_state"] == "needs_attention"
        assert conn_item["needs_attention"] is True
        pending = conn_item["unresolved_tasks"][0]
        assert pending["task_key"] == "repair-then-lost"

        # New admission on the same computer is fenced (409) until explicit reconciliation.
        fenced = catalogue.post(
            "/api/v1/operations/tracker.startDelivery/call",
            headers=node_g_env["catalogue_headers"](csrf),
            json={"arguments": start_args | {"task_key": "next-task"}},
        )
        assert fenced.status_code == 409, fenced.text

        # Explicit owner reconciliation through Desktop Catalogue clears only the transport fence.
        reconciled = catalogue.post(
            "/api/v1/operations/localRuntime.reconcile/call",
            headers=node_g_env["catalogue_headers"](csrf),
            json={
                "arguments": {
                    "project_id": project_id,
                    "connection_id": binding.connection_id,
                    "task_key": pending["task_key"],
                    "handoff_id": pending["handoff_id"],
                    "invocation_id": pending["invocation_id"],
                    "confirmed_stopped": True,
                    "outcome_note": "Confirmed local repair process stopped cleanly.",
                    "response_mode": "raw",
                }
            },
        )
        assert reconciled.status_code == 200, reconciled.text
        assert reconciled.json()["reconciled"] is True

        # Computer poll returns idle after reconciliation.
        fresh_worker = OutboundWorker(worker_client, store, runner, binding=binding)
        assert fresh_worker.exchange_once()["state"] == "idle"

    with Session(api.app.state.engine) as session:
        snap = TrackerRepository(session).get(project_id=project_id, task_key="repair-then-lost")
        ticket = snap.tickets[0]
        assert ticket.status == "failed"  # Reconciliation never self-accepts a ticket.
        evidence = ticket.completion_evidence_json["automatic_delivery"]
        assert evidence["repair_count"] == 1
        assert len(evidence["attempts"]) == 1
        prior = evidence["attempts"][0]
        assert prior["delivery"]["validated_outcome"] == "success"
        assert prior["review"]["validated_outcome"] == "repair"
        assert prior["candidate"]["commit_sha"] == "b" * 40
        assert evidence["sessions"]["delivery"]["thread_id"] == "delivery-session"
        assert evidence["sessions"]["review"]["thread_id"] == "review-session"
        delivery_state = snap.tasks[0].metadata_json["delivery"]
        assert delivery_state["reconciliation"]["invocation_id"] == pending["invocation_id"]
        assert not delivery_state.get("uncertain_invocation")
        retained_evidence = ticket.completion_evidence_json

    # After reconciliation, an independent new task starts cleanly with retained history intact.
    next_start = catalogue.post(
        "/api/v1/operations/tracker.startDelivery/call",
        headers=node_g_env["catalogue_headers"](csrf),
        json={"arguments": start_args | {"task_key": "next-task"}},
    )
    assert next_start.status_code == 200, next_start.text
    assert len(jobs) == 2

    with Session(api.app.state.engine) as session:
        after_snap = TrackerRepository(session).get(
            project_id=project_id, task_key="repair-then-lost"
        )
        assert after_snap.tickets[0].completion_evidence_json == retained_evidence
        assert (
            after_snap.tickets[0].completion_evidence_json["automatic_delivery"]["repair_count"]
            == 1
        )
