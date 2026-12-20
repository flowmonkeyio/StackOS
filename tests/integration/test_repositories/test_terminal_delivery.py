"""Exercise the tracker transaction itself, before scheduler cleanup can repair it."""

import pytest
from sqlmodel import Session, select

from stackos.db.models import RunPlanStepStatus, TrackerTask
from stackos.repositories.base import ConflictError
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.tracker import TrackerRepository


def admit(repo, project_id, status="running", *, key="task", plan=None):
    if plan is None:
        repo.create_task(project_id=project_id, key=key, title="Task")
        for ticket in ("first", "last"):
            repo.create_ticket(project_id=project_id, task_key=key, key=ticket, title=ticket)
    task = repo.get(project_id=project_id, task_key=key).tasks[0]
    handoff = "f" * 32
    delivery = {
        "status": status,
        "admission_id": "a" * 32,
        "handoff_id": handoff,
        "job_ref": f"task-delivery:{project_id}:{task.id}:{handoff}",
        "ticket_key": f"{key}-work" if plan else "first",
        "project_dir": "/work",
        "agents": {"delivery_agent": {"name": "build", "instructions": "Fixture"}},
        "slot_reserved": status in {"running", "pausing"},
        "continuation_intent": {"schema_version": 1, "handoff_id": handoff, "attempt": 2},
        **({"run_plan_id": plan.id, "controller_run_id": plan.run_id} if plan else {}),
    }
    repo.update_task(
        project_id=project_id,
        task_key=key,
        patch_json={"metadata_json": {"delivery": delivery, "note": "keep"}},
    )
    return delivery


def assert_stopped(task, original):
    delivery = task.metadata_json["delivery"]
    assert task.metadata_json["note"] == "keep"
    assert delivery["status"] == "stopped"
    assert delivery["reason"]
    assert delivery == {
        **original,
        "status": "stopped",
        "reason": delivery["reason"],
        "updated_at": delivery["updated_at"],
    }
    assert not task.delivery.allowed_actions


@pytest.mark.parametrize("handoff", ["queued", "running", "pausing", "paused", "manual"])
def test_reject_and_reopen_keep_original_retirement_owner(session, project_id, handoff):
    repo = TrackerRepository(session)
    original = admit(repo, project_id, handoff)
    task = repo.reject_task(project_id=project_id, task_key="task", reason="Withdraw").data.task
    assert task.status == "aborted"
    assert_stopped(task, original)
    assert task.delivery.reason == "Withdraw"
    with Session(session.get_bind()) as fresh:
        direct = TrackerRepository.for_direct_write(fresh, project_id)
        reopened = direct.reopen_task(project_id=project_id, task_key="task", reason="Retry")
        assert reopened.data.task.status == "in-progress"
        assert reopened.data.task.metadata_json["delivery"] == task.metadata_json["delivery"]
        late = (
            TrackerRepository(fresh)
            .update_ticket(
                project_id=project_id,
                ticket_key="first",
                patch_json={
                    "completion_evidence_json": {"automatic_delivery": {"cancelled": True}}
                },
            )
            .data
        )
        assert late.task.status == "in-progress"
        assert late.task.metadata_json == reopened.data.task.metadata_json


@pytest.mark.parametrize("status", ["aborted", "failed", "skipped", "deferred"])
@pytest.mark.parametrize("writer", ["task", "patch", "ticket", "list"])
def test_terminal_writes_and_late_receipts(session, project_id, status, writer):
    repo = TrackerRepository(session)
    original = admit(repo, project_id)
    if writer == "task":
        repo.update_task(project_id=project_id, task_key="task", patch_json={"status": status})
    elif writer == "patch":
        repo.patch(project_id=project_id, patch_json={"tasks": {"task": {"status": status}}})
    else:
        repo.update_ticket(
            project_id=project_id, ticket_key="first", patch_json={"status": "complete"}
        )
        mid = repo.get(project_id=project_id, task_key="task").tasks[0]
        assert mid.status == "in-progress" and mid.metadata_json["delivery"] == original
        update = {
            "ticket_key": "last",
            "patch_json": {"status": status, "blocker_reason": "fixture"},
        }
        if writer == "ticket":
            repo.update_ticket(project_id=project_id, **update)
        else:
            assert repo.update_ticket_list(project_id=project_id, updates_json=[update]).data.valid
    before = repo.get(project_id=project_id, task_key="task").tasks[0]
    assert before.status == status
    receipt = {
        "completion_evidence_json": {"automatic_delivery": {"attempt": 2, "cancelled": True}}
    }
    if writer == "patch":
        repo.patch(project_id=project_id, patch_json={"tickets": {"first": receipt}})
    elif writer == "list":
        assert repo.update_ticket_list(
            project_id=project_id, updates_json=[{"ticket_key": "first", "patch_json": receipt}]
        ).data.valid
    else:
        repo.update_ticket(project_id=project_id, ticket_key="first", patch_json=receipt)
    after = repo.get(project_id=project_id, task_key="task").tasks[0]
    assert after.status == status
    assert_stopped(after, original)
    assert after.metadata_json == before.metadata_json


@pytest.mark.parametrize("reopen", ["direct", "rollup"])
def test_reserved_completion_defers_to_controller_until_retirement_or_reopen(
    session, project_id, reopen
):
    repo = TrackerRepository(session)
    original = admit(repo, project_id)
    for key in ("first", "last"):
        repo.update_ticket(project_id=project_id, ticket_key=key, patch_json={"status": "complete"})
    task = repo.get(project_id=project_id, task_key="task").tasks[0]
    assert task.status == "complete" and task.metadata_json["delivery"] == original
    retired = repo.terminal_delivery(task, original, retiring=True)
    assert retired["status"] == "stopped" and retired["slot_reserved"]
    direct = TrackerRepository.for_direct_write(session, project_id)
    if reopen == "direct":
        direct.reopen_task(project_id=project_id, task_key="task", reason="More work")
    else:
        direct.update_ticket(
            project_id=project_id, ticket_key="last", patch_json={"status": "in-progress"}
        )
    reopened = repo.get(project_id=project_id, task_key="task").tasks[0]
    assert reopened.status == "in-progress"
    assert_stopped(reopened, original)


@pytest.mark.parametrize("handoff", ["queued", "running", "manual"])
def test_historical_terminal_reopen_and_active_direct_guard(session, project_id, handoff):
    repo = TrackerRepository(session)
    original = admit(repo, project_id, handoff)
    if handoff != "manual":
        with pytest.raises(ConflictError):
            TrackerRepository.for_direct_write(session, project_id).reopen_task(
                project_id=project_id, task_key="task", reason="No takeover"
            )
        session.rollback()
    row = session.exec(select(TrackerTask).where(TrackerTask.key == "task")).one()
    row.status = "aborted"
    session.add(row)
    session.commit()
    reopened = (
        TrackerRepository.for_direct_write(session, project_id)
        .reopen_task(project_id=project_id, task_key="task", reason="Explicit reconciliation")
        .data.task
    )
    assert_stopped(reopened, original)


@pytest.mark.parametrize("action", ["abort", "failure", "success", "skipped", "reopen_reserved"])
def test_mirror_lifecycle_without_runtime_cleanup(session, project_id, action):
    plans = RunPlanRepository(session)
    plan = plans.create(
        project_id=project_id,
        run_plan_json={
            "schema_version": "stackos.run-plan.v1",
            "key": "lifecycle",
            "title": "Fixture",
            "steps": [{"id": "work", "title": "Work"}],
        },
    ).data
    plans.start(plan.id, project_id=project_id)
    plan = plans.get(plan.id)
    plans.claim_step(run_plan_id=plan.id, run_id=plan.run_id, step_id="work")
    repo = TrackerRepository(session)
    key = f"workflow-{plan.id}"
    original = admit(
        repo,
        project_id,
        "manual" if action in {"success", "skipped"} else "running",
        key=key,
        plan=plan,
    )
    if action == "abort":
        plans.abort(run_plan_id=plan.id, project_id=project_id, reason="Stop")
    else:
        plans.record_step(
            run_plan_id=plan.id,
            run_id=plan.run_id,
            step_id="work",
            status={
                "failure": RunPlanStepStatus.FAILED,
                "skipped": RunPlanStepStatus.SKIPPED,
            }.get(action, RunPlanStepStatus.SUCCESS),
            result_json={"summary": "Fixture"},
        )
    task = repo.get(project_id=project_id, task_key=key).tasks[0]
    if action == "success":
        assert task.delivery.status == "complete"
        assert task.delivery.ticketKey is None
    else:
        if action == "reopen_reserved":
            assert task.status == "complete" and task.metadata_json["delivery"] == original
        else:
            assert_stopped(task, original)
        if action == "abort":
            assert task.delivery.reason == "Stop"
        plans.reopen(run_plan_id=plan.id, project_id=project_id, step_id="work", reason="Retry")
        reopened = repo.get(project_id=project_id, task_key=key).tasks[0]
        assert reopened.status == "in-progress"
        assert_stopped(reopened, original)


@pytest.mark.parametrize("status", ["queued", "running"])
@pytest.mark.parametrize("has_job", [True, False])
def test_imported_terminal_task_cannot_claim_directory(
    session, project_id, tmp_path, status, has_job
):
    from stackos.task_delivery import _require_delivery_directory

    repo = TrackerRepository.for_direct_write(session, project_id)
    legacy = {"status": status, "project_dir": str(tmp_path)}
    if has_job:
        legacy["job_ref"] = "task-delivery:fixture"
    imported = repo.create_task(
        project_id=project_id,
        key="past",
        title="Past",
        status="aborted",
        metadata_json={"delivery": legacy},
    ).data.task
    assert imported.metadata_json["delivery"]["status"] == "stopped"
    next_task = repo.create_task(project_id=project_id, key="next", title="Next").data.task
    _require_delivery_directory(session, next_task, tmp_path, "generation")
