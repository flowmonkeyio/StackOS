"""A terminal task cannot dispatch again or strand its directory after retirement."""

import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlmodel import Session

from stackos import task_delivery
from stackos.host_mcp.result import AgentRunResult
from stackos.repositories.base import ValidationError
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.tracker import TrackerRepository
from stackos.task_capacity import save_limits
from tests.helpers.native_task_routes import native_route_defaults  # noqa: F401
from tests.integration.test_repositories.test_runtime_continuation import startup
from tests.integration.test_repositories.test_task_delivery import (
    QueuedScheduler,
    generic_result,
    native_source_fixtures,  # noqa: F401
    prepared_task,
    submit,
    use_codex_native,
    workflow_task,
)


def _state(engine, project_id, key):
    with Session(engine) as db:
        task = TrackerRepository(db).get(project_id=project_id, task_key=key).tasks[0]
        delivery = task.metadata_json["delivery"]
        return task.status, delivery["status"], delivery["slot_reserved"]


def _reject(api, project_id):
    return api.post(
        "/api/v1/operations/tracker.rejectTask/call",
        json={"arguments": {"project_id": project_id, "task_key": "deliver", "reason": "Stop"}},
    )


@pytest.mark.parametrize("running", [False, True], ids=["queued", "running"])
def test_reject_task_fences_late_returns_until_callback_retires(
    api, project_id, tmp_path, monkeypatch, running
):
    engine = api.app.state.engine
    scheduler = api.app.state.scheduler
    scheduler.pause()
    with Session(engine) as db:
        prepared_task(db, project_id)
        receipt = submit(db, project_id, tmp_path, scheduler)
        job = scheduler.get_job(receipt["job_ref"], jobstore="memory")

    observed = []

    def agent(*args, **kwargs):
        if not running or observed:
            pytest.fail("a rejected task launched another worker")
        response = _reject(api, project_id)
        with Session(engine) as db, pytest.raises(ValidationError, match="working directory"):
            submit(db, project_id, tmp_path, scheduler, task_key="unrelated")
        observed.append((response.status_code, _state(engine, project_id, "deliver")))
        return AgentRunResult(0, thread_id="fixture", result=generic_result())

    monkeypatch.setattr(task_delivery, "run_agent", agent)
    if running:
        scheduler.remove_job(job.id, jobstore="memory")
    else:
        response = _reject(api, project_id)
        assert response.status_code == 200, response.text
        assert _state(engine, project_id, "deliver") == ("aborted", "stopped", False)
        assert scheduler.get_job(job.id, jobstore="memory") is None

    # Also deliver an already buffered callback after queued cancellation.
    job.func(**job.kwargs)
    if running:
        assert observed == [(409, ("aborted", "stopped", True))]
    assert _state(engine, project_id, "deliver") == ("aborted", "stopped", False)
    with Session(engine) as db:
        submit(db, project_id, tmp_path, scheduler, task_key="unrelated")


def test_reject_terminates_only_the_selected_managed_worker(api, project_id, tmp_path, monkeypatch):
    engine = api.app.state.engine
    scheduler = api.app.state.scheduler
    scheduler.pause()
    ready, processes = Event(), []

    def execute(*args, process_control, **kwargs):
        process = process_control.spawn([sys.executable, "-c", "import time; time.sleep(30)"])
        processes.append(process)
        ready.set()
        return AgentRunResult(process.wait(timeout=10), thread_id="managed-reject-fixture")

    use_codex_native(monkeypatch, execute)
    with Session(engine) as db:
        save_limits(db, {project_id: 2})
        prepared_task(db, project_id)
    with ThreadPoolExecutor(max_workers=2) as workers:
        running = {}
        try:
            for key in ("deliver", "unrelated"):
                directory = tmp_path / key
                directory.mkdir()
                with Session(engine) as db:
                    receipt = submit(db, project_id, directory, scheduler, task_key=key)
                job = scheduler.get_job(receipt["job_ref"], jobstore="memory")
                scheduler.remove_job(job.id, jobstore="memory")
                ready.clear()
                running[key] = workers.submit(job.func, **job.kwargs)
                assert ready.wait(5)
            response = _reject(api, project_id)
            assert response.status_code == 200, response.text
            assert processes[0].poll() is not None
            running["deliver"].result(timeout=5)
            assert _state(engine, project_id, "deliver") == ("aborted", "stopped", False)
            assert processes[1].poll() is None
            assert _state(engine, project_id, "unrelated") == ("in-progress", "running", True)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                process.wait(timeout=3)


def test_restart_after_workflow_abort_commit_before_job_removal(api, project_id, tmp_path):
    engine = api.app.state.engine
    old = QueuedScheduler()
    with Session(engine) as db:
        prepared_task(db, project_id)
        plan_id = workflow_task(db, project_id)
        key = f"workflow-{plan_id}"
        submit(db, project_id, tmp_path, old, task_key=key, run_plan_id=plan_id, step_id="deliver")
        # Simulate losing the daemon immediately after its lifecycle transaction commits.
        RunPlanRepository(db).abort(run_plan_id=plan_id, project_id=project_id)

    assert _state(engine, project_id, key) == ("aborted", "stopped", True)
    fresh = QueuedScheduler()
    with Session(engine) as db:
        startup(db, fresh)
        assert not fresh.jobs
        assert _state(engine, project_id, key) == ("aborted", "stopped", False)
        submit(db, project_id, tmp_path, fresh, task_key="unrelated")
    old.run()
    assert _state(engine, project_id, "unrelated") == ("not-started", "queued", True)
