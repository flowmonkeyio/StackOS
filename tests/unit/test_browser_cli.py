"""One authenticated lifecycle selection per StackOS browser CLI command."""

from __future__ import annotations

import json
import os
import secrets
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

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


def test_command_pins_one_authorized_instance_and_preserves_argv_cwd(selection, capsys):
    request, execute, owner = selection
    argv = ["fill", "@e1", "a b ✓\n--session", "--tab-id", "8"]
    assert browser_cli.main([*PREFIX, *argv]) == 0
    assert capsys.readouterr().out == "line 1\nline 2\n"
    request.assert_called_once_with(
        "POST",
        "/api/v1/operations/browser.session.status/call",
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


@pytest.mark.parametrize(
    ("verb", "operations"),
    [
        ("status", ["status"]),
        ("stop", ["status", "stop"]),
        ("start", ["status", "start"]),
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
