"""Orphan-runs reaper job (audit BLOCKER-13).

Every 5 minutes and at daemon startup, we sweep ``runs`` for rows whose ``status='running'``
and ``heartbeat_at`` is older than 5 minutes. Process-bound stale rows
flip to ``aborted`` with ``error='daemon-restart-orphan'`` and any live
child runs cascade-abort. Live started run plans are durable workflow
state, so the sweep preserves them and their last audit heartbeat.
Maintenance does not establish fresh workflow activity or worker liveness.

APScheduler invokes this wrapper. ``RunRepository.reap_stale`` owns the
transition and the exceptions for durable run plans.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from sqlalchemy.engine import Engine
from sqlmodel import Session

from stackos.logging import get_logger

if TYPE_CHECKING:
    pass

DEFAULT_STALE_AFTER_SECONDS = 300

_log = get_logger(__name__)


def __getattr__(name: str) -> Any:
    if name == "RunRepository":
        from stackos.repositories.runs import RunRepository

        globals()[name] = RunRepository
        return RunRepository
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _sym(name: str) -> Any:
    return getattr(sys.modules[__name__], name)


async def reap_orphaned_runs(
    *,
    session_factory: Callable[[], Session],
    stale_after_seconds: int = DEFAULT_STALE_AFTER_SECONDS,
) -> dict[str, int]:
    """Scan + reap stale runs.

    Returns ``{"reaped": <int>}`` so tests + ops dashboards can surface
    the count. Wraps ``RunRepository.reap_stale`` in a fresh session so
    each job firing has its own transaction boundary.
    """
    with session_factory() as session:
        repo = _sym("RunRepository")(session)
        reaped = repo.reap_stale(stale_after_seconds=stale_after_seconds)
    if reaped:
        _log.info("jobs.reaper.reaped_orphans", count=reaped)
    return {"reaped": reaped}


def make_session_factory(engine: Engine) -> Callable[[], Session]:
    """Return a no-arg callable that opens a fresh session.

    APScheduler can't pickle a ``Session`` so we close over the engine
    instead and open one lazily inside the job body.
    """

    def _factory() -> Session:
        return Session(engine)

    return _factory


__all__ = [
    "DEFAULT_STALE_AFTER_SECONDS",
    "make_session_factory",
    "reap_orphaned_runs",
]
