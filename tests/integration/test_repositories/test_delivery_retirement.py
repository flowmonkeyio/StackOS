"""Directory ownership follows the exact writer through cancellation and restart."""

import json
from copy import deepcopy
from types import SimpleNamespace

import pytest
from sqlmodel import Session, select

from stackos import task_delivery as td
from stackos.db.models import TrackerItemStatus, TrackerTask, TrackerTicket
from stackos.host_mcp.result import AgentRunResult
from stackos.repositories.base import ConflictError, ValidationError
from stackos.repositories.tracker import TrackerRepository
from tests.integration.test_repositories.test_managed_upgrade import prepare
from tests.integration.test_repositories.test_runtime_continuation import startup, state
from tests.integration.test_repositories.test_task_delivery import (
    QueuedScheduler,
    generic_result,
    native_source_fixtures,  # noqa: F401
    prepared_task,
    submit,
)


@pytest.mark.parametrize("other", ["aborted", "skipped", "deferred", "failed", "complete"])
def test_successful_last_ticket_retires_mixed_rollup(
    session, project_id, tmp_path, monkeypatch, other
):
    calls = []

    def native(*args, **kwargs):
        phase = json.loads(args[3])["phase"]
        calls.append(phase)
        return AgentRunResult(0, thread_id=phase, result=generic_result())

    monkeypatch.setattr(td, "run_agent", native)
    scheduler = QueuedScheduler()
    prepared_task(session, project_id)
    submit(session, project_id, tmp_path, scheduler)
    repo = TrackerRepository(session)
    sibling = {"project_id": project_id, "ticket_key": "second"}
    patch = {"status": other, "blocker_reason": "fixture"}
    if other == "complete":
        with pytest.raises(ValidationError, match="blocker"):
            repo.update_ticket(**sibling, patch_json=patch)
        repo.update_ticket(**sibling, patch_json={"blocker_reason": "fixture"})
        repo.update_ticket(**sibling, patch_json={"blocker_reason": None})
        patch = {"status": other}
    repo.update_ticket(**sibling, patch_json=patch)
    scheduler.run()
    current = state(session, project_id)
    assert calls == ["delivery", "review"]
    assert repo.get(project_id=project_id, task_key="deliver").tasks[0].status == other
    assert current["status"] == ("complete" if other == "complete" else "stopped")
    assert current["slot_reserved"] is False
    submit(session, project_id, tmp_path, scheduler, task_key="unrelated")


def _historical(session, project_id, directory, terminal, **overrides):
    """Seed the pre-fix contradiction without going through the repaired writer."""
    prepared_task(session, project_id)
    scheduler = QueuedScheduler()
    submit(session, project_id, directory, scheduler)
    row = session.exec(select(TrackerTask).where(TrackerTask.key == "deliver")).one()
    row.status = TrackerItemStatus(terminal)
    metadata = deepcopy(row.metadata_json)
    metadata["delivery"].update(overrides)
    row.metadata_json = metadata
    session.add(row)
    session.commit()
    return scheduler


@pytest.mark.parametrize("terminal", ["aborted", "failed", "skipped", "deferred", "complete"])
@pytest.mark.parametrize("delivery", ["running", "queued"])
def test_recover_released_historical_owner_once(session, project_id, tmp_path, terminal, delivery):
    old = _historical(
        session,
        project_id,
        tmp_path,
        terminal,
        status=delivery,
        slot_reserved=False,
        continuation_intent=None,
        admission_id=None,
    )
    new = QueuedScheduler()
    startup(session, new)
    after = state(session, project_id)
    assert after["status"] == "stopped"
    assert after["slot_reserved"] is False
    startup(session, new)
    old.run()
    assert state(session, project_id) == after
    assert new.jobs == []
    submit(session, project_id, tmp_path, new, task_key="unrelated")


@pytest.mark.parametrize("observation", ["running", "unknown", "stopped"])
@pytest.mark.parametrize("reopen", [False, True])
def test_terminal_worker_uses_exact_identity_until_stopped(
    session, project_id, tmp_path, monkeypatch, observation, reopen
):
    old = _historical(
        session, project_id, tmp_path, "aborted", status="running", ticket_key="first"
    )
    task = session.exec(select(TrackerTask).where(TrackerTask.key == "deliver")).one()
    metadata = deepcopy(task.metadata_json)
    intent = metadata["delivery"]["continuation_intent"]
    intent.update(ticket_key="first", phase="delivery", attempt=1, native_never_spawned=False)
    task.metadata_json = metadata
    ticket = session.exec(select(TrackerTicket).where(TrackerTicket.key == "first")).one()
    identity = {"pid": 789, "pgid": 789, "started": "fixture"}
    execution = {
        "invocation_id": "exact-call",
        "process_identity": identity,
        "host_key": "codex",
        "finished": True,
        "process_retirement": {"outcome": "unconfirmed"},
    }
    ticket.completion_evidence_json = {
        "automatic_delivery": {"attempt": 1, "delivery": {"execution": execution}}
    }
    session.add_all([task, ticket])
    session.commit()
    if reopen:
        TrackerRepository.for_direct_write(session, project_id).reopen_task(
            project_id=project_id, task_key="deliver", reason="New assignment"
        )
    observations = []

    def observe(value):
        observations.append(value)
        return observation if value == identity else "unknown"

    monkeypatch.setattr(td.ManagedProcessControl, "observe_identity", observe)
    new = QueuedScheduler()
    startup(session, new)
    assert observations and all(v == identity for v in observations)
    assert state(session, project_id)["status"] == "stopped"
    if observation != "stopped":
        if reopen:
            with pytest.raises(ValidationError, match="still retiring"):
                submit(session, project_id, tmp_path, new)
        old.run()  # Late callbacks do not release a hold created during recovery.
        new = QueuedScheduler()
        startup(session, new)
        assert td.delivery_capacity(session, new)["projects"][0]["running_count"] == 1
        with pytest.raises(ValidationError, match="working directory"):
            submit(session, project_id, tmp_path, new, task_key="unrelated")
        observation = "stopped"
    submit(session, project_id, tmp_path, new, task_key="unrelated")
    assert state(session, project_id)["slot_reserved"] is False
    assert td.delivery_capacity(session, new)["projects"][0]["running_count"] == 1


@pytest.mark.parametrize("reopen", [False, True])
def test_uncertain_owner_survives_old_generation_and_late_missed_job(
    session, project_id, tmp_path, reopen
):
    old = _historical(
        session,
        project_id,
        tmp_path,
        "failed",
        status="running",
        continuation_intent=None,
        ticket_key="first",
    )
    if reopen:
        TrackerRepository.for_direct_write(session, project_id).reopen_task(
            project_id=project_id, task_key="deliver", reason="New assignment"
        )
    new = QueuedScheduler()
    startup(session, new)
    old.run()
    td.missed_delivery_job(
        SimpleNamespace(job_id=state(session, project_id)["job_ref"]),
        session_factory=lambda: Session(session.get_bind()),
        scheduler=new,
    )
    assert state(session, project_id)["slot_reserved"]
    assert td.delivery_capacity(session, new)["projects"][0]["running_count"] == 1
    with pytest.raises(ConflictError, match="held delivery"):
        prepare(session, new)
    with pytest.raises(ValidationError, match="working directory"):
        submit(session, project_id, tmp_path, new, task_key="unrelated")


def test_callback_exit_does_not_retire_an_unconfirmed_native_handle(
    session, project_id, tmp_path, monkeypatch
):
    scheduler = _historical(session, project_id, tmp_path, "aborted", status="stopped")
    retained = {
        "project_id": project_id,
        "task_key": "deliver",
        "finished": True,
        "process_identity": {"pid": 126, "pgid": 126, "started": "fixture"},
        "process_retirement": {"outcome": "unconfirmed"},
    }
    monkeypatch.setattr(td, "invocation_timings", lambda: [retained])
    scheduler.run()
    saved = state(session, project_id)
    assert saved["slot_reserved"]
    assert saved["continuation_intent"]["status"] == "held"
    assert saved["continuation_intent"]["process_identity"] == retained["process_identity"]
    with pytest.raises(ValidationError, match="working directory"):
        submit(session, project_id, tmp_path, scheduler, task_key="unrelated")


def test_missed_closed_job_releases_exact_slot_without_dispatch(session, project_id, tmp_path):
    scheduler = _historical(session, project_id, tmp_path, "deferred", status="stopped")
    _, options = scheduler.jobs.pop()
    td.missed_delivery_job(
        SimpleNamespace(job_id=options["id"]),
        session_factory=lambda: Session(session.get_bind()),
        scheduler=scheduler,
    )
    assert not state(session, project_id)["slot_reserved"]
    assert not scheduler.jobs
    submit(session, project_id, tmp_path, scheduler, task_key="unrelated")
