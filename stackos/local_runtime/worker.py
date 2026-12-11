"""Outbound-only consumer; the existing native adapter supplies the runner."""

from __future__ import annotations

import inspect
import time
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict
from pathlib import Path
from threading import Event, Lock
from typing import Any, cast

import httpx

from stackos.execution_context import (
    ExecutionContext,
    bind_execution_context,
    spawn_context_thread,
)
from stackos.host_mcp.result import AgentRunResult
from stackos.local_runtime.connection import (
    LocalBinding,
    LocalConnectionStore,
    UpstreamUnavailable,
    _call,
    check_connection,
)
from stackos.local_runtime.exchange import (
    InvocationCommand,
    InvocationReport,
    NativeResult,
    StopOutcome,
)
from stackos.logging import get_logger
from stackos.validation_errors import is_safe_request_id

_log = get_logger("stackos.local_runtime")


class _WorkerFencedError(ValueError):
    """Internal ``ValueError`` marker indicating ``local_runtime.worker.fenced`` was logged."""

    _stackos_worker_fenced_logged = True


def _runner_accepts_on_spawned(runner: Any) -> bool:
    try:
        sig = inspect.signature(runner)
    except (TypeError, ValueError):
        return False
    params = sig.parameters
    if "on_spawned" in params:
        return True
    return any(param.kind == inspect.Parameter.VAR_KEYWORD for param in params.values())


class OutboundWorker:
    def __init__(
        self,
        client: Any,
        store: LocalConnectionStore,
        runner: Callable[[Any, Path, LocalBinding], AgentRunResult] | None = None,
        *,
        binding: LocalBinding | None = None,
    ) -> None:
        if runner is None:
            from stackos.local_runtime.native import NativeAgentRunner

            runner = NativeAgentRunner(store)
        self.client, self.store, self.runner = client, store, runner
        selected = binding or store.load()
        self.binding = selected.model_copy(deep=True) if selected is not None else None
        self._lock = Lock()
        self._last_id: str | None = None
        self._report: InvocationReport | None = None
        self._acknowledged = False
        self._stop_outcome: StopOutcome | None = None
        self._active_trace_id: str | None = None
        self._last_duration_ms: int | None = None
        self._last_failed: bool = False

    def _fence(
        self,
        binding: LocalBinding,
        message: str,
        *,
        invocation_id: str | None = None,
        attempt: int | None = None,
        state: str | None = None,
    ) -> _WorkerFencedError:
        fields: dict[str, Any] = {
            "connection_id": binding.connection_id,
            "project_id": binding.project_id,
            "error_type": "ValueError",
        }
        if invocation_id is not None:
            fields["invocation_id"] = invocation_id
        if attempt is not None:
            fields["attempt"] = attempt
        if state is not None:
            fields["state"] = state
        _log.warning("local_runtime.worker.fenced", **fields)
        return _WorkerFencedError(message)

    def exchange_once(self) -> dict[str, Any]:
        """One poll/launch/report, or report retry, without an automatic I/O loop."""
        with self._lock:
            binding = self.binding
            if binding is None:
                raise ValueError("connect this computer before polling")
            pending_trace_id = (
                self._active_trace_id
                if self._report is not None and not self._acknowledged
                else None
            )
            worker_ctx = ExecutionContext.for_system(
                purpose="outbound_worker",
                process_role="runtime",
                environment_id=binding.environment_id,
                trace_id=pending_trace_id,
                surface="worker",
                project_id=binding.project_id,
            )
            with bind_execution_context(worker_ctx):
                try:
                    return self._exchange_bound(binding, worker_ctx)
                except (httpx.TransportError, UpstreamUnavailable):
                    raise
                except (ValueError, OSError, httpx.HTTPError) as exc:
                    if not getattr(exc, "_stackos_worker_fenced_logged", False):
                        _log.warning(
                            "local_runtime.worker.fenced",
                            connection_id=binding.connection_id,
                            project_id=binding.project_id,
                            environment_id=binding.environment_id,
                            error_type=type(exc).__name__,
                        )
                        with suppress(AttributeError, TypeError):
                            cast(Any, exc)._stackos_worker_fenced_logged = True
                    raise

    def _exchange_bound(
        self, binding: LocalBinding, worker_ctx: ExecutionContext
    ) -> dict[str, Any]:
        self.store.require_binding(binding)
        check_connection(self.client, binding)
        identity = {
            "project_id": binding.project_id,
            "connection_id": binding.connection_id,
        }
        if self._report is not None and not self._acknowledged:
            return self._send_report(binding, identity)
        response = _call(self.client, binding.server_url, "poll", identity, binding.credential)
        if response.get("needs_attention"):
            raise self._fence(
                binding,
                "invocation outcome uncertain; explicit reconciliation required",
                state="needs_attention",
            )
        if response.get("state") != "launch":
            return response
        command = InvocationCommand.model_validate(response)
        if (
            command.trace_id is not None
            and is_safe_request_id(command.trace_id)
            and binding.credential.get_secret_value() not in command.trace_id
        ):
            worker_ctx = worker_ctx.with_trace_id(command.trace_id)
        with bind_execution_context(worker_ctx):
            invocation_id, scope = command.invocation_id, command.scope
            if scope.attempt is None or scope.attempt < 1:
                raise self._fence(
                    binding,
                    "an exact invocation attempt is required",
                    invocation_id=invocation_id,
                    state="invalid_attempt",
                )
            if invocation_id == self._last_id or scope.project_id != binding.project_id:
                raise self._fence(
                    binding,
                    "duplicate or foreign invocation; refusing relaunch",
                    invocation_id=invocation_id,
                    attempt=scope.attempt,
                    state="fenced_invocation",
                )
            self._last_id = invocation_id  # Fence before entering any native runner.
            self._active_trace_id = worker_ctx.trace_id
            self._acknowledged = False
            self._stop_outcome = None
            self._last_duration_ms = None
            self._last_failed = False
            self._report = InvocationReport(
                invocation_id=invocation_id, attempt=scope.attempt, state="unknown"
            )
            started: float | None = None
            try:
                root = self.store.require_binding(binding)
                prepare = getattr(self.runner, "prepare", None)
                if prepare is not None:
                    prepare(command)
                # Presence names only this invocation. An explicit matching
                # stop intent can reach only its locally registered handle.
                stop_presence = Event()
                presence = spawn_context_thread(
                    target=self._presence,
                    args=(binding, identity, invocation_id, stop_presence, worker_ctx),
                    daemon=True,
                    name="stackos-invocation-presence",
                    ctx=worker_ctx,
                )
                presence.start()
                try:
                    command_arg: InvocationCommand | dict[str, Any] = (
                        command
                        if getattr(self.runner, "accepts_invocation_command", False)
                        else command.model_dump()
                    )
                    started_logged = False

                    def _emit_started() -> None:
                        nonlocal started_logged
                        if started_logged:
                            return
                        started_logged = True
                        _log.info(
                            "local_runtime.invocation.started",
                            connection_id=binding.connection_id,
                            project_id=binding.project_id,
                            invocation_id=invocation_id,
                            attempt=scope.attempt,
                        )

                    started = time.perf_counter()
                    if _runner_accepts_on_spawned(self.runner):
                        result = cast(Any, self.runner)(
                            command_arg,
                            root,
                            binding.model_copy(deep=True),
                            on_spawned=_emit_started,
                        )
                    else:
                        result = self.runner(command_arg, root, binding.model_copy(deep=True))
                        if getattr(result, "status", None) != "fenced":
                            _emit_started()
                finally:
                    if started is not None:
                        self._last_duration_ms = int((time.perf_counter() - started) * 1000)
                    stop_presence.set()
                    presence.join(4)
                if presence.is_alive():
                    raise self._fence(
                        binding,
                        "owned stop observation has not retired",
                        invocation_id=invocation_id,
                        attempt=scope.attempt,
                        state="stop_observation_active",
                    )
                self._report = InvocationReport(
                    invocation_id=invocation_id,
                    attempt=scope.attempt,
                    state="unknown"
                    if self._stop_outcome == "unconfirmed"
                    else "stopped"
                    if self._stop_outcome
                    else "completed",
                    stop_outcome=self._stop_outcome,
                    outcome=NativeResult.model_validate(asdict(result)),
                )
            except Exception as exc:
                # No guessed process identity, signals, or second launch. Report
                # uncertainty without sending exception text or local paths.
                self._last_failed = True
                if self._stop_outcome is not None:
                    self._report = InvocationReport(
                        invocation_id=invocation_id,
                        attempt=scope.attempt,
                        state="unknown" if self._stop_outcome == "unconfirmed" else "stopped",
                        stop_outcome=self._stop_outcome,
                    )
                _log.error(
                    "local_runtime.invocation.failed",
                    connection_id=binding.connection_id,
                    project_id=binding.project_id,
                    invocation_id=invocation_id,
                    attempt=scope.attempt,
                    state=self._report.state,
                    stop_outcome=self._report.stop_outcome,
                    duration_ms=self._last_duration_ms,
                    error_type="ValueError"
                    if isinstance(exc, _WorkerFencedError)
                    else type(exc).__name__,
                )
                self._send_report(binding, identity)
                raise
            return self._send_report(binding, identity)

    def _presence(
        self,
        binding: LocalBinding,
        identity: dict[str, Any],
        invocation_id: str,
        stop: Event,
        worker_ctx: ExecutionContext | None = None,
    ) -> None:
        def _loop() -> None:
            while not stop.wait(1):
                try:
                    response = _call(
                        self.client,
                        binding.server_url,
                        "poll",
                        identity | {"invocation_id": invocation_id},
                        binding.credential,
                    )
                    if (
                        response.get("state") == "stop"
                        and response.get("invocation_id") == invocation_id
                    ):
                        command = self._report
                        if command is None or response.get("attempt") != command.attempt:
                            return
                        cancel = getattr(self.runner, "stop", None)
                        self._stop_outcome = (
                            cancel(invocation_id, command.attempt) if cancel else "unconfirmed"
                        )
                        return
                    if (
                        response.get("needs_attention")
                        or response.get("invocation_id") != invocation_id
                    ):
                        return  # Keep native work alone; the result still needs reconciliation.
                except (httpx.HTTPError, UpstreamUnavailable):
                    # Presence loss changes server observation, never native lifetime.
                    continue
                except (ValueError, OSError):
                    return

        if worker_ctx is not None:
            with bind_execution_context(worker_ctx):
                _loop()
        else:
            _loop()

    def _send_report(self, binding: LocalBinding, identity: dict[str, Any]) -> dict[str, Any]:
        assert self._report is not None
        response = _call(
            self.client,
            binding.server_url,
            "report",
            identity | {"report": self._report.model_dump()},
            binding.credential,
        )
        if (
            response.get("invocation_id") != self._report.invocation_id
            or response.get("state") != self._report.state
        ):
            raise self._fence(
                binding,
                "invocation report identity/state mismatch; reconciliation required",
                invocation_id=self._report.invocation_id,
                attempt=self._report.attempt,
                state=self._report.state,
            )
        self._acknowledged = True
        self._active_trace_id = None
        if not self._last_failed:
            _log.info(
                "local_runtime.invocation.completed",
                connection_id=binding.connection_id,
                project_id=binding.project_id,
                invocation_id=self._report.invocation_id,
                attempt=self._report.attempt,
                state=self._report.state,
                stop_outcome=self._report.stop_outcome,
                duration_ms=self._last_duration_ms,
            )
        return response
