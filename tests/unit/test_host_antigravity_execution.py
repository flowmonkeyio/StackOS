"""Independent documented agy 1.5.13 envelopes, never live model evidence.

Source: https://antigravity.google/docs/cli/headless/ (2026-11-21), init,
step_update and result examples. Counts/session IDs/content are synthetic.
"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from stackos.host_mcp import run_agent, service
from stackos.host_mcp.adapters import antigravity_execution as native
from stackos.host_mcp.adapters.retired_gemini import remove_owned_registration
from stackos.host_mcp.agent_execution import ManagedProcessControl, execute_json_agent
from stackos.host_mcp.result import AgentRunResult, normalize_usage

SCHEMA = {"type": "object", "properties": {"summary": {"type": "string"}}, "required": ["summary"]}
COUNTS = {
    "input_tokens": 100,
    "output_tokens": 30,
    "total_tokens": 130,
    "thinking_tokens": 20,
    "cache_read_tokens": 80,
}


@pytest.fixture(autouse=True)
def native_home(tmp_path, monkeypatch):
    monkeypatch.setattr(native, "default_home", lambda: tmp_path)


def documented_stream(*, status="SUCCESS", structured=True):
    result = {
        "conversation_id": "exact-conversation",
        "status": status,
        "response": '{"summary":"untrusted assistant text"}',
        "usage": COUNTS,
    }
    if structured:
        result["structured_output"] = {"summary": "native schema value"}
    return [
        {
            "event": "init",
            "conversation_id": "exact-conversation",
            "init": {"cwd": "/synthetic/project", "permission_mode": "request-review"},
        },
        {
            "event": "step_update",
            "step_update": {
                "conversation_id": "exact-conversation",
                "step_index": 3,
                "state": "DONE",
                "step_type": "agent_response",
                "usage": COUNTS,
            },
        },
        {"event": "result", "result": result},
    ]


def encode(events):
    return "\n".join(json.dumps(event) for event in events) + "\n"


@pytest.mark.parametrize("status", ["SUCCESS", "ERROR", "FAILED", "CANCELLED", "UNKNOWN"])
@pytest.mark.parametrize("structured", [True, False])
def test_terminal_status_and_native_schema_are_independent(status, structured):
    result = native.decode_result(encode(documented_stream(status=status, structured=structured)))
    assert result.ok is (status == "SUCCESS" and structured)
    assert result.thread_id == "exact-conversation"
    assert (
        result.usage["snapshot"]["total"] == 210
    )  # Cache included once; result not added to steps.
    if result.ok:
        assert result.result == {"summary": "native schema value"}


@pytest.mark.parametrize(
    "fault", ["truncated", "invalid", "duplicate", "identity", "schema", "missing_terminal_id"]
)
def test_partial_or_conflicting_stream_cannot_succeed(fault):
    events = documented_stream()
    if fault == "truncated":
        events.pop()
    elif fault == "duplicate":
        events.append(events[-1])
    elif fault == "identity":
        events[-1]["result"]["conversation_id"] = "foreign"
    elif fault == "schema":
        events[-1]["result"]["structured_output"] = None
    elif fault == "missing_terminal_id":
        del events[-1]["result"]["conversation_id"]
    result = native.decode_result(encode(events) + ("broken\n" if fault == "invalid" else ""))
    assert not result.ok and result.error
    assert result.thread_id == "exact-conversation"
    assert result.usage["snapshot"]["total"] == 210


def test_step_updates_count_once_and_resumed_basis_remains_unknown():
    events = documented_stream()[:-1]
    events.append(events[-1])
    partial = native.decode_result(encode(events))
    assert partial.usage["basis"] == "invocation"
    assert partial.usage["snapshot"]["total"] == 210
    resumed = native.decode_result(encode(documented_stream()), resumed=True)
    assert resumed.ok and resumed.usage is None
    previous = normalize_usage(partial.usage, session_id=partial.thread_id, resumed=False)
    measured = normalize_usage(
        resumed.usage, session_id=resumed.thread_id, resumed=True, previous=previous
    )
    assert measured["status"] == "unavailable" and measured["measured"] is None


def test_captured_1514_uncached_input_is_combined_with_cache_once():
    # Sanitized counters from the owned 2026-11-22 1.5.14 native MCP/scratch
    # conversation 9620b0fa-88af-423b-b1b3-3305b1eef9a3. No transcript content.
    # Native terminal usage equals the sum of these distinct completed steps.
    counts = [
        {
            "input_tokens": 10165,
            "output_tokens": 854,
            "cache_read_tokens": 0,
            "total_tokens": 11019,
        },
        {
            "input_tokens": 2184,
            "output_tokens": 229,
            "cache_read_tokens": 9821,
            "total_tokens": 2413,
        },
        {
            "input_tokens": 2504,
            "output_tokens": 349,
            "cache_read_tokens": 9956,
            "total_tokens": 2853,
        },
    ]
    events = documented_stream()[:1]
    for index, usage in enumerate(counts):
        events.append(
            {
                "event": "step_update",
                "step_update": {
                    "conversation_id": "exact-conversation",
                    "step_index": index,
                    "state": "DONE",
                    "usage": usage,
                },
            }
        )
    events.append(events[-1])
    partial = native.decode_result(encode(events))
    assert partial.usage["snapshot"]["input"] == 34630
    assert partial.usage["snapshot"]["cache_read"] == 19777
    assert partial.usage["snapshot"]["total"] == 36062
    terminal = documented_stream()[-1]
    terminal["result"]["usage"] = {key: sum(c[key] for c in counts) for key in counts[0]}
    events.append(terminal)
    assert native.decode_result(encode(events)).usage == partial.usage


def incomplete_usage_stream(*, terminal_recovers=False, missing="cache_read_tokens"):
    events = json.loads(json.dumps(documented_stream()))
    second = json.loads(json.dumps(events[1]))
    second["step_update"]["step_index"] = 4
    second["step_update"]["usage"].pop(missing)
    events.insert(2, second)
    if terminal_recovers:
        events[-1]["result"]["usage"] = {key: value * 2 for key, value in COUNTS.items()}
    else:
        events[-1]["result"]["usage"].pop(missing)
    return events


@pytest.mark.parametrize(
    "missing", ["input_tokens", "cache_read_tokens", "output_tokens", "total_tokens"]
)
@pytest.mark.parametrize("terminal_recovers", [False, True])
def test_mixed_incomplete_steps_need_authoritative_terminal_usage(missing, terminal_recovers):
    events = incomplete_usage_stream(terminal_recovers=terminal_recovers, missing=missing)
    partial = native.decode_result(encode(events[:-1]))
    assert partial.usage is None
    result = native.decode_result(encode(events))
    assert result.ok  # Missing telemetry does not invalidate the structured outcome.
    if terminal_recovers:
        assert result.usage["snapshot"]["total"] == 420
        assert result.usage["snapshot"]["cache_read"] == 160
    else:
        assert result.usage is None


@pytest.mark.parametrize("step_type", ["agent_response", "checkpoint"])
def test_completed_model_step_without_usage_invalidates_aggregate(step_type):
    events = incomplete_usage_stream()
    events[2]["step_update"]["step_type"] = step_type
    del events[2]["step_update"]["usage"]
    assert native.decode_result(encode(events)).usage is None


def test_incomplete_duplicate_does_not_retain_previous_valid_step_counts():
    events = incomplete_usage_stream()
    events[2]["step_update"]["step_index"] = events[1]["step_update"]["step_index"]
    assert native.decode_result(encode(events)).usage is None


@pytest.mark.parametrize("terminal_recovers", [False, True])
@pytest.mark.parametrize("tool_denial", [False, True])
def test_native_incomplete_usage_invalidates_live_and_final_consumers(
    tmp_path, monkeypatch, terminal_recovers, tool_denial
):
    events = incomplete_usage_stream(terminal_recovers=terminal_recovers)
    if tool_denial:
        events[2]["step_update"]["tool_info"] = {"error": "required tool permission denied"}
    executable_fixture(tmp_path, monkeypatch, events=events)
    observed, handoffs = [], []
    observe_usage = service._observe_usage

    def observe(call, raw):
        observe_usage(call, raw)
        observed.append((call.projection(), service.provisional_usage(1)))

    monkeypatch.setattr(service, "_observe_usage", observe)
    result = run_agent(
        "antigravity",
        tmp_path,
        "complete instructions",
        "assignment packet",
        SCHEMA,
        execution_scope=service.AgentExecutionScope(1, "fixture", "child", "worker", 1, "delivery"),
        on_execution_change=lambda call, active: (
            handoffs.append((call.projection(), service.provisional_usage(1)))
            if not active
            else None
        ),
    )
    assert result.ok
    assert bool(result.diagnostics) is tool_denial
    assert observed[0][0]["live_usage"]["usage"]["measured"]["total"] == 210
    assert observed[0][1][1, "child"][0][2]["measured"]["total"] == 210
    assert observed[1][0]["live_usage"] is None
    assert observed[1][1] == {}
    if terminal_recovers:
        assert result.usage["snapshot"]["total"] == 420
        assert handoffs[0][0]["live_usage"]["usage"]["measured"]["total"] == 420
        assert handoffs[0][1][1, "child"][0][2]["measured"]["total"] == 420
    else:
        assert result.usage is None
        assert handoffs[0][0]["live_usage"] is None
        assert handoffs[0][1] == {}
    assert not service._active_invocations


@pytest.mark.parametrize("usage_case", ["valid_prefix", "incomplete", "recovered", "tool_denied"])
def test_cancelled_native_drain_reconciles_usage(usage_case, tmp_path, monkeypatch):
    events = (
        documented_stream()[:-1]
        if usage_case == "valid_prefix"
        else incomplete_usage_stream(terminal_recovers=usage_case == "recovered")
    )
    if usage_case == "tool_denied":
        events = denied_tool_then_alternative()
    executable_fixture(tmp_path, monkeypatch, events=events, pause=30)
    observe_usage = service._observe_usage
    observations, handoffs, retired = [], [], []

    def observe(call, raw):
        observe_usage(call, raw)
        observations.append(call.projection())
        if len(observations) == 1:
            assert service.cancel_task_invocations(1, "fixture") == [call]
            retired.append(service.retire_invocation(call))

    monkeypatch.setattr(service, "_observe_usage", observe)
    result = run_agent(
        "antigravity",
        tmp_path,
        "complete instructions",
        "assignment packet",
        SCHEMA,
        execution_scope=service.AgentExecutionScope(1, "fixture", "child", "worker", 1, "delivery"),
        on_execution_change=lambda call, active: (
            handoffs.append((call.projection(), service.provisional_usage(1)))
            if not active
            else None
        ),
    )
    assert not result.ok and result.exit_code != 0
    if usage_case == "tool_denied":
        assert result.diagnostics == [
            {"code": "tool_permission_denied", "source": "antigravity.tool", "count": 1}
        ]
    assert retired == ["stopped"] and not service._active_invocations
    if usage_case == "incomplete":
        assert observations[-1]["live_usage"] is None
        assert result.usage is None
        assert handoffs[0][0]["live_usage"] is None
        assert handoffs[0][1] == {}
    else:
        expected = 420 if usage_case in {"recovered", "tool_denied"} else 210
        assert result.usage["snapshot"]["total"] == expected
        assert handoffs[0][0]["live_usage"]["usage"]["measured"]["total"] == expected
        assert handoffs[0][1][1, "child"][0][2]["measured"]["total"] == expected


@pytest.mark.parametrize(
    "counts",
    [
        None,
        [],
        {"input_tokens": True, "output_tokens": 2},
        {"input_tokens": 10, "output_tokens": 2, "total_tokens": 99},
    ],
)
def test_unproven_or_malformed_counters_stay_unknown(counts):
    events = documented_stream()
    events.pop(1)
    events[-1]["result"]["usage"] = counts
    result = native.decode_result(encode(events))
    assert result.ok and result.usage is None


def test_invalid_optional_details_do_not_invent_cache_write_or_erase_base():
    events = documented_stream()
    events[-1]["result"]["usage"] = {**COUNTS, "thinking_tokens": 999}
    result = native.decode_result(encode(events))
    assert result.usage["snapshot"] == {
        "input": 180,
        "output": 30,
        "total": 210,
        "cache_read": 80,
        "cache_write": None,
        "reasoning": None,
    }


@pytest.mark.parametrize(
    "field,value", [("cwd", "/foreign"), ("permission_mode", "always-proceed")]
)
def test_native_init_mismatch_cannot_succeed(field, value):
    events = documented_stream()
    events[0]["init"][field] = value
    result = native.decode_result(encode(events), project_dir=Path("/synthetic/project"))
    assert not result.ok and "unexpected native" in result.error


def executable_fixture(
    tmp_path, monkeypatch, *, events=None, diagnostic="", pause=0, exit_code=0, expected_resume=None
):
    # Exercise the actual shared Popen/deadline boundary and registered runner.
    script = tmp_path / "agy-fixture"
    events = json.loads(json.dumps(events if events is not None else documented_stream()))
    if events:
        events[0]["init"]["cwd"] = str(tmp_path.resolve())
    script.write_text(
        f"#!{sys.executable}\nimport json, os, sys, time\n"
        "args = sys.argv[1:]\n"
        "assert '--dangerously-skip-permissions' not in args\n"
        "assert '--continue' not in args and '-c' not in args\n"
        f"expected_resume = {expected_resume!r}\n"
        "actual_resume = None\n"
        "if '--conversation' in args: actual_resume = args[args.index('--conversation') + 1]\n"
        "assert actual_resume == expected_resume\n"
        "assert '--json-schema' in args and '--disable-slash-commands' in args\n"
        "assert 'complete instructions' in args[args.index('--print')+1]\n"
        "assert 'assignment packet' in args[args.index('--print')+1]\n"
        f"assert os.getcwd() == {str(tmp_path)!r}\n"
        f"print({encode(events)!r}, end='', flush=True)\n"
        f"print({diagnostic!r}, file=sys.stderr, flush=True)\n"
        f"open({str(tmp_path / 'emitted')!r}, 'w').close()\n"
        f"time.sleep({pause!r})\nsys.exit({exit_code!r})\n"
    )
    script.chmod(0o755)
    monkeypatch.setattr(native, "resolve_antigravity_bin", lambda: str(script))
    return script


def denied_tool_then_alternative(*, status="SUCCESS"):
    """Independent authorized work after a denied optional probe, not a retry."""
    events = documented_stream(status=status)
    events[2:2] = [
        {
            "event": "step_update",
            "step_update": {
                "step_index": 4,
                "state": "DONE",
                "tool_info": {"error": "Permission denied; api_key=private-fixture-value"},
            },
        },
        {
            "event": "step_update",
            "step_update": {"step_index": 5, "state": "DONE", "tool_info": {}},
        },
        {
            "event": "step_update",
            "step_update": {
                "step_index": 6,
                "state": "DONE",
                "step_type": "agent_response",
                "usage": COUNTS,
            },
        },
    ]
    events[-1]["result"]["usage"] = {key: count * 2 for key, count in COUNTS.items()}
    return events


def test_optional_tool_denial_keeps_valid_completion_and_later_usage(tmp_path, monkeypatch):
    executable_fixture(tmp_path, monkeypatch, events=denied_tool_then_alternative())
    sessions, usage = [], []
    control = ManagedProcessControl()
    result = native.run_agent(
        tmp_path,
        "complete instructions",
        "assignment packet",
        SCHEMA,
        process_control=control,
        on_session=sessions.append,
        on_usage=usage.append,
    )
    assert result.ok, result.error
    assert result.result == {"summary": "native schema value"}
    assert sessions == ["exact-conversation"]
    assert [item["snapshot"]["total"] for item in usage] == [210, 420]
    assert result.usage["snapshot"]["total"] == 420
    assert result.diagnostics == [
        {"code": "tool_permission_denied", "source": "antigravity.tool", "count": 1}
    ]
    assert "private-fixture-value" not in json.dumps(result.diagnostics)
    assert control.retirement_status() == "stopped"


@pytest.mark.parametrize(
    "fault",
    [
        "CANCELLED",
        "FAILED",
        "ERROR",
        "terminal_error",
        "missing_terminal",
        "duplicate_terminal",
        "identity",
        "missing_structured",
        "schema",
        "nonzero",
        "resume_identity",
    ],
)
def test_tool_diagnostic_cannot_rescue_invocation_failure(tmp_path, monkeypatch, fault):
    events = denied_tool_then_alternative()
    terminal = events[-1]["result"]
    if fault in {"CANCELLED", "FAILED", "ERROR"}:
        terminal["status"] = fault
    elif fault == "terminal_error":
        terminal["error"] = "Native operation cancelled"
    elif fault == "missing_terminal":
        events.pop()
    elif fault == "duplicate_terminal":
        events.append(events[-1])
    elif fault == "identity":
        terminal["conversation_id"] = "other-conversation"
    elif fault == "missing_structured":
        terminal.pop("structured_output")
    elif fault == "schema":
        terminal["structured_output"] = {"summary": 42}
    resume = "different-conversation" if fault == "resume_identity" else None
    executable_fixture(
        tmp_path,
        monkeypatch,
        events=events,
        exit_code=2 if fault == "nonzero" else 0,
        expected_resume=resume,
    )
    result = run_agent(
        "antigravity",
        tmp_path,
        "complete instructions",
        "assignment packet",
        SCHEMA,
        resume_thread_id=resume,
    )
    assert not result.ok and result.error
    assert result.result is None
    assert result.thread_id == "exact-conversation"
    assert result.diagnostics == [
        {"code": "tool_permission_denied", "source": "antigravity.tool", "count": 1}
    ]


def test_many_denial_observations_keep_only_bounded_safe_diagnostics():
    events = denied_tool_then_alternative()
    events[2:2] = [events[2]] * 100
    result = native.decode_result(encode(events))
    assert result.ok
    assert result.diagnostics == [
        {"code": "tool_permission_denied", "source": "antigravity.tool", "count": 101}
    ]
    assert len(json.dumps(result.diagnostics)) < 100


@pytest.mark.parametrize("resume", [None, "exact-conversation", "different-conversation"])
@pytest.mark.parametrize("exit_code", [0, 2])
def test_registered_native_caller_and_exact_resume(tmp_path, monkeypatch, resume, exit_code):
    executable_fixture(tmp_path, monkeypatch, exit_code=exit_code, expected_resume=resume)
    result = run_agent(
        "antigravity",
        tmp_path,
        "complete instructions",
        "assignment packet",
        SCHEMA,
        resume_thread_id=resume,
    )
    assert result.ok is (exit_code == 0 and resume != "different-conversation")
    assert result.thread_id == "exact-conversation"
    assert result.exit_code == exit_code


@pytest.mark.parametrize("resume", [None, "exact-conversation"])
def test_native_invocation_has_no_implicit_deadline(tmp_path, monkeypatch, resume):
    import time

    from stackos.host_mcp import progress

    executable_fixture(tmp_path, monkeypatch, pause=0.2, expected_resume=resume)
    control = ManagedProcessControl()
    spawn = control.spawn
    elapsed = [0.0]
    commands = []
    identities, usage = [], []
    monkeypatch.setattr(progress, "monotonic", lambda: elapsed[0])

    def ready_spawn(command, **kwargs):
        commands.append(command)
        child = spawn(command, **kwargs)
        deadline = time.monotonic() + 2
        while (
            not (tmp_path / "emitted").exists()
            and child.poll() is None
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        assert (tmp_path / "emitted").exists(), "fixture must reach the shared stream boundary"
        assert child.poll() is None
        # Advance the shared runner's clock beyond the former overall limit,
        # while retaining its actual subprocess, stream, wait and cleanup path.
        elapsed[0] = 901.0
        return child

    monkeypatch.setattr(control, "spawn", ready_spawn)
    result = native.run_agent(
        tmp_path,
        "complete instructions",
        "assignment packet",
        SCHEMA,
        resume_thread_id=resume,
        process_control=control,
        on_session=identities.append,
        on_usage=usage.append,
    )
    assert elapsed[0] > 900
    assert (result.ok, "--print-timeout" not in commands[0]) == (True, True), result.error
    assert result.exit_code == 0 and result.thread_id == "exact-conversation"
    assert identities == ["exact-conversation"]
    if resume is None:
        assert usage[-1]["snapshot"]["total"] == 210
        assert result.usage["snapshot"]["total"] == 210
    else:
        assert usage == [] and result.usage is None  # No native pre-resume baseline.
    assert control.retirement_status() == "stopped"


@pytest.mark.parametrize(
    "diagnostic",
    [
        "Tool soft-denied in headless mode",
        "Permission denied for run_command",
        "Tool requires confirmation; allow it in permissions.allow",
        "approval required",
        "Previous attempt reported permission denied; independent check now passed",
    ],
)
@pytest.mark.parametrize("native_status", ["SUCCESS", "CANCELLED", "missing"])
def test_permission_stderr_does_not_decide_invocation_outcome(
    tmp_path, monkeypatch, diagnostic, native_status
):
    events = documented_stream(status=native_status)
    if native_status == "missing":
        events.pop()
    executable_fixture(tmp_path, monkeypatch, events=events, diagnostic=diagnostic)
    result = run_agent(
        "antigravity", tmp_path, "complete instructions", "assignment packet", SCHEMA
    )
    assert result.exit_code == 0 and result.ok is (native_status == "SUCCESS")
    assert result.thread_id == "exact-conversation"
    assert result.diagnostics == [
        {"code": "permission_notice", "source": "antigravity.stderr", "count": 1}
    ]
    if native_status != "SUCCESS":
        assert result.error and "required tool action" not in result.error
        assert result.result is None


@pytest.mark.parametrize("events", [[], documented_stream()[:-1], documented_stream()])
@pytest.mark.parametrize("streaming", [False, True])
def test_explicit_shared_deadline_preserves_observation_and_retires_process(
    tmp_path, monkeypatch, events, streaming
):
    from stackos.host_mcp.agent_execution import execute_json_agent

    script = executable_fixture(tmp_path, monkeypatch, events=events, pause=30)
    control = ManagedProcessControl()
    spawn = control.spawn

    def ready_spawn(*args, **kwargs):
        import time

        child = spawn(*args, **kwargs)
        deadline = time.monotonic() + 2
        while (
            not (tmp_path / "emitted").exists()
            and child.poll() is None
            and time.monotonic() < deadline
        ):
            time.sleep(0.01)
        assert (tmp_path / "emitted").exists(), "fixture must emit before testing drain retention"
        return child

    monkeypatch.setattr(control, "spawn", ready_spawn)
    result = execute_json_agent(
        [
            str(script),
            "--print",
            "complete instructions\nassignment packet",
            "--json-schema",
            json.dumps(SCHEMA),
            "--disable-slash-commands",
        ],
        tmp_path,
        "",
        SCHEMA,
        "Antigravity",
        native.decode_result,
        process_control=control,
        timeout=0.2,
        on_output_line=(lambda _: None) if streaming else None,
    )
    assert not result.ok and "external deadline" in result.error
    assert result.thread_id == ("exact-conversation" if events else None)
    if events:
        assert result.usage["snapshot"]["total"] == 210
    assert control.retirement_status() == "stopped"


def test_cancellation_retains_observed_session_and_usage(tmp_path, monkeypatch):
    executable_fixture(tmp_path, monkeypatch, events=documented_stream()[:-1], pause=30)
    control = ManagedProcessControl()
    identities = []
    result = native.run_agent(
        tmp_path,
        "complete instructions",
        "assignment packet",
        SCHEMA,
        process_control=control,
        on_session=identities.append,
        on_usage=lambda _: control.stop(),
    )
    assert not result.ok and result.thread_id == "exact-conversation"
    assert identities == ["exact-conversation"]
    assert result.usage["snapshot"]["total"] == 210
    assert control.retirement_status() == "stopped"


def test_early_init_and_live_usage_reach_invocation_before_interruption(tmp_path, monkeypatch):
    from threading import Event, Thread

    executable_fixture(tmp_path, monkeypatch, events=documented_stream()[:-1], pause=30)
    attached = Event()
    calls, handoffs, results = [], [], []

    def observe(call):
        calls.append(call)
        attached.set()

    worker = Thread(
        target=lambda: results.append(
            run_agent(
                "antigravity",
                tmp_path,
                "complete instructions",
                "assignment packet",
                SCHEMA,
                execution_scope=service.AgentExecutionScope(
                    1, "fixture", "child", "worker", 1, "delivery"
                ),
                on_session_attached=observe,
                on_execution_change=lambda call, active: (
                    handoffs.append(call.projection()) if not active else None
                ),
            )
        )
    )
    worker.start()
    try:
        assert attached.wait(2), "native init must be published before exit"
        call = calls[0]
        assert call.thread_id == "exact-conversation" and not call.finished
        # Wait for the subsequent DONE observation, independently of process exit.
        import time

        deadline = time.monotonic() + 2
        while call.usage is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert call.usage["measured"]["total"] == 210
    finally:
        for call in list(service._active_invocations.values()):
            if call.scope.task_key == "fixture":
                service.retire_invocation(call)
        worker.join(4)
    assert not worker.is_alive()
    assert not results[0].ok and results[0].thread_id == "exact-conversation"
    assert handoffs[0]["thread_id"] == "exact-conversation"
    assert handoffs[0]["live_usage"]["usage"]["measured"]["total"] == 210
    assert not service._active_invocations


def test_antigravity_session_persistence_failure_retires_native_process(tmp_path, monkeypatch):
    executable_fixture(tmp_path, monkeypatch, events=documented_stream()[:-1], pause=30)
    seen = []

    def persist(call):
        seen.append(call)
        raise RuntimeError("identity commit failed")

    result = run_agent(
        "antigravity",
        tmp_path,
        "complete instructions",
        "assignment packet",
        SCHEMA,
        execution_scope=service.AgentExecutionScope(1, "fixture", "child", "worker", 1, "delivery"),
        on_session_attached=persist,
    )
    assert not result.ok and "identity commit failed" in result.error
    assert result.thread_id == "exact-conversation"
    assert seen[0].process_control.retirement_status() == "stopped"
    assert not service._active_invocations


def test_interrupted_init_resumes_exact_retained_conversation(tmp_path, monkeypatch):
    from threading import Event, Thread

    executable_fixture(tmp_path, monkeypatch, events=documented_stream()[:-1], pause=30)
    scope = service.AgentExecutionScope(1, "fixture", "child", "worker", 1, "delivery")
    retained, handoffs, results = [], [], []
    attached = Event()

    def observe(call):
        retained.append(call.thread_id)
        attached.set()

    worker = Thread(
        target=lambda: results.append(
            run_agent(
                "antigravity",
                tmp_path,
                "complete instructions",
                "assignment packet",
                SCHEMA,
                execution_scope=scope,
                on_session_attached=observe,
            )
        )
    )
    worker.start()
    try:
        assert attached.wait(2)
    finally:
        for call in list(service._active_invocations.values()):
            if call.scope.task_key == "fixture":
                service.retire_invocation(call)
        worker.join(4)
    assert not worker.is_alive()
    first = results[0]
    assert not first.ok and retained == ["exact-conversation"]
    assert first.thread_id == retained[0]
    assert not service._active_invocations
    executable_fixture(tmp_path, monkeypatch, expected_resume=retained[0])
    resumed = run_agent(
        "antigravity",
        tmp_path,
        "complete instructions",
        "assignment packet",
        SCHEMA,
        resume_thread_id=retained[0],
        execution_scope=scope,
        previous_usage=normalize_usage(first.usage, session_id=first.thread_id, resumed=False),
        on_session_attached=lambda call: retained.append(call.thread_id),
        on_execution_change=lambda call, active: (
            handoffs.append(call.projection()) if not active else None
        ),
    )
    assert resumed.ok and resumed.thread_id == "exact-conversation"
    assert retained == ["exact-conversation", "exact-conversation"]
    assert resumed.usage is None  # The old receipt is not a native baseline.
    assert handoffs[0]["live_usage"] is None
    assert not service._active_invocations


def test_session_local_policy_keeps_scoped_mcp_and_sandbox_controls(tmp_path, monkeypatch):
    from stackos.host_mcp.result import AgentRunResult

    commands = []
    monkeypatch.setattr(native, "resolve_antigravity_bin", lambda: "agy")
    monkeypatch.setattr(
        native,
        "execute_json_agent",
        lambda command, *a, **kw: commands.append(command) or AgentRunResult(1),
    )
    native.run_agent(tmp_path, "role", "packet", SCHEMA)
    settings = json.loads(commands[0][commands[0].index("--settings") + 1])
    assert settings["toolPermission"] == "proceed-in-sandbox"
    assert settings["enableTerminalSandbox"] is True
    assert settings["allowNonWorkspaceAccess"] is False
    assert settings["permissions"]["allow"] == [
        "mcp(stackos/workspace_startSession)",
        "mcp(stackos/workspace_resolve)",
        "mcp(stackos/toolbox_describe)",
        "mcp(stackos/toolbox_call)",
        "mcp(stackos/browser_runtime_status)",
        "mcp(stackos/browser_profile_list)",
        "mcp(stackos/browser_profile_create)",
        "mcp(stackos/browser_session_list)",
        "mcp(stackos/browser_session_start)",
        "mcp(stackos/browser_session_status)",
        "mcp(stackos/browser_session_stop)",
    ]
    assert not any(
        rule in {"command(*)", "mcp(*)", "mcp(stackos/*)"}
        for rule in settings["permissions"]["allow"]
    )


def test_an_unattended_session_denies_every_mcp_tool(tmp_path):
    """Deny wins over ask and allow, and over tools a server declares read-only."""
    path = tmp_path / ".gemini/antigravity-cli/settings.json"
    path.parent.mkdir(parents=True)
    saved = {"allow": ["mcp(stackos/toolbox_call)"], "deny": ["command(rm)"]}
    path.write_text(json.dumps({"permissions": saved}))
    for sandbox in ("normal", "workspace-write"):
        rules = native._session_settings(sandbox, tmp_path, unattended=True)["permissions"]
        assert rules["deny"] == ["command(rm)", "mcp(*)"]
        assert rules["allow"] == saved["allow"]


@pytest.mark.parametrize("unattended", [True, False])
def test_linked_review_inspects_unchanged_sibling_and_common_git_dir(
    tmp_path, monkeypatch, unattended
):
    """A native protocol double checks its grants before reading real worktree data."""
    from stackos.host_mcp import bridge

    repo = tmp_path / "sample repo"
    tree = repo / ".worktrees" / "TASK-1"
    repo.mkdir()

    def git(cwd, *args):
        command = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.org", *args]
        return subprocess.check_output(command, cwd=cwd, text=True).strip()

    git(repo, "init", "-q")
    (repo / "sibling.py").write_text("LIMIT = 17\n")
    git(repo, "add", "sibling.py")
    git(repo, "commit", "-qm", "Base")
    git(repo, "worktree", "add", "-q", "--detach", str(tree))
    (tree / "caller.py").write_text("from sibling import LIMIT\n")
    git(tree, "add", "caller.py")
    git(tree, "commit", "-qm", "Use sibling")
    patch = git(tree, "diff", "-U8", "HEAD^", "HEAD")
    assert "LIMIT = 17" not in patch
    route = None
    if not unattended:
        monkeypatch.setattr(service, "default_home", lambda: tmp_path)
        command = bridge.resolve_bridge_command(runtime="antigravity", workspace_root=tree)
        config = tree / ".agents/mcp_config.json"
        config.parent.mkdir()
        server = {"command": command[0], "args": command[1:]}
        config.write_text(json.dumps({"mcpServers": {"stackos": server, "workspace-tool": {}}}))
        global_config = native.config_path(tmp_path)
        global_config.parent.mkdir(parents=True)
        global_config.write_text(json.dumps({"mcpServers": {"personal-tool": {}}}))
        plugin = tmp_path / "plugin"
        plugin.mkdir()
        (plugin / "mcp_config.json").write_text(json.dumps({"mcpServers": {"plugin-tool": {}}}))
        saved = tmp_path / ".gemini/antigravity-cli/settings.json"
        saved.parent.mkdir()
        permissions = {"allow": ["command(*)", "mcp(*)"], "deny": ["command(rm)"]}
        saved.write_text(json.dumps({"permissions": permissions}))
        route = service.task_mcp_route("antigravity", tree, None)
    script = tmp_path / "agy-fixture"
    script.write_text(
        f"""#!{sys.executable}
import json, os, subprocess, sys
from pathlib import Path
if sys.argv[1:] == ["plugin", "list", "--json"]:
    assert {not unattended} and os.environ["GH_CONFIG_DIR"] == "/dev/null"
    print(json.dumps([dict(enabled=True, path={str(tmp_path / "plugin")!r})]))
    sys.exit(0)
settings = json.loads(sys.argv[sys.argv.index("--settings") + 1])
assert settings["enableTerminalSandbox"] and not settings["allowNonWorkspaceAccess"]
assert settings["toolPermission"] == "proceed-in-sandbox" and settings["agentMode"] == ""
assert "--add-dir" not in sys.argv and "--dangerously-skip-permissions" not in sys.argv
rules = settings["permissions"]
common = Path({str(repo.resolve())!r}) / ".git"
assert [r for r in rules["allow"] if not r.startswith("mcp(")] == [
    f"read_file({{Path.cwd()}})", f"read_file({{common}})"
]
assert ("mcp(*)" in rules.get("deny", [])) is {unattended}
assert ("mcp(stackos/toolbox_call)" in rules["allow"]) is {not unattended}
assert "write_file(*)" in rules["deny"]
if {not unattended}:
    assert "command(rm)" in rules["deny"]
    assert "mcp(stackos/browser_session_start)" in rules["deny"]
    assert all("mcp(" + name + "/*)" in rules["deny"] for name in
               ["personal-tool", "workspace-tool", "plugin-tool"])
    assert all(not r.startswith("mcp(") or r.startswith("mcp(stackos/") for r in rules["allow"])
assert os.environ["GIT_OPTIONAL_LOCKS"] == "0"
assert os.environ["GH_CONFIG_DIR"] == "/dev/null"
assert os.environ["STACKOS_WORKSPACE_ROOT"] == str(Path.cwd())
data = Path("sibling.py").read_text()
assert subprocess.check_output(["git", "show", "HEAD^:sibling.py"], text=True) == data
assert subprocess.check_output(["git", "status", "--porcelain", "-uno"]) == b""
print(json.dumps(dict(event="init", conversation_id="review",
    init=dict(cwd=os.getcwd(), permission_mode=settings["toolPermission"]))))
print(json.dumps(dict(event="result", result=dict(status="SUCCESS", conversation_id="review",
    structured_output=dict(summary=data.strip())))))
"""
    )
    script.chmod(0o755)
    monkeypatch.setattr(native, "resolve_antigravity_bin", lambda: str(script))
    result = run_agent(
        "antigravity",
        tree,
        "Inspect the sibling module.",
        patch,
        SCHEMA,
        sandbox=service.agent_review_sandbox("antigravity"),
        unattended=unattended,
        mcp_route_identity=route,
        execution_scope=service.AgentExecutionScope(
            1, "fixture", "child", "reviewer", 1, "review", restrict_publication=not unattended
        ),
    )
    assert result.ok and not result.diagnostics, result.error
    assert result.result == {"summary": "LIMIT = 17"}
    if not unattended:
        assert json.loads(saved.read_text()) == {"permissions": permissions}
    # A valid Git lookup with a mismatched backlink must not extend sandbox access.
    admin = Path(git(tree, "rev-parse", "--absolute-git-dir"))
    (admin / "gitdir").write_text(str(repo / ".git") + "\n")
    monkeypatch.setattr(native, "resolve_antigravity_bin", lambda: pytest.fail("must not launch"))
    refused = native.run_agent(tree, "role", "packet", SCHEMA, sandbox="normal")
    assert not refused.ok and "worktree" in refused.error


def test_restricted_review_requires_a_real_stackos_route(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "default_home", lambda: tmp_path)
    monkeypatch.setattr(native, "resolve_antigravity_bin", lambda: "agy")
    monkeypatch.setattr(native, "execute_json_agent", lambda *a, **kw: pytest.fail("no launch"))
    result = run_agent(
        "antigravity",
        tmp_path,
        "Inspect the change.",
        "Review",
        SCHEMA,
        sandbox="normal",
        execution_scope=service.AgentExecutionScope(
            1, "fixture", "child", "reviewer", 1, "review", restrict_publication=True
        ),
    )
    assert not result.ok and "native workspace servers" in result.error


@pytest.mark.parametrize("unattended", [True, False])
def test_only_an_unattended_launch_loses_its_connections(tmp_path, monkeypatch, unattended):
    launched = {}

    def execute(command, _folder, _input, _schema, _host, _decode, env, **_options):
        settings = json.loads(command[command.index("--settings") + 1])
        launched.update(rules=settings["permissions"], env=env)
        return AgentRunResult(0, result={"summary": "done"})

    monkeypatch.setattr(native, "resolve_antigravity_bin", lambda: "/bin/agy")
    monkeypatch.setattr(native, "execute_json_agent", execute)
    assert run_agent("antigravity", tmp_path, "role", "go", SCHEMA, unattended=unattended).ok
    assert ("mcp(*)" in launched["rules"].get("deny", [])) is unattended
    assert (launched["env"].get("GH_CONFIG_DIR") == "/dev/null") is unattended


def test_session_policy_preserves_saved_ask_and_deny_without_writes(tmp_path):
    path = tmp_path / ".gemini/antigravity-cli/settings.json"
    path.parent.mkdir(parents=True)
    path.write_text(
        json.dumps(
            {
                "permissions": {
                    "deny": ["mcp(stackos/toolbox_call)"],
                    "ask": ["command(git push)"],
                    "allow": ["command(git status)"],
                }
            }
        )
    )
    before = path.read_bytes()
    settings = native._session_settings("normal", tmp_path)
    assert settings["permissions"]["deny"] == ["mcp(stackos/toolbox_call)"]
    assert settings["permissions"]["ask"] == ["command(git push)"]
    assert settings["permissions"]["allow"][0] == "command(git status)"
    assert settings["agentMode"] == ""
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "value", ["broken", "[]", '{"permissions":false}', '{"toolPermission":"strict"}']
)
def test_unusable_native_permission_settings_fail_before_discovery(tmp_path, monkeypatch, value):
    path = tmp_path / ".gemini/antigravity-cli/settings.json"
    path.parent.mkdir(parents=True)
    path.write_text(value)
    monkeypatch.setattr(native, "resolve_antigravity_bin", lambda: pytest.fail("must not discover"))
    result = native.run_agent(tmp_path, "role", "packet", SCHEMA)
    assert not result.ok and result.exit_code is None


@pytest.mark.parametrize("cache", [None, True, -1])
def test_unknown_required_cache_bucket_leaves_full_usage_unknown(cache):
    events = json.loads(json.dumps(documented_stream()))
    events.pop(1)
    events[-1]["result"]["usage"]["cache_read_tokens"] = cache
    assert native.decode_result(encode(events)).usage is None


def test_unconfirmed_retirement_returns_bounded_latest_observation(tmp_path, monkeypatch):
    from io import StringIO
    from types import SimpleNamespace

    from stackos.host_mcp.agent_execution import execute_json_agent

    partial = documented_stream()[:-1]
    later = json.loads(json.dumps(partial))
    later[-1]["step_update"]["usage"] = {
        "input_tokens": 110,
        "output_tokens": 40,
        "total_tokens": 150,
        "cache_read_tokens": 80,
    }
    calls = []

    def communicate(*args, **kwargs):
        calls.append(kwargs["timeout"])
        output = encode(partial if len(calls) == 1 else later).encode()
        raise subprocess.TimeoutExpired(["fixture"], kwargs["timeout"], output=output)

    child = SimpleNamespace(
        communicate=communicate,
        returncode=None,
        stdin=StringIO(),
        stdout=StringIO(),
        stderr=StringIO(),
    )
    control = ManagedProcessControl()
    monkeypatch.setattr(control, "spawn", lambda *a, **kw: child)
    monkeypatch.setattr(control, "stop", lambda: "unconfirmed")
    result = execute_json_agent(
        [sys.executable],
        tmp_path,
        "",
        SCHEMA,
        "Antigravity",
        native.decode_result,
        process_control=control,
        timeout=0.01,
    )
    assert not result.ok and result.exit_code is None
    assert "retirement unconfirmed" in result.error
    assert result.thread_id == "exact-conversation" and result.usage["snapshot"]["total"] == 230
    assert calls == [0.01, 2]
    assert all(pipe.closed for pipe in (child.stdin, child.stdout, child.stderr))


@pytest.mark.parametrize(
    "selection",
    [
        {"sandbox": "read-only"},
        {"provider": "google"},
        {"profile": "work"},
        {"model": "gemini-3.8-flash-high", "model_reasoning_effort": "max"},
        {"resume_thread_id": "latest"},
    ],
)
def test_unsupported_choices_reject_before_discovery(tmp_path, monkeypatch, selection):
    monkeypatch.setattr(native, "resolve_antigravity_bin", lambda: pytest.fail("must not discover"))
    assert not run_agent("antigravity", tmp_path, "role", "packet", SCHEMA, **selection).ok


def test_unknown_model_rejects_after_current_native_catalog_read(tmp_path, monkeypatch):
    from dataclasses import asdict

    definition = service._definition_by_key("antigravity")
    reads = []
    monkeypatch.setattr(
        service,
        "execution_catalog",
        lambda *a, **kw: reads.append(True) or asdict(definition.policy.agent_execution),
    )
    monkeypatch.setattr(
        native, "execute_json_agent", lambda *a, **kw: pytest.fail("must not launch")
    )
    result = run_agent(
        "antigravity", tmp_path, "role", "packet", SCHEMA, model="not-a-native-model"
    )
    assert not result.ok and "native model catalog" in result.error
    assert reads == [True]


def test_retired_gemini_is_never_aliased_or_launched(tmp_path, monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: pytest.fail("retired launch"))
    assert service.agent_review_sandbox("antigravity") == "normal"
    result = run_agent("gemini-cli", tmp_path, "historical role", "packet", SCHEMA)
    assert not result.ok
    assert all(row.policy.host_key != "gemini-cli" for row in service._definitions())


@pytest.mark.parametrize("foreign", [False, True])
def test_retired_cleanup_only_removes_owned_wiring(tmp_path, foreign):
    path = tmp_path / ".gemini/settings.json"
    path.parent.mkdir()
    entry = {
        "command": "foreign" if foreign else "stackos",
        "args": ["mcp-bridge", "--runtime", "gemini-cli"],
    }
    value = {"theme": "keep", "mcpServers": {"stackos": entry, "foreign": {"command": "other"}}}
    path.write_text(json.dumps(value))
    original = path.read_bytes()
    result = remove_owned_registration(tmp_path)
    if foreign:
        assert result is None and path.read_bytes() == original
    else:
        assert result.ok and result.status == "removed"
        assert json.loads(path.read_text()) == {
            "theme": "keep",
            "mcpServers": {"foreign": {"command": "other"}},
        }
        assert remove_owned_registration(tmp_path) is None


@pytest.mark.parametrize(
    "extra",
    [
        {"env": {"FOREIGN_SETTING": "keep"}},
        {"serverUrl": "https://example.invalid/mcp"},
        {"args": ["mcp-bridge", "--runtime", "antigravity"]},
    ],
)
def test_retired_cleanup_preserves_ambiguous_entries_byte_for_byte(tmp_path, extra):
    path = tmp_path / ".gemini/settings.json"
    path.parent.mkdir()
    path.write_text(
        json.dumps(
            {
                "mcpServers": {
                    "stackos": {
                        "command": "stackos",
                        "args": ["mcp-bridge", "--runtime", "gemini-cli"],
                        **extra,
                    }
                }
            }
        )
    )
    before = path.read_bytes()
    assert remove_owned_registration(tmp_path) is None and path.read_bytes() == before


def test_terminal_response_text_requires_one_clean_matching_success():
    def text(change=lambda events: None, **options):
        events = documented_stream(**options)
        change(events)
        return native.extract_terminal_response_text("\n".join(json.dumps(e) for e in events))

    expected = '{"summary":"untrusted assistant text"}'
    assert text() == expected
    assert text(structured=False) == expected
    assert text(status="CANCELLED") is None
    terminal_faults = (
        {"conversation_id": "another-conversation"},
        {"conversation_id": None},
        {"error": "late failure"},
        {"error": ""},
        {"response": ""},
    )
    for fault in terminal_faults:
        assert text(lambda events, fault=fault: events[-1]["result"].update(fault)) is None
    assert text(lambda events: events.append(events[-1])) is None
    assert native.extract_terminal_response_text('{"verdict": "PASS"}') is None
    assert native.extract_terminal_response_text("") is None


def test_raw_output_reaches_the_caller_without_changing_the_result(tmp_path, monkeypatch):
    events = documented_stream(structured=False)
    events[0]["init"]["cwd"] = str(tmp_path.resolve())
    output = "\n".join(json.dumps(event) for event in events)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, output, ""),
    )
    result = execute_json_agent(
        [sys.executable],
        tmp_path,
        "prompt",
        SCHEMA,
        "Antigravity",
        native.decode_result,
        {},
    )
    assert result.result is None and result.error == native.MISSING_STRUCTURED_OUTPUT
    assert result.raw_text == output
    assert output not in repr(result)
