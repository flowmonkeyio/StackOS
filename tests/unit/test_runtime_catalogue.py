"""Finite local caller admission and native session custody regressions."""

import json

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from stackos.auth import session_cookie_name
from stackos.cli.server_session import ServerSession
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
    state = {"calls": [], "user": "a", "failure": None, "replace": False}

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
        if request.url.path.endswith("logout"):
            if state["replace"]:
                save("b")
            return httpx.Response(200, json={"status": "signed_out"})
        return httpx.Response(200, json=identity)

    monkeypatch.setattr(
        httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(upstream), **kw)
    )
    app = FastAPI()
    mount_catalogue(app, selected)
    with TestClient(app, base_url="http://127.0.0.1:19511") as client:
        yield client, native, state, save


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
    assert response.status_code == 200 and response.json()["user_id"] == "a"
    assert "set-cookie" not in response.headers and "opaque" not in response.text
    assert native.path.stat().st_mode & 0o077 == 0
    assert client.get("/api/v1/auth/session").json()["user_id"] == "a"
    response = client.get(
        "/api/v1/projects?limit=1&after=0&active_only=true", headers={"X-CSRF-Token": "csrf-a"}
    )
    assert response.status_code == 200 and response.json()["total_estimate"] == 1
    assert str(state["calls"][-1].url).endswith("projects?limit=1&after=0&active_only=true")
    assert (
        client.post(
            "/api/v1/auth/refresh", headers={**origin, "X-CSRF-Token": "csrf-a"}
        ).status_code
        == 200
    )
    assert (
        client.post("/api/v1/auth/logout", headers={**origin, "X-CSRF-Token": "csrf-a"}).json()[
            "status"
        ]
        == "signed_out"
    )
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
