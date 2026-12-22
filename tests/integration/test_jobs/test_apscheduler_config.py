"""Check daemon scheduler executors, job stores and defaults (audit MAJOR-23)."""

from __future__ import annotations

from apscheduler.executors.asyncio import AsyncIOExecutor
from apscheduler.executors.pool import ThreadPoolExecutor
from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.jobstores.sqlalchemy import SQLAlchemyJobStore

from stackos.config import Settings
from stackos.jobs.scheduler import build_scheduler, task_executor


def test_scheduler_has_default_and_long_executors(engine: object) -> None:
    """The runner needs async jobs plus capacity for three long jobs."""
    s = build_scheduler(Settings(), engine)  # type: ignore[arg-type]
    assert isinstance(s._executors["default"], AsyncIOExecutor)
    assert isinstance(s._executors["long"], ThreadPoolExecutor)
    assert s._executors["long"]._pool._max_workers == 3
    assert set(s._executors) == {"default", "long"}
    first = task_executor(s, 1)
    other = task_executor(s, 2)
    assert first != other
    assert task_executor(s, 1) == first
    assert s._executors[first] is not s._executors[other]
    assert isinstance(s._executors[first], ThreadPoolExecutor)
    assert s._executors[first]._pool._max_workers == 32


def test_scheduler_has_sqlalchemy_default_jobstore_and_memory(engine: object) -> None:
    """Scheduled run jobs persist via SQLAlchemyJobStore; closures use MemoryJobStore."""
    s = build_scheduler(Settings(), engine)  # type: ignore[arg-type]
    assert isinstance(s._jobstores["default"], SQLAlchemyJobStore)
    assert isinstance(s._jobstores["memory"], MemoryJobStore)


def test_scheduler_job_defaults_match_plan(engine: object) -> None:
    """``coalesce=True``, ``max_instances=1``, ``misfire_grace_time=3600``."""
    s = build_scheduler(Settings(), engine)  # type: ignore[arg-type]
    defaults = s._job_defaults
    assert defaults["coalesce"] is True
    assert defaults["max_instances"] == 1
    assert defaults["misfire_grace_time"] == 3600


def test_scheduler_timezone_is_utc(engine: object) -> None:
    """Scheduler global timezone is UTC; per-job timezones live in CronTrigger."""
    s = build_scheduler(Settings(), engine)  # type: ignore[arg-type]
    assert str(s.timezone) == "UTC"


def test_bare_scheduler_recovers_on_sqlite_owner_before_immediate_shutdown():
    import asyncio
    from threading import get_ident

    from apscheduler.events import EVENT_SCHEDULER_SHUTDOWN
    from sqlalchemy import create_engine, event

    engine = create_engine("sqlite://")
    reads = []

    @event.listens_for(engine, "before_cursor_execute")
    def record(_conn, _cursor, statement, *_args):
        if "tracker_tasks" in statement:
            reads.append(get_ident())

    async def run():
        scheduler = build_scheduler(Settings(), engine)
        stopped = asyncio.Event()
        scheduler.add_listener(lambda _: stopped.set(), EVENT_SCHEDULER_SHUTDOWN)
        scheduler.start(paused=True)
        try:
            assert reads == [get_ident()]
        finally:
            scheduler.shutdown(wait=False)
            await asyncio.wait_for(stopped.wait(), 5)

    asyncio.run(run())


def test_delivery_shutdown_joins_worker_before_scheduler_teardown(tmp_path, monkeypatch):
    import asyncio
    from threading import Event

    from stackos import task_delivery
    from stackos.db.connection import make_engine

    engine = make_engine(tmp_path / "scheduler.sqlite")
    with engine.begin() as conn:
        # This embedded scheduler has tracker tables but no upgrade support.
        conn.exec_driver_sql("CREATE TABLE tracker_tasks (metadata_json JSON)")
    entered, release = Event(), Event()
    passes = []

    def drain(**kwargs):
        passes.append(1)
        entered.set()
        assert release.wait(5)

    monkeypatch.setattr(task_delivery, "drain_delivery", drain)

    async def run():
        scheduler = build_scheduler(Settings(), engine, background_delivery=True)
        scheduler.start()
        try:
            await scheduler.task_delivery_startup
            await asyncio.to_thread(scheduler.task_delivery_drain)
            assert await asyncio.to_thread(entered.wait, 5)
            scheduler.task_delivery_drain()
            closing = asyncio.create_task(scheduler.task_delivery_stop())
            await asyncio.sleep(0)
            assert not closing.done()
            release.set()
            await closing
            scheduler.task_delivery_drain()
            await asyncio.sleep(0)
            assert passes == [1]
        finally:
            release.set()
            await scheduler.task_delivery_stop()
            scheduler.shutdown(wait=True)
            await asyncio.sleep(0)

    asyncio.run(run())


def test_tracker_start_offloads_only_for_managed_workers(tmp_path, monkeypatch):
    import asyncio
    from threading import get_ident

    from sqlmodel import Session, create_engine

    from stackos import task_delivery
    from stackos.mcp.context import MCPContext
    from stackos.operations.tracker.schemas import TrackerStartDeliveryInput
    from stackos.operations.tracker.write_handlers import tracker_start_delivery

    def start(*, session_factory, **kwargs):
        with session_factory() as session:
            session.connection().exec_driver_sql("SELECT * FROM marker")
        return {"thread": get_ident()}

    monkeypatch.setattr(task_delivery, "start_delivery", start)
    request = TrackerStartDeliveryInput(project_id=1, task_key="inert", project_dir=str(tmp_path))

    async def run(background):
        engine = create_engine(f"sqlite:///{tmp_path}/file.db" if background else "sqlite://")
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE marker (value INTEGER)")
        scheduler = build_scheduler(Settings(), engine, background_delivery=background)
        scheduler.start(paused=True)
        try:
            if background:
                await scheduler.task_delivery_startup
            with Session(engine) as session:
                ctx = MCPContext(
                    request_id="test",
                    project_id=1,
                    session=session,
                    extras={"scheduler": scheduler, "session_factory": lambda: Session(engine)},
                )
                result = await tracker_start_delivery(request, ctx, None)
                assert (result.data["thread"] != get_ident()) == background
        finally:
            if background:
                await scheduler.task_delivery_stop()
            scheduler.shutdown(wait=True)
            await asyncio.sleep(0)

    asyncio.run(run(False))
    asyncio.run(run(True))
