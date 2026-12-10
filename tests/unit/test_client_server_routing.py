"""Native client session/target safety; HTTP transport is substituted here."""

import json

import httpx
import pytest
import typer
from pydantic import SecretStr
from typer.testing import CliRunner

from stackos.auth import session_cookie_name
from stackos.cli import app, daemon_commands
from stackos.cli.api_client import _api_request
from stackos.cli.server_session import ServerSession
from stackos.local_runtime.connection import LocalBinding, LocalConnectionStore
from stackos.mcp.bridge import AgentBridgeProxy


@pytest.fixture
def selected(settings):
    return settings.model_copy(
        update={
            "process_role": "runtime",
            "server_url": "http://127.0.0.1:18510",
            "environment_id": "native-test",
        }
    )


def save(selected):
    session = ServerSession(selected)
    with httpx.Client() as client:
        client.cookies.set(session_cookie_name(selected), "opaque-cookie")
        session.save(
            client, {"environment_id": "native-test", "user_id": "owner", "csrf_token": "csrf"}
        )
    return session


@pytest.mark.parametrize("status", [200, 401, 503])
def test_cli_logout_uses_retained_native_auth_path(selected, monkeypatch, status):
    from stackos.cli import local_commands

    native = save(selected)
    calls = []
    original = httpx.Client

    def upstream(request):
        calls.append(request)
        assert request.method == "POST"
        assert str(request.url) == selected.server_url + "/api/v1/auth/logout"
        assert request.headers["cookie"].endswith("=opaque-cookie")
        assert request.headers["x-csrf-token"] == "csrf"
        return httpx.Response(status, json={"status": "signed_out"})

    monkeypatch.setattr(local_commands, "get_settings", lambda: selected)
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(upstream), **kw)
    )
    result = CliRunner().invoke(app, ["logout"])
    assert result.exit_code == (1 if status == 503 else 0)
    assert native.path.exists() is (status == 503)
    assert len(calls) == 1


@pytest.fixture
def native_bridge(selected, tmp_path, monkeypatch):
    """Run the real stdio loop/session/folder owners with substituted HTTP transport."""
    save(selected)
    folder = (tmp_path / "project").resolve()
    folder.mkdir()
    other = (tmp_path / "other").resolve()
    other.mkdir()
    info = folder.stat()
    store = LocalConnectionStore(selected.state_dir)
    state = {
        "binding": LocalBinding(
            server_url=selected.server_url,
            environment_id=selected.environment_id,
            user_id="owner",
            project_id=12,
            connection_id="initial-connection",
            credential=SecretStr("stackos_runtime_synthetic"),
            root=str(folder),
            root_device=info.st_dev,
            root_inode=info.st_ino,
        ),
        "forwarded_ids": [],
        "replace_after": None,
        "add_after": None,
        "revokes": [],
    }

    def replace(**changes):
        binding = state["binding"].model_copy(update=changes)
        payload = binding.model_dump(mode="json")
        payload["credential"] = binding.credential.get_secret_value()
        store.path.write_text(json.dumps(payload))
        store.path.chmod(0o600)
        state["binding"] = binding

    replace()

    def respond(request):
        if request.url.path.endswith("localRuntime.revoke/call"):
            state["revokes"].append(json.loads(request.content)["arguments"])
            return httpx.Response(200, json={"status": "revoked"})
        if request.url.path == "/api/v1/auth/session":
            return httpx.Response(
                200,
                json={
                    "status": "authenticated",
                    "environment_id": selected.environment_id,
                    "user_id": "owner",
                },
            )
        if request.url.path.endswith("localRuntime.status/call"):
            return httpx.Response(
                200,
                json={
                    **{
                        key: getattr(state["binding"], key)
                        for key in (
                            "server_url",
                            "environment_id",
                            "user_id",
                            "project_id",
                            "connection_id",
                        )
                    },
                    "status": "authorized",
                },
            )
        assert request.url.path == "/mcp"
        message = json.loads(request.content)
        state["forwarded_ids"].append(message["id"])
        result = {}
        if message["method"] == "initialize":
            result = {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "serverInfo": {"name": "synthetic-server", "version": "1"},
            }
        if message["id"] == 2 and state["replace_after"] is not None:
            replace(**state["replace_after"])
        if message["id"] == 2 and state["add_after"] is not None:
            state["add_after"]()
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": message["id"], "result": result})

    original = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: original(**kw, transport=httpx.MockTransport(respond))
    )
    monkeypatch.setattr(daemon_commands, "get_settings", lambda: selected)
    monkeypatch.delenv("STACKOS_WORKSPACE_ROOT", raising=False)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    return folder, other, state


def initialize():
    return {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "native-regression", "version": "1"},
        },
    }


@pytest.mark.parametrize(
    "cwd_bound,env_root,claude_root,flag_root,accept",
    [
        (True, "other", None, None, False),
        (False, "bound", None, None, True),
        (False, None, "bound", None, True),
        (False, "other", "other", "bound", True),
        (True, "bound", "bound", "other", False),
        (False, "bound", "other", None, True),
        (True, "missing", None, None, False),
        (True, None, None, None, True),
    ],
)
def test_runtime_bridge_uses_canonical_workspace_selection(
    native_bridge, monkeypatch, cwd_bound, env_root, claude_root, flag_root, accept
):
    folder, other, state = native_bridge
    roots = {"bound": folder, "other": other, "missing": folder.parent / "missing"}
    monkeypatch.chdir(folder if cwd_bound else other)
    if env_root:
        monkeypatch.setenv("STACKOS_WORKSPACE_ROOT", str(roots[env_root]))
    if claude_root:
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(roots[claude_root]))
    args = ["mcp-bridge"]
    if flag_root:
        args += ["--workspace-root", str(roots[flag_root])]
    result = CliRunner().invoke(app, args, input=json.dumps(initialize()) + "\n")
    assert (result.exit_code == 0) is accept, result.output
    assert state["forwarded_ids"] == ([1] if accept else [])
    assert state["binding"].project_id == 12 and state["binding"].root == str(folder)


@pytest.mark.parametrize("replacement_project", [12, 13])
def test_persistent_runtime_bridge_refuses_replacement_connection(
    native_bridge, monkeypatch, replacement_project
):
    folder, _other, state = native_bridge
    monkeypatch.chdir(folder)
    state["replace_after"] = {
        "connection_id": "replacement-connection",
        "project_id": replacement_project,
    }
    messages = [initialize(), *({"jsonrpc": "2.0", "id": n, "method": "ping"} for n in (2, 3))]
    result = CliRunner().invoke(
        app, ["mcp-bridge"], input="".join(json.dumps(message) + "\n" for message in messages)
    )
    assert result.exit_code == 0
    responses = {json.loads(line)["id"]: json.loads(line) for line in result.stdout.splitlines()}
    assert "result" in responses[2]  # The established connection remains usable.
    assert state["forwarded_ids"] == [1, 2]  # Replacement cannot authorize the old process.
    assert "error" in responses[3]


def test_multi_binding_exact_selection_and_pinned_bridge(native_bridge, monkeypatch):
    folder, other, state = native_bridge
    from stackos.cli.daemon_commands import get_settings

    settings = get_settings()
    monkeypatch.setattr("stackos.cli.local_commands.get_settings", lambda: settings)
    store = LocalConnectionStore(settings.state_dir)
    a = store.load()
    info = other.stat()
    b = a.model_copy(
        update={
            "project_id": 13,
            "connection_id": "b",
            "root": str(other),
            "root_device": info.st_dev,
            "root_inode": info.st_ino,
            "credential": SecretStr("b-secret"),
        }
    )

    def add():
        with store.mutation():
            store.replace([a, b])

    state["add_after"] = add
    monkeypatch.chdir(folder)
    messages = [initialize(), *({"jsonrpc": "2.0", "id": n, "method": "ping"} for n in (2, 3))]
    result = CliRunner().invoke(
        app, ["mcp-bridge"], input="".join(json.dumps(m) + "\n" for m in messages)
    )
    assert result.exit_code == 0, result.output
    assert state["forwarded_ids"] == [1, 2, 3]
    assert store.resolve(project_id=12, folder=folder) == a
    assert store.resolve(project_id=13, folder=other) == b
    with pytest.raises(ValueError):
        store.resolve(project_id=13, folder=folder)
    # Ambiguous and unknown disconnects never send a revoke.
    for args in (["disconnect"], ["disconnect", "--project-id", "999"]):
        result = CliRunner().invoke(app, args)
        assert result.exit_code == 1
    assert state["revokes"] == [] and store.load_all() == [a, b]
    result = CliRunner().invoke(app, ["disconnect", "--project-id", "13"])
    assert result.exit_code == 0, result.output
    assert state["revokes"][0]["connection_id"] == b.connection_id
    assert store.load() == a


@pytest.mark.parametrize("binding_count", [1, 2])
@pytest.mark.parametrize("failure", ["before", "after", "unreadable", "unexpected"])
def test_multi_binding_disconnect_publication_reporting(
    native_bridge, monkeypatch, binding_count, failure
):
    import os
    import stat
    from pathlib import Path

    settings = daemon_commands.get_settings()
    store = LocalConnectionStore(settings.state_dir)
    a = store.load()
    _folder, other, state = native_bridge
    info = other.stat()
    b = a.model_copy(
        update={
            "project_id": 13,
            "connection_id": "b",
            "credential": SecretStr("b-secret"),
            "root": str(other),
            "root_device": info.st_dev,
            "root_inode": info.st_ino,
        }
    )
    records = [a] if binding_count == 1 else [a, b]
    with store.mutation():
        store.replace(records)
    target = records[-1]
    expected = records[:-1]
    before = store.path.read_bytes()
    native_path = ServerSession(settings).path
    native_before = native_path.read_bytes()
    real_fsync, real_unlink = os.fsync, Path.unlink
    real_load = LocalConnectionStore.load_all
    published = False

    def fsync(fd):
        nonlocal published
        if failure != "before" and stat.S_ISDIR(os.fstat(fd).st_mode):
            published = True
            raise OSError("injected directory fsync failure")
        return real_fsync(fd)

    def replace(*args):
        raise OSError("injected failure before atomic replacement")

    def unlink(path, *args, **kwargs):
        if failure == "before" and path == store.path:
            raise OSError("injected failure before last-binding unlink")
        return real_unlink(path, *args, **kwargs)

    def load(selected):
        if published and failure == "unreadable":
            raise OSError("injected unreadable persistence")
        if published and failure == "unexpected":
            return [target.model_copy(update={"connection_id": "unexpected"})]
        return real_load(selected)

    with monkeypatch.context() as patch:
        patch.setattr("stackos.cli.local_commands.get_settings", lambda: settings)
        patch.setattr(os, "fsync", fsync)
        patch.setattr(LocalConnectionStore, "load_all", load)
        if failure == "before":
            if binding_count == 1:
                patch.setattr(Path, "unlink", unlink)
            else:
                patch.setattr(os, "replace", replace)
        result = CliRunner().invoke(app, ["disconnect", "--project-id", str(target.project_id)])

    assert result.exit_code == 1
    assert len(state["revokes"]) == 1
    assert state["revokes"][0]["connection_id"] == target.connection_id
    assert "authorization revoked" in result.output.lower()
    assert "disconnection not confirmed" not in result.output.lower()
    if failure == "before":
        assert store.path.read_bytes() == before
        assert store.load_all() == records
        assert "local binding retained" in result.output.lower()
    else:
        assert store.load_all() == expected
        assert "local binding retained" not in result.output.lower()
        if failure == "after":
            assert "local binding removed" in result.output.lower()
            assert "durability" in result.output.lower()
        else:
            assert "state is uncertain" in result.output.lower()
            assert "local binding removed" not in result.output.lower()
    assert native_path.read_bytes() == native_before


def test_native_session_is_private_and_wrong_environment_refuses(selected):
    session = save(selected)
    assert session.path.stat().st_mode & 0o777 == 0o600
    assert "opaque-cookie" not in repr(session.load())
    with pytest.raises(ValueError, match="another server or environment"):
        ServerSession(selected.model_copy(update={"environment_id": "other"})).load()
    session.path.chmod(0o644)
    with pytest.raises(ValueError, match="private client session"):
        session.load()
    session.path.unlink()
    session.path.symlink_to(selected.state_dir / "other")
    with pytest.raises(OSError):
        session.load()


def test_cli_data_uses_server_session_without_daemon_token(selected, monkeypatch):
    session = save(selected)
    seen = []

    def respond(request):
        seen.append(request)
        assert request.url.host == "127.0.0.1" and request.url.port == 18510
        assert request.headers["Cookie"].endswith("=opaque-cookie")
        assert "Authorization" not in request.headers
        if request.url.path == "/api/v1/auth/session":
            return httpx.Response(
                200,
                json={
                    "status": "authenticated",
                    "environment_id": "native-test",
                    "user_id": "owner",
                },
            )
        return httpx.Response(200, json={"id": 12})

    original = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: original(**kw, transport=httpx.MockTransport(respond))
    )
    assert _api_request("GET", "/api/v1/projects/12", settings=selected) == {"id": 12}
    assert len(seen) == 2
    assert not selected.token_path.exists()
    session.path.unlink()
    with pytest.raises(typer.Exit):
        _api_request("GET", "/api/v1/projects/12", settings=selected)
    assert len(seen) == 2  # No local listener or anonymous fallback.


@pytest.mark.parametrize(
    "status,identity",
    [
        (401, {}),
        (200, {"status": "authenticated", "environment_id": "other", "user_id": "owner"}),
        (200, {"status": "recovery_required", "environment_id": "native-test", "user_id": "owner"}),
    ],
)
def test_expired_foreign_and_recovery_sessions_refuse(selected, monkeypatch, status, identity):
    session = save(selected)
    original = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: original(
            **kw, transport=httpx.MockTransport(lambda _: httpx.Response(status, json=identity))
        ),
    )
    with pytest.raises(ValueError):
        session.headers()


def test_bound_proxy_keeps_local_scope_and_rechecks_headers():
    checks = []
    proxy = AgentBridgeProxy(
        url="http://127.0.0.1:18510/mcp",
        headers={},
        connected_project_id=12,
        headers_provider=lambda: checks.append(True) or {"Cookie": "session"},
    )
    for project, expected_error in [(12, False), (13, True)]:
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "workspace.startSession", "arguments": {"project_id": project}},
        }
        response = json.loads(
            proxy.handle(None, payload=payload, line=json.dumps(payload), request_id=1)
        )
        assert response["result"]["isError"] is expected_error
    assert proxy.scoped_project_id == 12
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {}})
        )
    ) as client:
        proxy.request_daemon(client, '{"jsonrpc":"2.0","id":1,"method":"ping"}')
    assert checks == [True, True, True]


def test_bound_browser_proxy_uses_local_adapter_without_server_native_call():
    calls = []
    proxy = AgentBridgeProxy(
        url="http://127.0.0.1:18510/mcp",
        headers={},
        connected_project_id=12,
        browser_call=lambda name, args: calls.append((name, args)) or {"local": True},
    )
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "browser.session.status",
            "arguments": {"project_id": 12, "session_ref": "ref"},
        },
    }
    result = json.loads(proxy.request_daemon(None, json.dumps(payload)))
    assert result["result"]["structuredContent"] == {"local": True}
    assert calls == [("browser.session.status", {"project_id": 12, "session_ref": "ref"})]


def test_session_repr_and_malformed_record_do_not_expose_cookie(selected):
    session = save(selected)
    session.path.write_text('{"cookie":"private-secret"}')
    with pytest.raises(ValueError) as error:
        session.load()
    assert "private-secret" not in str(error.value)


def test_download_direct_read_policy_does_not_require_a_run(monkeypatch):
    proxy = AgentBridgeProxy(url="http://127.0.0.1:18510/mcp", headers={}, connected_project_id=12)
    proxy.tool_catalog = {
        "artifact.download": {
            "inputSchema": {"properties": {"project_id": {"type": "integer"}}},
            "_meta": {"operation_name": "artifact.download", "grant_policy": "direct-read"},
        }
    }
    monkeypatch.setattr(proxy, "_validate_project", lambda *_: None)
    calls = []

    def request(_client, body):
        calls.append(json.loads(body))
        return json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "result": {
                    "structuredContent": {"download_uri": "/owned/file"},
                    "isError": False,
                },
            }
        )

    monkeypatch.setattr(proxy, "request_daemon", request)
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "toolbox.call",
            "arguments": {"tool_name": "artifact.download", "arguments": {"artifact_id": 3}},
        },
    }
    response = json.loads(
        proxy.handle(None, payload=payload, line=json.dumps(payload), request_id=1)
    )
    assert not response["result"]["isError"]
    assert len(calls) == 1 and calls[0]["params"]["name"] == "artifact.download"


def test_runtime_bridge_env_file_symlink_alias_completes_initialize(
    native_bridge, tmp_path, monkeypatch
):
    import os

    folder, _other, state = native_bridge
    real_dir = tmp_path / "real-env-dir"
    real_dir.mkdir()
    real_env = (real_dir / "runtime.env").resolve(strict=False)
    real_env.write_text("STACKOS_PROCESS_ROLE=runtime\n", encoding="utf-8")
    real_env.chmod(0o600)
    alias_dir = tmp_path / "alias-env-dir"
    alias_dir.symlink_to(real_dir)
    alias_env = alias_dir / "runtime.env"

    monkeypatch.chdir(folder)
    monkeypatch.setenv("STACKOS_ENV_FILE", str(alias_env))
    result = CliRunner().invoke(
        app,
        ["mcp-bridge", "--env-file", str(real_env)],
        input=json.dumps(initialize()) + "\n",
    )
    assert result.exit_code == 0, result.output
    assert state["forwarded_ids"] == [1]
    assert os.environ.get("STACKOS_ENV_FILE") == str(real_env)


def test_cli_ops_call_plugin_activation_and_list_route_via_server_session(
    selected, tmp_path, monkeypatch
):
    """CLI `stackos ops call plugin.{enable,disable,list}` routes via ServerSession only."""
    from stackos.cli import api_client

    session = save(selected)
    seen: list[tuple[str, str, dict[str, str], dict | None]] = []

    def respond(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content) if request.content else None
        seen.append((request.method, request.url.path, dict(request.headers), body))
        assert request.url.host == "127.0.0.1" and request.url.port == 18510
        assert request.headers["cookie"].endswith("=opaque-cookie")
        assert request.headers["x-csrf-token"] == "csrf"
        assert request.headers["origin"] == selected.server_url
        assert "authorization" not in request.headers
        if request.url.path == "/api/v1/auth/session":
            return httpx.Response(
                200,
                json={
                    "status": "authenticated",
                    "environment_id": selected.environment_id,
                    "user_id": "owner",
                },
            )
        assert request.headers["x-stackos-client-surface"] == "cli"
        args = (body or {}).get("arguments", {})
        if args.get("project_id") == 999:
            return httpx.Response(
                404,
                json={"detail": "project or child not found", "code": -32004, "retryable": False},
            )
        if request.url.path == "/api/v1/operations/plugin.enable/call":
            if "config_json" in args:
                return httpx.Response(
                    403,
                    json={
                        "detail": (
                            "verified user plugin enablement cannot change plugin configuration"
                        ),
                        "code": -32007,
                        "retryable": False,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "operation": "plugin.enable",
                    "status": "success",
                    "project_id": args["project_id"],
                    "data": {"plugin_slug": args["plugin_slug"], "enabled": True},
                },
            )
        if request.url.path == "/api/v1/operations/plugin.disable/call":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "operation": "plugin.disable",
                    "status": "success",
                    "project_id": args["project_id"],
                    "data": {"plugin_slug": args["plugin_slug"], "enabled": False},
                },
            )
        if request.url.path == "/api/v1/operations/plugin.list/call":
            return httpx.Response(
                200,
                json={
                    "ok": True,
                    "operation": "plugin.list",
                    "status": "success",
                    "count": 2,
                    "items": [
                        {"slug": "finance", "enabled_for_project": True},
                        {"slug": "utils", "enabled_for_project": False},
                    ],
                },
            )
        raise AssertionError(f"unexpected path: {request.url.path}")

    original = httpx.Client
    monkeypatch.setattr(api_client, "get_settings", lambda: selected)
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: original(**kw, transport=httpx.MockTransport(respond))
    )
    runner = CliRunner()

    enable_res = runner.invoke(
        app,
        ["ops", "call", "plugin.enable", "--project", "12", "--input", "-"],
        input=json.dumps({"plugin_slug": "finance"}),
    )
    assert enable_res.exit_code == 0, enable_res.output
    assert json.loads(enable_res.stdout)["data"] == {"plugin_slug": "finance", "enabled": True}

    disable_input = tmp_path / "disable.json"
    disable_input.write_text(json.dumps({"plugin_slug": "utils"}), encoding="utf-8")
    disable_res = runner.invoke(
        app,
        ["ops", "call", "plugin.disable", "--project", "12", "--input", str(disable_input)],
    )
    assert disable_res.exit_code == 0, disable_res.output
    assert json.loads(disable_res.stdout)["data"] == {"plugin_slug": "utils", "enabled": False}

    list_res = runner.invoke(app, ["ops", "call", "plugin.list", "--project", "12"])
    assert list_res.exit_code == 0, list_res.output
    listed = {
        item["slug"]: item["enabled_for_project"] for item in json.loads(list_res.stdout)["items"]
    }
    assert listed == {"finance": True, "utils": False}

    cfg_res = runner.invoke(
        app,
        ["ops", "call", "plugin.enable", "--project", "12", "--input", "-"],
        input=json.dumps({"plugin_slug": "finance", "config_json": {"tampered": True}}),
    )
    assert cfg_res.exit_code == 1
    assert "daemon API error 403" in cfg_res.stderr
    assert "-32007" in cfg_res.stderr

    foreign_res = runner.invoke(
        app,
        ["ops", "call", "plugin.enable", "--project", "999", "--input", "-"],
        input=json.dumps({"plugin_slug": "finance"}),
    )
    assert foreign_res.exit_code == 1
    assert "daemon API error 404" in foreign_res.stderr

    assert not selected.token_path.exists()
    op_calls = [
        path for _method, path, _headers, _body in seen if path.startswith("/api/v1/operations/")
    ]
    assert op_calls == [
        "/api/v1/operations/plugin.enable/call",
        "/api/v1/operations/plugin.disable/call",
        "/api/v1/operations/plugin.list/call",
        "/api/v1/operations/plugin.enable/call",
        "/api/v1/operations/plugin.enable/call",
    ]

    # Removing client-session.json refuses calls before touching upstream.
    before_unlink = len(seen)
    session.path.unlink()
    unauth = runner.invoke(app, ["ops", "call", "plugin.list", "--project", "12"])
    assert unauth.exit_code == 1
    assert len(seen) == before_unlink
