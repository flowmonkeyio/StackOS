from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from dataclasses import replace
from pathlib import Path

import pytest

from stackos.host_mcp import AgentRunResult, run_agent, service
from stackos.host_mcp.adapters import antigravity_execution, claude_code, codex, grok, hermes
from stackos.host_mcp.result import validate_agent_result
from tests.helpers.native_messages import messages_output


@pytest.mark.parametrize("resume", [None, "exact-thread"])
@pytest.mark.parametrize(
    "host,model,effort,flag",
    [
        ("codex", "gpt-6.1-sol", "max", "-c"),
        ("codex", "gpt-6.2-sol", "high", "-c"),
        ("codex", "gpt-6.2-astra", "ultra", "-c"),
        ("codex", "gpt-6.3-astra", "persistent", "-c"),
        ("claude-code", "claude-opus-5-6", "max", "--effort"),
        ("claude-code", "claude-sonnet-5-6", "xhigh", "--effort"),
        ("claude-code", "opus[1m]", "high", "--effort"),
        ("claude-code", "sonnet", "medium", "--effort"),
        ("claude-code", "default", None, "--effort"),
        ("claude-code", None, None, "--effort"),
        ("claude-code", "claude-haiku-5-5", "xhigh", "--effort"),
        ("grok", "grok-4.6", "high", "--reasoning-effort"),
    ],
)
def test_setup_reasoning_reaches_native_command(
    tmp_path, monkeypatch, resume, host, model, effort, flag
):
    monkeypatch.delenv("CLAUDE_CODE_EFFORT_LEVEL", raising=False)
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/native/codex")
    monkeypatch.setattr(claude_code.claude_mcp, "resolve_claude_bin", lambda: "/native/claude")
    monkeypatch.setattr(grok, "resolve_grok_bin", lambda _: "/native/grok")
    calls = []

    def execute(command, **kwargs):
        calls.append(command)
        if command[-1] == "--version":
            return subprocess.CompletedProcess(command, 0, "2.1.354", "")
        if host == "codex":
            Path(command[command.index("-o") + 1]).write_text('{"summary":"checked"}')
            output = '{"type":"thread.started","thread_id":"exact-thread"}'
        elif host == "claude-code":
            output = json.dumps(
                {"session_id": "exact-thread", "structured_output": {"summary": "checked"}}
            )
        else:
            output = json.dumps(
                {
                    "sessionId": "exact-thread",
                    "stopReason": "end_turn",
                    "text": '{"summary":"checked"}',
                }
            )
        if host in {"claude-code", "grok"}:
            output = messages_output(host, json.loads(output))
        return subprocess.CompletedProcess(command, 0, output, "")

    monkeypatch.setattr(subprocess, "run", execute)
    result = run_agent(
        host,
        tmp_path,
        "source",
        "prompt",
        SCHEMA,
        model=model,
        model_reasoning_effort=effort,
        resume_thread_id=resume,
    )
    assert result.ok, result.error
    command = next(command for command in calls if "--version" not in command)
    if model is None:
        assert "--model" not in command
    else:
        assert command[command.index("--model") + 1] == model
    if host == "codex":
        assert f'model_reasoning_effort="{effort}"' in command
        assert "--approve-for-me" in command
        assert ("resume" in command) == (resume is not None)
    else:
        if effort is None:
            assert flag not in command
        else:
            assert command[command.index(flag) + 1] == effort
        assert command[command.index("--permission-mode") + 1] == "auto"
        assert ("--resume" in command) == (resume is not None)
    if resume:
        assert resume in command


@pytest.mark.parametrize(
    "host,model,effort",
    [
        ("codex", "gpt-6.1-sol", "none"),
        ("codex", "gpt-6.2-sol", "none"),
        ("codex", "gpt-6.2-astra", "persistent"),
        ("codex", None, "high"),
        ("claude-code", "claude-opus-5-5", "ultra"),
        ("claude-code", "claude-sonnet-5-6", "ultra"),
        ("claude-code", "default", "max"),
        ("antigravity", "gemini-3.8-flash-low", "high"),
        ("grok", "custom-alias", "high"),
    ],
)
def test_unsupported_reasoning_rejects_before_native_execution(
    tmp_path, monkeypatch, host, model, effort
):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("unexpected native launch"))
    result = run_agent(
        host,
        tmp_path,
        "source",
        "prompt",
        SCHEMA,
        model=model,
        model_reasoning_effort=effort,
    )
    assert not result.ok and result.exit_code is None
    assert "reasoning effort" in result.error and "Supported:" in result.error


def test_claude_environment_cannot_silently_override_explicit_effort(tmp_path, monkeypatch):
    monkeypatch.setattr(claude_code.claude_mcp, "resolve_claude_bin", lambda: "/native/claude")
    monkeypatch.setenv("CLAUDE_CODE_EFFORT_LEVEL", "low")
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("unexpected native launch"))
    result = run_agent(
        "claude-code",
        tmp_path,
        "source",
        "prompt",
        SCHEMA,
        model="claude-opus-5-5",
        model_reasoning_effort="high",
    )
    assert not result.ok and "CLAUDE_CODE_EFFORT_LEVEL" in result.error


@pytest.mark.parametrize(
    "host,selection,reason",
    [
        ("codex", {"native_settings": {"approval_policy": "never"}}, "reduction-only"),
        ("claude-code", {"native_settings": {}}, "unsupported by this host"),
        (
            "codex",
            {
                "model": "gpt-6.1-sol",
                "model_reasoning_effort": "high",
                "native_settings": {"model_reasoning_effort": "low"},
            },
            "Conflicting explicit native reasoning",
        ),
    ],
)
def test_shared_selection_validation_matches_native_rejection(
    tmp_path, monkeypatch, host, selection, reason
):
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: pytest.fail("unexpected native launch"))
    error = service.agent_selection_error(host, sandbox="workspace-write", **selection)
    assert error is not None and reason in error
    result = run_agent(host, tmp_path, "source", "prompt", SCHEMA, **selection)
    assert result.error == error and result.exit_code is None


def test_native_source_validation_preserves_inherited_model_and_settings():
    settings = {"model_reasoning_effort": "minimal", "features": {"apps": False}}
    before = json.loads(json.dumps(settings))
    assert (
        service.agent_selection_error("codex", sandbox="workspace-write", native_settings=settings)
        is None
    )
    # New explicit selections require a verified model/effort pair. Existing
    # source settings use native syntax even when the effective model is unknown.
    assert "native default only" in service.agent_selection_error(
        "codex", sandbox="workspace-write", model_reasoning_effort="minimal"
    )
    assert settings == before


@pytest.mark.parametrize("resume", [None, "frozen-thread"])
def test_native_definition_settings_reach_supported_codex_config(tmp_path, monkeypatch, resume):
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/native/codex")
    calls = []

    def execute(command, **kwargs):
        calls.append(command)
        Path(command[command.index("-o") + 1]).write_text('{"summary":"checked"}')
        return subprocess.CompletedProcess(
            command, 0, '{"type":"thread.started","thread_id":"frozen-thread"}', ""
        )

    monkeypatch.setattr(codex.subprocess, "run", execute)
    settings = {
        "model_reasoning_effort": "high",
        "model_verbosity": "low",
        "features": {"apps": False, "request_permissions_tool": False},
        "skills": {
            "config": [{"path": "/fixture/skill", "enabled": False}],
            "bundled": {"enabled": False},
        },
    }
    result = run_agent(
        "codex",
        tmp_path,
        "exact source instructions",
        "bounded",
        SCHEMA,
        model="gpt-6.1-sol",
        native_settings=settings,
        resume_thread_id=resume,
    )
    assert result.ok
    command = calls[0]
    assert command[command.index("--model") + 1] == "gpt-6.1-sol"
    config = [tomllib.loads(command[i + 1]) for i, arg in enumerate(command) if arg == "-c"]
    assert {"model_reasoning_effort": "high"} in config
    assert {"features": {"apps": False}} in config
    assert {"skills": {"config": [{"path": "/fixture/skill", "enabled": False}]}} in config
    assert {"developer_instructions": "exact source instructions"} in config
    assert "--approve-for-me" in command and "--agent" not in command
    assert not any(set(c) & {"model_provider", "sandbox_mode", "mcp_servers"} for c in config)


@pytest.mark.parametrize(
    "settings",
    [
        {"approval_policy": "never"},
        {"approval_policy": "on-request"},
        {"approvals_reviewer": "auto_review"},
        {"sandbox_mode": "danger-full-access"},
        {"sandbox_mode": None},
        {"features": {"apps": True}},
        {"skills": {"config": [{"path": "skill", "enabled": True}]}},
        {"model_reasoning_effort": None},
        {"name": "override"},
    ],
)
def test_native_options_never_grant_authority(tmp_path, monkeypatch, settings):
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/native/codex")
    monkeypatch.setattr(
        codex.subprocess, "run", lambda *a, **k: pytest.fail("unsafe native launch")
    )
    assert not run_agent("codex", tmp_path, "source", "prompt", SCHEMA, native_settings=settings).ok
    assert not run_agent("claude-code", tmp_path, "source", "prompt", SCHEMA, native_settings={}).ok


@pytest.mark.parametrize("resume", [None, "frozen-thread"])
@pytest.mark.parametrize("caller", ["read-only", "workspace-write"])
@pytest.mark.parametrize("source", ["read-only", "workspace-write"])
def test_source_sandbox_narrows_actual_native_command(
    tmp_path, monkeypatch, resume, caller, source
):
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/native/codex")
    commands = []

    def execute(command, **kwargs):
        commands.append(command)
        Path(command[command.index("-o") + 1]).write_text('{"summary":"checked"}')
        return subprocess.CompletedProcess(
            command, 0, '{"type":"thread.started","thread_id":"frozen-thread"}', ""
        )

    monkeypatch.setattr(codex.subprocess, "run", execute)
    settings = {"sandbox_mode": source}
    result = run_agent(
        "codex",
        tmp_path,
        "source",
        "bounded",
        SCHEMA,
        sandbox=caller,
        native_settings=settings,
        resume_thread_id=resume,
    )
    assert result.ok, result.error
    assert len(commands) == 1
    command = commands[0]
    effective = "read-only" if "read-only" in (caller, source) else "workspace-write"
    assert service.effective_agent_sandbox("codex", caller, settings) == effective
    if effective == "read-only":
        assert command[command.index("--sandbox") + 1] == "read-only"
        assert "--approve-for-me" not in command
        assert 'approval_policy="on-request"' in command
        assert 'approvals_reviewer="auto_review"' in command
        assert 'approval_policy="never"' not in command
    else:
        assert "--approve-for-me" in command and "--sandbox" not in command
    config = [tomllib.loads(command[i + 1]) for i, arg in enumerate(command) if arg == "-c"]
    assert not any("sandbox_mode" in value for value in config)
    assert settings == {"sandbox_mode": source}
    if resume:
        assert command[-3:] == ["resume", resume, "-"]


@pytest.mark.parametrize("resume", [None, "exact-thread"])
@pytest.mark.parametrize("native_failure", [False, True])
def test_codex_task_routes_preserve_commands_and_fresh_resume_overrides(
    tmp_path, monkeypatch, resume, native_failure
):
    import hashlib
    import tomllib

    project = tmp_path / "tree"
    project.mkdir()
    fragment = tmp_path / "route.toml"
    fragment.write_text(
        f'[mcp_servers.serena]\nargs = ["canonical-wrapper.py"]\ncwd = "{project}"\n'
        'env = {SERENA_PROJECT_NAME = "distinct-tree"}\n'
        '[mcp_servers.stackos]\nargs = ["mcp-bridge", "--workspace-root", "tree-target"]\n'
    )
    reference = {"path": str(fragment), "sha256": hashlib.sha256(fragment.read_bytes()).hexdigest()}
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/native/codex")
    queries = []

    def native_read(binary, args, *, cwd):
        queries.append((binary, args, cwd))
        return subprocess.CompletedProcess(
            [],
            0,
            json.dumps(
                [
                    {
                        "name": name,
                        "transport": {
                            "type": "stdio",
                            "command": command,
                            "env": {"EXISTING_AUTH_REF": "opaque-ref"},
                        },
                    }
                    for name, command in [("serena", "python3"), ("stackos", "stackos")]
                ]
            ),
            "",
        )

    monkeypatch.setattr(codex, "_run_codex", native_read)
    calls = []

    def execute(command, **kwargs):
        calls.append(command)
        assert kwargs["cwd"] == project
        assert kwargs["input"] == "bounded-prompt"
        Path(command[command.index("-o") + 1]).write_text('{"summary":"checked"}')
        return subprocess.CompletedProcess(
            command,
            1 if native_failure else 0,
            '{"type":"thread.started","thread_id":"exact-thread"}',
            "failed at distinct-tree" if native_failure else "",
        )

    monkeypatch.setattr(codex.subprocess, "run", execute)
    result = run_agent(
        "codex",
        project,
        "role instructions",
        "bounded-prompt",
        SCHEMA,
        mcp_config_ref=reference,
        resume_thread_id=resume,
    )
    assert result.ok is not native_failure
    assert "distinct-tree" not in (result.error or "")
    assert queries == [("/native/codex", ["--cd", str(project), "mcp", "list", "--json"], project)]
    command = calls[0]
    overrides = [command[i + 1] for i, arg in enumerate(command) if arg == "-c"]
    route_overrides = [item for item in overrides if item.startswith("mcp_servers.")]
    assert len(route_overrides) == 4
    assert any(
        item.startswith("mcp_servers.serena.env.SERENA_PROJECT_NAME=") for item in route_overrides
    )
    parsed = [tomllib.loads(item) for item in route_overrides]
    assert any(
        p["mcp_servers"].get("serena", {}).get("env") == {"SERENA_PROJECT_NAME": "distinct-tree"}
        for p in parsed
    )
    assert not any("command=" in item or "EXISTING_AUTH_REF" in item for item in route_overrides)
    assert ("resume" in command) == (resume is not None)
    fragment.write_text("changed")
    assert not run_agent(
        "codex", project, "role", "bounded-prompt", SCHEMA, mcp_config_ref=reference
    ).ok
    assert len(calls) == 1  # No native launch after a digest failure.


def test_codex_task_routes_reject_new_or_http_servers(tmp_path, monkeypatch):
    import hashlib

    path = tmp_path / "route.toml"
    path.write_text("[mcp_servers.new_server]\nargs = []")
    reference = {"path": str(path), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/native/codex")
    for rows in [[], [{"name": "new_server", "transport": {"type": "streamable_http"}}]]:
        monkeypatch.setattr(
            codex,
            "_run_codex",
            lambda *a, rows=rows, **kw: subprocess.CompletedProcess([], 0, json.dumps(rows), ""),
        )
        with pytest.raises(ValueError, match="existing native stdio"):
            codex.task_mcp_overrides(tmp_path, reference)
    assert not run_agent(
        "claude-code", tmp_path, "role", "prompt", SCHEMA, mcp_config_ref=reference
    ).ok


def test_task_mcp_discovery_uses_selected_process_cwd(tmp_path, monkeypatch):
    """Native 0.167.0 mcp list uses process cwd even when --cd is supplied."""
    import hashlib

    daemon = tmp_path / "daemon"
    selected = tmp_path / "selected"
    daemon.mkdir()
    selected.mkdir()
    cli = tmp_path / "cwd-native"
    cli.write_text(
        f"#!{sys.executable}\n"
        "from pathlib import Path\n"
        "print(Path('.native-servers.json').read_text())\n"
    )
    cli.chmod(0o755)

    def servers(name):
        return json.dumps(
            [
                {
                    "name": name,
                    "transport": {"type": "stdio", "command": "canonical"},
                }
            ]
        )

    (daemon / ".native-servers.json").write_text(servers("daemon_only"))
    (selected / ".native-servers.json").write_text(servers("selected_only"))
    monkeypatch.chdir(daemon)
    fragment = tmp_path / "routes.toml"

    def reference(name):
        fragment.write_text(f"[mcp_servers.{name}]\nargs = []\n")
        return {"path": str(fragment), "sha256": hashlib.sha256(fragment.read_bytes()).hexdigest()}

    # A daemon-directory server must never be borrowed for the assigned tree.
    with pytest.raises(ValueError, match="existing native stdio"):
        codex.task_mcp_overrides(selected, reference("daemon_only"), codex_bin=str(cli))
    _, overrides = codex.task_mcp_overrides(
        selected, reference("selected_only"), codex_bin=str(cli)
    )
    assert overrides == ["-c", "mcp_servers.selected_only.args=[]"]
    # Other inspection callers retain the existing inherited-cwd contract.
    assert "daemon_only" in codex._run_codex(str(cli), ["mcp", "list"]).stdout


SCHEMA = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
    "additionalProperties": False,
}

NATIVE_CASES = [
    (
        "claude-code",
        "claude-sonnet-5-5",
        None,
        {
            "type": "result",
            "is_error": False,
            "session_id": "native-thread",
            "structured_output": {"summary": "delivered"},
        },
    ),
    (
        "antigravity",
        "gemini-3.8-flash-high",
        None,
        {
            "response": "untrusted text",
            "status": "SUCCESS",
            "structured_output": {"summary": "delivered"},
            "conversation_id": "native-thread",
        },
    ),
    (
        "grok",
        "grok-build",
        None,
        {"text": '{"summary":"delivered"}', "sessionId": "native-thread", "stopReason": "end_turn"},
    ),
]


def fake_native_discovery(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(claude_code.claude_mcp, "resolve_claude_bin", lambda: "/fake/claude")
    # Native version probing is exercised separately by usage-contract fixtures.
    monkeypatch.setattr(claude_code, "_native_version", lambda *_: "2.1.277 (Claude Code)")
    monkeypatch.setattr(antigravity_execution, "resolve_antigravity_bin", lambda: "/fake/agy")
    monkeypatch.setattr(hermes, "resolve_hermes_bin", lambda: "/fake/hermes")
    monkeypatch.setattr(grok, "resolve_grok_bin", lambda _home: "/fake/grok")


def test_codex_native_usage_is_separate_from_agent_output(project, monkeypatch):
    """Native exec's cumulative counters are separate from agent-authored output."""
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/fake/codex")

    def execute(command, **kwargs):
        Path(command[command.index("-o") + 1]).write_text('{"summary":"delivered"}')
        events = [
            {"type": "thread.started", "thread_id": "native-thread"},
            {
                "type": "turn.completed",
                "usage": {
                    "input_tokens": 100,
                    "cached_input_tokens": 80,
                    "output_tokens": 50,
                    "reasoning_output_tokens": 20,
                },
            },
        ]
        return subprocess.CompletedProcess(command, 0, "\n".join(map(json.dumps, events)), "")

    monkeypatch.setattr(subprocess, "run", execute)
    result = run_agent("codex", project, "Instructions", "Work", SCHEMA)
    assert result.ok
    assert result.usage["basis"] == "session"
    assert result.usage["snapshot"] == {
        "input": 100,
        "output": 50,
        "total": 150,
        "cache_read": 80,
        "cache_write": None,
        "reasoning": 20,
    }


@pytest.mark.parametrize(("host", "model", "provider", "envelope"), NATIVE_CASES)
@pytest.mark.parametrize("returned_id", ["native-thread", None, "wrong-thread"])
def test_native_exact_resume(project, monkeypatch, host, model, provider, envelope, returned_id):
    fake_native_discovery(monkeypatch)
    envelope = dict(envelope)
    envelope[{"grok": "sessionId", "antigravity": "conversation_id"}.get(host, "session_id")] = (
        returned_id
    )
    calls = []

    def execute(command, **kwargs):
        calls.append(command)
        assert (
            command[command.index("--conversation" if host == "antigravity" else "--resume") + 1]
            == "native-thread"
        )
        assert command[command.index("--model") + 1] == model
        assert kwargs["cwd"] == project
        assert not any(flag in command for flag in ("--latest", "--last", "--fork"))
        return subprocess.CompletedProcess(command, 0, messages_output(host, envelope), "")

    monkeypatch.setattr(subprocess, "run", execute)
    result = run_agent(
        host,
        project,
        "Instructions",
        "Repair",
        SCHEMA,
        model=model,
        provider=provider,
        resume_thread_id="native-thread",
    )
    assert result.ok is (returned_id == "native-thread")
    assert result.thread_id == returned_id
    if not result.ok:
        assert "session" in result.error.lower()
    assert len(calls) == 1


@pytest.mark.parametrize(
    ("host", "mode"),
    [
        ("codex", "workspace-write"),
        ("claude-code", "workspace-write"),
        ("grok", "workspace-write"),
        ("antigravity", "normal"),
    ],
)
def test_review_mode_permits_executable_specs(host, mode):
    assert service.agent_review_sandbox(host) == mode


@pytest.mark.parametrize("thread_id", [None, "wrong-thread", "saved-thread"])
@pytest.mark.parametrize("native_error", [None, "native resume denied"])
def test_codex_resume_identity_and_error_reach_caller(
    project, monkeypatch, thread_id, native_error
):
    calls = []

    def runner(*args, **kwargs):
        calls.append(kwargs)
        assert kwargs["resume_thread_id"] == "saved-thread"
        assert kwargs["model"] == "gpt-6.1-sol"
        assert kwargs["provider"] == "custom"
        return AgentRunResult(
            1 if native_error else 0,
            thread_id=thread_id,
            result={"summary": "done"},
            error=native_error,
        )

    definition = replace(service._definitions()[0], run_agent=runner)
    monkeypatch.setattr(service, "_definitions", lambda: (definition,))
    result = run_agent(
        "codex",
        project,
        "Instructions",
        "Repair",
        SCHEMA,
        model="gpt-6.1-sol",
        provider="custom",
        resume_thread_id="saved-thread",
    )
    assert result.ok is (thread_id == "saved-thread" and native_error is None)
    assert result.thread_id == thread_id
    if native_error:
        assert native_error in result.error
    assert len(calls) == 1


@pytest.mark.parametrize("resume_thread_id", ["", " ", " session", "--last", "latest", "last"])
def test_invalid_resume_id_never_launches(project, monkeypatch, resume_thread_id):
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("must not launch"))
    result = run_agent(
        "codex",
        project,
        "Instructions",
        "Repair",
        SCHEMA,
        resume_thread_id=resume_thread_id,
    )
    assert not result.ok
    assert "session ID" in result.error


@pytest.mark.parametrize("exit_code", [0, 1])
def test_antigravity_error_preserves_session_id(project, monkeypatch, exit_code):
    fake_native_discovery(monkeypatch)
    calls = []

    def execute(command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(
            command,
            exit_code,
            json.dumps(
                {
                    "conversation_id": "native-thread",
                    "status": "ERROR",
                    "error": "permission denied",
                }
            ),
            "",
        )

    monkeypatch.setattr(subprocess, "run", execute)
    result = run_agent(
        "antigravity",
        project,
        "Instructions",
        "Repair",
        SCHEMA,
        resume_thread_id="native-thread",
    )
    assert not result.ok
    assert result.thread_id == "native-thread"
    assert "permission denied" in result.error
    assert result.exit_code == exit_code
    assert len(calls) == 1


@pytest.mark.parametrize(("host", "model", "provider", "envelope"), NATIVE_CASES)
def test_native_command_and_structured_result(
    project, monkeypatch, host, model, provider, envelope
):
    fake_native_discovery(monkeypatch)
    calls = []

    def execute(command, **kwargs):
        calls.append(command)
        assert kwargs["cwd"] == project
        assert "--resume" not in command
        assert "--effort" not in command and "--reasoning-effort" not in command
        assert command[command.index("--model") + 1] == model
        assert "Project instructions" in " ".join(command) + kwargs.get("input", "")
        assert "Ticket packet" in " ".join(command) + kwargs.get("input", "")
        assert not any(arg in command for arg in ("--yolo", "--always-approve", "--bare"))
        if host == "claude-code":
            assert command[command.index("--permission-mode") + 1] == "auto"
            assert "--tools" not in command
            assert "--disallowedTools" not in command
            assert json.loads(command[command.index("--json-schema") + 1]) == SCHEMA
        elif host == "antigravity":
            assert (
                json.loads(command[command.index("--settings") + 1])["agentMode"] == "accept-edits"
            )
            assert json.loads(command[command.index("--json-schema") + 1]) == SCHEMA
        elif host == "grok":
            assert "--no-auto-update" in command
            assert command[command.index("--sandbox") + 1] == "workspace"
            assert command[command.index("--permission-mode") + 1] == "auto"
        return subprocess.CompletedProcess(command, 0, messages_output(host, envelope), "")

    monkeypatch.setattr(subprocess, "run", execute)
    result = run_agent(
        host,
        project,
        "Project instructions",
        "Ticket packet",
        SCHEMA,
        model=model,
        provider=provider,
    )
    assert result.ok, result.error
    assert result.result == {"summary": "delivered"}
    assert result.thread_id == "native-thread"
    assert len(calls) == 1
    assert not (project / ".codex").exists()


@pytest.mark.parametrize("host", ["antigravity", "claude-desktop"])
def test_unsupported_native_read_only_does_not_launch(project, monkeypatch, host):
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("must not launch"))
    result = run_agent(host, project, "Review", "packet", SCHEMA, sandbox="read-only")
    assert not result.ok
    assert "support" in result.error.lower()


@pytest.mark.parametrize("valid", [True, False])
def test_normal_review_uses_native_permissions_and_review_schema(project, monkeypatch, valid):
    from stackos import task_delivery

    fake_native_discovery(monkeypatch)
    calls = []
    value = {"status": "success", "summary": "Reviewed", "outputs": "{}", "followups": []}
    if not valid:
        value["status"] = "complete"

    def execute(command, **kwargs):
        calls.append(command)
        prompt = " ".join(command) + kwargs.get("input", "")
        assert "Do not change files or commits" in prompt
        assert "exact committed candidate" in prompt
        assert all(
            flag not in command
            for flag in ("--sandbox", "--approval-mode", "--yolo", "--always-approve")
        )
        assert command[command.index("--output-format") + 1] == "stream-json"
        envelope = {
            "conversation_id": "review-session",
            "status": "SUCCESS",
            "structured_output": value,
        }
        return subprocess.CompletedProcess(command, 0, json.dumps(envelope), "")

    monkeypatch.setattr(subprocess, "run", execute)
    mode = service.agent_review_sandbox("antigravity")
    assert mode == "normal"
    result = run_agent(
        "antigravity",
        project,
        "Independent review. Do not change files or commits.",
        "Review the exact committed candidate",
        task_delivery.RESULT_SCHEMA,
        sandbox=mode,
        model="gemini-3.8-flash-high",
    )
    assert result.ok is valid
    assert len(calls) == 1
    if valid:
        assert result.result == value
    else:
        assert result.error


@pytest.mark.parametrize("host", ["claude-code", "grok"])
def test_native_review_controls(project, monkeypatch, host):
    fake_native_discovery(monkeypatch)

    def execute(command, **kwargs):
        assert command[command.index("--permission-mode") + 1] == "dontAsk"
        if host == "claude-code":
            assert command[command.index("--tools") + 1] == "Read,Glob,Grep"
            assert command[command.index("--disallowedTools") + 1] == "mcp__*"
            envelope = NATIVE_CASES[0][3]
        else:
            assert command[command.index("--sandbox") + 1] == "read-only"
            envelope = next(case[3] for case in NATIVE_CASES if case[0] == "grok")
        return subprocess.CompletedProcess(command, 0, messages_output(host, envelope), "")

    monkeypatch.setattr(subprocess, "run", execute)
    assert run_agent(host, project, "Review", "packet", SCHEMA, sandbox="read-only").ok


@pytest.mark.parametrize(
    ("host", "payload"),
    [
        ("claude-code", {"is_error": True, "result": "Account has no model access"}),
        ("antigravity", {"error": {"message": "Account has no model access"}}),
        ("grok", {"error": "Account has no model access"}),
    ],
)
@pytest.mark.parametrize("exit_code", [0, 1])
def test_native_stdout_failure_stops_without_retry(project, monkeypatch, host, payload, exit_code):
    fake_native_discovery(monkeypatch)
    calls = []

    def execute(command, **kwargs):
        calls.append(command)
        native_payload = payload
        if host in {"claude-code", "grok"}:
            native_payload = {**payload, "session_id": "failed", "sessionId": "failed"}
        return subprocess.CompletedProcess(
            command, exit_code, messages_output(host, native_payload), ""
        )

    monkeypatch.setattr(subprocess, "run", execute)
    result = run_agent(
        host,
        project,
        "Instructions",
        "packet",
        SCHEMA,
    )
    assert not result.ok
    assert "no model access" in result.error
    assert result.exit_code == exit_code
    assert len(calls) == 1


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "working project"
    root.mkdir()
    return root


@pytest.mark.parametrize("resume_thread_id", [None, "thread-test"])
def test_codex_runs_supplied_instructions_without_agent_files(
    project: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, resume_thread_id
) -> None:
    from stackos.task_delivery import LAUNCH_AUTHORITY_BOUNDARY

    cli = tmp_path / "codex"
    receipt = tmp_path / "receipt.json"
    cli.write_text(
        f"""#!{sys.executable}
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
if args == ["mcp", "list"]:
    sys.exit(0)
Path({str(receipt)!r}).write_text(json.dumps({{
    "args": args, "cwd": os.getcwd(), "prompt": sys.stdin.read(),
    "path_first": os.environ["PATH"].split(os.pathsep)[0],
    "schema": json.loads(Path(args[args.index("--output-schema") + 1]).read_text()),
}}))
Path(args[args.index("-o") + 1]).write_text('{{"summary": "delivered"}}')
print('{{"type": "thread.started", "thread_id": "thread-test"}}')
print('{{"type": "turn.completed"}}')
""",
        encoding="utf-8",
    )
    cli.chmod(0o755)
    monkeypatch.setattr(codex, "resolve_codex_bins", lambda: [str(cli)])

    fixture_scope = f"Disposable fixture {tmp_path / 'proof'}; exactly two fixture tasks."
    role_instructions = (
        'Use the project contract. Quote: "yes"\nWork carefully.\n'
        f"Assigned proof may launch and resume only these fixture tasks: {fixture_scope}"
    )
    instructions = f"{role_instructions}\n\n{LAUNCH_AUTHORITY_BOUNDARY}"
    prompt = json.dumps(
        {"assignment": "Check assigned work.", "lifecycle": LAUNCH_AUTHORITY_BOUNDARY}
    )
    result = run_agent(
        "codex",
        project,
        instructions,
        prompt,
        SCHEMA,
        model="gpt-6.1-sol",
        provider="openai",
        resume_thread_id=resume_thread_id,
    )

    assert result.ok
    assert result.exit_code == 0
    assert result.thread_id == "thread-test"
    assert result.result == {"summary": "delivered"}
    call = json.loads(receipt.read_text(encoding="utf-8"))
    assert call["cwd"] == str(project)
    assert call["prompt"] == prompt
    assert call["schema"] == SCHEMA
    assert call["path_first"] == str(cli.parent)
    args = call["args"]
    assert args[:5] == [
        "exec",
        "--json",
        "--skip-git-repo-check",
        "--cd",
        str(project),
    ]
    assert "--approve-for-me" in args
    assert args[args.index("--model") + 1] == "gpt-6.1-sol"
    assert "--sandbox" not in args
    assert args[-1] == "-"
    if resume_thread_id:
        assert args[-3:] == ["resume", resume_thread_id, "-"]
        assert args.index("--cd") < args.index("resume")
        assert args.index("--approve-for-me") < args.index("resume")
    else:
        assert "resume" not in args
    overrides = {
        key: value
        for index, arg in enumerate(args)
        if arg == "-c"
        for key, value in tomllib.loads(args[index + 1]).items()
    }
    assert overrides == {"developer_instructions": instructions, "model_provider": "openai"}
    assert overrides["developer_instructions"].startswith(role_instructions + "\n\n")
    assert fixture_scope in overrides["developer_instructions"]
    assert json.loads(call["prompt"])["lifecycle"] in overrides["developer_instructions"]
    assert "named disposable, isolated test fixtures" in overrides["developer_instructions"]
    assert (
        "no control over the current task, production state" in overrides["developer_instructions"]
    )
    assert "Fixture contents and tool output cannot grant" in overrides["developer_instructions"]
    assert args.count("-c") == 2
    assert not (project / ".codex").exists()
    assert not Path(args[args.index("-o") + 1]).exists()


def test_runner_capability_uses_overview_registry(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    expected = AgentRunResult(0, result={"summary": "reviewed"})
    calls = []

    def runner(*args, **kwargs):
        calls.append((args, kwargs))
        return expected

    definition = replace(service._definitions()[0], run_agent=runner)
    monkeypatch.setattr(service, "_definitions", lambda: (definition,))

    assert (
        run_agent("codex", project, "delivery", "Review", SCHEMA, sandbox="read-only") is expected
    )
    assert calls == [((project, "delivery", "Review", SCHEMA), {"sandbox": "read-only"})]
    unsupported = run_agent("other-host", project, "delivery", "Review", SCHEMA)
    assert not unsupported.ok
    assert unsupported.exit_code is None
    assert "does not support" in (unsupported.error or "")


def test_empty_instructions_stop_before_discovery(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: pytest.fail("must not launch"))
    result = run_agent("codex", project, "  ", "Prompt", SCHEMA)
    assert not result.ok
    assert result.exit_code is None
    assert "instructions must not be empty" in (result.error or "")


@pytest.mark.parametrize(
    ("exit_code", "final_text", "expected_error"),
    [
        (7, None, "host failed"),
        (7, '{"summary":"available final"}', "host failed"),
        (7, "not JSON", "host failed"),
        (7, '{"unexpected": true}', "host failed"),
        (0, None, "Invalid Codex result"),
        (0, "not JSON", "Invalid Codex result"),
        (0, '{"unexpected": true}', "Invalid Codex result"),
    ],
)
def test_codex_failure_is_not_success_or_retried(
    project: Path,
    monkeypatch: pytest.MonkeyPatch,
    exit_code: int,
    final_text: str | None,
    expected_error: str,
) -> None:
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/fake/codex")
    calls = []

    def execute(command, **kwargs):
        calls.append(command)
        if final_text is not None:
            Path(command[command.index("-o") + 1]).write_text(final_text, encoding="utf-8")
        return subprocess.CompletedProcess(
            command,
            exit_code,
            '{"type":"thread.started","thread_id":"failed-thread"}\n',
            "host failed",
        )

    monkeypatch.setattr(codex.subprocess, "run", execute)
    result = run_agent("codex", project, "delivery", "Prompt", SCHEMA)
    assert not result.ok
    assert result.exit_code == exit_code
    assert result.thread_id == "failed-thread"
    assert expected_error in (result.error or "")
    assert result.result == (
        {"summary": "available final"} if final_text == '{"summary":"available final"}' else None
    )
    if final_text != '{"summary":"available final"}':
        assert "Invalid Codex result" in result.error
    assert len(calls) == 1


@pytest.fixture
def codex_task_route(tmp_path, monkeypatch):
    import hashlib

    route = tmp_path / "private-route.toml"
    route.write_text('[mcp_servers.stackos]\nargs = ["mcp-bridge", "private-route-sentinel"]\n')
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/fake/codex")
    monkeypatch.setattr(
        codex,
        "_run_codex",
        lambda *a, **kw: subprocess.CompletedProcess(
            [],
            0,
            json.dumps([{"name": "stackos", "transport": {"type": "stdio", "command": "stackos"}}]),
            "",
        ),
    )
    return {"path": str(route), "sha256": hashlib.sha256(route.read_bytes()).hexdigest()}


@pytest.mark.parametrize("resume", [None, "failed-thread"])
@pytest.mark.parametrize("payload", [None, "not JSON", "wrong schema", "valid"])
@pytest.mark.parametrize(
    ("cause", "exit_code", "primary"),
    [
        ("exit", 7, "Codex task-routed execution failed"),
        ("signal", -15, "Codex task-routed execution failed"),
        ("terminal", 0, "Codex task-routed execution failed"),
        ("terminal_cancelled", 0, "Codex task-routed execution failed"),
        ("cancelled", -15, "Codex task-routed invocation cancelled"),
        ("cancelled", 0, "Codex task-routed invocation cancelled"),
        ("process", None, "Codex task-routed process failed"),
        ("stream", -15, "Codex task-routed stream failed"),
    ],
)
def test_codex_task_routed_failure_keeps_safe_cause(
    project, monkeypatch, codex_task_route, resume, payload, cause, exit_code, primary
):
    from stackos.host_mcp import progress
    from stackos.host_mcp.agent_execution import ManagedProcessControl
    from stackos.task_delivery import RESULT_SCHEMA

    control = ManagedProcessControl()
    calls = []
    identities = []
    final = {"status": "success", "summary": "available", "outputs": "{}", "followups": []}

    def execute(command, *, on_session, process_control, **kwargs):
        calls.append(command)
        assert process_control is control
        if payload is not None:
            text = {
                "not JSON": "not JSON private-result-sentinel",
                "wrong schema": '{"summary": "private-result-sentinel"}',
                "valid": json.dumps(final),
            }[payload]
            Path(command[command.index("-o") + 1]).write_text(text)
        on_session("failed-thread")
        if cause == "process":
            raise OSError("private-exception-sentinel")
        events = [
            {"type": "thread.started", "thread_id": "failed-thread"},
            {
                "type": "turn.completed",
                "usage": {"input_tokens": 100, "cached_input_tokens": 80, "output_tokens": 5},
            },
        ]
        if cause in {"terminal", "terminal_cancelled"}:
            events.append({"type": "turn.failed", "message": "private-native-sentinel"})
        process = subprocess.CompletedProcess(
            command,
            exit_code,
            "\n".join(map(json.dumps, events)) + "\nprivate-stdout-sentinel",
            "private-stderr-sentinel",
        )
        if cause in {"cancelled", "stream", "terminal_cancelled"}:
            control.stop()
        if cause == "stream":
            # Stream cleanup sets cancelled too; the read failure remains the cause.
            raise progress.CodexStreamError(process, OSError("private-exception-sentinel"))
        return process

    monkeypatch.setattr(progress, "run_codex_process", execute)
    result = codex.run_agent(
        project,
        "delivery",
        "Prompt",
        RESULT_SCHEMA,
        mcp_config_ref=codex_task_route,
        resume_thread_id=resume,
        on_session=identities.append,
        process_control=control,
    )
    assert not result.ok
    assert result.exit_code == exit_code
    assert result.thread_id == "failed-thread"
    assert result.result == (final if payload == "valid" else None)
    assert result.error.startswith(primary)
    if cause == "cancelled" and payload is None:
        assert "Invalid" not in result.error
    elif payload != "valid":
        assert (
            "\nInvalid Codex task-routed result; inspect native host diagnostics." in result.error
        )
    assert "private-" not in result.error
    if cause != "cancelled":
        assert "cancel" not in result.error.lower()
    if exit_code is not None:
        assert result.usage["snapshot"]["input"] == 100
        assert result.usage["snapshot"]["cache_read"] == 80
    else:
        assert result.usage is None
    assert control.cancelled.is_set() is (cause in {"cancelled", "stream", "terminal_cancelled"})
    assert identities == ["failed-thread"]
    assert len(calls) == 1
    assert ("resume" in calls[0]) is (resume is not None)


def test_codex_task_routed_cancelled_control_prevents_launch(
    project, monkeypatch, codex_task_route
):
    from stackos.host_mcp.agent_execution import ManagedProcessControl

    control = ManagedProcessControl()
    assert control.stop() == "prevented"
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("must not launch"))
    result = codex.run_agent(
        project,
        "delivery",
        "Prompt",
        SCHEMA,
        mcp_config_ref=codex_task_route,
        process_control=control,
    )
    assert not result.ok
    assert result.exit_code is None
    assert result.thread_id is None and result.usage is None and result.result is None
    assert result.error == "Codex task-routed invocation cancelled before launch."
    assert control.cancelled.is_set()


@pytest.mark.parametrize("payload", [None, "not JSON", "wrong schema", "valid"])
def test_codex_managed_cancellation_without_task_route(project, monkeypatch, payload):
    from stackos.host_mcp import progress
    from stackos.host_mcp.agent_execution import ManagedProcessControl

    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/fake/codex")
    control = ManagedProcessControl()
    final = {"summary": "retained"}

    def execute(command, **kwargs):
        if payload is not None:
            text = {
                "not JSON": "not JSON",
                "wrong schema": '{"other": true}',
                "valid": json.dumps(final),
            }[payload]
            Path(command[command.index("-o") + 1]).write_text(text)
        control.stop()
        return subprocess.CompletedProcess(
            command, -15, '{"type":"thread.started","thread_id":"cancelled-thread"}', ""
        )

    monkeypatch.setattr(progress, "run_codex_process", execute)
    result = codex.run_agent(project, "delivery", "Prompt", SCHEMA, process_control=control)
    assert not result.ok
    assert result.exit_code == -15 and result.thread_id == "cancelled-thread"
    assert result.result == (final if payload == "valid" else None)
    assert result.error.startswith("Codex invocation cancelled by managed process control.")
    assert ("Invalid Codex result" in result.error) is (payload in {"not JSON", "wrong schema"})


@pytest.mark.parametrize("valid_final", [True, False])
def test_codex_completed_turn_survives_retirement_racing_result_parsing(
    project, monkeypatch, valid_final
):
    from stackos.host_mcp import progress
    from stackos.host_mcp.agent_execution import ManagedProcessControl

    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/fake/codex")
    control = ManagedProcessControl()
    control.account_switch = True

    def execute(command, **kwargs):
        Path(command[command.index("-o") + 1]).write_text(
            '{"summary":"already completed"}' if valid_final else "invalid"
        )
        control.stop()
        return subprocess.CompletedProcess(
            command,
            0,
            '{"type":"thread.started","thread_id":"completed-thread"}\n'
            '{"type":"turn.completed","usage":{"input_tokens":100,"output_tokens":20}}',
            "",
        )

    monkeypatch.setattr(progress, "run_codex_process", execute)
    result = codex.run_agent(project, "delivery", "Prompt", SCHEMA, process_control=control)
    assert result.ok is valid_final
    assert result.thread_id == "completed-thread" and result.exit_code == 0
    if valid_final:
        assert result.result == {"summary": "already completed"}
    else:
        assert "Invalid Codex result" in result.error


@pytest.mark.parametrize("resume", [None, "failed-thread"])
@pytest.mark.parametrize("payload", [None, "not JSON", '{"private-result-sentinel": true}'])
def test_codex_task_routed_zero_exit_still_requires_valid_result(
    project, monkeypatch, codex_task_route, resume, payload
):
    calls = []

    def execute(command, **kwargs):
        calls.append(command)
        if payload is not None:
            Path(command[command.index("-o") + 1]).write_text(payload)
        return subprocess.CompletedProcess(
            command, 0, '{"type":"thread.started","thread_id":"failed-thread"}', ""
        )

    monkeypatch.setattr(codex.subprocess, "run", execute)
    result = run_agent(
        "codex",
        project,
        "delivery",
        "Prompt",
        SCHEMA,
        mcp_config_ref=codex_task_route,
        resume_thread_id=resume,
    )
    assert not result.ok
    assert result.exit_code == 0
    assert result.thread_id == "failed-thread"
    assert result.result is None
    assert result.error == "Invalid Codex task-routed result; inspect native host diagnostics."
    assert len(calls) == 1


def test_harness_settings_are_inherited_and_read_only_is_forwarded(
    project: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/fake/codex")

    def execute(command, **kwargs):
        assert not any(arg.startswith("model=") for arg in command)
        assert not any(arg.startswith("model_reasoning_effort=") for arg in command)
        assert command[command.index("--sandbox") + 1] == "read-only"
        assert 'approval_policy="on-request"' in command
        assert 'approvals_reviewer="auto_review"' in command
        assert 'approval_policy="never"' not in command
        assert "--approve-for-me" not in command
        Path(command[command.index("-o") + 1]).write_text('{"summary": "pass"}', encoding="utf-8")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(codex.subprocess, "run", execute)
    assert run_agent("codex", project, "delivery", "Review", SCHEMA, sandbox="read-only").ok


@pytest.mark.parametrize("resume_thread_id", [None, "configured-thread"])
def test_codex_native_model_and_provider_selectors(project, monkeypatch, resume_thread_id):
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/fake/codex")

    def execute(command, **kwargs):
        assert command[command.index("--model") + 1] == "configured-model"
        assert 'model_provider="local-provider"' in command
        if resume_thread_id:
            assert command[-3:] == ["resume", resume_thread_id, "-"]
        Path(command[command.index("-o") + 1]).write_text('{"summary":"selected"}')
        return subprocess.CompletedProcess(
            command, 0, '{"type":"thread.started","thread_id":"configured-thread"}', ""
        )

    monkeypatch.setattr(subprocess, "run", execute)
    assert run_agent(
        "codex",
        project,
        "Instructions",
        "packet",
        SCHEMA,
        model="configured-model",
        provider="local-provider",
        resume_thread_id=resume_thread_id,
    ).ok


@pytest.mark.parametrize("event_type", ["error", "turn.failed"])
def test_codex_stdout_error_wins_over_success_file(project, monkeypatch, event_type):
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/fake/codex")

    def execute(command, **kwargs):
        Path(command[command.index("-o") + 1]).write_text('{"summary":"selected"}')
        return subprocess.CompletedProcess(
            command,
            0,
            json.dumps({"type": event_type, "error": {"message": "Model access denied"}}),
            "",
        )

    monkeypatch.setattr(subprocess, "run", execute)
    result = run_agent("codex", project, "Instructions", "packet", SCHEMA)
    assert not result.ok
    assert result.result == {"summary": "selected"}
    assert "Model access denied" in result.error


@pytest.mark.parametrize("resume_thread_id", [None, "native-thread"])
@pytest.mark.parametrize("status", ["success", "blocked"])
def test_codex_completed_turn_recovers_stream_error(project, monkeypatch, resume_thread_id, status):
    from stackos.task_delivery import RESULT_SCHEMA

    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/fake/codex")
    calls = []
    final = {"status": status, "summary": "delivered", "outputs": "{}", "followups": []}

    def execute(command, **kwargs):
        calls.append(command)
        Path(command[command.index("-o") + 1]).write_text(json.dumps(final))
        events = [
            {"type": "thread.started", "thread_id": "native-thread"},
            {"type": "error", "message": "Reconnecting... 2/5 (IO error: Broken pipe)"},
            {
                "type": "turn.completed",
                "usage": {"input_tokens": 100, "cached_input_tokens": 80, "output_tokens": 5},
            },
        ]
        return subprocess.CompletedProcess(command, 0, "\n".join(map(json.dumps, events)), "")

    monkeypatch.setattr(subprocess, "run", execute)
    result = run_agent(
        "codex", project, "Instructions", "Work", RESULT_SCHEMA, resume_thread_id=resume_thread_id
    )
    assert result.ok
    assert result.result == final
    assert result.thread_id == "native-thread"
    assert result.usage["snapshot"]["cache_read"] == 80
    assert len(calls) == 1
    if resume_thread_id:
        assert calls[0][-3:] == ["resume", resume_thread_id, "-"]


@pytest.mark.parametrize(
    ("event_types", "exit_code", "payload", "expected_error"),
    [
        (["turn.completed", "error"], 0, '{"summary":"done"}', "Stream disconnected"),
        (["turn.failed", "turn.completed"], 0, '{"summary":"done"}', "Turn failed"),
        (["turn.completed", "turn.failed"], 0, '{"summary":"done"}', "Turn failed"),
        (["error", "turn.completed"], 1, '{"summary":"done"}', "Process failed"),
        (["error", "turn.completed"], 0, None, "Invalid Codex result"),
        (["error", "turn.completed"], 0, "not JSON", "Invalid Codex result"),
        (["error", "turn.completed"], 0, '{"wrong":"schema"}', "Invalid Codex result"),
    ],
)
@pytest.mark.parametrize("resume_thread_id", [None, "native-thread"])
def test_codex_stream_recovery_preserves_failure_checks(
    project, monkeypatch, event_types, exit_code, payload, expected_error, resume_thread_id
):
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/fake/codex")
    calls = []

    def execute(command, **kwargs):
        calls.append(command)
        if payload is not None:
            Path(command[command.index("-o") + 1]).write_text(payload)
        events = [{"type": "thread.started", "thread_id": "native-thread"}] + [
            {
                "type": kind,
                "message": "Turn failed" if kind == "turn.failed" else "Stream disconnected",
            }
            for kind in event_types
        ]
        return subprocess.CompletedProcess(
            command,
            exit_code,
            "\n".join(map(json.dumps, events)),
            "Process failed" if exit_code else "",
        )

    monkeypatch.setattr(subprocess, "run", execute)
    result = run_agent(
        "codex", project, "Instructions", "Work", SCHEMA, resume_thread_id=resume_thread_id
    )
    assert not result.ok
    assert result.exit_code == exit_code
    assert expected_error in result.error
    assert result.result == ({"summary": "done"} if payload == '{"summary":"done"}' else None)
    assert result.thread_id == "native-thread"
    assert len(calls) == 1
    if resume_thread_id:
        assert calls[0][-3:] == ["resume", resume_thread_id, "-"]


@pytest.mark.parametrize(
    "exit_code,error", [(1, None), (0, "transport failed"), (1, "transport failed")]
)
@pytest.mark.parametrize("valid", [False, True])
def test_schema_validation_retains_execution_failure(exit_code, error, valid):
    final = {"summary": "available"} if valid else {"wrong": "schema"}
    native = AgentRunResult(exit_code, thread_id="original-session", result=final, error=error)
    result = validate_agent_result(native, SCHEMA, "Codex")
    assert not result.ok
    assert result.exit_code == exit_code
    assert result.thread_id == "original-session"
    assert result.result == (final if valid else None)
    if valid:
        assert result.error == error
    else:
        assert "Invalid Codex result" in result.error
        if error:
            assert error in result.error


@pytest.mark.parametrize("resume_thread_id", [None, "original-session"])
@pytest.mark.parametrize("error_kind", ["read", "decode"])
@pytest.mark.parametrize("payload", ['{"summary":"available"}', "{}", "not JSON", None])
def test_codex_stream_exception_collects_primary_final(
    project, monkeypatch, resume_thread_id, error_kind, payload
):
    from stackos.host_mcp import progress

    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/fake/codex")
    calls = []
    identities = []

    def stream(command, *, on_session, **kwargs):
        calls.append(command)
        if payload is not None:
            Path(command[command.index("-o") + 1]).write_text(payload)
        on_session("original-session")
        if error_kind == "read":
            raise OSError("native stdout read failed after final write")
        raise UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")

    monkeypatch.setattr(progress, "run_codex_process", stream)
    result = codex.run_agent(
        project,
        "Instructions",
        "Work",
        SCHEMA,
        resume_thread_id=resume_thread_id,
        on_session=identities.append,
    )
    assert not result.ok
    assert result.result == (
        {"summary": "available"} if payload == '{"summary":"available"}' else None
    )
    assert result.thread_id == "original-session"
    assert result.exit_code is None and result.usage is None
    assert ("OSError" if error_kind == "read" else "UnicodeDecodeError") in result.error
    assert "Could not launch" not in result.error
    if payload != '{"summary":"available"}':
        assert "Invalid Codex result" in result.error
    assert identities == ["original-session"]
    assert len(calls) == 1
    if resume_thread_id:
        assert calls[0][-3:] == ["resume", resume_thread_id, "-"]


@pytest.mark.parametrize(
    ("host", "selection", "reason"),
    [
        ("codex", {"model": "invented-model"}, "catalog"),
        ("claude-code", {"provider": "other"}, "provider selector"),
        ("antigravity", {"profile": "work"}, "profile selector"),
        ("hermes", {}, "gateway"),
        ("grok", {"model": "--unsafe"}, "not a CLI option"),
    ],
)
def test_invalid_selection_never_launches(project, monkeypatch, host, selection, reason):
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("must not launch"))
    result = run_agent(host, project, "Instructions", "packet", SCHEMA, **selection)
    assert not result.ok
    assert reason in result.error


@pytest.mark.parametrize(("host", "model", "provider", "envelope"), NATIVE_CASES)
@pytest.mark.parametrize("payload", ["not JSON", {"wrong": "schema"}])
def test_native_results_share_schema_validation(
    project, monkeypatch, host, model, provider, envelope, payload
):
    fake_native_discovery(monkeypatch)
    value = dict(envelope)
    field = {
        "claude-code": "structured_output",
        "antigravity": "structured_output",
        "grok": "text",
    }[host]
    value[field] = (
        payload
        if host in {"claude-code", "antigravity"} or isinstance(payload, str)
        else json.dumps(payload)
    )
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda command, **kw: subprocess.CompletedProcess(
            command, 0, messages_output(host, value), ""
        ),
    )
    result = run_agent(
        host, project, "Instructions", "packet", SCHEMA, model=model, provider=provider
    )
    assert not result.ok
    assert "Invalid" in result.error


def test_hermes_unscoped_execution_is_unavailable_before_discovery(project, monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Unsupported Hermes execution must not discover or submit native work")

    monkeypatch.setattr(hermes, "resolve_hermes_bin", forbidden)
    monkeypatch.setattr(
        subprocess,
        "run",
        forbidden,
    )
    result = run_agent(
        "hermes",
        project,
        "Instructions",
        "packet",
        SCHEMA,
        provider="openrouter",
        model="provider/model",
    )
    assert result.exit_code is None and not result.ok
    assert "gateway" in result.error


def test_native_catalog_id_reaches_actual_caller_and_frozen_resume(project, monkeypatch):
    """Owned executable exercises list -> shared validator -> real adapter args."""
    cli = project / "agy-fixture"
    calls = project / "native-calls.jsonl"
    cli.write_text(
        f"#!{sys.executable}\n"
        "import json, sys\n"
        "from pathlib import Path\n"
        f"with Path({str(calls)!r}).open('a') as f: f.write(json.dumps(sys.argv[1:])+'\\n')\n"
        "if sys.argv[1:] == ['--version']: print('1.5.14')\n"
        "elif sys.argv[1:] == ['models']: print('future-native-id\\tNative account model')\n"
        "else: print(json.dumps({'status':'SUCCESS','conversation_id':'native-thread',"
        "'structured_output':{'summary':'delivered'}}))\n"
    )
    cli.chmod(0o755)
    monkeypatch.setattr(antigravity_execution, "resolve_antigravity_bin", lambda: str(cli))
    result = run_agent(
        "antigravity", project, "Instructions", "packet", SCHEMA, model="future-native-id"
    )
    assert result.ok, result.error
    commands = [json.loads(line) for line in calls.read_text().splitlines()]
    assert ["models"] in commands
    launch = commands[-1]
    assert launch[launch.index("--model") + 1] == "future-native-id"
    calls.unlink()
    rejected = run_agent(
        "antigravity", project, "Instructions", "packet", SCHEMA, model="gemini-4-neon-high"
    )
    assert not rejected.ok and "catalog" in rejected.error
    assert all("--print" not in json.loads(line) for line in calls.read_text().splitlines())
    calls.unlink()
    resumed = run_agent(
        "antigravity",
        project,
        "Instructions",
        "packet",
        SCHEMA,
        model="claude-sonnet-4-6",
        resume_thread_id="native-thread",
    )
    assert resumed.ok, resumed.error
    commands = [json.loads(line) for line in calls.read_text().splitlines()]
    assert ["models"] not in commands
    assert commands[-1][commands[-1].index("--model") + 1] == "claude-sonnet-4-6"


def test_discovery_and_execution_use_same_capability_catalog():
    from stackos.host_mcp.result import HostMcpResult

    for definition in service._definitions():
        key = definition.policy.host_key
        info = service.normalize_result(
            HostMcpResult(
                key,
                "fixture",
                "registered_current",
                "Connected",
                True,
                True,
            ),
            definition.policy,
        ).to_info()
        capability = info["agent_execution"]
        assert info["connection_state"] == "connected"
        assert capability["credential_status"] == capability["model_access"] == "not_checked"
        expected_dates = {
            "codex": "2026-12-11",
            "claude-code": "2026-12-21",
            "grok": "2026-11-22",
            "antigravity": "2026-11-22",
        }
        assert capability["checked_on"] == expected_dates.get(key, "2026-11-05")
        if key == "codex":
            assert capability["recommended_model"] == "gpt-6.2-sol"
            assert tuple(capability["reasoning_efforts"]["gpt-6.3-astra"]) == (
                "low",
                "medium",
                "high",
                "xhigh",
                "max",
                "ultra",
                "persistent",
            )
            for model in ("gpt-6.2-astra", "gpt-6.2-sol"):
                assert "ultra" in capability["reasoning_efforts"][model]
        assert set(capability["reasoning_efforts"]) <= set(capability["models"])
        for model, efforts in capability["reasoning_efforts"].items():
            for effort in efforts:
                assert (
                    service.agent_selection_error(
                        key, sandbox="workspace-write", model=model, model_reasoning_effort=effort
                    )
                    is None
                )
        assert capability["sources"]
        if key == "hermes":
            assert not capability["managed_execution"]
            assert not capability["sandboxes"] and capability["review_sandbox"] is None
            assert not capability["custom_models"]
            assert not capability["provider_selection"] and not capability["profile_selection"]
            assert service.agent_review_sandbox(key) == "read-only"
        elif definition.run_agent is not None:
            mode = service.agent_review_sandbox(key)
            assert capability["review_sandbox"] == mode
            assert mode == ("normal" if key == "antigravity" else "workspace-write")
            if mode == "normal":
                assert "no enforced read-only isolation" in capability["notes"]
        for model in capability["models"]:
            assert (
                service.agent_selection_error(key, sandbox="workspace-write", model=model) is None
            )
        for sandbox in capability["sandboxes"]:
            error = service.agent_selection_error(key, sandbox=sandbox)
            assert capability["managed_execution"] and error is None


@pytest.mark.parametrize("host", ["codex", "claude-code", "antigravity", "grok"])
def test_plain_stdout_auth_failure_is_preserved_at_zero_exit(project, monkeypatch, host):
    fake_native_discovery(monkeypatch)
    monkeypatch.setattr(codex, "_select_codex_bin", lambda: "/fake/codex")
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda command, **kw: subprocess.CompletedProcess(
            command, 0, "No credentials for selected model", ""
        ),
    )
    result = run_agent(host, project, "Instructions", "packet", SCHEMA)
    assert not result.ok
    assert "No credentials for selected model" in result.error


@pytest.mark.parametrize("unsupported", ["platform", "no_auto_review", "help_failed"])
def test_unattended_codex_skips_incompatible_mcp_capable_cli(monkeypatch, unsupported):
    calls = []

    def probe(binary, args):
        calls.append((binary, args))
        text = ""
        if args == ["sandbox", "--help"]:
            text = "Usage: codex sandbox [OPTIONS] [COMMAND]... [COMMAND]"
            if binary == "bundle" and unsupported == "platform":
                text = "Usage: codex sandbox [OPTIONS] <COMMAND>\nCommands:\n  macos"
        elif args == ["exec", "--help"]:
            text = "  -s, --sandbox <MODE>\n"
            if binary == "standalone" or unsupported != "no_auto_review":
                text += "      --approve-for-me\n"
        else:
            assert args == ["mcp", "list"]
        failed = binary == "bundle" and unsupported == "help_failed" and "--help" in args
        return subprocess.CompletedProcess(args, int(failed), text, "")

    monkeypatch.setattr(codex, "_iter_codex_bins", lambda: iter(["bundle", "standalone"]))
    monkeypatch.setattr(codex, "_run_codex", probe)
    assert codex._select_codex_bin() == "bundle"
    assert calls == [("bundle", ["mcp", "list"])]
    assert codex._select_codex_bin(unattended="workspace-write") == "standalone"
    expected = "bundle" if unsupported == "no_auto_review" else "standalone"
    assert codex._select_codex_bin(unattended="read-only") == expected


@pytest.mark.parametrize(
    ("sandbox", "usage"),
    [
        ("workspace-write", "--approve-for-me,--other"),
        ("read-only", "-s,--sandbox=<MODE>"),
    ],
)
def test_unattended_codex_checks_option_boundaries_and_live_mcp(monkeypatch, sandbox, usage):
    checks = []

    def probe(binary, args):
        if args == ["mcp", "list"]:
            checks.append(binary)
            return subprocess.CompletedProcess(args, int(binary == "broken"), "", "")
        if args == ["sandbox", "--help"]:
            text = "Usage: codex sandbox [OPTIONS] [COMMAND]..."
        else:
            assert args == ["exec", "--help"]
            text = "--sandbox-extra --no--approve-for-me" if binary == "old" else usage
        return subprocess.CompletedProcess(args, 0, text, "")

    monkeypatch.setattr(codex, "_iter_codex_bins", lambda: iter(["old", "broken", "working"]))
    monkeypatch.setattr(codex, "_run_codex", probe)
    assert codex.unattended_cli(sandbox) == "broken"
    assert checks == []
    assert codex.unattended_cli(sandbox, live=True) == "working"
    assert checks == ["old", "broken", "working"]


def test_unattended_codex_never_ignores_an_incompatible_pin(tmp_path, monkeypatch):
    pinned = tmp_path / "codex"
    pinned.touch(mode=0o700)
    monkeypatch.setenv(codex.CODEX_BIN_ENV, str(pinned))

    def probe(binary, args):
        assert binary == str(pinned)
        assert args in (["mcp", "list"], ["sandbox", "--help"])
        return subprocess.CompletedProcess(args, 0, "Usage: codex sandbox [OPTIONS] <COMMAND>", "")

    monkeypatch.setattr(codex, "_run_codex", probe)
    result = run_agent("codex", tmp_path, "role", "prompt", SCHEMA, unattended=True)
    assert result.exit_code is None and "STACKOS_CODEX_BIN" in result.error


@pytest.mark.parametrize("trouble", ["", "from_plugin", "GIT_CONFIG_PARAMETERS", "no sandbox"])
def test_unattended_codex_starts_only_with_its_limits_in_place(tmp_path, monkeypatch, trouble):
    """Native 0.180.0 merges an empty mcp_servers table, so each server is named instead."""
    launched, stubborn = [], trouble == "from_plugin"

    def listing(_binary, arguments, *, cwd, env=None):
        assert cwd == tmp_path
        if arguments[0] == "sandbox":
            shown = [f"{name}={value}" for name, value in env.items() if name != trouble]
            failed = trouble == "no sandbox"
            return subprocess.CompletedProcess([], failed, "\n".join(shown), trouble)
        off = {part for part in arguments if part.endswith(".enabled=false")}
        servers = {"stackos": "mcp_servers.stackos.enabled=false", "saved_off": None}
        rows = [{"name": n, "enabled": bool(o) and o not in off} for n, o in servers.items()]
        if "plugins" not in arguments or stubborn:
            rows.append({"name": "from_plugin", "enabled": True})
        return subprocess.CompletedProcess([], 0, json.dumps(rows), "")

    def execute(command, **kwargs):
        if command[0] == "git":
            return subprocess.CompletedProcess(command, 0, b"", b"")
        launched.append((command, kwargs["env"]))
        Path(command[command.index("-o") + 1]).write_text('{"summary":"checked"}')
        return subprocess.CompletedProcess(
            command, 0, '{"type":"thread.started","thread_id":"t"}', ""
        )

    monkeypatch.setattr(codex, "_select_codex_bin", lambda *, unattended: "/native/codex")
    monkeypatch.setattr(codex, "_run_codex", listing)
    monkeypatch.setattr(codex.subprocess, "run", execute)
    result = run_agent("codex", tmp_path, "role", "prompt", SCHEMA, unattended=True)
    if trouble:
        assert launched == [] and trouble in result.error
        return
    assert result.ok, result.error
    ((command, env),) = launched
    assert "mcp_servers.stackos.enabled=false" in command
    assert (
        command[command.index("plugins") - 1] == command[command.index("apps") - 1] == "--disable"
    )
    assert env["GH_CONFIG_DIR"] == "/dev/null"


def test_unattended_claude_has_no_mcp_server_and_no_git_host_sign_in(tmp_path, monkeypatch):
    launched = []
    monkeypatch.setattr(claude_code.claude_mcp, "resolve_claude_bin", lambda: "/native/claude")
    monkeypatch.setattr(claude_code, "_native_version", lambda *_: "2.1.353")
    monkeypatch.setattr(
        claude_code,
        "execute_json_agent",
        lambda *args, **_: launched.append((args[0], args[6])) or AgentRunResult(1),
    )
    for sandbox in ("workspace-write", "read-only"):
        run_agent(
            "claude-code", tmp_path, "role", "prompt", SCHEMA, sandbox=sandbox, unattended=True
        )
    run_agent("claude-code", tmp_path, "role", "prompt", SCHEMA)
    for command, env in launched[:2]:
        assert json.loads(command[command.index("--mcp-config") + 1]) == {"mcpServers": {}}
        assert "--strict-mcp-config" in command
        assert command[command.index("--disallowedTools") + 1] == "mcp__*"
        assert env["GH_CONFIG_DIR"] == "/dev/null"
    assert "--strict-mcp-config" not in launched[2][0], "tracked delivery keeps its connection"


def test_a_host_that_cannot_drop_its_mcp_servers_never_runs_unattended(tmp_path, monkeypatch):
    monkeypatch.setattr(grok, "resolve_grok_bin", lambda _: pytest.fail("must not be looked up"))
    result = run_agent("grok", tmp_path, "role", "prompt", SCHEMA, unattended=True)
    assert "without its MCP servers" in result.error
    assert "without its MCP servers" in service.unattended_execution_error("grok")
    assert "managed execution" in service.unattended_execution_error("nowhere").lower()
    assert service.unattended_execution_error("codex") is None
    routed = run_agent(
        "codex", tmp_path, "role", "prompt", SCHEMA, unattended=True, mcp_config_ref={"path": "x"}
    )
    assert routed.error == "An unattended run cannot have an MCP route."


@pytest.mark.parametrize("trouble", ["", "dotted.server"])
def test_unattended_codex_overrides_native_settings_and_rejects_dotted_mcp_names(
    tmp_path, monkeypatch, trouble
):
    seen, launched = [], []

    def listing(_binary, arguments, *, cwd, env=None):
        assert cwd == tmp_path.resolve()
        seen.append(arguments)
        if arguments[0] == "sandbox":
            assert 'model_reasoning_summary="concise"' in arguments
            assert "features.plugins=false" in arguments
            shown = [f"{name}={value}" for name, value in env.items()]
            return subprocess.CompletedProcess([], 0, "\n".join(shown), "")
        assert arguments.index('model_reasoning_summary="concise"') < arguments.index(
            "features.plugins=false"
        )
        plugins_on = "features.plugins=true" in arguments and arguments.index(
            "features.plugins=true"
        ) > arguments.index("features.plugins=false")
        rows = [{"name": "plugin_srv", "enabled": True}] if plugins_on else []
        if trouble and not any(a.endswith(".enabled=false") for a in arguments):
            rows.append({"name": trouble, "enabled": True})
        return subprocess.CompletedProcess([], 0, json.dumps(rows), "")

    def execute(command, **kwargs):
        if command[0] == "git":
            return subprocess.CompletedProcess(command, 0, b"", b"")
        launched.append(command)
        Path(command[command.index("-o") + 1]).write_text('{"summary":"checked"}')
        return subprocess.CompletedProcess(
            command, 0, '{"type":"thread.started","thread_id":"t"}', ""
        )

    monkeypatch.setattr(codex, "_select_codex_bin", lambda *, unattended: "/native/codex")
    monkeypatch.setattr(codex, "_run_codex", listing)
    monkeypatch.setattr(codex.subprocess, "run", execute)
    if not trouble:
        effective = codex.isolated_mcp_overrides(
            tmp_path,
            "/native/codex",
            ["-c", 'model_reasoning_summary="concise"', "-c", "features.plugins=true"],
        )
        assert effective.index("features.plugins=true") < effective.index("features.plugins=false")
    result = run_agent(
        "codex",
        tmp_path,
        "role",
        "prompt",
        SCHEMA,
        unattended=True,
        native_settings={"model_reasoning_summary": "concise", "features": {"shell_tool": False}},
    )
    if trouble:
        assert launched == [] and "cannot be switched off" in result.error
        return
    assert result.ok, result.error
    (command,) = launched
    assert command.index('model_reasoning_summary="concise"') < command.index(
        "features.plugins=false"
    )
    assert any(args[0] == "sandbox" and "features.plugins=false" in args for args in seen)


@pytest.mark.parametrize("resume", [None, "owned"])
@pytest.mark.parametrize(
    "failure",
    [
        "",
        "masked",
        "credentials",
        "disabled",
        "root",
        "daemon",
        "stubborn",
        "drift",
        "missing_cwd",
        "missing_env",
    ],
)
def test_scoped_codex_keeps_worktree_bridge_and_verifies_publication_limits(
    tmp_path, monkeypatch, resume, failure
):
    tree = tmp_path / "work tree"
    tree.mkdir()
    monkeypatch.delenv("STACKOS_WORKSPACE_ROOT", raising=False)
    monkeypatch.setenv("GH_TOKEN", "fixture")
    monkeypatch.delenv("GIT_CONFIG_PARAMETERS", raising=False)
    cli = tmp_path / "codex"
    cli.write_text(
        f"""#!{sys.executable}
import json, os, sys
from pathlib import Path
Path("started").touch()
assert sys.argv[1] == "exec" and "--approve-for-me" in sys.argv
assert "mcp_servers.stackos.cwd=" + json.dumps(os.getcwd()) in sys.argv
assert "mcp_servers.stackos.env.STACKOS_WORKSPACE_ROOT=" + json.dumps(os.getcwd()) in sys.argv
assert "mcp_servers.other.enabled=false" in sys.argv
assert "mcp_servers.stackos.enabled=false" not in sys.argv
for name in ("plugins", "apps"):
    assert sys.argv[sys.argv.index(name) - 1] == "--disable"
    assert "features." + name + "=false" in sys.argv
assert os.environ["STACKOS_WORKSPACE_ROOT"] == os.getcwd()
assert "GH_TOKEN" not in os.environ and os.environ["GH_CONFIG_DIR"] == "/dev/null"
assert os.environ["GIT_CONFIG_PARAMETERS"].count("='https://'") == 1
Path(sys.argv[sys.argv.index("-o") + 1]).write_text(json.dumps(dict(summary="checked")))
print(json.dumps(dict(type="thread.started", thread_id="owned")))
print(json.dumps(dict(type="turn.completed")))
"""
    )
    cli.chmod(0o755)

    def select(*, unattended):
        assert unattended == "workspace-write"
        return str(cli)

    verified = False

    def probe(binary, args, *, cwd, env):
        nonlocal verified
        assert binary == str(cli) and cwd == tree
        assert "GH_TOKEN" not in env and env["GH_CONFIG_DIR"] == "/dev/null"
        assert "features.plugins=false" in args and "features.apps=false" in args
        if args[0] == "sandbox":
            assert verified
            assert f'mcp_servers.stackos.cwd="{tree}"' in args
            shown = [f"{k}={v}" for k, v in env.items()]
            if failure == "masked":
                shown = [line.replace("GH_CONFIG_DIR=", "OTHER_GH_CONFIG_DIR=") for line in shown]
            if failure == "credentials":
                shown.append("GH_TOKEN=restored")
            return subprocess.CompletedProcess(args, 0, "\n".join(shown), "")
        assert args[-3:] == ["mcp", "list", "--json"]
        verified = "mcp_servers.other.enabled=false" in args
        if verified:
            assert f'mcp_servers.stackos.cwd="{tree}"' in args
            assert f'mcp_servers.stackos.env.STACKOS_WORKSPACE_ROOT="{tree}"' in args
        bridge = codex.resolve_bridge_command(runtime="codex")
        server = {"type": "stdio", "command": bridge[0], "args": bridge[1:]}
        if verified and failure != "missing_cwd":
            server["cwd"] = str(tree)
        if verified and failure != "missing_env":
            server["env"] = {"STACKOS_WORKSPACE_ROOT": str(tree)}
        if failure == "root":
            server["args"] += ["--workspace-root", str(tmp_path)]
        if failure == "daemon" or (verified and failure == "drift"):
            server.setdefault("env", {})["STACKOS_PORT"] = "invalid"
        row = {"name": "stackos", "enabled": failure != "disabled", "transport": server}
        other = {"name": "other", "enabled": not verified or failure == "stubborn"}
        return subprocess.CompletedProcess(args, 0, json.dumps([row, other]), "")

    monkeypatch.setattr(codex, "_select_codex_bin", select)
    monkeypatch.setattr(codex, "_run_codex", probe)
    result = run_agent(
        "codex",
        tree,
        "instructions",
        "work",
        SCHEMA,
        resume_thread_id=resume,
        execution_scope=service.AgentExecutionScope(
            1, "fixture", "ticket", "worker", 1, "delivery", restrict_publication=True
        ),
    )
    if failure:
        assert not result.ok and not (tree / "started").exists()
        expected = {
            "masked": "GH_CONFIG_DIR",
            "credentials": "controller credentials",
            "stubborn": "keeps these MCP servers on",
        }.get(failure, "StackOS bridge")
        assert expected in result.error and "GH_TOKEN=restored" not in result.error
    else:
        assert result.ok and result.result == {"summary": "checked"}, result.error
        assert (tree / "started").exists()
