"""APScheduler configuration for the daemon.

The scheduler is built once at daemon startup and held on
``app.state.scheduler``. Job sources:

1. **Background ops jobs** — the runs reaper is registered explicitly in
   the lifespan hook.
2. **Future project automations** — each admitted occurrence creates one
   request-owned native main-agent thread. The agent may explicitly create an
   applicable run plan through ordinary tools and approvals.

The two jobstore tables are deliberately distinct:

- ``apscheduler_jobs`` — the SDK's own pickle-blob persistence, managed
  end-to-end by SQLAlchemyJobStore. Schema is *not* tracked by Alembic;
  the SDK creates it idempotently on first use. We never query this
  table from application code.
- ``scheduled_jobs`` — operator-facing per-project goal, optional workflow and
  cron configuration. Its runtime owns future-only request admission, while
  request/native owners retain admitted execution and history.

Per audit MAJOR-23 the executor map is:

- ``default`` — ``AsyncIOExecutor`` for short jobs.
- ``long`` — ``ThreadPoolExecutor(max_workers=3)`` for genuinely
  blocking calls, including encrypted backups.
- ``task-delivery:<project_id>`` — lazily registered project pools of 32 workers.
  The shared task/setup admission owner applies each persisted 1..32 project
  limit before scheduling. Limit changes never replace or resize these pools.

Job defaults:

- ``coalesce=True`` so a daemon that was offline for a week
  collapses missed cron firings into one.
- ``max_instances=1`` per ``job_id`` — APScheduler refuses to start a
  second instance while one is in-flight.
- ``misfire_grace_time=3600`` (1 h) — the daemon will still fire a job
  that drifted up to an hour from its scheduled time.

Timezone is ``UTC`` for the scheduler globally.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from apscheduler.events import EVENT_JOB_MISSED, EVENT_SCHEDULER_STARTED
from apscheduler.executors.asyncio import AsyncIOExecutor
from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.schedulers.base import BaseScheduler
from sqlalchemy.engine import Engine
from sqlmodel import Session

from stackos.config import Settings
from stackos.task_capacity import MAX_TASK_CAPACITY

# Stable job_id prefixes so operators and tests can find / cancel jobs by
# predictable ids.
RUNNER_JOB_PREFIX = "run-"
RUNS_REAPER_JOB_ID = "background-runs-reaper"

# Misfire grace times — kept here so all jobs read the same numbers.
JOB_DEFAULT_MISFIRE_GRACE_SECONDS = 3600  # 1h — generous default
REAPER_MISFIRE_GRACE_SECONDS = 600  # 10 min — reaper should run promptly
RUNNER_MISFIRE_GRACE_SECONDS = 7200  # 2h


def task_executor(scheduler: BaseScheduler, project_id: int) -> str:
    """Reuse APScheduler's executor owner without an aggregate project ceiling."""
    alias = f"task-delivery:{project_id}"
    # Use the scheduler's own registry lock for concurrent task/setup drains.
    # add_executor starts a new pool when the scheduler is already running;
    # scheduler shutdown owns its retirement along with every other executor.
    with scheduler._executors_lock:
        if alias not in scheduler._executors:
            scheduler.add_executor(ThreadPoolExecutor(max_workers=MAX_TASK_CAPACITY), alias=alias)
    return alias


def build_scheduler(
    settings: Settings, engine: Engine, *, background_delivery: bool = False
) -> AsyncIOScheduler:
    """Return an ``AsyncIOScheduler`` wired against the daemon's engine.

    The daemon opts into background delivery and joins it before shutdown.
    Bare schedulers can use thread-local SQLite and dispose the job store
    immediately after start, so their recovery stays on the owning thread.

    ``tests/integration/test_jobs/test_apscheduler_config.py`` pins the
    executor, job store and job defaults (audit MAJOR-23).
    """
    _ = settings
    executors: dict[str, Any] = {
        "default": AsyncIOExecutor(),
        "long": ThreadPoolExecutor(max_workers=3),
    }
    jobstores: dict[str, Any] = {
        # Kept available for simple picklable jobs.
        "default": SQLAlchemyJobStore(
            engine=engine,
            tablename="apscheduler_jobs",
        ),
        # Ops jobs rely on closures over the daemon-local engine/session
        # factory and therefore cannot be pickled into the SQL store. They
        # live in memory and the lifespan re-registers them on every boot.
        "memory": MemoryJobStore(),
    }
    job_defaults: dict[str, Any] = {
        "coalesce": True,
        "max_instances": 1,
        "misfire_grace_time": JOB_DEFAULT_MISFIRE_GRACE_SECONDS,
    }
    scheduler = AsyncIOScheduler(
        executors=executors,
        jobstores=jobstores,
        job_defaults=job_defaults,
        timezone="UTC",
    )

    def recover() -> None:
        with Session(engine) as session:
            conn = session.connection()
            tables = conn.exec_driver_sql(
                "SELECT COUNT(*) FROM sqlite_master WHERE type='table' "
                "AND name IN ('tracker_tasks', 'managed_upgrades')"
            ).scalar_one()
            has_delivery = (
                tables == 2
                # continue_delivery would immediately return at an active
                # upgrade fence. Avoid scanning task JSON and importing the
                # delivery runtime on this path. The writer rechecks the fence.
                and conn.exec_driver_sql("SELECT 1 FROM managed_upgrades WHERE active = 1").first()
                is None
                and conn.exec_driver_sql(
                    "SELECT 1 FROM tracker_tasks "
                    "WHERE json_extract(metadata_json, '$.delivery') IS NOT NULL LIMIT 1"
                ).first()
                is not None
            )
        if not has_delivery:
            return
        from stackos.task_delivery import continue_delivery

        continue_delivery(session_factory=lambda: Session(engine), scheduler=scheduler)

    def drain() -> None:
        from stackos.task_delivery import drain_delivery

        drain_delivery(session_factory=lambda: Session(engine), scheduler=scheduler)

    # Only the event loop updates these flags. A callback retiring while a
    # drain is in progress requests another pass, even if the worker has
    # already inspected the last slot. The database remains the only queue.
    worker: asyncio.Task[None] | None = None
    requested = False
    closing = False

    async def drain_requested() -> None:
        nonlocal requested
        while requested and not closing and scheduler.running:
            requested = False
            try:
                await asyncio.to_thread(drain)
            except Exception:
                logging.getLogger(__name__).exception("Queued task registration failed")

    def request_on_loop() -> None:
        nonlocal worker, requested
        if closing or not scheduler.running:
            return
        requested = True
        if worker is None or worker.done():
            worker = asyncio.create_task(drain_requested())

    def started(_event: Any) -> None:
        loop = asyncio.get_running_loop()
        scheduler.task_delivery_started = True
        if not background_delivery:
            scheduler.task_delivery_drain = lambda: loop.call_soon_threadsafe(drain)
            recover()
            return
        scheduler.task_delivery_drain = lambda: loop.call_soon_threadsafe(request_on_loop)
        scheduler.task_delivery_startup = loop.run_in_executor(None, recover)

    async def stop_delivery() -> None:
        nonlocal closing
        closing = True
        # Avoid racing add_job with shutdown, which waits for callbacks
        # while holding the scheduler's executor and job store locks.
        await asyncio.gather(scheduler.task_delivery_startup, return_exceptions=True)
        if worker is not None:
            await asyncio.shield(worker)

    if background_delivery:
        scheduler.task_delivery_stop = stop_delivery
    scheduler.add_listener(started, EVENT_SCHEDULER_STARTED)

    def _on_job_missed(event: Any) -> None:
        if not str(getattr(event, "job_id", "")).startswith("task-delivery:"):
            return
        from stackos.task_delivery import missed_delivery_job

        missed_delivery_job(event, session_factory=lambda: Session(engine), scheduler=scheduler)

    scheduler.add_listener(
        _on_job_missed,
        EVENT_JOB_MISSED,
    )
    return scheduler


__all__ = [
    "JOB_DEFAULT_MISFIRE_GRACE_SECONDS",
    "REAPER_MISFIRE_GRACE_SECONDS",
    "RUNNER_JOB_PREFIX",
    "RUNNER_MISFIRE_GRACE_SECONDS",
    "RUNS_REAPER_JOB_ID",
    "build_scheduler",
]
