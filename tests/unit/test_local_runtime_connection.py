"""Connection boundary through REST and the actual local folder consumer.

Supabase identity transport is substituted here; real Auth/Postgres proof is
run separately against an explicitly selected disposable environment.
"""

from pathlib import Path
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr
from sqlmodel import Session, select

from stackos.api.deps import get_settings
from stackos.config import Settings
from stackos.local_runtime.connection import LocalConnectionStore, connect, disconnect

ORIGIN = "http://127.0.0.1:18510"


@pytest.fixture
def online(client, settings: Settings, monkeypatch):
    selected = settings.model_copy(
        update={
            "process_role": "server",
            "environment_id": "connection-test",
            "server_url": ORIGIN,
            "supabase_url": "http://127.0.0.1:18521",
            "supabase_anon_key": SecretStr("synthetic-anon"),
        }
    )
    client.app.state.settings = selected
    client.app.dependency_overrides[get_settings] = lambda: selected
    client.base_url = httpx.URL(ORIGIN)
    client.headers.clear()
    client.headers["Origin"] = ORIGIN
    state = {"user_id": str(uuid4())}
    original = httpx.AsyncClient

    def respond(request):
        if request.url.path.endswith("/user"):
            return httpx.Response(
                200, json={"id": state["user_id"], "email_confirmed_at": "2026-11-10"}
            )
        return httpx.Response(200, json={"access_token": "access", "refresh_token": "refresh"})

    monkeypatch.setattr(
        "stackos.auth.httpx.AsyncClient",
        lambda **kw: original(**kw, transport=httpx.MockTransport(respond)),
    )
    login = client.post(
        "/api/v1/auth/login", json={"email": "owner@example.test", "password": "password123"}
    )
    assert login.status_code == 200
    client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
    project = client.post(
        "/api/v1/projects", json={"slug": "owned", "name": "Owned", "domain": "example.test"}
    )
    assert project.status_code in {200, 201}, project.text
    return client, selected, state, project.json()["data"]["id"]


def call(client, name, **arguments):
    return client.post(
        f"/api/v1/operations/localRuntime.{name}/call", json={"arguments": arguments}
    )


def test_authenticated_mcp_uses_same_owner_and_refuses_unadapted_tools(online):
    client, _selected, _state, project_id = online
    assert client.get("/api/v1/operations").status_code == 200
    assert client.get("/api/v1/operations/artifact.download").status_code == 200
    client.headers["Accept"] = "application/json, text/event-stream"

    def rpc(method, params):
        response = client.post(
            "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        )
        assert response.status_code == 200, response.text
        return response.json()

    initialized = rpc(
        "initialize",
        {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "proof", "version": "1"},
        },
    )
    assert "result" in initialized
    own = rpc("tools/call", {"name": "project.get", "arguments": {"id_or_slug": project_id}})
    assert own["result"]["isError"] is False, own
    foreign = rpc(
        "tools/call", {"name": "project.get", "arguments": {"id_or_slug": project_id + 1}}
    )
    assert foreign["result"]["isError"] is True
    unadapted = rpc(
        "tools/call",
        {
            "name": "workspace.startSession",
            "arguments": {"global_session": True, "project_id": project_id},
        },
    )
    assert unadapted["result"]["isError"] is True
    client.cookies.clear()
    response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert response.status_code == 401


def test_credential_is_scoped_revocable_and_never_replayed(online):
    from stackos.db.models import IdempotencyKey, LocalRuntimeConnection

    client, selected, state, project_id = online
    response = call(client, "authorize", project_id=project_id, response_mode="raw")
    assert response.status_code == 200, response.text
    issued = response.json()
    token = issued["credential"]
    identity = {"project_id": project_id, "connection_id": issued["connection_id"]}
    assert issued["user_id"] == state["user_id"]
    assert issued["environment_id"] == selected.environment_id
    with Session(client.app.state.engine) as session:
        row = session.exec(select(LocalRuntimeConnection)).one()
        assert token not in row.model_dump_json()
        assert session.exec(select(IdempotencyKey)).all() == []
    assert (
        call(client, "authorize", project_id=project_id, idempotency_key="replay").status_code
        == 403
    )
    client.cookies.clear()
    client.headers["Authorization"] = f"Bearer {token}"
    assert call(client, "status", **identity).status_code == 200
    assert call(client, "status", **(identity | {"project_id": project_id + 1})).status_code == 404
    assert client.get("/api/v1/projects").status_code == 403
    assert call(client, "authorize", project_id=project_id).status_code == 403
    assert call(client, "revoke", **identity).status_code == 200
    assert call(client, "status", **identity).status_code == 401


def test_deliberate_local_binding_reuse_and_changed_folder_refusal(online, tmp_path):
    client, selected, _state, project_id = online
    folder = tmp_path / "chosen"
    folder.mkdir()
    store = LocalConnectionStore(tmp_path / "runtime")
    bound = connect(
        client,
        store,
        server_url=ORIGIN,
        environment_id=selected.environment_id,
        project_id=project_id,
        folder=folder,
    )
    assert Path(bound.root) == folder.resolve()
    assert store.path.stat().st_mode & 0o777 == 0o600
    reused = connect(
        client,
        store,
        server_url=ORIGIN,
        environment_id=selected.environment_id,
        project_id=project_id,
        folder=folder,
    )
    assert reused.connection_id == bound.connection_id
    with pytest.raises(ValueError):
        store.require_folder(bound, folder.parent)
    folder.rename(tmp_path / "moved")
    folder.mkdir()
    with pytest.raises(ValueError, match="folder"):
        store.require_folder(bound, folder)
    assert not (store.path.parent / "stackos.db").exists()


def test_multi_binding_add_reuse_and_targeted_disconnect(online, tmp_path):
    client, selected, _state, project_id = online
    other = client.post(
        "/api/v1/projects", json={"slug": "other", "name": "Other", "domain": "other.test"}
    ).json()["data"]["id"]
    store = LocalConnectionStore(tmp_path / "runtime")
    bindings = []
    for pid in (project_id, other):
        folder = tmp_path / str(pid)
        folder.mkdir()
        bindings.append(
            connect(
                client,
                store,
                server_url=ORIGIN,
                environment_id=selected.environment_id,
                project_id=pid,
                folder=folder,
            )
        )
    a, b = bindings
    assert store.load_all() == bindings
    assert store.resolve(project_id=project_id, folder=Path(a.root)) == a
    with pytest.raises(ValueError):
        store.load()
    with pytest.raises(ValueError):
        store.resolve(project_id=other, folder=Path(a.root))
    assert (
        connect(
            client,
            store,
            server_url=ORIGIN,
            environment_id=selected.environment_id,
            project_id=project_id,
            folder=Path(a.root),
        )
        == a
    )
    with pytest.raises(ValueError):
        disconnect(client, store)
    assert store.load_all() == bindings
    csrf = client.headers["X-CSRF-Token"]
    client.headers["X-CSRF-Token"] = "unconfirmed-revoke"
    with pytest.raises(ValueError):
        disconnect(client, store, project_id=other)
    assert store.load_all() == bindings
    client.headers["X-CSRF-Token"] = csrf
    disconnect(client, store, project_id=other)
    assert store.load() == a
    store.require_binding(a)
    with pytest.raises(ValueError):
        store.require_binding(b)


@pytest.mark.parametrize("after_replace", [False, True])
def test_multi_binding_atomic_updates(online, tmp_path, monkeypatch, after_replace):
    import json
    import os
    import stat

    from stackos.local_runtime import connection

    client, selected, _state, project_id = online
    other = client.post(
        "/api/v1/projects",
        json={
            "slug": "other",
            "name": "Other",
            "domain": "other.test",
        },
    ).json()["data"]["id"]
    store = LocalConnectionStore(tmp_path / "runtime")
    folder = tmp_path / "a"
    folder.mkdir()
    a = connect(
        client,
        store,
        server_url=ORIGIN,
        environment_id=selected.environment_id,
        project_id=project_id,
        folder=folder,
    )
    # Genuine legacy bytes remain unchanged on every read and exact reuse.
    legacy = a.model_dump(mode="json")
    legacy["credential"] = a.credential.get_secret_value()
    store.path.write_text(json.dumps(legacy))
    before = store.path.read_bytes()
    assert store.load() == a
    assert store.path.read_bytes() == before
    folder_b = tmp_path / "b"
    folder_b.mkdir()
    original_fsync = os.fsync

    def fsync(fd):
        if after_replace and stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError("injected directory fsync uncertainty")
        return original_fsync(fd)

    def replace(*args):
        raise OSError("injected failure before publication")

    monkeypatch.setattr(connection.os, "fsync", fsync)
    if not after_replace:
        monkeypatch.setattr(connection.os, "replace", replace)
    with pytest.raises(OSError):
        connect(
            client,
            store,
            server_url=ORIGIN,
            environment_id=selected.environment_id,
            project_id=other,
            folder=folder_b,
        )
    records = store.load_all()
    assert records[0] == a
    listed = call(client, "list", project_id=other).json()
    # A published B must remain authorized. Only unpublished B is compensated.
    if after_replace:
        assert len(records) == 2
        assert records[1].project_id == other
        from stackos.local_runtime.connection import check_connection

        check_connection(client, records[1])
        assert json.loads(store.path.read_text())["schema_version"] == 1
    else:
        assert store.path.read_bytes() == before
        assert len(records) == 1
        assert listed["items"][0]["status"] == "revoked"


@pytest.mark.parametrize(
    "mutation",
    ["duplicate_project", "duplicate_folder", "mixed_owner", "mixed_origin", "version", "extra"],
)
def test_multi_binding_legacy_and_custody(online, tmp_path, mutation):
    import json

    client, selected, _state, project_id = online
    folder = tmp_path / "a"
    folder.mkdir()
    store = LocalConnectionStore(tmp_path / "runtime")
    a = connect(
        client,
        store,
        server_url=ORIGIN,
        environment_id=selected.environment_id,
        project_id=project_id,
        folder=folder,
    )
    payload = a.model_dump(mode="json")
    payload["credential"] = "synthetic-secret"
    b = payload | {
        "connection_id": "b",
        "project_id": project_id + 1,
        "root": str(tmp_path / "b"),
        "root_inode": a.root_inode + 1,
    }
    if mutation == "duplicate_project":
        b["project_id"] = a.project_id
    if mutation == "duplicate_folder":
        b["root_inode"] = a.root_inode
    if mutation == "mixed_owner":
        b["user_id"] = "foreign"
    if mutation == "mixed_origin":
        b["server_url"] = "http://127.0.0.1:9999"
    envelope = {"schema_version": 2 if mutation == "version" else 1, "bindings": [payload, b]}
    if mutation == "extra":
        envelope["active_project"] = a.project_id
    store.path.write_text(json.dumps(envelope))
    before = store.path.read_bytes()
    with pytest.raises(ValueError):
        store.load_all()
    assert store.path.read_bytes() == before


def test_multi_binding_concurrent_mutations_preserve_siblings(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from stackos.local_runtime.connection import LocalBinding

    store = LocalConnectionStore(tmp_path / "runtime")
    start = Barrier(2)
    records = []
    for pid in (1, 2):
        root = tmp_path / str(pid)
        root.mkdir()
        info = root.stat()
        records.append(
            LocalBinding(
                server_url=ORIGIN,
                environment_id="fixture",
                user_id="owner",
                project_id=pid,
                connection_id=str(pid),
                credential="synthetic",
                root=str(root),
                root_device=info.st_dev,
                root_inode=info.st_ino,
            )
        )

    def add(binding):
        start.wait(timeout=3)
        # Separate store instances exercise the stable OS lock, not a Python mutex.
        selected = LocalConnectionStore(store.path.parent)
        with selected.mutation():
            existing = selected.load_all()
            selected.replace([*existing, binding])

    with ThreadPoolExecutor(2) as pool:
        list(pool.map(add, records))
    assert set(b.project_id for b in store.load_all()) == {1, 2}
    lock = store.path.with_suffix(".lock").stat()
    with store.mutation():
        store.replace([records[0]])
    assert store.path.with_suffix(".lock").stat().st_ino == lock.st_ino
    with store.mutation():
        store.replace([])
    assert not store.path.exists()
    assert store.path.with_suffix(".lock").stat().st_ino == lock.st_ino
    # Duplicate envelope keys are not a way to smuggle a second interpretation.
    store.path.write_text('{"schema_version":1,"schema_version":1,"bindings":[]}')
    store.path.chmod(0o600)
    with pytest.raises(ValueError, match="duplicate"):
        store.load_all()
    import os

    store.path.unlink()
    os.mkfifo(store.path, 0o600)
    with pytest.raises(ValueError, match="private"):
        store.load_all()  # Nonregular files refuse without waiting for a writer.


def test_foreign_owner_environment_expiry_and_sibling_refuse(online):
    from stackos.db.models import LocalRuntimeConnection, Project

    client, selected, state, project_id = online
    first = call(client, "authorize", project_id=project_id).json()
    second = call(client, "authorize", project_id=project_id).json()
    identity = {"project_id": project_id, "connection_id": first["connection_id"]}
    assert (
        call(client, "authorize", project_id=project_id, response_mode="compact").status_code == 422
    )
    client.headers["Authorization"] = f"Bearer {first['credential']}"
    assert call(client, "list", project_id=project_id).status_code == 403
    assert (
        call(
            client, "revoke", project_id=project_id, connection_id=second["connection_id"]
        ).status_code
        == 404
    )
    client.app.state.settings = selected.model_copy(update={"environment_id": "other"})
    assert call(client, "status", **identity).status_code == 401
    client.app.state.settings = selected
    with Session(client.app.state.engine) as session:
        row = session.get(LocalRuntimeConnection, first["connection_id"])
        row.expires_at = 1
        session.add(row)
        session.commit()
    assert call(client, "status", **identity).status_code == 401
    client.headers.pop("Authorization")
    owner = state["user_id"]
    state["user_id"] = str(uuid4())
    login = client.post(
        "/api/v1/auth/login", json={"email": "foreign@example.test", "password": "password123"}
    )
    client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
    for name, arguments in (
        ("authorize", {"project_id": project_id}),
        ("list", {"project_id": project_id}),
        ("status", identity),
        ("revoke", identity),
    ):
        response = call(client, name, **arguments)
        assert response.status_code == 404, response.text
        assert owner not in response.text and first["credential"] not in response.text
    with Session(client.app.state.engine) as session:
        assert len(session.exec(select(LocalRuntimeConnection)).all()) == 2
        row = session.get(Project, project_id)
        row.owner_user_id = state["user_id"]
        session.add(row)
        session.commit()
    client.headers["Authorization"] = f"Bearer {second['credential']}"
    assert (
        call(
            client, "status", project_id=project_id, connection_id=second["connection_id"]
        ).status_code
        == 401
    )


def test_local_binding_refuses_implicit_rebind_and_revocation(online, tmp_path):
    from stackos.db.models import LocalRuntimeConnection

    client, selected, _state, project_id = online
    folder = tmp_path / "selected"
    folder.mkdir()
    store = LocalConnectionStore(tmp_path / "runtime")
    arguments = {
        "server_url": ORIGIN,
        "environment_id": selected.environment_id,
        "project_id": project_id,
        "folder": folder,
    }
    for invalid in (tmp_path / "missing", Path("/")):
        with pytest.raises(ValueError):
            connect(client, store, **(arguments | {"folder": invalid}))
    with Session(client.app.state.engine) as session:
        assert session.exec(select(LocalRuntimeConnection)).all() == []
    bound = connect(client, store, **arguments)
    for changes in (
        {"environment_id": "other"},
        {"project_id": project_id + 1},
        {"folder": tmp_path},
        {"server_url": "https://other.example"},
    ):
        with pytest.raises(ValueError):
            connect(client, store, **(arguments | changes))
    assert store.load() == bound
    call(client, "revoke", project_id=project_id, connection_id=bound.connection_id)
    with pytest.raises(ValueError, match="refused"):
        connect(client, store, **arguments)
    disconnect(client, store)
    assert store.load() is None
    rebound = connect(client, store, **arguments)
    assert rebound.connection_id != bound.connection_id
    with Session(client.app.state.engine) as session:
        assert len(session.exec(select(LocalRuntimeConnection)).all()) == 2


def test_private_local_config_and_symlink_checks(tmp_path):
    store = LocalConnectionStore(tmp_path / "private")
    assert store.load() is None
    store.path.symlink_to(tmp_path / "unrelated")
    with pytest.raises(OSError):
        store.load()
    store.path.unlink()
    store.path.write_text("{}")
    store.path.chmod(0o644)
    with pytest.raises(ValueError, match="private"):
        store.load()


def test_connection_setup_retains_origin_csrf_and_adapter_boundary(online):
    from stackos.operations.registry import build_operation_registry

    client, _selected, _state, project_id = online
    csrf = client.headers.pop("X-CSRF-Token")
    assert call(client, "authorize", project_id=project_id).status_code == 403
    client.headers["X-CSRF-Token"] = csrf
    client.headers["Origin"] = "http://127.0.0.1:19999"
    assert call(client, "authorize", project_id=project_id).status_code == 403
    registry = build_operation_registry()
    for name in ("authorize", "list", "status", "revoke"):
        spec = registry.get(f"localRuntime.{name}")
        assert spec.surfaces.rest.enabled and spec.surfaces.rest.browser_safe
        assert not spec.surfaces.mcp.enabled and not spec.surfaces.cli.enabled
        assert spec.idempotency_policy == "handler"
        assert spec.effective_response_policy.allowed_modes == ("raw",)
        spec.input_model.model_validate(spec.examples[0].arguments)
