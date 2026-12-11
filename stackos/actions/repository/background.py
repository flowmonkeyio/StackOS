"""Process-local action lifetimes and background progress."""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Callable, Coroutine, Iterator
from contextlib import contextmanager
from threading import Lock
from typing import Any

from stackos.actions.connectors import ActionProgressCallback
from stackos.execution_context import bind_execution_context, current_execution_context
from stackos.host_mcp.agent_execution import managed_launch_lock
from stackos.logging import get_logger, request_id_var

BackgroundWorker = Callable[[ActionProgressCallback], Coroutine[Any, Any, None]]


class BackgroundActionTasks:
    """Keep background action tasks alive and expose their live progress."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._tasks: set[asyncio.Task[None]] = set()
        self._progress: dict[int, dict[str, Any]] = {}
        self._foreground: dict[int, int] = {}

    @contextmanager
    def foreground(self, project_id: int, admit: Callable[[], None]) -> Iterator[None]:
        # Foreground/transient calls have no RUNNING row. Keep their actual
        # credential/provider/output lifetime visible without persisting inputs.
        with managed_launch_lock:
            admit()
            with self._lock:
                self._foreground[project_id] = self._foreground.get(project_id, 0) + 1
        try:
            yield
        finally:
            with self._lock:
                remaining = self._foreground[project_id] - 1
                if remaining:
                    self._foreground[project_id] = remaining
                else:
                    self._foreground.pop(project_id)

    def foreground_active(self, project_id: int) -> bool:
        with self._lock:
            return self._foreground.get(project_id, 0) > 0

    def start(self, action_call_id: int, worker: BackgroundWorker) -> None:
        with self._lock:
            self._progress[action_call_id] = {"phase": "accepted"}

        def report(progress: dict[str, Any]) -> None:
            with self._lock:
                self._progress[action_call_id] = dict(progress)

        caller_ctx = current_execution_context()
        detached_ctx = caller_ctx.without_session() if caller_ctx is not None else None
        caller_request_id = request_id_var.get()
        empty_ctx = contextvars.Context()
        task: asyncio.Task[None] = empty_ctx.run(
            asyncio.create_task,
            worker(report),
            name=f"stackos-action-{action_call_id}",
        )
        with self._lock:
            self._tasks.add(task)

        def completed(done: asyncio.Task[None]) -> None:
            with self._lock:
                self._tasks.discard(done)
                self._progress.pop(action_call_id, None)
            if done.cancelled():
                return
            try:
                done.result()
            except Exception as exc:
                if detached_ctx is not None:
                    with bind_execution_context(detached_ctx):
                        get_logger("stackos.actions.background").error(
                            "action.background.failed",
                            action_call_id=action_call_id,
                            error_type=type(exc).__name__,
                        )
                elif caller_request_id is not None:
                    tok = request_id_var.set(caller_request_id)
                    try:
                        get_logger("stackos.actions.background").error(
                            "action.background.failed",
                            action_call_id=action_call_id,
                            error_type=type(exc).__name__,
                        )
                    finally:
                        request_id_var.reset(tok)
                else:
                    get_logger("stackos.actions.background").error(
                        "action.background.failed",
                        action_call_id=action_call_id,
                        error_type=type(exc).__name__,
                    )

        task.add_done_callback(completed, context=contextvars.Context())

    def progress(self, action_call_id: int) -> dict[str, Any] | None:
        with self._lock:
            progress = self._progress.get(action_call_id)
            return dict(progress) if progress is not None else None


BACKGROUND_ACTION_TASKS = BackgroundActionTasks()


__all__ = ["BACKGROUND_ACTION_TASKS", "BackgroundActionTasks"]
