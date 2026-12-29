"""Explicit delivery control exercises the real queue, callbacks and task repository."""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlmodel import Session

from stackos import task_delivery
from stackos.host_mcp.result import AgentRunResult
from stackos.repositories.base import ConflictError, ValidationError
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.tracker import TrackerRepository
from tests.integration.test_repositories.test_managed_upgrade import finish, prepare
from tests.integration.test_repositories.test_runtime_continuation import startup, state
from tests.integration.test_repositories.test_task_delivery import (
    QueuedScheduler,
    commit,
    generic_result,
    git,
    native_source_fixtures,  # noqa: F401
    prepared_task,
    submit,
    use_codex_native,
    workflow_task,
)
from tests.integration.test_repositories.test_task_delivery import (
    delivery_engine as delivery_engine,
)
from tests.integration.test_repositories.test_task_delivery import git_project as git_project


def control(session, project_id, scheduler, action, *, key="deliver", expected=None, run_id=None):
    session.expire_all()
    current = (
        expected
        or (
            TrackerRepository(session)
            .get(project_id=project_id, task_key=key)
            .tasks[0]
            .metadata_json["delivery"]
        )
    )
    return task_delivery.control_delivery(
        session=session,
        session_factory=lambda: Session(session.get_bind()),
        scheduler=scheduler,
        project_id=project_id,
        task_key=key,
        expected_handoff_id=current["handoff_id"],
        expected_status=current["status"],
        controller_run_id=run_id,
        action=action,
        reason="Inspect the current work",
    )


def test_pause_fences_queued_callback_and_manual_reconciles_next_ticket(
    session, project_id, tmp_path, monkeypatch
):
    prepared_task(session, project_id)
    old, new = QueuedScheduler(), QueuedScheduler()
    submit(session, project_id, tmp_path, old)
    callback, options = old.jobs[0]
    original = state(session, project_id)
    assert control(session, project_id, old, "pause")["status"] == "paused"
    assert not old.jobs
    startup(session, new)
    assert not new.jobs
    with pytest.raises(ConflictError):
        control(session, project_id, new, "resume", expected=original)
    assert control(session, project_id, new, "take_over")["status"] == "manual"
    manual = state(session, project_id)
    assert not manual["slot_reserved"]
    with pytest.raises(ConflictError):
        submit(session, project_id, tmp_path, new)
    with pytest.raises(ValidationError, match="working directory"):
        submit(session, project_id, tmp_path, new, task_key="unrelated")
    startup(session, new)
    assert not new.jobs
    repo = TrackerRepository(session)
    repo.update_ticket(
        project_id=project_id,
        ticket_key="first",
        patch_json={"status": "complete", "completion_evidence_json": {"manual": "checked"}},
    )
    resumed = control(session, project_id, new, "resume")
    assert resumed["status"] == "queued" and resumed["handoff_id"] != original["handoff_id"]
    assert len(new.jobs) == 1
    callback(**options["kwargs"])
    assert state(session, project_id)["slot_reserved"]
    with pytest.raises(ConflictError):
        control(session, project_id, new, "resume", expected=manual)
    calls = []

    def execute(_root, _instructions, prompt, _schema, **kwargs):
        request = json.loads(prompt)
        boundary = "Do not pause, take over or resume the parent task."
        assert boundary in _instructions and boundary in request["lifecycle"]
        calls.append((request["brief"]["ticket"]["key"], request["phase"]))
        return AgentRunResult(0, thread_id=request["phase"], result=generic_result(outputs={}))

    use_codex_native(monkeypatch, execute)
    new.run()
    assert calls == [("second", "delivery"), ("second", "review")]
    assert state(session, project_id)["status"] == "complete"
    assert repo.brief(
        project_id=project_id, ticket_key="first"
    ).ticket.completion_evidence_json == {"manual": "checked"}


@pytest.mark.parametrize(
    "phase",
    [
        "delivery",
        "review",
        "mirror",
        "changed_review",
        "manual_complete",
        "mirror_added",
        "mirror_requeued",
        "mirror_bound",
        "mirror_registration",
        "mirror_dequeued",
    ],
)
def test_takeover_retires_worker_and_resumes_exact_phase(
    delivery_engine, project_id, tmp_path, monkeypatch, phase
):
    root = tmp_path / "work"
    root.mkdir()
    git(root, "init")
    git(root, "config", "user.name", "Fixture")
    git(root, "config", "user.email", "fixture@example.test")
    commit(root, "start")
    calls, workers = [], []
    ready = Event()
    scheduler = QueuedScheduler()
    mirror = phase.startswith("mirror")
    interrupt = "review" if phase in {"review", "changed_review"} else "delivery"

    def execute(_dir, _instructions, prompt, _schema, *, on_session, process_control, **kwargs):
        request = json.loads(prompt)
        current = request["phase"]
        session_id = f"session-{current}"
        calls.append((current, kwargs.get("resume_thread_id")))
        on_session(session_id)
        if current == interrupt and not workers:
            process = process_control.spawn(
                [sys.executable, "-c", "import time; print('ready',flush=True); time.sleep(30)"],
                cwd=root,
                stdout=subprocess.PIPE,
                text=True,
            )
            workers.append(process)
            assert process.stdout.readline().strip() == "ready"
            process.stdout.close()
            ready.set()
            process.wait(timeout=10)
            # Even a buffered valid late success cannot accept a superseded turn.
        if current == "delivery" and not mirror and (not workers or kwargs.get("resume_thread_id")):
            commit(root, "valid repair")
        result = generic_result(
            outputs={} if mirror else {"commit_sha": git(root, "rev-parse", "HEAD")}
        )
        return AgentRunResult(0, thread_id=session_id, result=result)

    use_codex_native(monkeypatch, execute)
    with Session(delivery_engine) as session:
        repo = TrackerRepository(session)
        plans = RunPlanRepository(session)
        scope = {}
        run_id = None
        if mirror:
            plan = plans.create(
                project_id=project_id,
                run_plan_json={
                    "schema_version": "stackos.run-plan.v1",
                    "key": "test-control",
                    "title": "Fixture",
                    "steps": [{"id": "work", "title": "Work"}],
                },
            ).data
            run_id = plans.start(plan.id, project_id=project_id).run_id
            plans.claim_step(run_plan_id=plan.id, run_id=run_id, step_id="work")
            scope = {"run_plan_id": plan.id, "step_id": "work"}
            key, ticket_key = f"workflow-{plan.id}", f"workflow-{plan.id}-work"
            child = dict(
                project_id=project_id,
                task_key=key,
                key="added",
                title="Required work",
                parent_ticket_key=None if phase == "mirror_bound" else ticket_key,
                dependency_keys=[ticket_key],
                run_plan_id=plan.id,
                run_plan_step_id=plans.get_step(plan.id, "work").id,
            )
            if phase == "mirror_requeued":
                repo.create_ticket(**child)
                repo.update_ticket(
                    project_id=project_id, ticket_key="added", patch_json={"status": "complete"}
                )
        else:
            key, ticket_key = "deliver", "first" if phase == "manual_complete" else "second"
            prepared_task(session, project_id)
        submit(session, project_id, root, scheduler, task_key=key, **scope)
        if not run_id and phase != "manual_complete":
            repo.update_ticket(
                project_id=project_id, ticket_key="first", patch_json={"status": "complete"}
            )
            repo.update_ticket(
                project_id=project_id,
                ticket_key=ticket_key,
                patch_json={
                    "completion_evidence_json": {"automatic_delivery": {"repair_count": 2}}
                },
            )
        with pytest.raises(ValidationError, match="controller"):
            control(session, project_id, scheduler, "pause", key=key, run_id=999999)
        assert len(scheduler.jobs) == 1
        with ThreadPoolExecutor(max_workers=1) as pool:
            job = pool.submit(scheduler.run)
            try:
                assert ready.wait(5)
                assert (
                    control(session, project_id, scheduler, "take_over", key=key, run_id=run_id)[
                        "status"
                    ]
                    == "manual"
                )
                assert workers[0].poll() is not None
                job.result(timeout=5)
            finally:
                for worker in workers:
                    if worker.poll() is None:
                        worker.terminate()
                        worker.wait(timeout=3)
        session.expire_all()
        before = repo.brief(project_id=project_id, ticket_key=ticket_key).ticket
        assert before.status == "in-progress"
        evidence = before.completion_evidence_json["automatic_delivery"]
        assert evidence[interrupt]["validated_outcome"] is None
        assert evidence[interrupt]["delivery_interrupted"]
        if run_id:
            assert plans.get_step(plan.id, "work").status == "running"
        assert (
            task_delivery.delivery_capacity(session, scheduler, project_id)["projects"][0][
                "running_count"
            ]
            == 0
        )
        generation = QueuedScheduler()
        startup(session, generation)
        assert not generation.jobs
        if phase in {"mirror_added", "mirror_requeued", "mirror_bound"}:
            if phase == "mirror_requeued":
                for status in ("in-progress", "not-started"):
                    repo.update_ticket(
                        project_id=project_id, ticket_key="added", patch_json={"status": status}
                    )
            else:
                repo.create_ticket(**child)
            with pytest.raises(ConflictError, match="required child"):
                control(session, project_id, generation, "resume", key=key, run_id=run_id)
            assert not generation.jobs and plans.get_step(plan.id, "work").status == "running"
            assert (
                repo.get(project_id=project_id, task_key=key).tasks[0].delivery.status == "manual"
            )
            if phase == "mirror_added":
                repo.update_ticket(
                    project_id=project_id, ticket_key="added", patch_json={"status": "skipped"}
                )
                repo.update_ticket(
                    project_id=project_id,
                    ticket_key="added",
                    patch_json={
                        "metadata_json": {
                            "delivery_scope": {
                                "disposition": "excluded",
                                "parent_ticket_key": ticket_key,
                                "reason": "Scope withdrawn by operator",
                                "source_ref": "operator:scope",
                            }
                        }
                    },
                )
            else:
                repo.update_ticket(
                    project_id=project_id, ticket_key="added", patch_json={"status": "complete"}
                )
        if phase == "changed_review":
            dirty = root / "unreviewed.txt"
            dirty.write_text("local changes")
            with pytest.raises(ValidationError, match="dirty"):
                control(session, project_id, generation, "resume", key=key)
            dirty.unlink()
            commit(root, "manual")
            with pytest.raises(ValidationError):
                control(session, project_id, generation, "resume", key=key)
            assert state(session, project_id)["status"] == "manual" and not generation.jobs
            return
        if phase == "manual_complete":
            repo.update_ticket(
                project_id=project_id,
                ticket_key=ticket_key,
                patch_json={"status": "complete", "outcome": "Manually completed and reviewed"},
            )
            control(session, project_id, generation, "pause")
        if phase in {"mirror_registration", "mirror_dequeued"}:
            registering, pausing = Event(), Event()
            retiring, release = Event(), Event()
            dispatched = []
            remove = generation.remove_job
            retire = task_delivery.release_delivery

            def fail_registration(callback, **options):
                registering.set()
                assert pausing.wait(5)
                if phase == "mirror_dequeued":
                    dispatched.append(pool.submit(callback, **options["kwargs"]))
                    assert retiring.wait(5)
                raise RuntimeError("Fixture registration failed")

            def wait_before_release(**kwargs):
                retiring.set()
                assert release.wait(5)
                retire(**kwargs)

            def acknowledge_pause(*args, **kwargs):
                pausing.set()
                return remove(*args, **kwargs)

            def resume():
                with Session(delivery_engine) as db:
                    try:
                        control(db, project_id, generation, "resume", key=key, run_id=run_id)
                        if phase == "mirror_dequeued":
                            assert retiring.is_set()
                            db.expire_all()
                            task = (
                                TrackerRepository(db)
                                .get(project_id=project_id, task_key=key)
                                .tasks[0]
                            )
                            assert task.metadata_json["delivery"]["slot_reserved"]
                    finally:
                        release.set()

            with monkeypatch.context() as registration, ThreadPoolExecutor(max_workers=2) as pool:
                registration.setattr(generation, "add_job", fail_registration)
                registration.setattr(generation, "remove_job", acknowledge_pause)
                registration.setattr(task_delivery, "release_delivery", wait_before_release)
                job = pool.submit(resume)
                assert registering.wait(5)
                paused = control(session, project_id, generation, "pause", key=key, run_id=run_id)
                job.result(timeout=5)
                for callback_job in dispatched:
                    callback_job.result(timeout=5)
            assert paused["status"] == "paused" and not generation.jobs
            snapshot = repo.get(project_id=project_id, task_key=key).tasks[0]
            assert not snapshot.metadata_json["delivery"]["slot_reserved"]
            assert snapshot.metadata_json["delivery"]["ticket_key"] == ticket_key
        assert (
            control(session, project_id, generation, "resume", key=key, run_id=run_id)["status"]
            == "queued"
        )
        queued = repo.get(project_id=project_id, task_key=key).tasks[0].metadata_json["delivery"]
        assert queued["reason"] == "Inspect the current work"
        if phase == "review":
            callback, options = generation.jobs[0]
            control(session, project_id, generation, "pause")
            assert not generation.jobs
            control(session, project_id, generation, "resume")
            callback(**options["kwargs"])
            assert state(session, project_id)["slot_reserved"]
            assert len(generation.jobs) == 1
        generation.run()
        session.expire_all()
        final = repo.brief(project_id=project_id, ticket_key=ticket_key).ticket
        assert final.status == "complete", (
            repo.get(project_id=project_id, task_key=key)
            .tasks[0]
            .metadata_json["delivery"]["reason"]
        )
        final_receipt = final.completion_evidence_json["automatic_delivery"]
        assert final_receipt["attempt"] == evidence["attempt"]
        if phase == "manual_complete":
            assert final_receipt == evidence
            assert (
                repo.brief(project_id=project_id, ticket_key="second").ticket.status == "complete"
            )
            assert calls == [("delivery", None), ("delivery", None), ("review", None)]
            return
        assert final_receipt["runtime_interruptions"][-1]["phase"] == interrupt
        assert calls.count((interrupt, f"session-{interrupt}")) == 1
        if run_id:
            assert plans.get(plan.id).status == "completed"
        else:
            assert final_receipt["repair_count"] == 2
        if phase == "review":
            assert calls == [("delivery", None), ("review", None), ("review", "session-review")]
            assert final_receipt["delivery"] == evidence["delivery"]


def test_dequeued_callback_must_retire_before_takeover(session, project_id, tmp_path, monkeypatch):
    prepared_task(session, project_id)
    scheduler = QueuedScheduler()
    submit(session, project_id, tmp_path, scheduler)
    fn, options = scheduler.jobs.pop()
    with monkeypatch.context() as clock:
        clock.setattr(task_delivery, "monotonic", iter([1.0, 4.0]).__next__)
        with pytest.raises(ConflictError, match="retirement"):
            control(session, project_id, scheduler, "take_over")
    assert state(session, project_id)["status"] == "pausing"
    restart = QueuedScheduler()
    startup(session, restart)
    assert not restart.jobs
    assert state(session, project_id)["status"] == "pausing"
    with pytest.raises(ConflictError, match="retire"):
        prepare(session, scheduler)
    with pytest.raises(ConflictError):
        control(session, project_id, scheduler, "resume")
    fn(**options["kwargs"])
    assert control(session, project_id, scheduler, "take_over")["status"] == "manual"
    manual = state(session, project_id)
    assert control(session, project_id, scheduler, "pause")["status"] == "paused"
    assert control(session, project_id, scheduler, "take_over")["status"] == "manual"
    with pytest.raises(ConflictError):
        control(session, project_id, scheduler, "resume", expected=manual)
    assert not scheduler.jobs
    TrackerRepository(session).update_task(
        project_id=project_id, task_key="deliver", patch_json={"status": "aborted"}
    )
    with pytest.raises(ConflictError):
        control(session, project_id, scheduler, "resume")
    submit(session, project_id, tmp_path, scheduler, task_key="unrelated")
    assert len(scheduler.jobs) == 1


def test_acknowledged_pause_survives_upgrade_and_manual_abort_cannot_resume(
    session, project_id, tmp_path
):
    plan_id = workflow_task(session, project_id)
    key = f"workflow-{plan_id}"
    scheduler = QueuedScheduler()
    submit(
        session,
        project_id,
        tmp_path,
        scheduler,
        task_key=key,
        run_plan_id=plan_id,
        step_id="deliver",
    )
    callback, options = scheduler.jobs[0]
    control(session, project_id, scheduler, "pause", key=key)
    prepared = prepare(session, scheduler)
    assert prepared["checkpoint_refs"] == []
    with pytest.raises(ConflictError, match="fenced"):
        control(session, project_id, scheduler, "resume", key=key)
    successor = QueuedScheduler()
    assert finish(session, successor, prepared)["status"] == "continued"
    assert not successor.jobs
    manual = control(session, project_id, successor, "take_over", key=key)
    env, cancellation = task_delivery.abort_run_plan(
        session, run_plan_id=plan_id, project_id=project_id, scheduler=successor
    )
    assert env.data.status == "aborted" and cancellation["status"] == "state_only"
    with pytest.raises(ConflictError):
        control(session, project_id, successor, "resume", key=key, expected=manual)
    callback(**options["kwargs"])
    startup(session, successor)
    task = TrackerRepository(session).get(project_id=project_id, task_key=key).tasks[0]
    assert not successor.jobs and task.delivery.status == "stopped"
    assert not task.delivery.allowed_actions


def test_manual_transfer_waits_for_running_actions_and_preserves_step(
    session, project_id, tmp_path
):
    from stackos.db.models import ActionCallStatus
    from tests.integration.test_repositories.test_run_plan_pending_actions import (
        _action,
        _running_plan,
    )

    plan = _running_plan(session, project_id)
    action = _action(session, plan)
    scheduler = QueuedScheduler()
    key = f"workflow-{plan.id}"
    submit(
        session, project_id, tmp_path, scheduler, task_key=key, run_plan_id=plan.id, step_id="work"
    )
    with pytest.raises(ValidationError, match="still running"):
        control(session, project_id, scheduler, "take_over", key=key)
    assert not scheduler.jobs
    assert action.status == "running"
    action.status = ActionCallStatus.SUCCESS
    session.add(action)
    session.commit()
    assert control(session, project_id, scheduler, "take_over", key=key)["status"] == "manual"
    assert RunPlanRepository(session).get_step(plan.id, "work").status == "running"
    assert control(session, project_id, scheduler, "resume", key=key)["status"] == "queued"
    assert len(scheduler.jobs) == 1


@pytest.mark.parametrize(
    "drift",
    [
        None,
        "before_claim",
        "after_claim",
        "contract_revision",
        "review_repair",
        "reopened",
        "replacement",
        "claim_identity",
        "before_launch",
        "replacement_before_launch",
        "revision_during_work",
        "replacement_success",
        "replacement_exception",
        "owned_exception",
        "pending_rewind",
        "rollback",
    ],
)
def test_resume_reopened_entry_only_accepts_own_claim(
    session, project_id, tmp_path, monkeypatch, drift
):
    from tests.integration.test_repositories.test_run_plan_pending_actions import _running_plan

    plan_id = _running_plan(session, project_id).id
    key = f"workflow-{plan_id}"
    scheduler = QueuedScheduler()
    submit(
        session, project_id, tmp_path, scheduler, task_key=key, run_plan_id=plan_id, step_id="work"
    )
    control(session, project_id, scheduler, "take_over", key=key)
    plans = RunPlanRepository(session)
    plans.reopen(run_plan_id=plan_id, project_id=project_id, step_id="work", reason="Repair")
    control(session, project_id, scheduler, "resume", key=key)
    assert plans.get_step(plan_id, "work").status == "pending"
    calls = []

    def execute(_root, _instructions, prompt, _schema, **kwargs):
        ticket = json.loads(prompt)["brief"]["ticket"]["key"]
        calls.append(ticket)
        return AgentRunResult(0, thread_id=ticket, result=generic_result(outputs={}))

    use_codex_native(monkeypatch, execute)
    repo = TrackerRepository(session)
    stale = drift in {"revision_during_work", "replacement_success", "replacement_exception"}
    if stale or drift in {"owned_exception", "pending_rewind"}:

        def returning_worker(_host, _root, _instructions, prompt, _schema, **kwargs):
            ticket = json.loads(prompt)["brief"]["ticket"]["key"]
            assert ticket == f"{key}-work"
            calls.append(ticket)
            if drift == "owned_exception":
                raise RuntimeError("worker failed")
            if drift == "revision_during_work":
                repo.update_ticket(
                    project_id=project_id,
                    ticket_key=ticket,
                    patch_json={"context_json": {"contract_revision": 3}},
                )
            else:
                plans.reopen(
                    run_plan_id=plan_id, project_id=project_id, step_id="work", reason="Replace"
                )
                if drift == "pending_rewind":
                    return AgentRunResult(0, thread_id=ticket, result=generic_result("repair"))
                plans.claim_step(
                    run_plan_id=plan_id,
                    run_id=plans.get(plan_id).run_id,
                    project_id=project_id,
                    step_id="work",
                    claimed_by="replacement",
                )
            if drift == "replacement_exception":
                raise RuntimeError("old worker failed")
            return AgentRunResult(0, thread_id=ticket, result=generic_result(outputs={}))

        monkeypatch.setattr(task_delivery, "run_agent", returning_worker)
    elif drift == "before_claim":
        # A different controller making the same transition cannot refresh our checkpoint.
        plans.claim_step(
            run_plan_id=plan_id,
            project_id=project_id,
            run_id=plans.get(plan_id).run_id,
            step_id="work",
        )
    elif drift in {"contract_revision", "review_repair"}:
        repo.update_ticket(
            project_id=project_id,
            ticket_key=f"{key}-work",
            patch_json={
                "context_json": {drift: 2 if drift == "contract_revision" else {"tree": "other"}}
            },
        )
    elif drift == "reopened":
        plans.reopen(run_plan_id=plan_id, project_id=project_id, step_id="work", reason="Repair")
    elif drift in {"after_claim", "replacement", "claim_identity"}:
        select_work = task_delivery._select_work

        def select_and_change(*args):
            result = select_work(*args)
            monkeypatch.setattr(task_delivery, "_select_work", select_work)
            if drift == "after_claim":
                repo.update_task(
                    project_id=project_id,
                    task_key=key,
                    patch_json={"context_json": {"contract_revision": 2}},
                )
            elif drift == "replacement":
                plans.reopen(
                    run_plan_id=plan_id, project_id=project_id, step_id="work", reason="Repair"
                )
                plans.claim_step(
                    run_plan_id=plan_id,
                    project_id=project_id,
                    step_id="work",
                    run_id=plans.get(plan_id).run_id,
                    claimed_by=task_delivery.ACTOR,
                )
            else:
                row = plans._fetch_step(plan_id, "work")
                row.claimed_by = "replacement"
                session.commit()
            return result

        monkeypatch.setattr(task_delivery, "_select_work", select_and_change)
    elif drift in {"before_launch", "replacement_before_launch"}:
        baseline = task_delivery._launch_baseline

        def change_selected_ticket(*args):
            if drift == "replacement_before_launch":
                plans.reopen(
                    run_plan_id=plan_id, project_id=project_id, step_id="work", reason="Repair"
                )
                plans.claim_step(
                    run_plan_id=plan_id,
                    project_id=project_id,
                    step_id="work",
                    run_id=plans.get(plan_id).run_id,
                    claimed_by="replacement",
                )
                return baseline(*args)
            repo.update_ticket(
                project_id=project_id,
                ticket_key=f"{key}-work",
                patch_json={"context_json": {"contract_revision": 99}},
            )
            return baseline(*args)

        monkeypatch.setattr(task_delivery, "_launch_baseline", change_selected_ticket)
    elif drift == "rollback":
        intent = (
            repo.get(project_id=project_id, task_key=key)
            .tasks[0]
            .metadata_json["delivery"]["continuation_intent"]
        )
        update_task = TrackerRepository.update_task

        def fail_staged_claim(self, **kwargs):
            result = update_task(self, **kwargs)
            if kwargs.get("commit") is False:
                step = RunPlanRepository(self._s).get_step(plan_id, "work")
                if step.status == "running":
                    raise RuntimeError("abort staged claim")
            return result

        monkeypatch.setattr(TrackerRepository, "update_task", fail_staged_claim)
    scheduler.run()
    session.expire_all()
    task = repo.get(project_id=project_id, task_key=key).tasks[0]
    if drift == "pending_rewind":
        assert plans.get_step(plan_id, "work").status == "pending"
        ticket = repo.brief(project_id=project_id, ticket_key=f"{key}-work").ticket
        assert ticket.completion_evidence_json["automatic_delivery"]["delivery"]["superseded"]
    elif drift == "owned_exception":
        assert plans.get_step(plan_id, "work").status == "blocked"
        assert "worker failed" in task.delivery.reason
    elif stale:
        current = plans.get_step(plan_id, "work")
        assert current.status == "running" and current.result_json is None
        assert current.claimed_by == (
            task_delivery.ACTOR if drift == "revision_during_work" else "replacement"
        )
        assert task.delivery.status == "stopped" and "authorization" in task.delivery.reason
        assert calls == [f"{key}-work"]
    elif drift:
        assert calls == []
        assert task.delivery.status == "stopped"
        if drift == "rollback":
            assert "abort staged claim" in task.delivery.reason
            assert plans.get_step(plan_id, "work").status == "pending"
            assert (
                repo.brief(project_id=project_id, ticket_key=f"{key}-work").ticket.status
                == "not-started"
            )
            assert task.metadata_json["delivery"]["continuation_intent"] == intent
        else:
            assert "authorization" in task.delivery.reason
            if drift == "replacement_before_launch":
                current = plans.get_step(plan_id, "work")
                assert current.status == "running" and current.claimed_by == "replacement"
    else:
        assert calls == [f"{key}-work", f"{key}-later"]
        assert task.delivery.status == "complete"
        assert plans.get(plan_id).status == "completed"


def test_manual_progress_must_be_reconciled_before_handback(session, project_id, tmp_path):
    prepared_task(session, project_id)
    scheduler = QueuedScheduler()
    submit(session, project_id, tmp_path, scheduler)
    control(session, project_id, scheduler, "take_over")
    repo = TrackerRepository(session)
    repo.update_ticket(
        project_id=project_id, ticket_key="first", patch_json={"status": "in-progress"}
    )
    with pytest.raises(ConflictError, match="requeue"):
        control(session, project_id, scheduler, "resume")
    assert state(session, project_id)["status"] == "manual" and not scheduler.jobs
    repo.update_ticket(
        project_id=project_id, ticket_key="first", patch_json={"status": "not-started"}
    )
    assert control(session, project_id, scheduler, "resume")["status"] == "queued"
    assert len(scheduler.jobs) == 1


def test_pause_only_removes_matching_task_and_registration_failure_is_visible(
    session, project_id, tmp_path, monkeypatch
):
    prepared_task(session, project_id)
    scheduler = QueuedScheduler()
    for name in ["deliver", "unrelated"]:
        root = tmp_path / name
        root.mkdir()
        submit(session, project_id, root, scheduler, task_key=name)
    assert len(scheduler.jobs) == 2
    other = scheduler.jobs[-1]
    control(session, project_id, scheduler, "pause")
    assert scheduler.jobs == [other]

    def fail(*args, **kwargs):
        raise RuntimeError("No queue")

    monkeypatch.setattr(scheduler, "add_job", fail)
    with pytest.raises(ConflictError, match="stopped"):
        control(session, project_id, scheduler, "resume")
    assert state(session, project_id)["status"] == "stopped"
    assert scheduler.jobs == [other]
