"""The computer consumer uses the existing native host, never a server runner."""

import json
from dataclasses import asdict

import pytest

from stackos.host_mcp import service as hosts
from stackos.host_mcp.result import AgentRunResult
from stackos.local_runtime.connection import LocalBinding, LocalConnectionStore
from stackos.local_runtime.exchange import InvocationCommand, NativeLaunch
from stackos.local_runtime.native import NativeAgentRunner
from stackos.local_runtime.worker import OutboundWorker


@pytest.fixture
def local(tmp_path, monkeypatch):
    root = tmp_path / "chosen"
    root.mkdir()
    stat = root.stat()
    binding = LocalBinding(
        server_url="http://127.0.0.1:19810",
        environment_id="native-test",
        user_id="owner",
        project_id=1,
        connection_id="computer",
        credential="synthetic",
        root=str(root),
        root_device=stat.st_dev,
        root_inode=stat.st_ino,
    )
    store = LocalConnectionStore(tmp_path / "state")
    with store.reserve() as stream:
        stream.write(json.dumps(binding.model_dump(mode="json") | {"credential": "synthetic"}))
    observed = []
    monkeypatch.setattr(
        "stackos.local_runtime.native.check_codex_source",
        lambda *args, **kwargs: observed.append(kwargs) or {"candidate": {}},
    )
    return root, store, observed


def command(**launch):
    return InvocationCommand(
        invocation_id="exact-invocation",
        state="launch",
        needs_attention=False,
        scope=hosts.AgentExecutionScope(1, "task", "ticket", "delivery", 2, "delivery"),
        host_key="codex",
        model="selected-model",
        launch=NativeLaunch(
            instructions="current instructions",
            prompt="current prompt",
            output_schema={"type": "object"},
            **launch,
        ),
    ).model_dump()


@pytest.mark.parametrize("request_id", [None, 31])
def test_native_runner_forwards_selection_scope_and_exact_resume(local, monkeypatch, request_id):
    root, store, observed = local
    reference = {"path": "/local/routes.toml", "sha256": "a" * 64}
    calls = []
    expected = AgentRunResult(
        0, thread_id="exact-session", result={"status": "success"}, usage={"status": "measured"}
    )
    monkeypatch.setattr(
        hosts, "run_agent", lambda *args, **kwargs: calls.append((args, kwargs)) or expected
    )
    run = NativeAgentRunner(store, mcp_config_ref=reference)
    selected = command(
        resume_thread_id="exact-session",
        provider="selected-provider",
        model_reasoning_effort="high",
        native_settings={"model_reasoning_effort": "high"},
    )
    if request_id is not None:
        selected["scope"] = asdict(
            hosts.AgentExecutionScope(
                project_id=1, request_id=request_id, agent="project-main", attempt=1
            )
        )
    assert (
        run(
            selected,
            root,
            store.load(),
        )
        == expected
    )
    args, kwargs = calls[0]
    assert args == ("codex", root, "current instructions", "current prompt", {"type": "object"})
    assert kwargs["model"] == "selected-model" and kwargs["provider"] == "selected-provider"
    assert kwargs["resume_thread_id"] == "exact-session"
    assert kwargs["mcp_config_ref"] == reference
    assert kwargs["model_reasoning_effort"] == "high"
    assert kwargs["native_settings"] == {"model_reasoning_effort": "high"}
    expected_scope = selected["scope"] | (
        {"request_id": None, "remote_invocation_id": selected["invocation_id"]}
        if request_id is not None
        else {}
    )
    assert asdict(kwargs["execution_scope"]) == expected_scope
    assert observed[0]["mcp_config_ref"] == reference


@pytest.mark.parametrize("change", ["folder", "project", "binding", "host", "source"])
def test_invalid_local_identity_never_enters_host(local, monkeypatch, change):
    root, store, _ = local
    request = command()
    if change == "folder":
        root = root.parent
    elif change == "project":
        request["scope"]["project_id"] = 2
    elif change == "binding":
        store.path.unlink()
    elif change == "host":
        request["host_key"] = "unsupported"
    else:

        def refuse(*args, **kwargs):
            raise ValueError("source drift")

        monkeypatch.setattr("stackos.local_runtime.native.check_codex_source", refuse)
    monkeypatch.setattr(hosts, "run_agent", lambda *a, **kw: pytest.fail("must not launch"))
    with pytest.raises(ValueError):
        NativeAgentRunner(store)(request, root, store.load())


def test_server_cannot_spawn_a_native_host(monkeypatch, tmp_path):
    from types import SimpleNamespace

    monkeypatch.setattr(
        "stackos.config.get_settings", lambda: SimpleNamespace(process_role="server")
    )
    monkeypatch.setattr(
        hosts, "_definition_by_key", lambda *_: pytest.fail("server must not discover/spawn hosts")
    )
    result = hosts.run_agent("codex", tmp_path, "instructions", "prompt", {})
    assert not result.ok and "connected computer" in result.error


def test_returned_candidate_is_checked_locally_and_failure_keeps_native_usage(local, monkeypatch):
    from stackos.repositories.base import ValidationError

    root, store, observed = local
    candidate = {"base_commit_sha": "a" * 40, "commit_sha": "b" * 40}
    expected = AgentRunResult(
        0,
        thread_id="delivery-session",
        result={"status": "success", "outputs": json.dumps({"commit_sha": "c" * 40})},
        usage={"status": "measured", "snapshot": {"total": 123}},
    )
    monkeypatch.setattr(hosts, "run_agent", lambda *a, **kw: expected)
    checks = []

    def refuse(*args):
        checks.append(args)
        raise ValidationError("dirty or wrong candidate")

    monkeypatch.setattr("stackos.local_runtime.native._candidate_commit", refuse)
    result = NativeAgentRunner(store)(command(candidate=candidate), root, store.load())
    assert observed[0]["candidate"] == candidate
    assert checks == [(str(root), "c" * 40, "a" * 40)]
    assert not result.ok and result.result is None
    assert result.thread_id == expected.thread_id and result.usage == expected.usage


def test_runtime_consumer_uses_local_routes_and_stops_on_uncertainty(local, monkeypatch):
    from threading import Event, Thread
    from types import SimpleNamespace

    from stackos.local_runtime.service import consume_invocations

    _root, store, _ = local
    selected = SimpleNamespace(
        state_dir=store.path.parent,
        environment_id="native-test",
        server_url="http://127.0.0.1:19810",
        native_mcp_config_ref={"local": "reference"},
    )
    calls = []
    polled = Event()

    class Consumer:
        def __init__(self, client, chosen_store, runner, *, binding):
            assert chosen_store.path == store.path
            assert runner.mcp_config_ref == selected.native_mcp_config_ref
            assert runner.launch_allowed()

        def exchange_once(self):
            calls.append("poll")
            polled.set()
            raise ValueError("uncertain; attention required")

    monkeypatch.setattr("stackos.local_runtime.service.OutboundWorker", Consumer)
    stop = Event()
    thread = Thread(target=consume_invocations, args=(selected, stop))
    thread.start()
    try:
        assert polled.wait(3)
        assert thread.is_alive()  # Supervisor remains available for siblings.
        assert not stop.wait(1.1)
    finally:
        stop.set()
        thread.join(3)
    assert not thread.is_alive()
    assert calls == ["poll"]  # No second poll, launch, signal or retry.


@pytest.mark.parametrize("unavailable", ["transport", 502, 503, 504])
def test_runtime_consumer_retains_worker_on_temporary_transport_loss(
    local, monkeypatch, unavailable
):
    from threading import Event
    from types import SimpleNamespace

    import httpx

    from stackos.local_runtime.connection import UpstreamUnavailable
    from stackos.local_runtime.service import consume_invocations

    _, store, _ = local
    selected = SimpleNamespace(
        state_dir=store.path.parent,
        environment_id="native-test",
        server_url="http://127.0.0.1:19810",
        native_mcp_config_ref=None,
    )
    stop = Event()
    instances = []

    class Consumer:
        def __init__(self, *args, **kwargs):
            self.calls = 0
            instances.append(self)

        def exchange_once(self):
            self.calls += 1
            if self.calls == 1:
                if unavailable == "transport":
                    raise httpx.ReadError("temporary loss with retained report")
                raise UpstreamUnavailable("temporary upstream availability loss")
            stop.set()

    monkeypatch.setattr("stackos.local_runtime.service.OutboundWorker", Consumer)
    consume_invocations(selected, stop)
    assert len(instances) == 1 and instances[0].calls == 2


def test_multi_binding_add_while_active_and_isolate_failure(local, monkeypatch):
    from pathlib import Path
    from threading import Event, Thread
    from types import SimpleNamespace

    from pydantic import SecretStr

    from stackos.local_runtime import service
    from stackos.local_runtime import worker as transport

    root, store, _ = local
    a = store.load()
    folder = root.parent / "b"
    folder.mkdir()
    info = folder.stat()
    b = a.model_copy(
        update={
            "project_id": 2,
            "connection_id": "b",
            "credential": SecretStr("b-secret"),
            "root": str(folder),
            "root_device": info.st_dev,
            "root_inode": info.st_ino,
        }
    )
    selected = SimpleNamespace(
        state_dir=store.path.parent,
        environment_id=a.environment_id,
        server_url=a.server_url,
        native_mcp_config_ref=None,
    )
    entered, release, completed = Event(), Event(), Event()
    stop = Event()
    reports, launches, runners, offered = [], [], [], set()

    class Runner:
        def __init__(self, *args, **kwargs):
            runners.append(self)

        def __call__(self, request, folder, binding):
            launches.append((self, request, folder, binding))
            if binding == a:
                entered.set()
                assert release.wait(8)
            return AgentRunResult(
                0,
                thread_id="session-" + binding.connection_id,
                result={"status": "success"},
                usage={"input_tokens": binding.project_id},
            )

    def call(client, origin, name, args, credential=None):
        identity = args["connection_id"]
        bound = a if identity == a.connection_id else b
        assert credential == bound.credential
        assert args["project_id"] == bound.project_id
        if name == "report":
            reports.append((bound, args["report"]))
            if bound == b:
                completed.set()
            return {
                "invocation_id": args["report"]["invocation_id"],
                "state": args["report"]["state"],
            }
        if "invocation_id" in args:
            return {"invocation_id": args["invocation_id"], "state": "running"}
        if identity in offered:
            return {"state": "idle"}
        offered.add(identity)
        request = command(resume_thread_id="session-" + identity)
        request["invocation_id"] = "invocation-" + identity
        request["scope"]["project_id"] = bound.project_id
        return request

    monkeypatch.setattr(service, "NativeAgentRunner", Runner)
    monkeypatch.setattr(transport, "check_connection", lambda *_: None)
    monkeypatch.setattr(transport, "_call", call)
    thread = Thread(target=service.consume_invocations, args=(selected, stop))
    thread.start()
    try:
        assert entered.wait(3)
        original_runner = launches[0][0]
        with store.mutation():
            store.replace([a, b])
        assert completed.wait(4)  # B causally completes before A is released.
        assert not release.is_set()
        assert len(runners) == 2
        assert launches[0][0] is original_runner
        assert launches[0][3] == a and launches[1][3] == b
        assert launches[0][2] == Path(a.root) and launches[1][2] == Path(b.root)
        assert reports[0][0] == b
        assert reports[0][1]["outcome"]["thread_id"] == "session-b"
        release.set()
        for _ in range(50):
            if len(reports) == 2:
                break
            stop.wait(0.02)
        assert reports[1][0] == a
        assert reports[1][1]["outcome"]["thread_id"] == "session-" + a.connection_id
        with store.mutation():
            store.replace([b])
        assert not stop.wait(1.1)
        assert len(runners) == 2  # No recreation of retired A.
    finally:
        release.set()
        stop.set()
        thread.join(4)
    assert not thread.is_alive()


@pytest.mark.parametrize("unavailable", ["transport", 502, 503, 504])
def test_pending_report_requires_current_authorization_after_outage(local, unavailable):
    import httpx

    from stackos.local_runtime.connection import UpstreamUnavailable
    from stackos.local_runtime.exchange import InvocationReport

    _, store, _ = local
    binding = store.load()
    phase = "outage"
    calls = []

    def respond(request):
        assert request.headers["Authorization"] == "Bearer " + binding.credential.get_secret_value()
        identity = json.loads(request.content)["arguments"]
        assert (identity["project_id"], identity["connection_id"]) == (
            binding.project_id,
            binding.connection_id,
        )
        name = request.url.path.split("localRuntime.")[1].split("/")[0]
        calls.append(name)
        if name == "status":
            if phase == "outage":
                if unavailable == "transport":
                    raise httpx.ReadTimeout("synthetic timeout")
                return httpx.Response(unavailable)
            if phase == "revoked":
                return httpx.Response(403)
            return httpx.Response(
                200,
                json={
                    key: getattr(binding, key)
                    for key in (
                        "server_url",
                        "environment_id",
                        "user_id",
                        "project_id",
                        "connection_id",
                    )
                }
                | {"status": "authorized"},
            )
        assert name == "report"  # A pending result is never repolled or relaunched.
        if phase == "report-loss":
            if unavailable == "transport":
                raise httpx.ReadTimeout("synthetic lost report response")
            return httpx.Response(unavailable)
        return httpx.Response(200, json={"invocation_id": "pending", "state": "unknown"})

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        worker = OutboundWorker(client, store, lambda *_: pytest.fail("no native launch"))
        report = InvocationReport(invocation_id="pending", attempt=2, state="unknown")
        worker._report = report
        with pytest.raises((httpx.TransportError, UpstreamUnavailable)):
            worker.exchange_once()
        assert calls == ["status"] and worker._report is report
        phase = "revoked"
        with pytest.raises(ValueError):
            worker.exchange_once()
        assert calls == ["status", "status"] and worker._report is report
        # A pending report must remain A after a sibling appears in the store.
        from pathlib import Path

        from pydantic import SecretStr

        folder = Path(binding.root).parent / "b"
        folder.mkdir()
        info = folder.stat()
        b = binding.model_copy(
            update={
                "project_id": 2,
                "connection_id": "b",
                "root": str(folder),
                "root_device": info.st_dev,
                "root_inode": info.st_ino,
                "credential": SecretStr("b-secret"),
            }
        )
        with store.mutation():
            store.replace([binding, b])
        phase = "report-loss"
        with pytest.raises((httpx.TransportError, UpstreamUnavailable)):
            worker.exchange_once()
        assert calls == ["status", "status", "status", "report"]
        assert worker._report is report
        phase = "online"
        worker.exchange_once()
        assert calls == ["status", "status", "status", "report", "status", "report"]


@pytest.mark.parametrize("unavailable", ["transport", 502, 503, 504])
def test_presence_retries_only_temporary_loss_then_refuses_revocation(local, unavailable):
    import httpx

    _, store, _ = local
    calls = []

    def respond(request):
        assert request.url.path.endswith("localRuntime.poll/call")
        calls.append("poll")
        if len(calls) == 1:
            if unavailable == "transport":
                raise httpx.ReadTimeout("synthetic presence loss")
            return httpx.Response(unavailable)
        assert len(calls) == 2
        return httpx.Response(403)

    class Active:
        def wait(self, _timeout):
            return False

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        worker = OutboundWorker(client, store, lambda *_: pytest.fail("no new launch"))
        binding = store.load()
        worker._presence(
            binding,
            {"project_id": binding.project_id, "connection_id": binding.connection_id},
            "pending",
            Active(),
        )
        assert calls == ["poll", "poll"]


@pytest.mark.parametrize("returned_id", [None, "", "replacement-session"])
def test_unknown_or_replacement_session_cannot_be_a_success(local, monkeypatch, returned_id):
    root, store, _ = local
    calls = []

    def run(*args, **kwargs):
        calls.append(kwargs["resume_thread_id"])
        return AgentRunResult(0, thread_id=returned_id, result={"status": "success"})

    monkeypatch.setattr(hosts, "run_agent", run)
    result = NativeAgentRunner(store)(command(resume_thread_id="exact-session"), root, store.load())
    assert not result.ok and result.result is None
    assert calls == ["exact-session"]


def test_returned_candidate_is_canonicalized_without_changing_other_outputs(local, monkeypatch):
    root, store, _ = local
    monkeypatch.setattr(
        hosts,
        "run_agent",
        lambda *a, **kw: AgentRunResult(
            0,
            thread_id="session",
            result={
                "status": "success",
                "outputs": json.dumps({"commit_sha": "abcdef0", "domain": 3}),
            },
        ),
    )
    monkeypatch.setattr("stackos.local_runtime.native._candidate_commit", lambda *a: "a" * 40)
    result = NativeAgentRunner(store)(command(), root, store.load())
    assert result.ok and json.loads(result.result["outputs"]) == {
        "commit_sha": "a" * 40,
        "domain": 3,
    }


def replace_binding(store, binding, change):
    """Change a real private record without involving live connection state."""
    if change == "disconnect":
        store.path.unlink()
        return
    value = binding.model_dump(mode="json")
    value[change] = (
        2
        if change == "project_id"
        else binding.root_inode + 1
        if change == "root_inode"
        else "http://127.0.0.1:19812"
        if change == "server_url"
        else "replacement"
    )
    value["credential"] = (
        "replacement" if change == "credential" else binding.credential.get_secret_value()
    )
    store.path.write_text(json.dumps(value))


@pytest.mark.parametrize("stage", ["poll", "discovery"])
@pytest.mark.parametrize(
    "change",
    [
        "disconnect",
        "connection_id",
        "user_id",
        "environment_id",
        "server_url",
        "credential",
        "project_id",
        "root_inode",
    ],
)
def test_worker_pins_authenticated_binding_through_discovery(local, monkeypatch, stage, change):
    import httpx

    _root, store, _ = local
    admitted = store.load()
    reports = []

    def respond(request):
        if "localRuntime.status" in request.url.path:
            return httpx.Response(
                200,
                json={
                    key: getattr(admitted, key)
                    for key in (
                        "server_url",
                        "environment_id",
                        "user_id",
                        "project_id",
                        "connection_id",
                    )
                }
                | {"status": "authorized"},
            )
        if "localRuntime.poll" in request.url.path:
            if stage == "poll":
                replace_binding(store, admitted, change)
            return httpx.Response(200, json=command())
        report = json.loads(request.content)["arguments"]["report"]
        reports.append(report)
        return httpx.Response(
            200, json={"invocation_id": report["invocation_id"], "state": report["state"]}
        )

    def discover(*args, **kwargs):
        if stage == "discovery":
            replace_binding(store, admitted, change)

    launches = []
    monkeypatch.setattr("stackos.local_runtime.native.check_codex_source", discover)
    monkeypatch.setattr(
        hosts,
        "run_agent",
        lambda *a, **kw: (
            launches.append(a)
            or AgentRunResult(0, thread_id="session", result={"status": "success"})
        ),
    )
    with (
        httpx.Client(transport=httpx.MockTransport(respond)) as client,
        pytest.raises(ValueError),
    ):
        OutboundWorker(client, store, NativeAgentRunner(store)).exchange_once()
    assert launches == []
    assert reports[-1]["state"] == "unknown" and reports[-1]["outcome"] is None


@pytest.mark.parametrize("stage", ["registration", "spawn", "shutdown"])
def test_binding_fence_reaches_existing_host_registration_and_process_owner(
    local, monkeypatch, stage
):
    from types import SimpleNamespace

    from stackos.host_mcp.agent_execution import InvocationCancelled

    root, store, _ = local
    admitted = store.load()
    request = command()
    request["model"] = None
    adapters = []

    def adapter(*args, process_control, **kwargs):
        adapters.append(True)
        replace_binding(store, admitted, "credential")
        with pytest.raises(InvocationCancelled):
            process_control.spawn(["must-not-spawn"])
        return AgentRunResult(None, error="binding fence prevented launch")

    def definition(*args):
        if stage == "registration":
            replace_binding(store, admitted, "connection_id")
        return SimpleNamespace(run_agent=adapter, native_models=False)

    monkeypatch.setattr(hosts, "agent_selection_error", lambda *a, **kw: None)
    monkeypatch.setattr(hosts, "_definition_by_key", definition)
    monkeypatch.setattr(
        "subprocess.Popen", lambda *a, **kw: pytest.fail("native spawn must be fenced")
    )
    result = NativeAgentRunner(store, launch_allowed=lambda: stage != "shutdown")(
        request, root, admitted
    )
    assert not result.ok
    assert len(adapters) == (1 if stage == "spawn" else 0)
