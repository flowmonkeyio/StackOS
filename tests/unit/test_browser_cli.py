"""One authenticated lifecycle selection per StackOS browser CLI command."""

from __future__ import annotations

import errno
import json
import os
import secrets
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from urllib.error import URLError

import pytest
import typer

from stackos import browser_cli
from stackos.browser import ipc
from stackos.browser.commands import HELP
from stackos.browser.runtime import owner_file

REF = "browser-session:project-7:_saved:review"
PREFIX = ["--session", REF]


@pytest.fixture
def selection(tmp_path, monkeypatch):
    owner = ipc.WorkerState(REF, os.getpid(), "stackos-browser-test", secrets.token_hex(32))
    path = owner_file(tmp_path, project_id=7, profile_key="_saved")
    path.parent.mkdir(parents=True)
    owner.publish(path)
    status = {
        "session_ref": REF,
        "profile_ref": "browser-profile:project-7:_saved",
        "project_id": 7,
        "provider": "playwright",
        "status": "running",
        "healthy": True,
        "native_cli": {"instance_id": owner.instance_id},
    }
    request = Mock(return_value=status)
    execute = AsyncMock(return_value="line 1\nline 2\n")
    monkeypatch.setattr(browser_cli, "_api_request", request)
    monkeypatch.setattr(browser_cli, "get_settings", lambda: SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(ipc, "request", execute)
    return request, execute, owner


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["--session"],
        ["tabs", *PREFIX],
        ["--session", "review"],
        ["--session", REF.replace("7", "07")],
        ["--session", REF.replace("_saved", "..")],
        ["--session", REF + ":another"],
        ["--session", REF + "\n"],
    ],
)
def test_requires_full_canonical_selector_before_any_request(selection, capsys, argv):
    request, execute, _ = selection
    assert browser_cli.main(argv) == 2
    assert "Usage: stackos.browser --session" in capsys.readouterr().err
    request.assert_not_called()
    execute.assert_not_called()


def test_help_is_local(selection, capsys):
    request, execute, _ = selection
    assert browser_cli.main([*PREFIX, "--help"]) == 0
    assert capsys.readouterr().out.strip() == HELP.strip()
    request.assert_not_called()
    execute.assert_not_called()


@pytest.mark.parametrize("code", [errno.EPERM, errno.EACCES])
@pytest.mark.parametrize("wrapped", [False, True])
def test_daemon_permission_denial_before_worker_dispatch(
    code, wrapped, tmp_path, monkeypatch, capsys
):
    from stackos.config import Settings

    settings = Settings(state_dir=tmp_path, data_dir=tmp_path, host="127.0.0.1", port=5189)
    settings.token_path.write_text("synthetic-token")
    monkeypatch.setattr(browser_cli, "get_settings", lambda: settings)
    denied = PermissionError(code, "fixture denial")
    request = Mock(side_effect=URLError(denied) if wrapped else denied)
    execute = AsyncMock()
    monkeypatch.setattr("urllib.request.urlopen", request)
    monkeypatch.setattr(ipc, "request", execute)

    assert browser_cli.main([*PREFIX, "tabs"]) == 1
    request.assert_called_once()
    assert request.call_args.args[0].full_url.endswith("/browser.session.status/call")
    execute.assert_not_called()
    result = capsys.readouterr()
    assert not result.out and "synthetic-token" not in result.err
    assert errno.errorcode[code] in result.err and "127.0.0.1:5189" in result.err
    assert "permission" in result.err.lower() and "is StackOS running" not in result.err
    assert "approval" in result.err and "tabs" in result.err


@pytest.mark.parametrize("command", ["--help", "tabs"])
def test_fresh_browser_process_loads_only_its_client_dependencies(tmp_path, command):
    """A warm interpreter would hide eager imports on every terminal command."""
    script = """
import io, json, sys, urllib.request
from stackos import browser_cli

ref, verb = sys.argv[1:]
requests = []
def respond(request, timeout):
    requests.append(request.full_url)
    assert request.get_header("Authorization") == "Bearer local-test"
    assert request.get_header("X-stackos-client-surface") == "cli"
    return io.BytesIO(json.dumps({
        "session_ref": ref, "project_id": 7, "profile_ref": "browser-profile:project-7:_saved",
        "provider": "playwright", "status": "stopped", "healthy": False,
    }).encode())

urllib.request.urlopen = respond
code = browser_cli.main(["--session", ref, verb])
forbidden = {"stackos.cli", "stackos.db", "stackos.mcp", "sqlmodel", "sqlalchemy", "boto3"}
if verb == "--help":
    assert code == 0 and not requests
    forbidden.update({"typer", "pydantic"})
else:
    assert code == 1 and requests == ["http://127.0.0.1:5189/api/v1/operations/browser.session.status/call"]
assert not forbidden.intersection(sys.modules), sorted(forbidden.intersection(sys.modules))
"""
    (tmp_path / "auth.token").write_text("local-test")
    subprocess.run(
        [sys.executable, "-B", "-c", script, REF, command],
        cwd=Path(__file__).resolve().parents[2],
        env={
            **os.environ,
            "STACKOS_STATE_DIR": str(tmp_path),
            "STACKOS_DATA_DIR": str(tmp_path),
            "STACKOS_HOST": "127.0.0.1",
            "STACKOS_PORT": "5189",
        },
        check=True,
    )


def test_command_pins_one_authorized_instance_and_preserves_argv_cwd(
    selection, capsys, tmp_path, monkeypatch
):
    request, execute, owner = selection
    settings = Mock(return_value=SimpleNamespace(data_dir=tmp_path))
    monkeypatch.setattr(browser_cli, "get_settings", settings)
    argv = ["fill", "@e1", "a b ✓\n--session", "--tab-id", "8"]
    assert browser_cli.main([*PREFIX, *argv]) == 0
    assert capsys.readouterr().out == "line 1\nline 2\n"
    settings.assert_called_once_with()
    request.assert_called_once_with(
        "POST",
        "/api/v1/operations/browser.session.status/call",
        settings=settings.return_value,
        body={"arguments": {"project_id": 7, "session_ref": REF, "response_mode": "raw"}},
    )
    execute.assert_awaited_once_with(owner, "execute", timeout=120, argv=argv, cwd=Path.cwd())


@pytest.mark.parametrize(
    "bad",
    [
        {"session_ref": REF + "-other"},
        {"project_id": 8},
        {"profile_ref": "other"},
        {"provider": "gstack"},
        {"native_cli": {}},
        {"native_cli": {"instance_id": "prior"}},
        {"healthy": False},
        {"status": "stopped"},
    ],
)
def test_invalid_or_stale_binding_never_starts_or_follows_another_owner(selection, capsys, bad):
    request, execute, owner = selection
    request.return_value.update(bad)
    assert browser_cli.main([*PREFIX, "tabs"]) == 1
    result = capsys.readouterr()
    assert not result.out and owner.token not in result.err and owner.instance_id not in result.err
    request.assert_called_once()
    execute.assert_not_called()


def test_lost_response_is_not_replayed_and_daemon_exit_propagates(selection, capsys):
    request, execute, _ = selection
    execute.side_effect = ValueError(ipc.UNAVAILABLE)
    assert browser_cli.main([*PREFIX, "click", "@e1"]) == 1
    assert ipc.UNAVAILABLE in capsys.readouterr().err
    request.assert_called_once()
    execute.assert_awaited_once()
    request.side_effect = typer.Exit(9)
    assert browser_cli.main([*PREFIX, "tabs"]) == 9
    execute.assert_awaited_once()


def test_permission_hint_never_recommends_approving_a_page_action(selection, capsys):
    from stackos.cli_transport import DaemonAPIError

    request, execute, _ = selection
    request.side_effect = DaemonAPIError(None, "fixture", local_permission_denied=True)
    assert browser_cli.main([*PREFIX, "click", "@e1"]) == 1
    assert "approval" not in capsys.readouterr().err
    request.assert_called_once()
    execute.assert_not_called()


@pytest.mark.parametrize(
    ("verb", "operations"),
    [
        ("status", ["status"]),
        ("stop", ["status", "stop"]),
        ("start", ["status"]),
        ("restart", ["status", "stop", "start"]),
    ],
)
def test_explicit_lifecycle_uses_authenticated_operations_and_preserves_exact_identity(
    selection, capsys, verb, operations
):
    request, execute, owner = selection
    status = request.return_value
    stopped = dict(status, status="stopped", healthy=False)
    request.side_effect = [
        status if op == "status" else {"data": stopped if op == "stop" else status}
        for op in operations
    ]
    assert browser_cli.main([*PREFIX, verb]) == 0
    result = capsys.readouterr()
    assert owner.instance_id not in result.out and owner.token not in result.out
    assert json.loads(result.out) == {
        "session_ref": REF,
        "status": "stopped" if verb == "stop" else "running",
        "healthy": verb != "stop",
        "repair": None,
    }
    assert request.call_count == len(operations)
    for call, op in zip(request.call_args_list, operations, strict=True):
        assert call.args == ("POST", f"/api/v1/operations/browser.session.{op}/call")
        selector = (
            {"profile_ref": status["profile_ref"], "session_key": "review"}
            if op == "start"
            else {"session_ref": REF}
        )
        assert call.kwargs["body"]["arguments"] == {
            "project_id": 7,
            "response_mode": "raw",
            **selector,
        }
    execute.assert_not_called()


def test_start_reopens_confirmed_stopped_session_and_rejects_unknown_session(selection):
    request, execute, _ = selection
    status = request.return_value
    request.side_effect = [
        dict(status, status="stopped", healthy=False),
        {"data": status},
        typer.Exit(1),
    ]
    assert browser_cli.main([*PREFIX, "start"]) == 0
    assert [call.args[1].split(".")[-1] for call in request.call_args_list] == [
        "status/call",
        "start/call",
    ]
    assert browser_cli.main([*PREFIX, "start"]) == 1
    assert request.call_count == 3
    execute.assert_not_called()


def test_restart_requires_confirmed_retirement_and_reports_stale_owners(selection, capsys):
    request, execute, _ = selection
    status = request.return_value
    request.side_effect = [
        status,
        {"data": status},
        dict(status, status="stale", healthy=False, repair="Close normally."),
    ]
    assert browser_cli.main([*PREFIX, "restart"]) == 1
    assert "retirement" in capsys.readouterr().err
    assert request.call_count == 2
    assert browser_cli.main([*PREFIX, "stop"]) == 1
    assert "Close normally." in capsys.readouterr().err
    assert request.call_count == 3
    execute.assert_not_called()
