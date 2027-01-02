"""Native quota signals must survive the host adapter without trusting prose."""

import json
import subprocess

import pytest

from stackos.host_mcp.adapters import claude_code


def _events():
    return [
        {"type": "system", "subtype": "init"},
        {
            "type": "rate_limit_event",
            "rate_limit_info": {"status": "rejected", "resetsAt": 1900000000},
        },
        {"type": "assistant", "error": "rate_limit"},
        {
            "type": "result",
            "subtype": "success",
            "is_error": True,
            "result": "Usage limit reached",
        },
    ]


def _run(monkeypatch, tmp_path, events, exit_code=1):
    stdout = "\n".join(json.dumps({"session_id": "session", **event}) for event in events)
    monkeypatch.setattr(claude_code.claude_mcp, "resolve_claude_bin", lambda: "claude")
    monkeypatch.setattr(claude_code, "_native_version", lambda *_: None)
    monkeypatch.setattr(claude_code, "subprocess_env_for_cli", lambda _: {})
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda cmd, **_: subprocess.CompletedProcess(cmd, exit_code, stdout, ""),
    )
    return claude_code.run_agent(tmp_path, "instructions", "prompt", {"type": "object"})


@pytest.mark.parametrize("reverse", [False, True])
def test_session_quota_rejection(monkeypatch, tmp_path, reverse):
    events = _events()
    if reverse:
        events[1:3] = reversed(events[1:3])
    result = _run(monkeypatch, tmp_path, events)
    assert result.thread_id == "session"
    assert result.quota_reset_at == 1900000000
    assert result.error == "Usage limit reached"
    assert not result.ok


@pytest.mark.parametrize(
    "info",
    [
        {"status": "allowed_warning", "resetsAt": 1900000000},
        {"status": "rejected"},
        {"status": "rejected", "resetsAt": True},
        {"status": "rejected", "resetsAt": "1900000000"},
        {"status": "rejected", "resetsAt": 1900000000, "errorCode": "credits_required"},
        {"status": "rejected", "resetsAt": 1900000000, "isUsingOverage": True},
    ],
)
def test_unusable_or_superseded_limit(monkeypatch, tmp_path, info):
    events = _events()
    events.insert(-1, {"type": "rate_limit_event", "rate_limit_info": info})
    assert _run(monkeypatch, tmp_path, events).quota_reset_at is None


@pytest.mark.parametrize(
    "index,change",
    [
        (1, {"session_id": "another"}),
        (1, {"session_id": None}),
        (1, {"type": "user"}),
        (2, {"error": "billing_error"}),
        (2, {"error": None, "message": {"content": "rate_limit"}}),
        (2, {"parent_tool_use_id": "nested"}),
        (3, {"is_error": False}),
        (3, {"subtype": "error_max_turns"}),
        (3, {"structured_output": {"status": "success"}}),
        (3, {"permission_denials": [{"tool_name": "Write"}]}),
    ],
)
def test_unrelated_or_untrusted_signal(monkeypatch, tmp_path, index, change):
    events = _events()
    events[index].update(change)
    assert _run(monkeypatch, tmp_path, events).quota_reset_at is None


def test_abnormal_exit_or_incomplete_stream(monkeypatch, tmp_path):
    events = _events()
    for code in (0, 2, -15):
        assert _run(monkeypatch, tmp_path, events, code).quota_reset_at is None
    assert _run(monkeypatch, tmp_path, events[:-1]).quota_reset_at is None
    assert _run(monkeypatch, tmp_path, [*events, events[-1]]).quota_reset_at is None
