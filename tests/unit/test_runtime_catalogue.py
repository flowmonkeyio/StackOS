"""Finite local caller admission and native session custody regressions."""

import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from stackos.api.auth import (
    AuthLogoutResponse,
    AuthRefreshResponse,
    AuthSessionResponse,
)
from stackos.auth import session_cookie_name
from stackos.cli.server_session import (
    ABORT_REQUEST_TIMEOUT,
    DATA_REQUEST_TIMEOUT,
    FILE_REQUEST_TIMEOUT,
    SCHEDULE_PATHS,
    WORK_OPERATION_PATHS,
    ServerSession,
    parse_catalogue_artifact_file_path,
)
from stackos.local_runtime.catalogue import mount_catalogue


@pytest.fixture
def catalogue(settings, monkeypatch):
    selected = settings.model_copy(
        update={
            "process_role": "runtime",
            "environment_id": "catalogue-test",
            "server_url": "http://127.0.0.1:19510",
            "host": "127.0.0.1",
            "port": 19511,
        }
    )
    native = ServerSession(selected)
    original = httpx.Client
    state = {
        "calls": [],
        "timeouts": [],
        "client_kwargs": [],
        "user": "a",
        "failure": None,
        "replace": False,
    }

    def save(user):
        with original() as client:
            client.cookies.set(session_cookie_name(selected), "opaque-" + user)
            native.save(
                client,
                {
                    "user_id": user,
                    "environment_id": selected.environment_id,
                    "csrf_token": "csrf-" + user,
                },
            )

    def upstream(request):
        state["calls"].append(request)
        assert str(request.url).startswith(selected.server_url + "/api/v1/")
        assert "authorization" not in request.headers
        assert request.headers["origin"] == selected.server_url
        if state["failure"] == "network":
            raise httpx.ConnectError("private provider message", request=request)
        if state["failure"]:
            return httpx.Response(
                state["failure"],
                json={"detail": {"code": "session_expired_or_invalid"}, "private": "never reflect"},
            )
        user = state["user"]
        identity = {
            "status": "authenticated",
            "user_id": user,
            "environment_id": selected.environment_id,
            "csrf_token": "csrf-" + user,
        }
        identity.update(state.get("identity_override", {}))
        if request.url.path.endswith("login"):
            return httpx.Response(
                200,
                json=identity,
                headers={"set-cookie": session_cookie_name(selected) + "=opaque-" + user},
            )
        assert request.headers["cookie"] == "".join(
            [session_cookie_name(selected), "=opaque-", user]
        )
        if parse_catalogue_artifact_file_path(request.url.path) is not None:
            if state.get("file_replace"):
                save("b")
            if state.get("file_network"):
                raise httpx.ReadTimeout(
                    "private /Users/alice/secret.png opaque-a csrf-a", request=request
                )
            if "file_response" in state:
                responder = state["file_response"]
                return responder(request) if callable(responder) else responder
            return httpx.Response(
                200,
                content=b"\x89PNG\r\n\x1a\npng-bytes",
                headers={
                    "content-type": "image/png",
                    "content-disposition": 'attachment; filename="image.png"',
                },
            )
        if request.url.path in {
            "/api/v1/projects",
            "/api/v1/operations/tracker.get/call",
            "/api/v1/operations/tracker.updateTaskContent/call",
            *SCHEDULE_PATHS,
            *WORK_OPERATION_PATHS,
        }:
            if state.get("data_replace"):
                save("b")
            if state.get("data_network"):
                raise httpx.ReadTimeout("private lost response", request=request)
            if "data_response" in state:
                return state["data_response"]
        if request.url.path.endswith("projects"):
            if state["replace"]:
                save("b")
            return httpx.Response(
                200,
                json={"items": [{"id": 1, "name": "A"}], "next_cursor": None, "total_estimate": 1},
            )
        if request.url.path.endswith("tracker.get/call"):
            if state["replace"]:
                save("b")
            if state.get("work_failure"):
                return httpx.Response(
                    state["work_failure"], json={"detail": "retired private error"}
                )
            return httpx.Response(200, json={"data": {"tracker": {"project_id": 1}, "tasks": []}})
        if request.url.path.endswith("tracker.updateTaskContent/call"):
            return httpx.Response(
                200, json=content_receipt(json.loads(request.content)["arguments"])
            )
        if request.url.path.endswith("logout"):
            if state["replace"]:
                save("b")
            return httpx.Response(200, json={"status": "signed_out"})
        return httpx.Response(200, json=identity)

    def make_client(**kw):
        state["timeouts"].append(kw.get("timeout"))
        state["client_kwargs"].append(kw)
        return original(transport=httpx.MockTransport(upstream), **kw)

    monkeypatch.setattr(httpx, "Client", make_client)
    app = FastAPI()
    mount_catalogue(app, selected)
    with TestClient(app, base_url="http://127.0.0.1:19511") as client:
        yield client, native, state, save


def data_read(client, action):
    headers = {"Origin": str(client.base_url).rstrip("/"), "X-CSRF-Token": "csrf-a"}
    if action == "projects":
        return client.get("/api/v1/projects", headers=headers)
    return client.post(
        "/api/v1/operations/tracker.get/call",
        headers=headers,
        json={"arguments": work_arguments()},
    )


def test_schedule_list_array_admission(catalogue, monkeypatch):
    client, _native, _state, save = catalogue
    save("a")
    calls = []
    monkeypatch.setattr(
        ServerSession,
        "data_request",
        lambda self, method, path, **kw: calls.append((method, path, kw)) or [],
    )
    response = client.post(
        "/api/v1/operations/schedule.list/call",
        headers={"Origin": str(client.base_url).rstrip("/"), "X-CSRF-Token": "csrf-a"},
        json={"arguments": {"project_id": 1, "response_mode": "raw"}},
    )
    assert response.status_code == 200
    assert response.json() == []
    assert len(calls) == 1


def schedule_row():
    return dict(
        id=4,
        project_id=1,
        kind="fixture",
        cron_expr="0 9 * * *",
        enabled=False,
        next_run_at=None,
        last_run_at=None,
        last_run_status=None,
        name=None,
        timezone=None,
        template_key=None,
        goal=None,
        inputs_json=None,
        execution_json=None,
        last_request_id=None,
    )


@pytest.mark.parametrize(
    "operation,args,result",
    [
        ("schedule.list", {}, {"items": [schedule_row()]}),
        ("schedule.list", {}, {"items": []}),
        (
            "schedule.set",
            {"kind": "fixture", "cron_expr": "0 9 * * *"},
            {"data": schedule_row(), "project_id": 1, "run_id": None},
        ),
        (
            "schedule.toggle",
            {"job_id": 4, "enabled": False},
            {"data": schedule_row(), "project_id": 1, "run_id": None},
        ),
        (
            "schedule.remove",
            {"job_id": 4},
            {
                "data": {"project_id": 1, "job_id": 4, "removed": True},
                "project_id": 1,
                "run_id": None,
            },
        ),
        ("schedule.runs", {"limit": 1}, {"items": [], "next_cursor": None, "total_estimate": 0}),
        ("workflowTemplate.list", {}, {"templates": [], "include_shadowed": False}),
        (
            "localRuntime.list",
            {},
            {
                "items": [
                    {
                        "connection_id": "a" * 36,
                        "project_id": 1,
                        "user_id": "a",
                        "environment_id": "catalogue-test",
                        "server_url": "http://127.0.0.1:19510",
                        "status": "authorized",
                        "connection_state": "disconnected",
                        "needs_attention": False,
                        "last_seen_at": None,
                        "invocation_id": None,
                        "last_known_state": None,
                        "needed_action": (
                            "Restore the connection and wait for the retained result; "
                            "do not relaunch."
                        ),
                        "unresolved_tasks": [],
                    }
                ]
            },
        ),
    ],
)
def test_automation_native_canonical_shapes(catalogue, operation, args, result):
    client, _native, state, save = catalogue
    save("a")
    state["data_response"] = httpx.Response(200, json=result)
    response = client.post(
        f"/api/v1/operations/{operation}/call",
        headers={"Origin": str(client.base_url).rstrip("/"), "X-CSRF-Token": "csrf-a"},
        json={"arguments": {"project_id": 1, "response_mode": "raw", **args}},
    )
    assert response.status_code == 200, response.text
    assert len(state["calls"]) == 2
    assert json.loads(state["calls"][-1].content)["arguments"] == {
        "project_id": 1,
        "response_mode": "raw",
        **args,
    }
    if operation != "localRuntime.list":
        expected = result
        if operation == "schedule.list":
            expected = {"items": [row | {"setup_issue": None} for row in result["items"]]}
        if operation in {"schedule.set", "schedule.toggle"}:
            expected = result | {"data": result["data"] | {"setup_issue": None}}
        assert response.json() == expected
    else:
        assert set(response.json()["items"][0]) == {
            "project_id",
            "connection_id",
            "status",
            "connection_state",
            "needs_attention",
            "last_seen_at",
            "invocation_id",
            "last_known_state",
            "needed_action",
            "unresolved_tasks",
        }


@pytest.mark.parametrize(
    "operation,args",
    [
        ("schedule.list", {"project_id": True}),
        ("schedule.list", {"project_id": "1"}),
        ("schedule.list", {"run_token": "untrusted"}),
        ("workflowTemplate.list", {"repo_root": "/private"}),
        ("localRuntime.list", {"connection_id": "a" * 36}),
        ("schedule.runs", {"limit": 201}),
        ("schedule.runs", {"after_id": 0}),
        ("schedule.toggle", {"job_id": 0, "enabled": True}),
        ("schedule.toggle", {"job_id": 4, "enabled": 1}),
        (
            "schedule.set",
            {
                "kind": "fixture",
                "cron_expr": "* * * * *",
                "execution_json": {"project_dir": "/private"},
            },
        ),
        ("schedule.set", {"kind": "fixture", "cron_expr": "* * * * *", "expected_etag": "ignored"}),
    ],
)
def test_automation_invalid_shapes_make_zero_upstream_calls(catalogue, operation, args):
    client, _native, state, save = catalogue
    save("a")
    response = client.post(
        f"/api/v1/operations/{operation}/call",
        headers={"Origin": str(client.base_url).rstrip("/"), "X-CSRF-Token": "csrf-a"},
        json={"arguments": {"project_id": 1, "response_mode": "raw", **args}},
    )
    assert response.status_code == 400
    assert state["calls"] == []


@pytest.mark.parametrize(
    "bad",
    [
        {},
        [],
        {"items": [schedule_row() | {"project_id": 2}]},
        {"items": [schedule_row() | {"enabled": "yes"}]},
    ],
)
def test_automation_malformed_success_never_becomes_empty_success(catalogue, bad):
    client, native, state, save = catalogue
    save("a")
    state["data_response"] = httpx.Response(200, json=bad)
    response = client.post(
        "/api/v1/operations/schedule.list/call",
        headers={"Origin": str(client.base_url).rstrip("/"), "X-CSRF-Token": "csrf-a"},
        json={"arguments": {"project_id": 1, "response_mode": "raw"}},
    )
    assert response.status_code == 503
    assert native.load().user_id == "a"


@pytest.mark.parametrize(
    "case", ["duplicate_json", "query", "origin", "credentials", "csrf", "size", "encoded_path"]
)
def test_automation_boundary_refuses_before_upstream(catalogue, case):
    client, _native, state, save = catalogue
    save("a")
    path = "/api/v1/operations/schedule.list/call"
    body = '{"arguments":{"project_id":1,"response_mode":"raw"}}'
    headers = {
        "Origin": str(client.base_url).rstrip("/"),
        "X-CSRF-Token": "csrf-a",
        "Content-Type": "application/json",
    }
    if case == "duplicate_json":
        body = '{"arguments":{"project_id":1,"project_id":2,"response_mode":"raw"}}'
    elif case == "query":
        path += "?upstream=private"
    elif case == "origin":
        headers["Origin"] = "http://foreign.test"
    elif case == "credentials":
        headers["Authorization"] = "Bearer foreign"
    elif case == "csrf":
        del headers["X-CSRF-Token"]
    elif case == "size":
        body = " " * (512 * 1024 + 1)
    elif case == "encoded_path":
        path = path.replace("schedule", "%73chedule")
    response = client.post(path, headers=headers, content=body)
    assert response.status_code in {400, 401, 403, 404, 413}
    assert state["calls"] == []


@pytest.mark.parametrize("retire", [False, True])
def test_automation_lost_write_is_never_replayed_and_retired_session_survives(catalogue, retire):
    client, native, state, save = catalogue
    save("a")
    state["data_network"] = True
    state["data_replace"] = retire
    response = client.post(
        "/api/v1/operations/schedule.set/call",
        headers={"Origin": str(client.base_url).rstrip("/"), "X-CSRF-Token": "csrf-a"},
        json={
            "arguments": {
                "project_id": 1,
                "response_mode": "raw",
                "kind": "stable",
                "cron_expr": "0 9 * * *",
            }
        },
    )
    assert response.status_code == (401 if retire else 503)
    assert (
        len([call for call in state["calls"] if call.url.path.endswith("schedule.set/call")]) == 1
    )
    assert native.load().user_id == ("b" if retire else "a")


def test_content_path_reaches_native_once(catalogue, monkeypatch):
    client, _native, _state, save = catalogue
    save("a")
    calls = []
    monkeypatch.setattr(
        ServerSession,
        "data_request",
        lambda self, method, path, **kw: calls.append((method, path, kw)) or {"accepted": True},
    )
    response = client.post(
        "/api/v1/operations/tracker.updateTaskContent/call",
        headers={"Origin": str(client.base_url).rstrip("/"), "X-CSRF-Token": "csrf-a"},
        json={
            "arguments": {
                "project_id": 1,
                "task_key": "task",
                "expected_updated_at": "2026-12-01T00:00:00",
                "idempotency_key": "intent",
                "description": "Updated",
                "response_mode": "raw",
            }
        },
    )
    assert response.status_code == 200
    assert len(calls) == 1


def content_arguments(**updates):
    return {
        "project_id": 1,
        "task_key": "task",
        "expected_updated_at": "2026-12-01T00:00:00",
        "idempotency_key": "intent",
        "description": "Updated",
        "additional_input": "Input",
        "response_mode": "raw",
        **updates,
    }


def content_receipt(args):
    from datetime import datetime

    from stackos.repositories.tracker.schema import (
        TrackerServerTaskContentOut,
        TrackerTaskContentOut,
        TrackerTaskInputOut,
    )
    from stackos.repositories.tracker.utils import content_request_sha256

    data = TrackerTaskContentOut(
        task=TrackerServerTaskContentOut(
            id=1,
            project_id=args["project_id"],
            key=args["task_key"],
            description=args.get("description", "Original"),
            updated_at="2026-12-01T00:00:01",
        ),
        rev=2,
        input=TrackerTaskInputOut(
            id=args["idempotency_key"],
            text=args["additional_input"],
            created_at="2026-12-01T00:00:01",
            actor="server-user:catalogue-test:a",
        )
        if "additional_input" in args
        else None,
        idempotency_key=args["idempotency_key"],
        request_sha256=content_request_sha256(
            project_id=args["project_id"],
            task_key=args["task_key"],
            expected_updated_at=datetime.fromisoformat(args["expected_updated_at"]),
            description=args.get("description"),
            additional_input=args.get("additional_input"),
            environment_id="catalogue-test",
            user_id="a",
        ),
    )
    return {"data": data.model_dump(mode="json"), "run_id": None, "project_id": args["project_id"]}


def content_call(client, args=None, **kwargs):
    return client.post(
        "/api/v1/operations/tracker.updateTaskContent/call",
        headers={
            "Origin": str(client.base_url).rstrip("/"),
            "X-CSRF-Token": "csrf-a",
            **kwargs.pop("headers", {}),
        },
        json={"arguments": content_arguments() if args is None else args},
        **kwargs,
    )


@pytest.mark.parametrize("submitted", ["1796083200", "1796083200.123456", "1796083200123"])
def test_content_canonical_numeric_timestamp_success_replay_and_diagnostics(catalogue, submitted):
    from stackos.api.errors import ErrorResponse
    from stackos.operations.tracker.schemas import TrackerUpdateTaskContentInput

    client, _native, state, save = catalogue
    save("a")
    args = content_arguments(expected_updated_at=submitted)
    parsed = TrackerUpdateTaskContentInput.model_validate(args)
    canonical = {**args, "expected_updated_at": parsed.expected_updated_at.isoformat()}
    receipt = content_receipt(canonical)
    state["data_response"] = httpx.Response(200, json=receipt)
    assert content_call(client, args).json() == receipt
    receipt["data"]["replayed"] = True
    state["data_response"] = httpx.Response(200, json=receipt)
    assert content_call(client, args).json() == receipt
    error = ErrorResponse(
        detail="task changed; refresh its details before saving again",
        code=-32008,
        data={
            "task_key": args["task_key"],
            "expected_updated_at": canonical["expected_updated_at"],
            "current_updated_at": "2026-12-01T00:00:01",
            "next_operations": ["tracker.get"],
        },
    )
    state["data_response"] = httpx.Response(409, json=error.model_dump(mode="json"))
    conflict = content_call(client, args)
    assert conflict.status_code == 409
    assert conflict.json()["data"]["expected_updated_at"] == canonical["expected_updated_at"]
    assert conflict.json()["data"]["next_operations"] == ["tracker.get"]
    writes = [request for request in state["calls"] if request.method == "POST"]
    assert len(writes) == 3
    assert all(json.loads(request.content)["arguments"] == args for request in writes)


@pytest.mark.parametrize(
    "change",
    [
        {"actor": "spoof"},
        {"run_token": None},
        {"expected_etag": None},
        {"description": None},
        {"additional_input": " "},
        {"description": 3},
        {"project_id": True},
        {"project_id": 2**53},
        {"response_mode": "compact"},
        {"task_key": " "},
        {"expected_updated_at": 123},
        {"expected_updated_at": "not-a-timestamp"},
    ],
)
def test_content_invalid_arguments_never_load_session(catalogue, monkeypatch, change):
    client, _native, state, _save = catalogue
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("invalid request opened private session")
    )
    assert content_call(client, content_arguments(**change)).status_code == 400
    assert state["calls"] == []


@pytest.mark.parametrize(
    "header",
    [
        "authorization",
        "cookie",
        "forwarded",
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
    ],
)
def test_content_caller_headers_never_load_session(catalogue, monkeypatch, header):
    client, _native, state, _save = catalogue
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("caller credentials opened session")
    )
    assert content_call(client, headers={header: "denied"}).status_code == 403
    assert state["calls"] == []


@pytest.mark.parametrize(
    "body",
    [
        '{"arguments":{},"arguments":{}}',
        '{"arguments":{"project_id":1,"project_id":2}}',
        "{",
        '{"arguments":{},"extra":1}',
    ],
)
def test_content_invalid_json_never_load_session(catalogue, monkeypatch, body):
    client, _native, state, _save = catalogue
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("invalid body opened session")
    )
    response = client.post(
        "/api/v1/operations/tracker.updateTaskContent/call",
        headers={"Origin": str(client.base_url).rstrip("/"), "Content-Type": "application/json"},
        content=body,
    )
    assert response.status_code == 400
    assert state["calls"] == []


def test_content_escaped_unicode_limits_and_exact_receipt(catalogue):
    client, _native, state, save = catalogue
    save("a")
    args = content_arguments(description="😀" * 20000, additional_input="😀" * 20000)
    response = client.post(
        "/api/v1/operations/tracker.updateTaskContent/call",
        headers={
            "Origin": str(client.base_url).rstrip("/"),
            "X-CSRF-Token": "csrf-a",
            "Content-Type": "application/json",
        },
        content=json.dumps({"arguments": args}, ensure_ascii=True),
    )
    assert response.status_code == 200
    assert response.json() == content_receipt(args)
    assert len(state["calls"]) == 2
    assert sum(r.method == "POST" for r in state["calls"]) == 1
    assert content_call(client, content_arguments(description="a" * 20001)).status_code == 400
    too_large = client.post(
        "/api/v1/operations/tracker.updateTaskContent/call",
        headers={"Origin": str(client.base_url).rstrip("/"), "Content-Type": "application/json"},
        content=" " * (512 * 1024 + 1),
    )
    assert too_large.status_code == 413
    assert len(state["calls"]) == 2


@pytest.mark.parametrize(
    "field,value",
    [
        ("request_sha256", "0" * 64),
        ("idempotency_key", "other"),
        ("rev", True),
        ("replayed", 1),
        ("unknown", "private"),
    ],
)
def test_content_mismatched_receipt_is_uncertain(catalogue, field, value):
    client, _native, state, save = catalogue
    save("a")
    body = content_receipt(content_arguments())
    body["data"][field] = value
    state["data_response"] = httpx.Response(200, json=body)
    response = content_call(client)
    assert response.status_code == 503
    assert sum(r.method == "POST" for r in state["calls"]) == 1


@pytest.mark.parametrize(
    "target,field,value",
    [
        ("task", "project_id", 2),
        ("task", "key", "foreign"),
        ("task", "id", True),
        ("task", "updated_at", "2026-12-01T00:00:00"),
        ("task", "context_json", {}),
        ("input", "actor", "local-user:operator"),
        ("input", "id", "other"),
        ("input", "created_at", "2026-12-01T00:00:02"),
        ("input", "text", "csrf-a"),
    ],
)
def test_content_wrong_task_or_input_is_uncertain(catalogue, target, field, value):
    client, _native, state, save = catalogue
    save("a")
    body = content_receipt(content_arguments())
    body["data"][target][field] = value
    state["data_response"] = httpx.Response(200, json=body)
    response = content_call(client)
    assert response.status_code == 503
    assert sum(r.method == "POST" for r in state["calls"]) == 1


@pytest.mark.parametrize("outcome", ["success", "error", "network"])
def test_content_replaced_identity_retires_all_outcomes(catalogue, outcome):
    client, native, state, save = catalogue
    save("a")
    state["data_replace"] = True
    if outcome == "error":
        state["data_response"] = httpx.Response(409, json={"detail": "retired"})
    if outcome == "network":
        state["data_network"] = True
    assert content_call(client).status_code == 401
    assert native.load().user_id == "b"
    assert sum(r.method == "POST" for r in state["calls"]) == 1


def test_content_lost_response_has_no_automatic_write_retry(catalogue):
    client, _native, state, save = catalogue
    save("a")
    state["data_network"] = True
    assert content_call(client).status_code == 503
    assert sum(r.method == "POST" for r in state["calls"]) == 1
    # Controlled transport loss only; a real committed lost reply belongs to the verifier.
    state.pop("data_network")
    assert content_call(client).status_code == 200
    assert sum(r.method == "POST" for r in state["calls"]) == 2


def test_content_canonical_conflict_projection_is_request_bound(catalogue):
    import asyncio

    from stackos.api.errors import conflict_handler
    from stackos.repositories.base import ConflictError

    client, _native, state, save = catalogue
    save("a")
    from starlette.requests import Request

    canonical = asyncio.run(
        conflict_handler(
            Request(
                {
                    "type": "http",
                    "path": "/api/v1/operations/tracker.updateTaskContent/call",
                    "headers": [],
                    "query_string": b"",
                }
            ),
            ConflictError(
                "task changed; refresh its details before saving again",
                data={
                    "task_key": "task",
                    "expected_updated_at": "2026-12-01T00:00:00",
                    "current_updated_at": "2026-12-01T00:00:01",
                    "next_operations": ["tracker.get"],
                    "idempotency_key": "foreign-intent",
                    "task": {"private": "never publish"},
                },
            ),
        )
    )
    state["data_response"] = httpx.Response(
        canonical.status_code,
        content=canonical.body,
        headers={"x-request-id": "content-conflict-1"},
    )
    result = content_call(client)
    assert result.status_code == 409
    assert result.headers["x-request-id"] == "content-conflict-1"
    assert result.json()["data"] == {
        "task_key": "task",
        "expected_updated_at": "2026-12-01T00:00:00",
        "current_updated_at": "2026-12-01T00:00:01",
        "next_operations": ["tracker.get"],
    }
    assert "foreign-intent" not in result.text and "never publish" not in result.text


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/operations/tracker.updateTaskContent/call?query=1",
        "/api/v1/operations/tracker%2eupdateTaskContent/call",
    ],
)
def test_content_nonliteral_target_has_no_upstream(catalogue, path):
    client, _native, state, _save = catalogue
    assert client.post(
        path,
        headers={"Origin": str(client.base_url).rstrip("/")},
        json={"arguments": content_arguments()},
    ).status_code in {400, 404}
    assert state["calls"] == []


@pytest.mark.parametrize(
    "headers,status",
    [
        ({"Host": "foreign.test"}, 421),
        ({"Origin": "http://foreign.test"}, 403),
        ({"X-CSRF-Token": "wrong"}, 401),
    ],
)
def test_content_local_target_and_csrf_refusals(catalogue, headers, status):
    client, _native, state, save = catalogue
    save("a")
    assert content_call(client, headers=headers).status_code == status
    assert state["calls"] == []


def test_content_missing_input_or_extra_envelope_is_uncertain(catalogue):
    client, _native, state, save = catalogue
    save("a")
    body = content_receipt(content_arguments())
    body["data"]["input"] = None
    state["data_response"] = httpx.Response(200, json=body)
    assert content_call(client).status_code == 503
    body = content_receipt(content_arguments())
    body["unknown"] = "extra"
    state["data_response"] = httpx.Response(200, json=body)
    assert content_call(client).status_code == 503
    assert sum(r.method == "POST" for r in state["calls"]) == 2


@pytest.mark.parametrize("action", ["projects", "work"])
@pytest.mark.parametrize("status", [409, 412, 422])
def test_canonical_error_preserves_reviewed_body_and_request_id(catalogue, action, status):
    # Real canonical producer, substituted upstream HTTP only; no mutation is admitted.
    import asyncio

    from stackos.api.errors import conflict_handler, validation_handler
    from stackos.repositories.base import ConflictError, ValidationError

    client, _, state, save = catalogue
    save("a")
    if status == 422:
        produced = asyncio.run(
            validation_handler(
                httpx.Request("GET", "/"),
                ValidationError(
                    "operation input validation failed", data={"operation": "tracker.get"}
                ),
            )
        )
    else:
        produced = asyncio.run(
            conflict_handler(
                httpx.Request("GET", "/"),
                ConflictError(
                    "project cursor no longer matches the list; refresh the first page",
                    data={"expected_etag": "1:1", "current_etag": "1:2"} if status == 412 else {},
                ),
            )
        )
    state["data_response"] = httpx.Response(
        produced.status_code,
        content=produced.body,
        headers={"x-request-id": "h1-proof:1", "set-cookie": "private", "x-private": "private"},
    )
    response = data_read(client, action)
    assert response.status_code == status
    expected = json.loads(produced.body)
    if action == "projects":
        expected["data"] = None if status == 422 else expected["data"]
    assert response.json() == expected
    assert response.headers["x-request-id"] == "h1-proof:1"
    assert "set-cookie" not in response.headers and "x-private" not in response.headers
    assert len(state["calls"]) == 2


@pytest.mark.parametrize("action", ["projects", "work"])
def test_data_consumers_share_native_invocation(catalogue, monkeypatch, action):
    client, _, _, save = catalogue
    save("a")
    calls = []
    original = ServerSession.data_request

    def invoke(self, method, path, **kwargs):
        calls.append((method, path))
        return original(self, method, path, **kwargs)

    monkeypatch.setattr(ServerSession, "data_request", invoke)
    assert data_read(client, action).status_code == 200
    assert calls == [
        ("GET", "/api/v1/projects")
        if action == "projects"
        else ("POST", "/api/v1/operations/tracker.get/call")
    ]


@pytest.mark.parametrize(
    "status,code", [(409, -32008), (412, -32008), (422, -32602), (403, -32007)]
)
def test_canonical_error_unsafe_optional_fields_keep_class(catalogue, status, code):
    client, _, state, save = catalogue
    save("a")
    private = "opaque-a csrf-a /private/customer/path Bearer private-token"
    state["data_response"] = httpx.Response(
        status,
        json={
            "detail": private,
            "code": code,
            "retryable": True,
            "retry_after": -1,
            "hint": private,
            "extra": private,
            "data": {
                "operation": "tracker.get",
                "input": private,
                "cookie": private,
                "expected_etag": "opaque-a",
                "current_etag": "1:2",
                "errors": [
                    {
                        "loc": ["body", "arguments", "project_id", 1, private],
                        "type": "int_type",
                        "msg": private,
                        "input": private,
                        "ctx": {"x": private},
                    },
                    {"loc": private, "type": private, "msg": private},
                ],
            },
        },
        headers={"x-request-id": "csrf-a"},
    )
    response = data_read(client, "work")
    assert response.status_code == status
    body = response.json()
    assert body["code"] == code and body["retryable"] is True
    assert body["detail"] in {
        "request conflict",
        "stale precondition",
        "invalid request",
        "permission refusal",
    }
    assert body["hint"] is None and body["retry_after"] is None
    assert body["data"] == {
        "operation": "tracker.get",
        "errors": [
            {
                "loc": ["body", "arguments", "project_id", 1, "field"],
                "type": "int_type",
                "msg": "Invalid value",
            },
            {"loc": ["field"], "type": "validation_error", "msg": "Invalid value"},
        ],
    }
    assert "x-request-id" not in response.headers
    for marker in ("opaque-a", "csrf-a", "/private", "private-token", "extra", "cookie"):
        assert marker not in response.text


@pytest.mark.parametrize("request_id", ["", "invalid id", "x" * 129, "csrf-a", "opaque-a", "a,b"])
def test_canonical_error_invalid_request_id_is_omitted(catalogue, request_id):
    client, _, state, save = catalogue
    save("a")
    state["data_response"] = httpx.Response(
        412,
        json={"detail": "unsupported", "code": -32008, "retryable": False},
        headers={"x-request-id": request_id},
    )
    response = data_read(client, "projects")
    assert response.status_code == 412
    assert "x-request-id" not in response.headers


@pytest.mark.parametrize(
    "pair",
    [
        {"expected_etag": "1:1"},
        {"expected_etag": "1:1", "current_etag": "unsafe/path"},
        {"expected_etag": "x" * 129, "current_etag": "1:2"},
        {"expected_etag": "1:1", "current_etag": "prefix-csrf-a"},
    ],
)
def test_canonical_error_unsupported_etag_pair_is_optional(catalogue, pair):
    client, _, state, save = catalogue
    save("a")
    state["data_response"] = httpx.Response(
        412,
        json={"detail": "private", "code": -32008, "data": pair, "retry_after": 3},
    )
    response = data_read(client, "projects")
    assert response.status_code == 412
    assert response.json()["data"] is None
    assert response.json()["retry_after"] == 3


def test_canonical_error_project_not_found_is_controlled(catalogue):
    client, _, state, save = catalogue
    save("a")
    state["data_response"] = httpx.Response(
        404,
        json={"detail": "private target", "code": -32004, "data": {"id_or_slug": 999}},
    )
    response = data_read(client, "projects")
    assert response.status_code == 404
    assert response.json()["detail"] == "unavailable target"
    assert response.json()["data"] is None


def test_canonical_error_duplicate_request_id_is_omitted(catalogue):
    client, _, state, save = catalogue
    save("a")
    state["data_response"] = httpx.Response(
        409,
        json={"detail": "unsupported", "code": -32008},
        headers=[("x-request-id", "first"), ("x-request-id", "second")],
    )
    response = data_read(client, "projects")
    assert response.status_code == 409
    assert "x-request-id" not in response.headers


@pytest.mark.parametrize(
    "status,body",
    [
        (500, {"detail": "private exception", "code": -32603, "data": {"error": "private"}}),
        (412, {"detail": "private", "code": "-32008"}),
        (422, {"detail": "private", "code": -32602, "retryable": "true"}),
        (409, {"detail": "private", "code": -32602}),
        (409, {"detail": {"code": "private"}}),
        (403, {"detail": {"code": ["private"]}}),
        (422, ["private"]),
        (201, {}),
        (200, []),
    ],
)
def test_canonical_error_malformed_unknown_and_internal_fail_closed(catalogue, status, body):
    client, _, state, save = catalogue
    save("a")
    state["data_response"] = httpx.Response(status, json=body)
    response = data_read(client, "work")
    assert response.status_code == 503
    assert response.json() == {"detail": {"code": "server_unavailable"}}


@pytest.mark.parametrize("action", ["projects", "work"])
@pytest.mark.parametrize("failure", ["network", "html", "auth", "canonical", "success"])
def test_data_late_outcomes_and_uncertainty_never_replay(catalogue, action, failure):
    client, native, state, save = catalogue
    save("a")
    state["data_network"] = failure == "network"
    state["data_response"] = {
        "html": httpx.Response(502, text="<html>private</html>"),
        "auth": httpx.Response(401, json={"detail": {"code": "session_invalid"}}),
        "canonical": httpx.Response(
            422, json={"detail": "request validation failed", "code": -32602}
        ),
        "success": httpx.Response(200, json={"data": "current"}),
        "network": httpx.Response(200),
    }[failure]
    response = data_read(client, action)
    assert response.status_code == {"auth": 401, "canonical": 422, "success": 200}.get(failure, 503)
    assert len(state["calls"]) == 2  # one session check and exactly one data submission
    state["calls"].clear()
    state["data_replace"] = True
    response = data_read(client, action)
    assert response.status_code == 401
    assert response.json() == {"detail": {"code": "session_invalid_sign_in_required"}}
    assert len(state["calls"]) == 2
    assert native.load().user_id == "b"


@pytest.mark.parametrize(
    "identity,status",
    [
        ({"environment_id": "foreign"}, 401),
        ({"user_id": "foreign"}, 401),
        ({"status": "recovery_required"}, 403),
    ],
)
def test_wrong_or_recovery_identity_never_reaches_project_owner(catalogue, identity, status):
    client, _, state, save = catalogue
    save("a")
    state["identity_override"] = identity
    response = client.get("/api/v1/projects", headers={"X-CSRF-Token": "csrf-a"})
    assert response.status_code == status
    assert [request.url.path for request in state["calls"]] == ["/api/v1/auth/session"]


def test_login_failure_is_sanitized_and_does_not_replace_native_session(catalogue):
    client, native, state, save = catalogue
    save("a")
    before = native.load()
    state["failure"] = 503
    response = client.post(
        "/api/v1/auth/login",
        headers={"Origin": "http://127.0.0.1:19511"},
        json={"email": "a@example.test", "password": "synthetic"},
    )
    assert response.status_code == 503 and "private" not in response.text
    assert native.load() == before


def test_non_ascii_csrf_is_a_denial_before_upstream(catalogue):
    client, _, state, save = catalogue
    save("a")
    response = client.get("/api/v1/projects", headers={b"X-CSRF-Token": b"\xff"})
    assert response.status_code == 401
    assert state["calls"] == []


@pytest.mark.parametrize(
    "path,headers,status",
    [
        ("/api/v1/%70rojects", {}, 404),
        ("/api/v1/auth/session?url=https://foreign.test", {}, 400),
        ("/api/v1/projects", {"Transfer-Encoding": "chunked"}, 400),
    ],
)
def test_noncanonical_routes_and_streamed_bodies_are_not_admitted(catalogue, path, headers, status):
    client, _, state, save = catalogue
    save("a")
    assert client.get(path, headers=headers).status_code == status
    assert state["calls"] == []


def test_native_login_projection_and_finite_list(catalogue):
    client, native, state, _ = catalogue
    origin = {"Origin": str(client.base_url).rstrip("/")}
    assert (
        client.get("/api/v1/auth/ui-token").json()["detail"]["client_mode"] == "desktop-catalogue"
    )
    response = client.post(
        "/api/v1/auth/login",
        headers=origin,
        json={"email": "a@example.test", "password": "synthetic"},
    )
    assert response.status_code == 200
    login_parsed = AuthSessionResponse.model_validate(response.json())
    assert login_parsed.user_id == "a"
    assert login_parsed.client_mode == "desktop-catalogue"
    assert "set-cookie" not in response.headers and "opaque" not in response.text
    assert native.path.stat().st_mode & 0o077 == 0
    session_response = client.get("/api/v1/auth/session")
    assert session_response.status_code == 200
    session_parsed = AuthSessionResponse.model_validate(session_response.json())
    assert session_parsed.user_id == "a"
    assert session_parsed.client_mode == "desktop-catalogue"
    response = client.get(
        "/api/v1/projects?limit=1&after=0&active_only=true", headers={"X-CSRF-Token": "csrf-a"}
    )
    assert response.status_code == 200 and response.json()["total_estimate"] == 1
    assert str(state["calls"][-1].url).endswith("projects?limit=1&after=0&active_only=true")
    refresh_response = client.post(
        "/api/v1/auth/refresh", headers={**origin, "X-CSRF-Token": "csrf-a"}
    )
    assert refresh_response.status_code == 200
    refresh_parsed = AuthRefreshResponse.model_validate(refresh_response.json())
    assert refresh_parsed.status == "authenticated"
    assert refresh_parsed.client_mode == "desktop-catalogue"
    logout_response = client.post(
        "/api/v1/auth/logout", headers={**origin, "X-CSRF-Token": "csrf-a"}
    )
    assert logout_response.status_code == 200
    logout_parsed = AuthLogoutResponse.model_validate(logout_response.json())
    assert logout_parsed.status == "signed_out"
    assert logout_parsed.client_mode == "desktop-catalogue"
    assert not native.path.exists()


@pytest.mark.parametrize(
    "method,path,headers,body,status",
    [
        ("GET", "/api/v1/projects", {"Host": "localhost:19511"}, None, 421),
        ("GET", "/api/v1/projects", {"Origin": "https://foreign.test"}, None, 403),
        ("GET", "/api/v1/projects", {"Authorization": "Bearer foreign"}, None, 403),
        ("GET", "/api/v1/projects", {"Cookie": "forged=foreign"}, None, 403),
        ("GET", "/api/v1/projects", {"X-Forwarded-Host": "foreign.test"}, None, 403),
        ("GET", "/api/v1/projects", {"X-CSRF-Token": "wrong"}, None, 401),
        ("POST", "/api/v1/auth/logout", {}, None, 403),
        ("POST", "/api/v1/projects", {"Origin": "http://127.0.0.1:19511"}, {}, 404),
        ("GET", "/api/v1/projects/1", {}, None, 404),
        ("GET", "/api/v1/operations", {}, None, 404),
        ("GET", "/api/v1/projects?url=https://foreign.test", {}, None, 400),
        ("GET", "/api/v1/projects?limit=1&limit=2", {}, None, 400),
        ("GET", "/api/v1/projects?limit=201", {}, None, 400),
        ("GET", "/api/v1/projects?after=-1", {}, None, 400),
        ("GET", "/api/v1/projects?active_only=yes", {}, None, 400),
        ("GET", "/api/v1/projects", {}, {}, 400),
    ],
)
def test_local_denials_precede_credential_attachment(
    catalogue, method, path, headers, body, status
):
    client, _, state, save = catalogue
    save("a")
    response = client.request(method, path, headers=headers, json=body)
    assert response.status_code == status
    assert state["calls"] == []


@pytest.mark.parametrize("action", ["projects", "logout", "work"])
def test_delayed_old_user_response_and_logout_cannot_cross_replacement(catalogue, action):
    client, native, state, save = catalogue
    save("a")
    state["replace"] = True
    method = client.get if action == "projects" else client.post
    response = method(
        "/api/v1/"
        + (
            {
                "projects": "projects",
                "logout": "auth/logout",
                "work": "operations/tracker.get/call",
            }[action]
        ),
        headers={"Origin": "http://127.0.0.1:19511", "X-CSRF-Token": "csrf-a"},
        **({"json": {"arguments": work_arguments()}} if action == "work" else {}),
    )
    assert response.status_code == 401 and "items" not in response.json()
    assert native.load().user_id == "b"
    state["calls"].clear()
    assert client.get("/api/v1/projects", headers={"X-CSRF-Token": "csrf-a"}).status_code == 401
    assert state["calls"] == []


def test_outage_preserves_native_logout_and_invalid_session_is_signed_out(catalogue):
    client, native, state, save = catalogue
    save("a")
    state["failure"] = "network"
    response = client.post(
        "/api/v1/auth/logout",
        headers={"Origin": "http://127.0.0.1:19511", "X-CSRF-Token": "csrf-a"},
    )
    assert response.status_code == 503 and "private" not in response.text
    assert native.load().user_id == "a"
    state["failure"] = 401
    assert client.get("/api/v1/auth/session").status_code == 401
    assert (
        client.post(
            "/api/v1/auth/logout",
            headers={"Origin": "http://127.0.0.1:19511", "X-CSRF-Token": "csrf-a"},
        ).status_code
        == 200
    )
    assert not native.path.exists()


def work_arguments():
    return {
        "project_id": 1,
        "response_mode": "raw",
        "projection": "ui",
        "task_index_only": True,
        "include_graph": False,
        "metric_demand": {"task_keys": [], "ticket_keys": []},
    }


def test_focused_work_read_uses_current_native_owner(catalogue):
    client, native, state, save = catalogue
    save("a")
    before = native.load()
    args = {**work_arguments(), "task_key": "task-a", "task_index_only": False}
    response = client.post(
        "/api/v1/operations/tracker.get/call",
        headers={"Origin": "http://127.0.0.1:19511", "X-CSRF-Token": "csrf-a"},
        json={"arguments": args},
    )
    assert response.status_code == 200
    assert [r.url.path for r in state["calls"]] == [
        "/api/v1/auth/session",
        "/api/v1/operations/tracker.get/call",
    ]
    assert json.loads(state["calls"][-1].content) == {"arguments": args}
    assert native.load() == before


@pytest.mark.parametrize("focused", [False, True])
@pytest.mark.parametrize("status", [200, 403, 503])
def test_work_replaced_session_fences_success_and_error(catalogue, status, focused):
    client, native, state, save = catalogue
    save("a")
    state.update(replace=True, work_failure=None if status == 200 else status)
    response = client.post(
        "/api/v1/operations/tracker.get/call",
        headers={"Origin": "http://127.0.0.1:19511", "X-CSRF-Token": "csrf-a"},
        json={
            "arguments": {
                **work_arguments(),
                **({"task_key": "task-a", "task_index_only": False} if focused else {}),
            }
        },
    )
    assert response.status_code == 401
    assert "retired" not in response.text
    assert native.load().user_id == "b"


def test_work_missing_project_is_not_a_transport_outage(catalogue):
    client, _, state, save = catalogue
    save("a")
    state["work_failure"] = 404
    response = client.post(
        "/api/v1/operations/tracker.get/call",
        headers={"Origin": "http://127.0.0.1:19511", "X-CSRF-Token": "csrf-a"},
        json={"arguments": work_arguments()},
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "project_unavailable"


@pytest.mark.parametrize(
    "headers,query,status",
    [
        ({"Host": "foreign.test"}, "", 421),
        ({"Origin": "http://foreign.test"}, "", 403),
        ({"X-CSRF-Token": "wrong"}, "", 401),
        ({"Authorization": "Bearer caller"}, "", 403),
        ({"Cookie": "caller=value"}, "", 403),
        ({"Forwarded": "host=foreign"}, "", 403),
        ({"X-Forwarded-Host": "foreign"}, "", 403),
        ({}, "?include_graph=true", 400),
    ],
)
@pytest.mark.parametrize("focused", [False, True])
def test_work_local_admission_precedes_attachment(catalogue, headers, query, status, focused):
    client, _, state, save = catalogue
    save("a")
    response = client.post(
        "/api/v1/operations/tracker.get/call" + query,
        headers={"Origin": "http://127.0.0.1:19511", "X-CSRF-Token": "csrf-a", **headers},
        json={
            "arguments": {
                **work_arguments(),
                **({"task_key": "task-a", "task_index_only": False} if focused else {}),
            }
        },
    )
    assert response.status_code == status
    assert state["calls"] == []


def test_finite_work_read_uses_current_native_owner(catalogue):
    client, native, state, save = catalogue
    save("a")
    before = native.load()
    response = client.post(
        "/api/v1/operations/tracker.get/call",
        headers={"Origin": "http://127.0.0.1:19511", "X-CSRF-Token": "csrf-a"},
        json={"arguments": work_arguments()},
    )
    assert response.status_code == 200
    assert response.json()["data"]["tasks"] == []
    assert [r.url.path for r in state["calls"]] == [
        "/api/v1/auth/session",
        "/api/v1/operations/tracker.get/call",
    ]
    assert native.load() == before


@pytest.mark.parametrize(
    "change",
    [
        {"project_id": True},
        {"project_id": 0},
        {"project_id": "1"},
        {"projection": "full"},
        {"include_graph": True},
        {"task_index_only": False},
        {"task_key": "private"},
        {"run_token": "private"},
        {"owner": "foreign"},
        {"metric_demand": {"task_keys": ["a", "a"], "ticket_keys": []}},
        {"metric_demand": {"task_keys": [""], "ticket_keys": []}},
        {"metric_demand": {"task_keys": [], "ticket_keys": ["private"]}},
        {"metric_demand": {"task_keys": [str(i) for i in range(201)], "ticket_keys": []}},
    ],
)
def test_work_input_denied_before_credentials(catalogue, change):
    client, _, state, save = catalogue
    save("a")
    response = client.post(
        "/api/v1/operations/tracker.get/call",
        headers={"Origin": "http://127.0.0.1:19511", "X-CSRF-Token": "csrf-a"},
        json={"arguments": {**work_arguments(), **change}},
    )
    assert response.status_code == 400
    assert state["calls"] == []


@pytest.mark.parametrize(
    "change",
    [
        {"task_key": None},
        {"task_key": ""},
        {"task_key": "  "},
        {"task_key": []},
        {"task_key": ["task-a"]},
        {"task_key": 1},
        {"task_index_only": True},
        {"task_index_only": 0},
        {"include_graph": True},
        {"projection": "full"},
        {"project_id": 2**53},
        {"project_id": True},
        {"run_plan_id": 1},
        {"metric_demand": {"task_keys": ["task-a"], "ticket_keys": []}},
        {"metric_demand": {"task_keys": [], "ticket_keys": ["ticket-a"]}},
    ],
)
def test_focused_input_denied_before_credentials(catalogue, change):
    client, _, state, save = catalogue
    save("a")
    response = client.post(
        "/api/v1/operations/tracker.get/call",
        headers={"Origin": "http://127.0.0.1:19511", "X-CSRF-Token": "csrf-a"},
        json={
            "arguments": {
                **work_arguments(),
                "task_key": "task-a",
                "task_index_only": False,
                **change,
            }
        },
    )
    assert response.status_code == 400
    assert state["calls"] == []


def _work_headers(client, **extra):
    return {
        "Origin": str(client.base_url).rstrip("/"),
        "X-CSRF-Token": "csrf-a",
        **extra,
    }


def _sample_task(project_id=1, key="task-a", priority_key="p1", lane_key="implementation"):
    return {
        "id": 7,
        "project_id": project_id,
        "tracker_id": 1,
        "key": key,
        "title": "Task A",
        "goal": "Goal",
        "description": "Description",
        "status": "not-started",
        "priority_key": priority_key,
        "lane_key": lane_key,
        "owner": None,
        "task_type": "task",
        "order_index": 0,
        "source_kind": "manual",
        "source_json": None,
        "definition_of_done_json": [],
        "constraints_json": [],
        "expected_outcomes_json": [],
        "completion_evidence_json": None,
        "context_json": None,
        "metadata_json": None,
        "created_by": "server-user:catalogue-test:a",
        "created_at": "2026-12-01T00:00:00",
        "updated_at": "2026-12-01T00:00:01",
        "started_at": None,
        "completed_at": None,
        "board_column": "backlog" if lane_key == "backlog" else "todo",
    }


def _sample_tracker(project_id=1, rev=2):
    return {
        "id": 1,
        "project_id": project_id,
        "key": "default",
        "name": "Default",
        "description": "",
        "rev": rev,
        "config_json": {},
        "created_at": "2026-12-01T00:00:00",
        "updated_at": "2026-12-01T00:00:01",
    }


def test_local_runtime_list_preserves_attention_fields_and_rejects_malformed(catalogue):
    client, _native, state, save = catalogue
    save("a")
    item = {
        "connection_id": "a" * 36,
        "project_id": 1,
        "user_id": "a",
        "environment_id": "catalogue-test",
        "server_url": "http://127.0.0.1:19510",
        "status": "authorized",
        "connection_state": "needs_attention",
        "needs_attention": True,
        "last_seen_at": 1796083200.5,
        "invocation_id": "inv-123",
        "last_known_state": "unknown",
        "needed_action": (
            "Confirm the native outcome and that owned work has stopped; reconcile explicitly."
        ),
        "unresolved_tasks": [
            {"task_key": "task-a", "handoff_id": "handoff-1", "invocation_id": "inv-123"}
        ],
        "credential_digest": "never-disclose",
    }
    state["data_response"] = httpx.Response(200, json={"items": [item]})
    response = client.post(
        "/api/v1/operations/localRuntime.list/call",
        headers=_work_headers(client),
        json={"arguments": {"project_id": 1, "response_mode": "raw"}},
    )
    assert response.status_code == 200, response.text
    projected = response.json()["items"][0]
    assert projected == {
        "project_id": 1,
        "connection_id": "a" * 36,
        "status": "authorized",
        "connection_state": "needs_attention",
        "needs_attention": True,
        "last_seen_at": 1796083200.5,
        "invocation_id": "inv-123",
        "last_known_state": "unknown",
        "needed_action": item["needed_action"],
        "unresolved_tasks": [
            {"task_key": "task-a", "handoff_id": "handoff-1", "invocation_id": "inv-123"}
        ],
    }
    assert "never-disclose" not in response.text
    for bad in (
        item | {"needs_attention": 1},
        item | {"last_known_state": "bogus"},
        item | {"last_seen_at": -1},
        item | {"last_seen_at": True},
        item | {"unresolved_tasks": [{"task_key": "task-a", "handoff_id": "h", "extra": 1}]},
    ):
        state["data_response"] = httpx.Response(200, json={"items": [bad]})
        bad_resp = client.post(
            "/api/v1/operations/localRuntime.list/call",
            headers=_work_headers(client),
            json={"arguments": {"project_id": 1, "response_mode": "raw"}},
        )
        assert bad_resp.status_code == 503


def test_focused_full_work_read_admits_exact_shape_and_rejects_variants(catalogue, monkeypatch):
    client, native, state, save = catalogue
    save("a")
    before = native.load()
    full_args = {
        "project_id": 1,
        "task_key": "task-a",
        "projection": "full",
        "task_index_only": False,
        "include_graph": False,
        "response_mode": "raw",
    }
    response = client.post(
        "/api/v1/operations/tracker.get/call",
        headers=_work_headers(client),
        json={"arguments": full_args},
    )
    assert response.status_code == 200, response.text
    assert json.loads(state["calls"][-1].content) == {"arguments": full_args}
    assert native.load() == before

    state["calls"].clear()
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("invalid full read opened session")
    )
    for bad in (
        {**full_args, "metric_demand": None},
        {**full_args, "metric_demand": {"task_keys": [], "ticket_keys": []}},
        {**full_args, "task_index_only": True},
        {**full_args, "include_graph": True},
        {**full_args, "task_key": " "},
        {**full_args, "run_plan_id": 1},
        {**full_args, "response_mode": "compact"},
        {k: v for k, v in full_args.items() if k != "task_key"},
    ):
        bad_resp = client.post(
            "/api/v1/operations/tracker.get/call",
            headers=_work_headers(client),
            json={"arguments": bad},
        )
        assert bad_resp.status_code == 400
    assert state["calls"] == []


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/auth/login",
        "/api/v1/operations/tracker.get/call",
        "/api/v1/operations/tracker.updateTaskContent/call",
        "/api/v1/operations/schedule.list/call",
        *WORK_OPERATION_PATHS,
    ],
)
def test_all_catalogue_json_post_routes_reject_duplicate_keys_before_load(
    catalogue, monkeypatch, path
):
    client, _native, state, _save = catalogue
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("duplicate JSON opened private session")
    )
    body = (
        '{"email":"a@example.test","email":"b@example.test","password":"pw"}'
        if path.endswith("/login")
        else '{"arguments":{"project_id":1,"project_id":2,"response_mode":"raw"}}'
    )
    response = client.post(
        path,
        headers={
            "Origin": str(client.base_url).rstrip("/"),
            "Content-Type": "application/json",
            "X-CSRF-Token": "csrf-a",
        },
        content=body,
    )
    assert response.status_code == 400
    assert state["calls"] == []


@pytest.mark.parametrize(
    "path,payload",
    [
        ("/api/v1/auth/refresh", None),
        ("/api/v1/auth/logout", None),
        (
            "/api/v1/operations/tracker.get/call",
            {"arguments": work_arguments()},
        ),
        (
            "/api/v1/operations/tracker.updateTaskContent/call",
            {"arguments": content_arguments()},
        ),
        (
            "/api/v1/operations/schedule.list/call",
            {"arguments": {"project_id": 1, "response_mode": "raw"}},
        ),
        (
            "/api/v1/operations/tracker.updateTaskPriority/call",
            {
                "arguments": {
                    "project_id": 1,
                    "task_key": "task-a",
                    "expected_status": "not-started",
                    "expected_updated_at": "2026-12-01T00:00:00",
                    "idempotency_key": "prio-1",
                    "priority_key": "p1",
                    "response_mode": "raw",
                }
            },
        ),
        (
            "/api/v1/operations/tracker.reorderTask/call",
            {
                "arguments": {
                    "project_id": 1,
                    "task_key": "task-a",
                    "expected_status": "not-started",
                    "expected_updated_at": "2026-12-01T00:00:00",
                    "idempotency_key": "move-1",
                    "anchor_task_key": "task-b",
                    "placement": "before",
                    "response_mode": "raw",
                }
            },
        ),
        (
            "/api/v1/operations/tracker.placeTask/call",
            {
                "arguments": {
                    "project_id": 1,
                    "task_key": "task-a",
                    "expected_status": "not-started",
                    "expected_updated_at": "2026-12-01T00:00:00",
                    "idempotency_key": "place-1",
                    "board_column": "backlog",
                    "response_mode": "raw",
                }
            },
        ),
        (
            "/api/v1/operations/tracker.createTask/call",
            {
                "arguments": {
                    "project_id": 1,
                    "key": "manual-1",
                    "title": "Manual 1",
                    "response_mode": "raw",
                }
            },
        ),
        (
            "/api/v1/operations/tracker.taskActivity/call",
            {
                "arguments": {
                    "project_id": 1,
                    "task_key": "task-a",
                    "limit": 3,
                    "cursor": None,
                    "response_mode": "raw",
                }
            },
        ),
        (
            "/api/v1/operations/tracker.taskResults/call",
            {
                "arguments": {
                    "project_id": 1,
                    "task_key": "task-a",
                    "limit": 20,
                    "cursor": None,
                    "response_mode": "raw",
                }
            },
        ),
        (
            "/api/v1/operations/tracker.startDelivery/call",
            {
                "arguments": {
                    "project_id": 1,
                    "task_key": "task-a",
                    "connection_id": "a" * 36,
                    "response_mode": "raw",
                }
            },
        ),
        (
            "/api/v1/operations/runPlan.abort/call",
            {"arguments": {"project_id": 1, "run_plan_id": 42, "response_mode": "raw"}},
        ),
        (
            "/api/v1/operations/tracker.rejectTask/call",
            {
                "arguments": {
                    "project_id": 1,
                    "task_key": "manual-1",
                    "reason": "Aborted by operator.",
                    "response_mode": "raw",
                }
            },
        ),
        (
            "/api/v1/operations/localRuntime.reconcile/call",
            {
                "arguments": {
                    "project_id": 1,
                    "connection_id": "a" * 36,
                    "task_key": "task-a",
                    "handoff_id": "handoff-1",
                    "invocation_id": None,
                    "confirmed_stopped": True,
                    "outcome_note": "Confirmed stopped.",
                    "response_mode": "raw",
                }
            },
        ),
    ],
)
@pytest.mark.parametrize("csrf_case", ["missing", "duplicate"])
def test_all_authenticated_post_routes_require_single_csrf_before_load(
    catalogue, monkeypatch, path, payload, csrf_case
):
    client, _native, state, _save = catalogue
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("invalid CSRF opened private session")
    )
    headers: list[tuple[str, str]] = [("Origin", str(client.base_url).rstrip("/"))]
    if payload is not None:
        headers.append(("Content-Type", "application/json"))
    if csrf_case == "duplicate":
        headers.extend([("X-CSRF-Token", "csrf-a"), ("X-CSRF-Token", "csrf-a")])
    response = client.post(
        path,
        headers=headers,
        content=json.dumps(payload) if payload is not None else b"",
    )
    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "session_invalid_sign_in_required"
    assert state["calls"] == []


def test_board_write_catalogue_success_conflict_and_fail_closed(catalogue, monkeypatch):
    from datetime import datetime

    from stackos.api.errors import ErrorResponse
    from stackos.repositories.tracker.mutations import board_request_sha256

    client, native, state, save = catalogue
    save("a")
    for op, extra in (
        ("tracker.updateTaskPriority", {"priority_key": "p1"}),
        ("tracker.reorderTask", {"anchor_task_key": "task-b", "placement": "before"}),
        ("tracker.placeTask", {"board_column": "backlog"}),
    ):
        args = {
            "project_id": 1,
            "task_key": "task-a",
            "expected_status": "not-started",
            "expected_updated_at": "2026-12-01T00:00:00",
            "idempotency_key": f"intent-{op}",
            "response_mode": "raw",
            **extra,
        }
        digest = board_request_sha256(
            project_id=1,
            task_key="task-a",
            expected_status="not-started",
            expected_updated_at=datetime.fromisoformat(args["expected_updated_at"]),
            priority_key=extra.get("priority_key"),
            board_column=extra.get("board_column"),
            anchor_task_key=extra.get("anchor_task_key"),
            placement=extra.get("placement"),
            environment_id="catalogue-test",
            user_id="a",
        )
        receipt = {
            "data": {
                "task": _sample_task(
                    lane_key="backlog" if op == "tracker.placeTask" else "implementation"
                ),
                "affected_task_keys": ["task-a"],
                "changed": True,
                "rev": 3,
                "idempotency_key": args["idempotency_key"],
                "request_sha256": digest,
                "replayed": False,
            },
            "run_id": None,
            "project_id": 1,
        }
        state["data_response"] = httpx.Response(200, json=receipt)
        ok = client.post(
            f"/api/v1/operations/{op}/call",
            headers=_work_headers(client),
            json={"arguments": args},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["data"]["request_sha256"] == digest

        # Mismatched request_sha256 must fail closed to 503 with zero auto-retry.
        bad_receipt = {**receipt, "data": {**receipt["data"], "request_sha256": "0" * 64}}
        state["data_response"] = httpx.Response(200, json=bad_receipt)
        posts_before = sum(r.method == "POST" for r in state["calls"])
        mismatched = client.post(
            f"/api/v1/operations/{op}/call",
            headers=_work_headers(client),
            json={"arguments": args},
        )
        assert mismatched.status_code == 503
        assert sum(r.method == "POST" for r in state["calls"]) == posts_before + 1

        # Canonical 409 conflict projection preserves safe fields and strips private ones.
        conflict = ErrorResponse(
            detail="task changed; refresh before saving again",
            code=-32008,
            data={
                "task_key": "task-a",
                "current_status": "in-progress",
                "current_updated_at": "2026-12-01T00:00:05",
                "next_operations": ["tracker.get"],
                "private": "never-disclose",
            },
        )
        state["data_response"] = httpx.Response(409, json=conflict.model_dump(mode="json"))
        err = client.post(
            f"/api/v1/operations/{op}/call",
            headers=_work_headers(client),
            json={"arguments": args},
        )
        assert err.status_code == 409
        assert err.json()["detail"] == "task changed; refresh before saving again"
        assert err.json()["data"] == {
            "task_key": "task-a",
            "current_status": "in-progress",
            "current_updated_at": "2026-12-01T00:00:05",
            "next_operations": ["tracker.get"],
        }
        assert "never-disclose" not in err.text

    # Lost write never auto-retries; replaced session fences outcome.
    state["data_network"] = True
    state["data_replace"] = True
    posts_before = sum(r.method == "POST" for r in state["calls"])
    fenced = client.post(
        "/api/v1/operations/tracker.updateTaskPriority/call",
        headers=_work_headers(client),
        json={
            "arguments": {
                "project_id": 1,
                "task_key": "task-a",
                "expected_status": "not-started",
                "expected_updated_at": "2026-12-01T00:00:00",
                "idempotency_key": "lost-1",
                "priority_key": "p0",
                "response_mode": "raw",
            }
        },
    )
    assert fenced.status_code == 401
    assert sum(r.method == "POST" for r in state["calls"]) == posts_before + 1
    assert native.load().user_id == "b"

    # Invalid inputs reject before ServerSession.load().
    state["calls"].clear()
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("invalid board write opened session")
    )
    for bad in (
        {"priority_key": "p9"},
        {"priority_key": "p1", "run_token": "x"},
        {"priority_key": "p1", "expected_etag": "1:1"},
        {"priority_key": "p1", "actor": "spoof"},
    ):
        resp = client.post(
            "/api/v1/operations/tracker.updateTaskPriority/call",
            headers=_work_headers(client),
            json={
                "arguments": {
                    "project_id": 1,
                    "task_key": "task-a",
                    "expected_status": "not-started",
                    "expected_updated_at": "2026-12-01T00:00:00",
                    "idempotency_key": "bad-1",
                    "response_mode": "raw",
                    **bad,
                }
            },
        )
        assert resp.status_code == 400
    assert state["calls"] == []


def test_create_task_catalogue_manual_only_and_forbids_unsafe_fields(catalogue, monkeypatch):
    from stackos.api.errors import ErrorResponse

    client, _native, state, save = catalogue
    save("a")
    args = {
        "project_id": 1,
        "key": "manual-work",
        "title": "Manual Work",
        "goal": "Deliver manually",
        "description": "Details",
        "priority_key": "p1",
        "lane_key": "backlog",
        "source_kind": "manual",
        "create_default_ticket": True,
        "response_mode": "raw",
    }
    receipt = {
        "data": {
            "tracker": _sample_tracker(),
            "task": _sample_task(key="manual-work", lane_key="backlog"),
            "ticket": None,
            "tickets": [],
            "rev": 2,
        },
        "run_id": None,
        "project_id": 1,
    }
    state["data_response"] = httpx.Response(200, json=receipt)
    ok = client.post(
        "/api/v1/operations/tracker.createTask/call",
        headers=_work_headers(client),
        json={"arguments": args},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json()["data"]["task"]["key"] == "manual-work"

    # Cross-project 200 fails closed.
    state["data_response"] = httpx.Response(
        200,
        json={
            **receipt,
            "data": {**receipt["data"], "task": _sample_task(project_id=2, key="manual-work")},
        },
    )
    assert (
        client.post(
            "/api/v1/operations/tracker.createTask/call",
            headers=_work_headers(client),
            json={"arguments": args},
        ).status_code
        == 503
    )

    # Duplicate key 409 projects safe detail and task_key.
    conflict = ErrorResponse(
        detail="tracker task key already exists",
        code=-32008,
        data={"task_key": "manual-work", "extra": "private"},
    )
    state["data_response"] = httpx.Response(409, json=conflict.model_dump(mode="json"))
    dup = client.post(
        "/api/v1/operations/tracker.createTask/call",
        headers=_work_headers(client),
        json={"arguments": args},
    )
    assert dup.status_code == 409
    assert dup.json()["detail"] == "tracker task key already exists"
    assert dup.json()["data"] == {"task_key": "manual-work"}

    state["calls"].clear()
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("invalid createTask opened session")
    )
    for bad in (
        {"source_kind": "workflow"},
        {"source_json": {"run_plan_id": 1}},
        {"metadata_json": {"delivery": {"status": "running"}}},
        {"context_json": {"operator_inputs": []}},
        {"completion_evidence_json": {"summary": "fake"}},
        {"created_by": "spoof"},
        {"run_token": "tok"},
        {"expected_etag": "1:1"},
        {"create_default_ticket": 1},
        {"key": "   "},
        {"title": ""},
    ):
        resp = client.post(
            "/api/v1/operations/tracker.createTask/call",
            headers=_work_headers(client),
            json={"arguments": {**args, **bad}},
        )
        assert resp.status_code == 400
    assert state["calls"] == []


def test_task_activity_and_results_catalogue_validation_and_scope(catalogue, monkeypatch):
    client, _native, state, save = catalogue
    save("a")
    activity_body = {
        "project_id": 1,
        "task_id": 7,
        "task_key": "task-a",
        "items": [],
        "next_cursor": None,
        "coverage": "Persisted linked project events.",
        "warnings": [],
    }
    state["data_response"] = httpx.Response(200, json=activity_body)
    resp = client.post(
        "/api/v1/operations/tracker.taskActivity/call",
        headers=_work_headers(client),
        json={
            "arguments": {
                "project_id": 1,
                "task_key": "task-a",
                "limit": 3,
                "cursor": None,
                "response_mode": "raw",
            }
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["task_key"] == "task-a"

    results_body = {
        "project_id": 1,
        "task_id": 7,
        "task_key": "task-a",
        "source_kind": "artifact",
        "items": [],
        "next_cursor": None,
        "coverage": "Explicit associations only.",
        "warnings": [],
    }
    state["data_response"] = httpx.Response(200, json=results_body)
    resp = client.post(
        "/api/v1/operations/tracker.taskResults/call",
        headers=_work_headers(client),
        json={
            "arguments": {
                "project_id": 1,
                "task_key": "task-a",
                "source_kind": "artifact",
                "limit": 20,
                "cursor": None,
                "response_mode": "raw",
            }
        },
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["source_kind"] == "artifact"

    # Cross-task / cross-project 200 fails closed.
    state["data_response"] = httpx.Response(200, json={**results_body, "project_id": 2})
    assert (
        client.post(
            "/api/v1/operations/tracker.taskResults/call",
            headers=_work_headers(client),
            json={"arguments": {"project_id": 1, "task_key": "task-a", "response_mode": "raw"}},
        ).status_code
        == 503
    )

    state["calls"].clear()
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("invalid inspection opened session")
    )
    for path, bad in (
        (
            "/api/v1/operations/tracker.taskActivity/call",
            {"project_id": 1, "task_key": "task-a", "limit": 0, "response_mode": "raw"},
        ),
        (
            "/api/v1/operations/tracker.taskActivity/call",
            {"project_id": 1, "task_key": "task-a", "limit": True, "response_mode": "raw"},
        ),
        (
            "/api/v1/operations/tracker.taskActivity/call",
            {
                "project_id": 1,
                "task_key": "task-a",
                "source_kind": "artifact",
                "response_mode": "raw",
            },
        ),
        (
            "/api/v1/operations/tracker.taskResults/call",
            {"project_id": 1, "task_key": "task-a", "limit": 201, "response_mode": "raw"},
        ),
        (
            "/api/v1/operations/tracker.taskResults/call",
            {
                "project_id": 1,
                "task_key": "task-a",
                "source_kind": "unknown",
                "response_mode": "raw",
            },
        ),
        (
            "/api/v1/operations/tracker.taskResults/call",
            {"project_id": 1, "task_key": "task-a", "run_token": "x", "response_mode": "raw"},
        ),
    ):
        assert (
            client.post(path, headers=_work_headers(client), json={"arguments": bad}).status_code
            == 400
        )
    assert state["calls"] == []


def test_start_delivery_catalogue_connected_only_conflicts_and_forbids_local_fields(
    catalogue, monkeypatch
):
    from stackos.api.errors import ErrorResponse

    client, _native, state, save = catalogue
    save("a")
    base_args = {
        "project_id": 1,
        "task_key": "task-a",
        "connection_id": "a" * 36,
        "base_commit_sha": "b" * 40,
        "host_key": "codex",
        "delivery_agent": {"name": "builder", "instructions": "Build it"},
        "review_agent": {"name": "reviewer", "instructions": "Review it"},
        "agents": {"delivery": {"name": "builder", "instructions": "Build it"}},
        "agent_assignments": {"ticket-1": "delivery"},
        "run_plan_id": 9,
        "step_id": "deliver",
        "response_mode": "raw",
    }
    receipt = {
        "data": {
            "task_key": "task-a",
            "status": "queued",
            "ticket_key": None,
            "job_ref": "task-delivery:1:7:handoff-1",
            "run_plan_id": 9,
            "step_id": "deliver",
            "recommended_tool": "tracker.get",
            "message": "Inspect this task with tracker.get, task_key and response_mode=raw.",
        },
        "run_id": None,
        "project_id": 1,
    }
    state["data_response"] = httpx.Response(200, json=receipt)
    ok = client.post(
        "/api/v1/operations/tracker.startDelivery/call",
        headers=_work_headers(client),
        json={"arguments": base_args},
    )
    assert ok.status_code == 200, ok.text
    assert ok.json() == receipt

    # Canonical 409 computer conflict preserves reviewed detail.
    conflict = ErrorResponse(
        detail="Computer disconnected; connect and poll before admission",
        code=-32008,
        data={"private": "never-disclose"},
    )
    state["data_response"] = httpx.Response(409, json=conflict.model_dump(mode="json"))
    err = client.post(
        "/api/v1/operations/tracker.startDelivery/call",
        headers=_work_headers(client),
        json={"arguments": base_args},
    )
    assert err.status_code == 409
    assert err.json()["detail"] == "Computer disconnected; connect and poll before admission"
    assert err.json()["data"] is None
    assert "never-disclose" not in err.text

    # Lost write never auto-retries.
    state["data_network"] = True
    posts_before = sum(r.method == "POST" for r in state["calls"])
    lost = client.post(
        "/api/v1/operations/tracker.startDelivery/call",
        headers=_work_headers(client),
        json={"arguments": base_args},
    )
    assert lost.status_code == 503
    assert sum(r.method == "POST" for r in state["calls"]) == posts_before + 1
    state.pop("data_network")

    # Forbidden local/recovery fields reject before ServerSession.load().
    state["calls"].clear()
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("invalid startDelivery opened session")
    )
    minimal = {
        "project_id": 1,
        "task_key": "task-a",
        "connection_id": "a" * 36,
        "response_mode": "raw",
    }
    source_ref = {
        "host_key": "codex",
        "native_name": "builder",
        "source_path": ".codex/agents/builder.toml",
    }
    for bad in (
        {**minimal, "project_dir": "/private/repo"},
        {**minimal, "mcp_config_ref": {"path": "/tmp/mcp.toml", "sha256": "a" * 64}},
        {**minimal, "delivery_agent": {"source_ref": source_ref}},
        {**minimal, "review_agent": {"source_ref": source_ref}},
        {**minimal, "agents": {"delivery": {"source_ref": source_ref}}},
        {**minimal, "replace_review": {"ticket_key": "t"}},
        {**minimal, "reconcile_candidate": {"ticket_key": "t"}},
        {**minimal, "run_token": "tok"},
        {**minimal, "expected_etag": "1:1"},
        {**minimal, "connection_id": "short"},
        {**minimal, "run_plan_id": 9},
        {k: v for k, v in minimal.items() if k != "connection_id"},
    ):
        resp = client.post(
            "/api/v1/operations/tracker.startDelivery/call",
            headers=_work_headers(client),
            json={"arguments": bad},
        )
        assert resp.status_code == 400
    assert state["calls"] == []


def test_run_plan_abort_catalogue_timeout_and_stop_unconfirmed_projection(catalogue, monkeypatch):
    from stackos.api.errors import ErrorResponse

    client, _native, state, save = catalogue
    save("a")
    abort_args = {
        "project_id": 1,
        "run_plan_id": 42,
        "reason": "Operator stopped workflow.",
        "response_mode": "raw",
    }
    abort_success = {
        "data": {
            "id": 42,
            "project_id": 1,
            "run_id": 5,
            "template_id": None,
            "template_version_id": None,
            "context_snapshot_id": None,
            "key": "workflow-42",
            "title": "Workflow 42",
            "goal": "Execute workflow",
            "status": "aborted",
            "template_key": "engineering.tracked-delivery",
            "template_version": "0.8.9",
            "template_source": "builtin",
            "created_by": "server-user:catalogue-test:a",
            "created_at": "2026-12-01T00:00:00",
            "updated_at": "2026-12-01T00:00:02",
            "started_at": "2026-12-01T00:00:01",
            "completed_at": "2026-12-01T00:00:02",
            "template_origin_path": None,
            "template_snapshot_json": None,
            "inputs_json": {},
            "selected_context_json": None,
            "context_filters_json": None,
            "grant_snapshot_json": None,
            "budget_snapshot_json": None,
            "policy_snapshot_json": None,
            "output_contract_json": None,
            "metadata_json": None,
            "steps": [],
            "approval_requests": [],
            "cancellation": {
                "status": "managed_stopped",
                "invocation_count": 1,
                "stopped_count": 1,
                "prevented_count": 0,
                "external_sessions_terminated": False,
            },
        },
        "run_id": 5,
        "project_id": 1,
    }
    state["data_response"] = httpx.Response(200, json=abort_success)
    ok_abort = client.post(
        "/api/v1/operations/runPlan.abort/call",
        headers=_work_headers(client),
        json={"arguments": abort_args},
    )
    assert ok_abort.status_code == 200, ok_abort.text
    assert ok_abort.json()["data"]["cancellation"]["status"] == "managed_stopped"
    assert state["timeouts"][-1] == ABORT_REQUEST_TIMEOUT

    cancellation = {
        "status": "stop_unconfirmed",
        "invocation_count": 1,
        "stopped_count": 0,
        "prevented_count": 0,
        "external_sessions_terminated": False,
    }
    unconfirmed = ErrorResponse(
        detail=(
            "Run aborted, but managed process termination could not be confirmed. "
            "External sessions were not terminated."
        ),
        code=-32008,
        data={
            "run_plan_id": 42,
            "status": "aborted",
            "cancellation": cancellation,
            "next_operations": ["runPlan.get", "runPlan.abort"],
            "private": "never-disclose",
        },
    )
    state["data_response"] = httpx.Response(409, json=unconfirmed.model_dump(mode="json"))
    response = client.post(
        "/api/v1/operations/runPlan.abort/call",
        headers=_work_headers(client),
        json={"arguments": abort_args},
    )
    assert response.status_code == 409
    assert state["timeouts"][-1] == ABORT_REQUEST_TIMEOUT
    assert ABORT_REQUEST_TIMEOUT > DATA_REQUEST_TIMEOUT
    body = response.json()
    assert body["detail"] == unconfirmed.detail
    assert body["data"] == {
        "run_plan_id": 42,
        "status": "aborted",
        "cancellation": cancellation,
        "next_operations": ["runPlan.get", "runPlan.abort"],
    }
    assert "never-disclose" not in response.text

    # Unsafe cancellation payload is stripped while preserving safe 409 class.
    bad_cancel = ErrorResponse(
        detail=unconfirmed.detail,
        code=-32008,
        data={
            "run_plan_id": 999,
            "status": "aborted",
            "cancellation": {**cancellation, "extra": "csrf-a"},
            "next_operations": ["other.op"],
        },
    )
    state["data_response"] = httpx.Response(409, json=bad_cancel.model_dump(mode="json"))
    stripped = client.post(
        "/api/v1/operations/runPlan.abort/call",
        headers=_work_headers(client),
        json={"arguments": abort_args},
    )
    assert stripped.status_code == 409
    assert stripped.json()["data"] == {"status": "aborted"}
    assert "csrf-a" not in stripped.text

    # Invalid inputs (including caller actor) reject before ServerSession.load().
    state["calls"].clear()
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("invalid abort opened session")
    )
    for bad in (
        {**abort_args, "actor": "local-console"},
        {**abort_args, "run_token": "tok"},
        {**abort_args, "expected_etag": "1:1"},
        {**abort_args, "run_plan_id": True},
        {k: v for k, v in abort_args.items() if k != "project_id"},
    ):
        assert (
            client.post(
                "/api/v1/operations/runPlan.abort/call",
                headers=_work_headers(client),
                json={"arguments": bad},
            ).status_code
            == 400
        )
    assert state["calls"] == []


def test_tracker_reject_task_catalogue_success_conflict_and_validation(catalogue, monkeypatch):
    from stackos.api.errors import ErrorResponse

    client, _native, state, save = catalogue
    save("a")
    reject_args = {
        "project_id": 1,
        "task_key": "manual-1",
        "reason": "Aborted by operator.",
        "response_mode": "raw",
    }
    reject_success = {
        "data": {
            "tracker": _sample_tracker(),
            "task": {**_sample_task(key="manual-1", lane_key="done"), "status": "aborted"},
            "ticket": None,
            "tickets": [],
            "rev": 3,
        },
        "run_id": None,
        "project_id": 1,
    }
    state["data_response"] = httpx.Response(200, json=reject_success)
    ok_resp = client.post(
        "/api/v1/operations/tracker.rejectTask/call",
        headers=_work_headers(client),
        json={"arguments": reject_args},
    )
    assert ok_resp.status_code == 200, ok_resp.text
    assert ok_resp.json()["data"]["task"]["status"] == "aborted"
    assert state["timeouts"][-1] == ABORT_REQUEST_TIMEOUT

    cancellation = {
        "status": "stop_unconfirmed",
        "invocation_count": 1,
        "stopped_count": 0,
        "prevented_count": 0,
        "external_sessions_terminated": False,
    }
    unconfirmed = ErrorResponse(
        detail=(
            "Task rejected, but managed process termination could not be confirmed. "
            "External sessions were not terminated."
        ),
        code=-32008,
        data={
            "task_key": "manual-1",
            "status": "aborted",
            "cancellation": cancellation,
            "next_operations": ["tracker.get", "tracker.rejectTask"],
            "private": "never-disclose",
        },
    )
    state["data_response"] = httpx.Response(409, json=unconfirmed.model_dump(mode="json"))
    conflict = client.post(
        "/api/v1/operations/tracker.rejectTask/call",
        headers=_work_headers(client),
        json={"arguments": reject_args},
    )
    assert conflict.status_code == 409
    assert state["timeouts"][-1] == ABORT_REQUEST_TIMEOUT
    assert conflict.json()["detail"] == unconfirmed.detail
    assert conflict.json()["data"] == {
        "task_key": "manual-1",
        "status": "aborted",
        "cancellation": cancellation,
        "next_operations": ["tracker.get", "tracker.rejectTask"],
    }
    assert "never-disclose" not in conflict.text

    # Mismatched task key or non-aborted status fails closed to 503.
    bad_success = json.loads(json.dumps(reject_success))
    bad_success["data"]["task"]["status"] = "in-progress"
    state["data_response"] = httpx.Response(200, json=bad_success)
    assert (
        client.post(
            "/api/v1/operations/tracker.rejectTask/call",
            headers=_work_headers(client),
            json={"arguments": reject_args},
        ).status_code
        == 503
    )

    # Invalid inputs (including workflow task key aliases) reject before load.
    state["calls"].clear()
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("invalid rejectTask opened session")
    )
    for bad in (
        {**reject_args, "actor": "local-console"},
        {**reject_args, "run_plan_id": 42},
        {**reject_args, "task_key": "workflow-42"},
        {**reject_args, "task_key": "workflow-01"},
        {**reject_args, "task_key": "workflow-007"},
        {**reject_args, "task_key": "workflow-0"},
        {**reject_args, "task_key": "workflow-+1"},
        {**reject_args, "task_key": "workflow-1_0"},
        {**reject_args, "task_key": " workflow-01 "},
        {**reject_args, "reason": "   "},
        {k: v for k, v in reject_args.items() if k != "reason"},
    ):
        assert (
            client.post(
                "/api/v1/operations/tracker.rejectTask/call",
                headers=_work_headers(client),
                json={"arguments": bad},
            ).status_code
            == 400
        )
    assert state["calls"] == []


def test_reconcile_catalogue_success_conflict_and_validation(catalogue, monkeypatch):
    from stackos.api.errors import ErrorResponse

    client, _native, state, save = catalogue
    save("a")
    for invocation_id in ("inv-123", None):
        args = {
            "project_id": 1,
            "connection_id": "a" * 36,
            "task_key": "task-a",
            "handoff_id": "handoff-1",
            "invocation_id": invocation_id,
            "confirmed_stopped": True,
            "outcome_note": "Verified process exited cleanly.",
            "response_mode": "raw",
        }
        state["data_response"] = httpx.Response(
            200,
            json={"task_key": "task-a", "connection_id": "a" * 36, "reconciled": True},
        )
        ok = client.post(
            "/api/v1/operations/localRuntime.reconcile/call",
            headers=_work_headers(client),
            json={"arguments": args},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json() == {"task_key": "task-a", "connection_id": "a" * 36, "reconciled": True}

    conflict = ErrorResponse(
        detail="Task outcome/identity changed or controller still active",
        code=-32008,
    )
    state["data_response"] = httpx.Response(409, json=conflict.model_dump(mode="json"))
    err = client.post(
        "/api/v1/operations/localRuntime.reconcile/call",
        headers=_work_headers(client),
        json={"arguments": args},
    )
    assert err.status_code == 409
    assert err.json()["detail"] == "Task outcome/identity changed or controller still active"

    # Mismatched 200 fails closed.
    state["data_response"] = httpx.Response(
        200, json={"task_key": "task-a", "connection_id": "b" * 36, "reconciled": True}
    )
    assert (
        client.post(
            "/api/v1/operations/localRuntime.reconcile/call",
            headers=_work_headers(client),
            json={"arguments": args},
        ).status_code
        == 503
    )

    state["calls"].clear()
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("invalid reconcile opened session")
    )
    for bad in (
        {**args, "confirmed_stopped": False},
        {**args, "confirmed_stopped": 1},
        {**args, "outcome_note": "   "},
        {**args, "run_token": "tok"},
        {**args, "expected_etag": "1:1"},
        {k: v for k, v in args.items() if k != "invocation_id"},
    ):
        assert (
            client.post(
                "/api/v1/operations/localRuntime.reconcile/call",
                headers=_work_headers(client),
                json={"arguments": bad},
            ).status_code
            == 400
        )
    assert state["calls"] == []


def test_malformed_optional_conflict_diagnostics_preserve_controlled_409_and_fencing(catalogue):
    from stackos.api.errors import ErrorResponse

    client, native, state, save = catalogue
    save("a")

    def post_conflict(path: str, args: dict, detail: str, data: dict):
        conflict = ErrorResponse(detail=detail, code=-32008, data=data)
        state["data_response"] = httpx.Response(409, json=conflict.model_dump(mode="json"))
        posts_before = sum(r.method == "POST" for r in state["calls"])
        resp = client.post(path, headers=_work_headers(client), json={"arguments": args})
        assert sum(r.method == "POST" for r in state["calls"]) == posts_before + 1
        return resp

    # 1. All three Board operations: valid conflict control + list/dict current_status omission.
    board_cases = (
        ("tracker.updateTaskPriority", {"priority_key": "p1"}),
        ("tracker.reorderTask", {"anchor_task_key": "task-b", "placement": "before"}),
        ("tracker.placeTask", {"board_column": "backlog"}),
    )
    for op, extra in board_cases:
        path = f"/api/v1/operations/{op}/call"
        args = {
            "project_id": 1,
            "task_key": "task-a",
            "expected_status": "not-started",
            "expected_updated_at": "2026-12-01T00:00:00",
            "idempotency_key": f"malformed-{op}",
            "response_mode": "raw",
            **extra,
        }
        detail = "task changed; refresh before saving again"
        valid = post_conflict(
            path,
            args,
            detail,
            {
                "task_key": "task-a",
                "current_status": "in-progress",
                "current_updated_at": "2026-12-01T00:00:05",
                "next_operations": ["tracker.get"],
                "private": "never-disclose",
            },
        )
        assert valid.status_code == 409, valid.text
        assert valid.json()["detail"] == detail
        assert valid.json()["data"] == {
            "task_key": "task-a",
            "current_status": "in-progress",
            "current_updated_at": "2026-12-01T00:00:05",
            "next_operations": ["tracker.get"],
        }
        for bad_value in ([], {}):
            only_bad = post_conflict(path, args, detail, {"current_status": bad_value})
            assert only_bad.status_code == 409, only_bad.text
            assert only_bad.json()["detail"] == detail
            assert only_bad.json()["data"] is None
            mixed = post_conflict(
                path,
                args,
                detail,
                {
                    "task_key": "task-a",
                    "current_status": bad_value,
                    "current_updated_at": "2026-12-01T00:00:05",
                    "next_operations": ["tracker.get"],
                    "private": "never-disclose",
                },
            )
            assert mixed.status_code == 409, mixed.text
            assert mixed.json()["detail"] == detail
            assert mixed.json()["data"] == {
                "task_key": "task-a",
                "current_updated_at": "2026-12-01T00:00:05",
                "next_operations": ["tracker.get"],
            }
            assert "never-disclose" not in mixed.text

    # 2. tracker.startDelivery: valid conflict control + list/dict board_column omission.
    start_path = "/api/v1/operations/tracker.startDelivery/call"
    start_args = {
        "project_id": 1,
        "task_key": "task-a",
        "connection_id": "a" * 36,
        "response_mode": "raw",
    }
    start_detail = (
        "Fresh automatic delivery requires a prepared Todo task. "
        "Place Backlog work in Todo before an explicit handoff; "
        "manually active work stays manual."
    )
    valid_start = post_conflict(
        start_path,
        start_args,
        start_detail,
        {
            "code": "delivery-handoff-retiring",
            "board_column": "backlog",
            "next_operations": ["tracker.get", "tracker.placeTask"],
            "private": "never-disclose",
        },
    )
    assert valid_start.status_code == 409, valid_start.text
    assert valid_start.json()["detail"] == start_detail
    assert valid_start.json()["data"] == {
        "code": "delivery-handoff-retiring",
        "board_column": "backlog",
        "next_operations": ["tracker.get", "tracker.placeTask"],
    }
    assert "never-disclose" not in valid_start.text
    for bad_value in ({}, []):
        only_bad = post_conflict(start_path, start_args, start_detail, {"board_column": bad_value})
        assert only_bad.status_code == 409, only_bad.text
        assert only_bad.json()["detail"] == start_detail
        assert only_bad.json()["data"] is None
        mixed = post_conflict(
            start_path,
            start_args,
            start_detail,
            {
                "code": "delivery-handoff-retiring",
                "board_column": bad_value,
                "next_operations": ["tracker.get"],
                "private": "never-disclose",
            },
        )
        assert mixed.status_code == 409, mixed.text
        assert mixed.json()["detail"] == start_detail
        assert mixed.json()["data"] == {
            "code": "delivery-handoff-retiring",
            "next_operations": ["tracker.get"],
        }
        assert "never-disclose" not in mixed.text

    # 3. runPlan.abort: valid control + list/dict status & cancellation.status omission.
    abort_path = "/api/v1/operations/runPlan.abort/call"
    abort_args = {"project_id": 1, "run_plan_id": 42, "response_mode": "raw"}
    abort_detail = (
        "Run aborted, but managed process termination could not be confirmed. "
        "External sessions were not terminated."
    )
    valid_cancel = {
        "status": "stop_unconfirmed",
        "invocation_count": 1,
        "stopped_count": 0,
        "prevented_count": 0,
        "external_sessions_terminated": False,
    }
    valid_abort = post_conflict(
        abort_path,
        abort_args,
        abort_detail,
        {
            "run_plan_id": 42,
            "status": "aborted",
            "cancellation": valid_cancel,
            "next_operations": ["runPlan.get", "runPlan.abort"],
            "private": "never-disclose",
        },
    )
    assert valid_abort.status_code == 409, valid_abort.text
    assert valid_abort.json()["detail"] == abort_detail
    assert valid_abort.json()["data"] == {
        "run_plan_id": 42,
        "status": "aborted",
        "cancellation": valid_cancel,
        "next_operations": ["runPlan.get", "runPlan.abort"],
    }
    assert "never-disclose" not in valid_abort.text
    for bad_value in ([], {}):
        bad_status_only = post_conflict(abort_path, abort_args, abort_detail, {"status": bad_value})
        assert bad_status_only.status_code == 409, bad_status_only.text
        assert bad_status_only.json()["detail"] == abort_detail
        assert bad_status_only.json()["data"] is None

        bad_cancel_only = post_conflict(
            abort_path,
            abort_args,
            abort_detail,
            {"cancellation": {**valid_cancel, "status": bad_value}},
        )
        assert bad_cancel_only.status_code == 409, bad_cancel_only.text
        assert bad_cancel_only.json()["detail"] == abort_detail
        assert bad_cancel_only.json()["data"] is None

        mixed_abort = post_conflict(
            abort_path,
            abort_args,
            abort_detail,
            {
                "run_plan_id": 42,
                "status": bad_value,
                "cancellation": {**valid_cancel, "status": bad_value},
                "next_operations": ["runPlan.get", "runPlan.abort"],
                "private": "never-disclose",
            },
        )
        assert mixed_abort.status_code == 409, mixed_abort.text
        assert mixed_abort.json()["detail"] == abort_detail
        assert mixed_abort.json()["data"] == {
            "run_plan_id": 42,
            "next_operations": ["runPlan.get", "runPlan.abort"],
        }
        assert "never-disclose" not in mixed_abort.text

    # 4. Replaced native session still fences malformed 409 outcomes with single upstream POST.
    for path, args, detail, bad_data in (
        (
            "/api/v1/operations/tracker.updateTaskPriority/call",
            {
                "project_id": 1,
                "task_key": "task-a",
                "expected_status": "not-started",
                "expected_updated_at": "2026-12-01T00:00:00",
                "idempotency_key": "fenced-prio",
                "priority_key": "p1",
                "response_mode": "raw",
            },
            "task changed; refresh before saving again",
            {"current_status": []},
        ),
        (start_path, start_args, start_detail, {"board_column": {}}),
        (abort_path, abort_args, abort_detail, {"status": []}),
    ):
        save("a")
        state["data_replace"] = True
        fenced = post_conflict(path, args, detail, bad_data)
        state.pop("data_replace")
        assert fenced.status_code == 401
        assert native.load().user_id == "b"


def _artifact_headers(client, **extra):
    return {
        "Origin": str(client.base_url).rstrip("/"),
        "X-CSRF-Token": "csrf-a",
        **extra,
    }


def test_artifact_file_download_happy_path_and_transport_policy(catalogue):
    client, _native, state, save = catalogue
    save("a")
    response = client.get(
        "/api/v1/projects/7/files/artifact/42",
        headers=_artifact_headers(client),
    )
    assert response.status_code == 200
    assert response.content == b"\x89PNG\r\n\x1a\npng-bytes"
    assert response.headers["content-type"] == "image/png"
    assert response.headers["content-disposition"] == 'attachment; filename="image.png"'
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert [call.url.path for call in state["calls"]] == [
        "/api/v1/auth/session",
        "/api/v1/projects/7/files/artifact/42",
    ]
    assert state["calls"][-1].headers["x-csrf-token"] == "csrf-a"
    assert state["client_kwargs"][-1]["follow_redirects"] is False
    assert state["client_kwargs"][-1]["trust_env"] is False
    assert state["timeouts"][-1] == FILE_REQUEST_TIMEOUT

    # Empty 0-byte artifact files are also valid downloads.
    state["file_response"] = httpx.Response(
        200,
        content=b"",
        headers={
            "content-type": "text/plain",
            "content-disposition": 'attachment; filename="empty.txt"',
        },
    )
    empty = client.get(
        "/api/v1/projects/7/files/artifact/43",
        headers=_artifact_headers(client),
    )
    assert empty.status_code == 200
    assert empty.content == b""
    assert empty.headers["content-type"].startswith("text/plain")
    assert empty.headers["content-disposition"] == 'attachment; filename="empty.txt"'


def test_artifact_file_csrf_required_before_upstream(catalogue, monkeypatch):
    client, _native, state, save = catalogue
    save("a")
    # Wrong / empty CSRF rejects after constant-time check with zero upstream calls.
    for bad_csrf in ("wrong", ""):
        res = client.get(
            "/api/v1/projects/1/files/artifact/2",
            headers={"Origin": str(client.base_url).rstrip("/"), "X-CSRF-Token": bad_csrf},
        )
        assert res.status_code == 401
        assert res.json() == {"detail": {"code": "session_invalid_sign_in_required"}}
    assert state["calls"] == []

    # Missing or duplicate X-CSRF-Token rejects before ServerSession.load().
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("missing/duplicate csrf opened session")
    )
    missing = client.get(
        "/api/v1/projects/1/files/artifact/2",
        headers={"Origin": str(client.base_url).rstrip("/")},
    )
    assert missing.status_code == 401
    duplicate = client.get(
        "/api/v1/projects/1/files/artifact/2",
        headers=[
            ("origin", str(client.base_url).rstrip("/")),
            ("x-csrf-token", "csrf-a"),
            ("x-csrf-token", "csrf-a"),
        ],
    )
    assert duplicate.status_code == 401
    assert state["calls"] == []


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/projects/0/files/artifact/1",
        "/api/v1/projects/1/files/artifact/0",
        "/api/v1/projects/01/files/artifact/2",
        "/api/v1/projects/1/files/artifact/02",
        "/api/v1/projects/-1/files/artifact/2",
        "/api/v1/projects/abc/files/artifact/2",
        "/api/v1/projects/1/files/artifact/xyz",
        f"/api/v1/projects/{2**53}/files/artifact/1",
        f"/api/v1/projects/1/files/artifact/{2**53}",
        "/api/v1/projects/1/files/artifact/2/",
        "/api/v1/projects/1/files/action-output/2",
        "/api/v1/projects/1/files/upload",
        "/api/v1/projects/1/files/%61rtifact/2",
        "/api/v1/projects/%31/files/artifact/2",
        "/api/v1/projects/1/files/artifact/%2e%2e/artifact/2",
        "/api/v1/projects/1//files/artifact/2",
    ],
)
def test_artifact_file_rejects_raw_path_and_invalid_ids_before_session(
    catalogue, monkeypatch, path
):
    client, _native, state, _save = catalogue
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("invalid artifact path opened session")
    )
    res = client.get(path, headers=_artifact_headers(client))
    assert res.status_code == 404
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["referrer-policy"] == "no-referrer"
    assert state["calls"] == []


def test_artifact_file_rejects_asgi_raw_path_dot_traversal_before_session(settings, monkeypatch):
    import asyncio

    selected = settings.model_copy(
        update={
            "process_role": "runtime",
            "environment_id": "catalogue-test",
            "server_url": "http://127.0.0.1:19510",
            "host": "127.0.0.1",
            "port": 19511,
        }
    )
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("raw_path mismatch opened session")
    )
    app = FastAPI()
    mount_catalogue(app, selected)

    async def invoke_raw_scope(raw_path: bytes) -> tuple[int, bytes]:
        status = 0
        body = bytearray()
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": "/api/v1/projects/1/files/artifact/2",
            "raw_path": raw_path,
            "query_string": b"",
            "headers": [
                (b"host", b"127.0.0.1:19511"),
                (b"origin", b"http://127.0.0.1:19511"),
                (b"x-csrf-token", b"csrf-a"),
            ],
        }

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            elif message["type"] == "http.response.body":
                body.extend(message.get("body", b""))

        await app(scope, receive, send)
        return status, bytes(body)

    for raw in (
        b"/api/v1/projects/1/files/artifact/../artifact/2",
        b"/api/v1/projects/1/files/%61rtifact/2",
        b"/api/v1/projects/1//files/artifact/2",
    ):
        status, body = asyncio.run(invoke_raw_scope(raw))
        assert status == 404
        assert json.loads(body)["detail"]["code"] == "route_not_available"


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH", "HEAD"])
def test_artifact_file_rejects_non_get_methods_before_session(catalogue, monkeypatch, method):
    client, _native, state, _save = catalogue
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("non-GET method opened session")
    )
    res = client.request(
        method,
        "/api/v1/projects/1/files/artifact/2",
        headers=_artifact_headers(client),
    )
    assert res.status_code == 404
    assert state["calls"] == []


def test_artifact_file_rejects_query_body_caller_credentials_and_bad_target(catalogue, monkeypatch):
    client, _native, state, _save = catalogue
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("rejected request opened session")
    )
    assert (
        client.get(
            "/api/v1/projects/1/files/artifact/2?download=1",
            headers=_artifact_headers(client),
        ).status_code
        == 400
    )
    assert (
        client.request(
            "GET",
            "/api/v1/projects/1/files/artifact/2",
            headers=_artifact_headers(client),
            content=b"unexpected-body",
        ).status_code
        == 400
    )
    for header in (
        "authorization",
        "cookie",
        "forwarded",
        "x-forwarded-for",
        "x-forwarded-host",
        "x-forwarded-proto",
    ):
        assert (
            client.get(
                "/api/v1/projects/1/files/artifact/2",
                headers=_artifact_headers(client, **{header: "denied"}),
            ).status_code
            == 403
        )
    assert (
        client.get(
            "/api/v1/projects/1/files/artifact/2",
            headers=_artifact_headers(client, Host="foreign.test"),
        ).status_code
        == 421
    )
    assert (
        client.get(
            "/api/v1/projects/1/files/artifact/2",
            headers=_artifact_headers(client, Origin="http://foreign.test"),
        ).status_code
        == 403
    )
    assert state["calls"] == []


def test_artifact_file_mid_download_session_replacement_fencing(catalogue):
    client, native, state, save = catalogue

    class ReplaceMidStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b"secret-chunk-1-"
            save("b")
            yield b"secret-chunk-2"

    save("a")
    state["file_response"] = lambda _req: httpx.Response(
        200,
        stream=ReplaceMidStream(),
        headers={
            "content-type": "image/png",
            "content-disposition": 'attachment; filename="secret.png"',
        },
    )
    fenced = client.get(
        "/api/v1/projects/1/files/artifact/5",
        headers=_artifact_headers(client),
    )
    assert fenced.status_code == 401
    assert fenced.json() == {"detail": {"code": "session_invalid_sign_in_required"}}
    assert b"secret-chunk-1" not in fenced.content
    assert b"secret-chunk-2" not in fenced.content
    assert native.load().user_id == "b"

    # Session replacement during upstream 404 or transport failure also fences as 401.
    for mode in ("error", "network"):
        save("a")
        state["file_replace"] = True
        state.pop("file_network", None)
        if mode == "error":
            state["file_response"] = httpx.Response(404, json={"detail": "retired /Users/alice"})
        else:
            state["file_network"] = True
        res = client.get(
            "/api/v1/projects/1/files/artifact/5",
            headers=_artifact_headers(client),
        )
        assert res.status_code == 401
        assert native.load().user_id == "b"
        assert "alice" not in res.text
    state.pop("file_replace", None)
    state.pop("file_network", None)


def test_artifact_file_max_bytes_cap(catalogue, monkeypatch):
    import stackos.cli.server_session as ss

    client, _native, state, save = catalogue
    save("a")
    monkeypatch.setattr(ss, "MAX_ARTIFACT_FILE_BYTES", 16)

    # 1. Upfront Content-Length > cap rejects without reading body stream.
    consumed = []

    class TrackingStream(httpx.SyncByteStream):
        def __iter__(self):
            consumed.append(True)
            yield b"x" * 17

    state["file_response"] = lambda _req: httpx.Response(
        200,
        stream=TrackingStream(),
        headers={"content-type": "application/octet-stream", "content-length": "17"},
    )
    too_big_cl = client.get(
        "/api/v1/projects/1/files/artifact/9",
        headers=_artifact_headers(client),
    )
    assert too_big_cl.status_code == 413
    assert too_big_cl.json() == {"detail": {"code": "payload_too_large"}}
    assert consumed == []

    # 2. Chunked stream without Content-Length exceeding cap aborts cleanly without leaking bytes.
    class OversizedChunkStream(httpx.SyncByteStream):
        def __iter__(self):
            yield b"secret-ten"
            yield b"-plus-7"

    state["file_response"] = lambda _req: httpx.Response(
        200,
        stream=OversizedChunkStream(),
        headers={"content-type": "image/png"},
    )
    too_big_stream = client.get(
        "/api/v1/projects/1/files/artifact/9",
        headers=_artifact_headers(client),
    )
    assert too_big_stream.status_code == 413
    assert b"secret-ten" not in too_big_stream.content

    # 3. Lying small Content-Length header still enforces actual streamed bytes.
    state["file_response"] = lambda _req: httpx.Response(
        200,
        stream=OversizedChunkStream(),
        headers={"content-type": "image/png", "content-length": "5"},
    )
    lying_cl = client.get(
        "/api/v1/projects/1/files/artifact/9",
        headers=_artifact_headers(client),
    )
    assert lying_cl.status_code == 413

    # 4. Exact boundary (16 bytes) succeeds.
    state["file_response"] = httpx.Response(
        200,
        content=b"0123456789abcdef",
        headers={"content-type": "image/png"},
    )
    exact = client.get(
        "/api/v1/projects/1/files/artifact/9",
        headers=_artifact_headers(client),
    )
    assert exact.status_code == 200
    assert exact.content == b"0123456789abcdef"


@pytest.mark.parametrize(
    "upstream_ct,expected_ct",
    [
        (["image/png; extra=evil"], "image/png"),
        (["image/jpeg"], "image/jpeg"),
        (["image/svg+xml"], "application/octet-stream"),
        (["text/html; charset=utf-8"], "application/octet-stream"),
        (["application/xhtml+xml"], "application/octet-stream"),
        (["application/javascript"], "application/octet-stream"),
        (["text/xml"], "application/octet-stream"),
        (["not-a-mime-type"], "application/octet-stream"),
        (["image/png", "text/html"], "application/octet-stream"),
        ([], "application/octet-stream"),
    ],
)
@pytest.mark.parametrize(
    "upstream_cd,expected_cd",
    [
        (['inline; filename="safe.png"'], 'attachment; filename="safe.png"'),
        (['attachment; filename="Q4 Report_1.pdf"'], 'attachment; filename="Q4 Report_1.pdf"'),
        (['attachment; filename="../../etc/passwd"'], "attachment"),
        (['attachment; filename="csrf-a.png"'], "attachment"),
        (['attachment; filename="opaque-a.png"'], "attachment"),
        (["attachment; filename*=utf-8''..%2Fsecret.txt"], "attachment"),
        (['attachment; filename="a.png"', 'attachment; filename="b.png"'], "attachment"),
        ([], "attachment"),
    ],
)
def test_artifact_file_sanitizes_headers_and_strips_raw_upstream_headers(
    catalogue, upstream_ct, expected_ct, upstream_cd, expected_cd
):
    client, _native, state, save = catalogue
    save("a")
    raw_headers = [
        ("set-cookie", "hijack=1; Path=/"),
        ("x-upstream-secret", "never-forward"),
        ("etag", '"upstream-etag"'),
        ("location", "http://evil.test/steal"),
    ]
    raw_headers.extend(("content-type", value) for value in upstream_ct)
    raw_headers.extend(("content-disposition", value) for value in upstream_cd)
    state["file_response"] = httpx.Response(200, content=b"payload", headers=raw_headers)
    res = client.get(
        "/api/v1/projects/1/files/artifact/11",
        headers=_artifact_headers(client),
    )
    assert res.status_code == 200
    assert res.content == b"payload"
    assert res.headers["content-type"] == expected_ct
    assert res.headers["content-disposition"] == expected_cd
    assert res.headers["x-content-type-options"] == "nosniff"
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["referrer-policy"] == "no-referrer"
    for forbidden in ("set-cookie", "x-upstream-secret", "etag", "location"):
        assert forbidden not in res.headers


@pytest.mark.parametrize(
    "upstream_status,upstream_body,upstream_headers,expected_status,expected_code",
    [
        (
            401,
            json.dumps(
                {"detail": {"code": "authentication_failed", "path": "/Users/alice"}}
            ).encode(),
            {"content-type": "application/json"},
            401,
            "authentication_failed",
        ),
        (
            401,
            json.dumps({"detail": {"code": "session_expired_or_invalid"}}).encode(),
            {"content-type": "application/json"},
            401,
            "session_expired_or_invalid",
        ),
        (
            401,
            b"unauthorized /Users/alice opaque-a csrf-a",
            {"content-type": "text/plain"},
            401,
            "session_expired_or_invalid",
        ),
        (
            403,
            json.dumps({"detail": {"code": "password_reset_required"}}).encode(),
            {"content-type": "application/json"},
            403,
            "password_reset_required",
        ),
        (
            403,
            json.dumps({"detail": "denied /Users/alice opaque-a csrf-a"}).encode(),
            {"content-type": "application/json"},
            403,
            "artifact_access_denied",
        ),
        (
            404,
            json.dumps(
                {"detail": "missing /Users/alice/secret.png opaque-a", "code": -32004}
            ).encode(),
            {"content-type": "application/json"},
            404,
            "artifact_not_found",
        ),
        (
            302,
            b"redirecting",
            {"location": "http://evil.test/steal"},
            503,
            "server_unavailable",
        ),
        (
            422,
            json.dumps({"detail": "path /Users/alice escaped", "code": -32602}).encode(),
            {"content-type": "application/json"},
            503,
            "server_unavailable",
        ),
        (
            500,
            b"<html>Traceback /Users/alice opaque-a csrf-a</html>",
            {"content-type": "text/html"},
            503,
            "server_unavailable",
        ),
    ],
)
def test_artifact_file_error_mapping_never_leaks_cookies_or_paths(
    catalogue,
    upstream_status,
    upstream_body,
    upstream_headers,
    expected_status,
    expected_code,
):
    client, _native, state, save = catalogue
    save("a")
    state["file_response"] = httpx.Response(
        upstream_status,
        content=upstream_body,
        headers=upstream_headers,
    )
    res = client.get(
        "/api/v1/projects/1/files/artifact/12",
        headers=_artifact_headers(client),
    )
    assert res.status_code == expected_status
    assert res.json() == {"detail": {"code": expected_code}}
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["referrer-policy"] == "no-referrer"
    for secret in ("/Users/alice", "opaque-a", "csrf-a", "evil.test", "Traceback"):
        assert secret not in res.text
    assert "location" not in res.headers
    assert len(state["calls"]) == 2


def test_artifact_file_network_error_maps_to_retryable_503_without_leaks(catalogue):
    client, native, state, save = catalogue
    save("a")
    state["file_network"] = True
    res = client.get(
        "/api/v1/projects/1/files/artifact/13",
        headers=_artifact_headers(client),
    )
    assert res.status_code == 503
    assert res.json() == {"detail": {"code": "server_unavailable", "retryable": True}}
    for secret in ("/Users/alice", "opaque-a", "csrf-a"):
        assert secret not in res.text
    assert native.load().user_id == "a"


def test_server_session_file_request_rejects_invalid_route_before_load(catalogue, monkeypatch):
    _client, native, state, _save = catalogue
    monkeypatch.setattr(
        ServerSession, "load", lambda self: pytest.fail("invalid route opened session")
    )
    for bad in (
        "/api/v1/projects/0/files/artifact/1",
        "/api/v1/projects/1/files/action-output/1",
        "/api/v1/projects/1/files/artifact/1?x=1",
        "/api/v1/projects/1/files/%61rtifact/1",
    ):
        with pytest.raises(ValueError, match="unsupported file route"):
            native.file_request(bad, csrf="csrf-a")
    assert state["calls"] == []


@pytest.mark.parametrize(
    "deep_body",
    [
        b"[" * 12000 + b"0" + b"]" * 12000,
        b'{"":' * 12000 + b"0" + b"}" * 12000,
    ],
)
@pytest.mark.parametrize(
    "upstream_status,expected_status,expected_code",
    [
        (401, 401, "session_expired_or_invalid"),
        (403, 403, "artifact_access_denied"),
        (404, 404, "artifact_not_found"),
        (500, 503, "server_unavailable"),
    ],
)
def test_artifact_file_deeply_nested_malformed_error_json_stays_fenced(
    catalogue, deep_body, upstream_status, expected_status, expected_code
):
    client, native, state, save = catalogue
    save("a")
    state["file_response"] = httpx.Response(
        upstream_status,
        content=deep_body,
        headers={"content-type": "application/json"},
    )
    res = client.get(
        "/api/v1/projects/1/files/artifact/14",
        headers=_artifact_headers(client),
    )
    assert res.status_code == expected_status
    assert res.json() == {"detail": {"code": expected_code}}
    assert res.headers["cache-control"] == "no-store"
    assert res.headers["referrer-policy"] == "no-referrer"
    assert native.load().user_id == "a"

    # Session replacement during a deeply nested upstream error still fences as 401.
    state["file_replace"] = True
    fenced = client.get(
        "/api/v1/projects/1/files/artifact/14",
        headers=_artifact_headers(client),
    )
    state.pop("file_replace", None)
    assert fenced.status_code == 401
    assert fenced.json() == {"detail": {"code": "session_invalid_sign_in_required"}}
    assert fenced.headers["cache-control"] == "no-store"
    assert fenced.headers["referrer-policy"] == "no-referrer"
    assert native.load().user_id == "b"


@pytest.mark.parametrize(
    "reviewed_detail",
    [
        "Selected delivery_agent is missing or invalid; provide name and instructions.",
        "Selected review_agent is missing or invalid; provide name and instructions.",
        "Selected agent role is missing or invalid; provide name and instructions.",
        "Ordinary tickets require an independent review_agent binding",
        "Ordinary delivery and review identities must be independent",
        "An ordinary ticket cannot be delivered by its reviewer",
        "Task delivery must retain its admitted agent selection",
    ],
)
def test_start_delivery_catalogue_admits_reviewed_422_literals(catalogue, reviewed_detail):
    from stackos.api.errors import ErrorResponse

    client, _native, state, save = catalogue
    save("a")
    args = {
        "project_id": 1,
        "task_key": "task-a",
        "connection_id": "a" * 36,
        "response_mode": "raw",
    }
    err = ErrorResponse(
        detail=reviewed_detail,
        code=-32602,
        data={"private": "never-disclose", "path": "/Users/alice/secret.env"},
    )
    state["data_response"] = httpx.Response(422, json=err.model_dump(mode="json"))
    response = client.post(
        "/api/v1/operations/tracker.startDelivery/call",
        headers=_work_headers(client),
        json={"arguments": args},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == reviewed_detail
    assert response.json()["code"] == -32602
    assert response.json()["data"] is None
    assert "never-disclose" not in response.text
    assert "/Users/alice" not in response.text


@pytest.mark.parametrize(
    "raw_detail",
    [
        (
            "Resolved delivery_agent is invalid: 2 validation errors for TaskDeliveryAgent\n"
            "name\n  Field required [type=missing, input_value={}, input_type=dict]\n"
            "    For further information visit https://errors.pydantic.dev/2.11/v/missing"
        ),
        "Unreviewed detail with /Users/alice/secret.env opaque-a csrf-a",
        "Arbitrary upstream 422 diagnostic",
    ],
)
def test_start_delivery_catalogue_collapses_unreviewed_and_pydantic_422_text(catalogue, raw_detail):
    from stackos.api.errors import ErrorResponse

    client, _native, state, save = catalogue
    save("a")
    args = {
        "project_id": 1,
        "task_key": "task-a",
        "connection_id": "a" * 36,
        "response_mode": "raw",
    }
    err = ErrorResponse(
        detail=raw_detail,
        code=-32602,
        data={"private": "never-disclose", "cookie": "opaque-a", "csrf": "csrf-a"},
    )
    state["data_response"] = httpx.Response(422, json=err.model_dump(mode="json"))
    response = client.post(
        "/api/v1/operations/tracker.startDelivery/call",
        headers=_work_headers(client),
        json={"arguments": args},
    )
    assert response.status_code == 422, response.text
    assert response.json()["detail"] == "invalid request"
    assert response.json()["code"] == -32602
    assert response.json()["data"] is None
    for forbidden in (
        "pydantic",
        "TaskDeliveryAgent",
        "https://",
        "/Users/alice",
        "opaque-a",
        "csrf-a",
        "never-disclose",
        "Arbitrary upstream",
    ):
        assert forbidden not in response.text
