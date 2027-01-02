"""Ordinary startup/wake uses persisted delivery authority, never failure retry."""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime
from threading import Event
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from stackos import task_delivery
from stackos.host_mcp import service
from stackos.host_mcp.result import AgentRunResult, usage_snapshot
from stackos.repositories.base import ValidationError
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.tracker import TrackerRepository
from stackos.repositories.tracker.agent_stats import invocation_receipts, usage_refresh
from stackos.repositories.tracker.receipt_projection import initialize_receipt_projection
from tests.integration.test_repositories.test_task_delivery import (
    QueuedScheduler,
    generic_result,
    git,
    native_source_fixtures,  # noqa: F401
    prepared_task,
    submit,
    use_codex_native,
)
from tests.integration.test_repositories.test_task_delivery import (
    delivery_engine as delivery_engine,
)
from tests.integration.test_repositories.test_task_delivery import git_project as git_project


def state(session, project_id):
    session.expire_all()
    return (
        TrackerRepository(session)
        .get(project_id=project_id, task_key="deliver")
        .tasks[0]
        .metadata_json["delivery"]
    )


def startup(session, scheduler):
    task_delivery.continue_delivery(
        session_factory=lambda: Session(session.get_bind()), scheduler=scheduler
    )


class QuotaScheduler(QueuedScheduler):
    def __init__(self):
        super().__init__()
        self.wakes = {}

    def add_job(self, function, **options):
        if function is task_delivery._request_delivery_drain:
            assert options["replace_existing"] and options["misfire_grace_time"] is None
            self.wakes[options["id"]] = (function, options)
        else:
            super().add_job(function, **options)


@pytest.mark.parametrize(
    "scenario",
    ["success", "limited_again", "changed", "prose", "expired", "too_late", "partial", "workflow"],
)
def test_quota_reset_continues_once_in_retained_session(
    session, project_id, tmp_path, monkeypatch, git_project, scenario
):
    class Clock(datetime):
        current = datetime.now(UTC)

        @classmethod
        def now(cls, tz=None):
            return cls.current.astimezone(tz)

    monkeypatch.setattr(task_delivery, "datetime", Clock)
    calls = []

    def native(_dir, _instructions, prompt, _schema, *, on_session, **kwargs):
        packet = json.loads(prompt)
        phase = packet["phase"]
        key = packet["brief"]["ticket"]["key"]
        if key != "first":
            on_session(f"{key}-{phase}")
            return AgentRunResult(0, thread_id=f"{key}-{phase}", result=generic_result())
        calls.append((phase, kwargs.get("resume_thread_id")))
        thread = f"first-{phase}"
        on_session(thread)
        if len(calls) == 1 or scenario == "limited_again":
            if scenario == "partial":
                (tmp_path / "partial").write_text("incomplete")
            reset = int(Clock.current.timestamp()) + {"expired": -1, "too_late": 86400}.get(
                scenario, 300
            )
            return AgentRunResult(
                1,
                thread_id=thread,
                error="Quota reached. Resets 4am (UTC)",
                quota_reset_at=None if scenario == "prose" else reset,
            )
        return AgentRunResult(0, thread_id=thread, result=generic_result())

    lookup = service._definition_by_key
    monkeypatch.setattr(
        service,
        "_definition_by_key",
        lambda key: replace(lookup(key), run_agent=native),
    )
    monkeypatch.setattr(task_delivery, "run_agent", service.run_agent)
    repo = TrackerRepository(session)
    scope = {}
    task_key = "deliver"
    if scenario == "workflow":
        plans = RunPlanRepository(session)
        plan = plans.create(
            project_id=project_id,
            run_plan_json={
                "schema_version": "stackos.run-plan.v1",
                "key": "runtime-quota",
                "title": "Fixture",
                "steps": [{"id": "verify", "title": "Verify"}],
            },
        ).data
        started = plans.start(plan.id, project_id=project_id)
        plans.claim_step(run_plan_id=plan.id, run_id=started.run_id, step_id="verify")
        task_key = f"workflow-{plan.id}"
        scope = {"run_plan_id": plan.id, "step_id": "verify"}
        repo.create_ticket(
            project_id=project_id,
            task_key=task_key,
            key="first",
            title="First",
            parent_ticket_key=f"{task_key}-verify",
            dependency_keys=[f"{task_key}-verify"],
            run_plan_id=plan.id,
            run_plan_step_id=plans.get_step(plan.id, "verify").id,
        )
    else:
        repo.create_task(project_id=project_id, key=task_key, title="Deliver")
        repo.create_ticket(project_id=project_id, task_key=task_key, key="first", title="First")

    def current():
        session.expire_all()
        return repo.get(project_id=project_id, task_key=task_key).tasks[0].metadata_json["delivery"]

    old = QuotaScheduler()
    submit(session, project_id, tmp_path, old, task_key=task_key, host_key="claude-code", **scope)
    old.run()
    waiting = current()
    if scenario in {"prose", "expired", "too_late", "partial"}:
        assert waiting["status"] == "stopped" and not old.wakes
        return
    assert waiting["status"] == "queued", waiting.get("reason")
    assert not waiting["slot_reserved"] and not old.jobs
    assert len(old.wakes) == 1
    if scenario == "success":
        other = tmp_path.parent / f"{tmp_path.name}-other"
        other.mkdir()
        repo.create_task(project_id=project_id, key="other", title="Independent")
        repo.create_ticket(project_id=project_id, task_key="other", key="parallel", title="Next")
        submit(session, project_id, other, old, task_key="other", host_key="claude-code")
        assert len(old.jobs) == 1 and old.jobs[0][1]["kwargs"]["task_key"] == "other"
        old.run()
        assert current()["status"] == "queued" and not old.jobs
        assert repo.get(project_id=project_id, task_key="other").tasks[0].status == "complete"
    new = QuotaScheduler()
    startup(session, new)
    assert not new.jobs and len(new.wakes) == 1
    wake, options = next(iter(new.wakes.values()))
    wake(**options["kwargs"])
    assert not new.jobs and len(new.wakes) == 1
    if scenario == "changed":
        (tmp_path / "intervening-edit").write_text("hold")
    Clock.current = options["run_date"]
    wake(**options["kwargs"])
    wake(**options["kwargs"])
    assert len(new.jobs) == 1
    new.run()
    final = current()
    if scenario == "changed":
        assert final["status"] == "stopped" and len(calls) == 1
        return
    assert calls[:2] == [("delivery", None), ("delivery", "first-delivery")], final.get("reason")
    if scenario == "limited_again":
        assert final["status"] == "stopped" and len(calls) == 2
    else:
        assert final["status"] == "complete", final.get("reason")
        assert calls[2:] == [("review", None)]
        if scenario == "workflow":
            assert plans.get(plan.id).status == "completed"
    ticket = repo.brief(project_id=project_id, ticket_key="first").ticket
    evidence = ticket.completion_evidence_json["automatic_delivery"]
    assert evidence["attempt"] == 1 and evidence["repair_count"] == 0
    assert evidence["runtime_interruptions"][0]["receipt"]["exit_code"] == 1


def test_new_generation_rejoins_authorized_queue_once_and_fences_old_callback(
    session, project_id, tmp_path
):
    prepared_task(session, project_id)
    old = QueuedScheduler()
    submit(session, project_id, tmp_path, old)
    callback, options = old.jobs[0]
    before = deepcopy(state(session, project_id))
    new = QueuedScheduler()
    startup(session, new)
    after = state(session, project_id)
    assert len(new.jobs) == 1
    assert after["admission_id"] != before["admission_id"]
    assert after["handoff_id"] != before["handoff_id"]
    assert after["agents"] == before["agents"]
    assert after["runtime_continuation_event"] == "daemon_start"
    assert "runtime_continuations" not in after
    callback(**options["kwargs"])
    startup(session, new)
    assert len(new.jobs) == 1
    assert state(session, project_id) == after


@pytest.mark.parametrize("host_in_receipt", [True, False])
def test_hermes_client_exit_holds_restart_and_explicit_rehandoff(
    session, project_id, tmp_path, monkeypatch, host_in_receipt
):
    prepared_task(session, project_id)
    old, new = QueuedScheduler(), QueuedScheduler()
    submit(session, project_id, tmp_path, old)
    repo = TrackerRepository(session)
    task = repo.get(project_id=project_id, task_key="deliver").tasks[0]
    metadata = deepcopy(task.metadata_json)
    saved = metadata["delivery"]
    saved["status"] = "running"
    saved["agents"]["delivery_agent"]["host_key"] = "hermes"
    saved["continuation_intent"].update(ticket_key="first", phase="delivery")
    execution = {"invocation_id": "retained-hermes-viewer", "process_identity": {"pid": 12345}}
    if host_in_receipt:
        execution["host_key"] = "hermes"
    repo.update_task(
        project_id=project_id, task_key="deliver", patch_json={"metadata_json": metadata}
    )
    repo.update_ticket(
        project_id=project_id,
        ticket_key="first",
        patch_json={
            "completion_evidence_json": {
                "automatic_delivery": {
                    "repair_count": 1,
                    "delivery": {
                        "thread_id": "exact-owned-session",
                        "execution": execution,
                    },
                },
            }
        },
    )
    monkeypatch.setattr(
        task_delivery.ManagedProcessControl, "observe_identity", lambda _: "stopped"
    )
    startup(session, new)
    held = state(session, project_id)
    assert held["status"] == "stopped" and held["slot_reserved"]
    assert "gateway" in held["reason"] and not new.jobs
    assert held["continuation_intent"]["host_key"] == "hermes"
    with pytest.raises(ValidationError, match="retiring"):
        task_delivery._retain_reservation(held)
    assert (
        repo.brief(project_id=project_id, ticket_key="first").ticket.completion_evidence_json[
            "automatic_delivery"
        ]["repair_count"]
        == 1
    )


def test_upgrade_rejects_hermes_viewer_only_retirement(session, project_id, tmp_path):
    prepared_task(session, project_id)
    submit(session, project_id, tmp_path, QueuedScheduler())
    repo = TrackerRepository(session)
    task = repo.get(project_id=project_id, task_key="deliver").tasks[0]
    saved = {**task.metadata_json["delivery"], "slot_reserved": False}
    checkpoint = deepcopy(saved["continuation_intent"])
    checkpoint.update(
        invocations=[{"invocation_id": "viewer", "host_key": "hermes"}],
        retirement={"viewer": {"outcome": "stopped", "retired": True}},
    )
    with pytest.raises(ValidationError, match="gateway"):
        task_delivery._validate_upgrade_checkpoint(session, task, saved, checkpoint)


def test_missed_authorized_launch_requeues_once_without_accepting_late_callback(
    session, project_id, tmp_path, git_project
):
    prepared_task(session, project_id)
    scheduler = QueuedScheduler()
    submit(session, project_id, tmp_path, scheduler)
    (tmp_path / "unrelated.txt").write_text("changed while asleep")
    callback, options = scheduler.jobs.pop(0)
    event = SimpleNamespace(job_id=options["id"])
    task_delivery.missed_delivery_job(
        event, session_factory=lambda: Session(session.get_bind()), scheduler=scheduler
    )
    assert len(scheduler.jobs) == 1
    assert state(session, project_id)["status"] == "queued"
    assert state(session, project_id)["runtime_continuation_event"] == "missed_launch"
    callback(**options["kwargs"])
    task_delivery.missed_delivery_job(
        event, session_factory=lambda: Session(session.get_bind()), scheduler=scheduler
    )
    assert len(scheduler.jobs) == 1


@pytest.mark.parametrize("excluded", ["legacy", "stopped", "complete"])
@pytest.mark.parametrize("reserved", [True, False])
def test_startup_preserves_history_and_releases_only_interrupted_closed_slots(
    session, project_id, tmp_path, excluded, reserved
):
    prepared_task(session, project_id)
    old = QueuedScheduler()
    submit(session, project_id, tmp_path, old)
    repo = TrackerRepository(session)
    task = repo.get(project_id=project_id, task_key="deliver").tasks[0]
    metadata = deepcopy(task.metadata_json)
    metadata["delivery"]["slot_reserved"] = reserved
    if excluded == "legacy":
        metadata["delivery"].pop("continuation_intent")
    else:
        metadata["delivery"]["status"] = "complete" if excluded == "complete" else "stopped"
        metadata["delivery"]["reason"] = excluded
    repo.update_task(
        project_id=project_id, task_key="deliver", patch_json={"metadata_json": metadata}
    )
    before = state(session, project_id)
    startup(session, QueuedScheduler())
    after = state(session, project_id)
    if excluded != "legacy" and reserved:
        # This queued callback never spawned. Only retirement fields may change.
        assert after == {**before, "slot_reserved": False, "updated_at": after["updated_at"]}
    else:
        assert after == before


def test_scheduler_start_event_uses_the_same_queue_owner(
    delivery_engine, project_id, tmp_path, monkeypatch
):
    import asyncio
    from threading import get_ident

    from stackos.config import Settings
    from stackos.jobs.scheduler import build_scheduler

    old, invoked = QueuedScheduler(), Event()
    calls = []
    with Session(delivery_engine) as session:
        prepared_task(session, project_id)
        submit(session, project_id, tmp_path, old)

    def callback(**kwargs):
        calls.append(kwargs["handoff_id"])
        invoked.set()

    recover = task_delivery.continue_delivery
    recovery_threads = []

    def observe_recovery(**kwargs):
        recovery_threads.append(get_ident())
        recover(**kwargs)

    monkeypatch.setattr(task_delivery, "continue_delivery", observe_recovery)
    monkeypatch.setattr(task_delivery, "run_delivery", callback)

    async def run():
        scheduler = build_scheduler(Settings(), delivery_engine, background_delivery=True)
        scheduler.start()
        try:
            await scheduler.task_delivery_startup
            assert recovery_threads and get_ident() not in recovery_threads
            assert await asyncio.to_thread(invoked.wait, 5)
            with Session(delivery_engine) as session:
                assert calls == [state(session, project_id)["handoff_id"]]
                startup(session, scheduler)
                assert len(calls) == 1
        finally:
            await scheduler.task_delivery_stop()
            scheduler.shutdown(wait=True)
            await asyncio.sleep(0)

    asyncio.run(run())


@pytest.mark.parametrize("mirror", [False, True])
def test_loss_after_acceptance_advances_without_replaying_completed_producer(
    session, project_id, tmp_path, monkeypatch, mirror
):
    class ControllerLost(BaseException):
        pass

    repo = TrackerRepository(session)
    scope = {}
    if mirror:
        plans = RunPlanRepository(session)
        plan = plans.create(
            project_id=project_id,
            run_plan_json={
                "schema_version": "stackos.run-plan.v1",
                "key": "runtime-mirrors",
                "title": "Fixture",
                "steps": [
                    {"id": "first", "title": "First"},
                    {"id": "next", "title": "Next", "depends_on": ["first"]},
                ],
            },
        ).data
        started = plans.start(plan.id, project_id=project_id)
        plans.claim_step(run_plan_id=plan.id, run_id=started.run_id, step_id="first")
        task_key, target = f"workflow-{plan.id}", f"workflow-{plan.id}-first"
        scope = {"run_plan_id": plan.id, "step_id": "first"}
    else:
        prepared_task(session, project_id)
        task_key, target = "deliver", "first"
    calls = []

    def native(_dir, _instructions, prompt, _schema, *, on_session, **_kwargs):
        packet = json.loads(prompt)
        key, phase = packet["brief"]["ticket"]["key"], packet["phase"]
        calls.append((key, phase))
        thread = f"{key}-{phase}"
        on_session(thread)
        return AgentRunResult(0, thread_id=thread, result=generic_result())

    use_codex_native(monkeypatch, native)
    save = task_delivery._save_evidence
    interrupted = False

    def lose_after_acceptance(*args, accepted=False, **kwargs):
        nonlocal interrupted
        save(*args, accepted=accepted, **kwargs)
        if accepted and args[2] == target and not interrupted:
            interrupted = True
            raise ControllerLost()

    monkeypatch.setattr(task_delivery, "_save_evidence", lose_after_acceptance)
    old, new = QueuedScheduler(), QueuedScheduler()
    submit(session, project_id, tmp_path, old, task_key=task_key, **scope)
    with pytest.raises(ControllerLost):
        old.run()
    monkeypatch.setattr(task_delivery, "_save_evidence", save)
    startup(session, new)
    assert len(new.jobs) == 1
    new.run()
    session.expire_all()
    assert (
        repo.get(project_id=project_id, task_key=task_key)
        .tasks[0]
        .metadata_json["delivery"]["status"]
        == "complete"
    )
    assert calls.count((target, "delivery")) == 1
    if mirror:
        assert plans.get(plan.id).status == "completed"
    else:
        assert calls.count((target, "review")) == 1


@pytest.mark.parametrize(
    ("phase", "control"),
    [
        (phase, control)
        for phase in ("delivery", "review")
        for control in (
            "retired",
            "surviving",
            "missing-session",
            "missing-owner",
            "authority",
            "settings",
            "stop",
            "failed",
            "exhausted",
        )
        if phase == "delivery" or control not in {"authority", "settings", "stop", "exhausted"}
    ]
    + [("delivery", "dirty"), ("delivery", "shared"), ("review", "managed")],
)
def test_retired_phase_resumes_exact_session_while_unsafe_owners_hold(
    delivery_engine, project_id, tmp_path, monkeypatch, phase, control
):
    root = tmp_path / "source"
    root.mkdir()
    git(root, "init")
    git(root, "config", "user.name", "Fixture")
    git(root, "config", "user.email", "fixture@example.test")
    git(root, "commit", "--allow-empty", "-m", "baseline")
    if control == "shared":
        (root / "notes").write_text("unrelated work before launch")
    old, new = QueuedScheduler(), QueuedScheduler()
    ready, release = Event(), Event()
    calls, processes = [], []

    def native(_dir, _instructions, prompt, _schema, *, process_control, on_session, **kwargs):
        current_phase = json.loads(prompt)["phase"]
        calls.append((current_phase, kwargs.get("resume_thread_id")))
        thread = f"retained-{current_phase}"
        if current_phase == phase and kwargs.get("resume_thread_id") is None:
            script = "import time; print('ready', flush=True); time.sleep(30)"
            if control == "dirty":
                script = (
                    "from pathlib import Path; Path('owned.txt').write_text('owned work'); "
                    + script
                )
            child = process_control.spawn(
                [sys.executable, "-c", script],
                cwd=root,
                stdout=subprocess.PIPE,
                text=True,
            )
            processes.append(child)
            assert child.stdout.readline().strip() == "ready"
            child.stdout.close()
            on_session(thread)
            ready.set()
            assert release.wait(15)
            child.wait(timeout=5)
            return AgentRunResult(child.returncode, thread_id=thread, error="Interrupted fixture")
        else:
            on_session(thread)
        if control == "shared":
            if current_phase == "delivery":
                assert "Preserve unrelated edits" in json.loads(prompt)["continuation"]
            return AgentRunResult(0, thread_id=thread, result=generic_result(outputs={}))
        if current_phase == "delivery":
            if control == "dirty":
                git(root, "add", "owned.txt")
            git(root, "commit", "--allow-empty", "-m", "delivered candidate")
        return AgentRunResult(
            0,
            thread_id=thread,
            result=generic_result(outputs={"commit_sha": git(root, "rev-parse", "HEAD")}),
        )

    use_codex_native(monkeypatch, native)
    with Session(delivery_engine) as session:
        prepared_task(session, project_id)
        repo = TrackerRepository(session)
        accepted = {"accepted": {"candidate": "unchanged", "independent_review": True}}
        submit(session, project_id, root, old)
        repo.update_ticket(
            project_id=project_id,
            ticket_key="first",
            patch_json={"status": "complete", "completion_evidence_json": accepted},
        )
        repo.update_ticket(
            project_id=project_id,
            ticket_key="second",
            patch_json={"completion_evidence_json": {"automatic_delivery": {"repair_count": 2}}},
        )
        managed = None
        if control == "managed":
            from tests.integration.test_repositories.test_managed_upgrade import prepare
            from tests.integration.test_repositories.test_upgrade_continuation import finish

            prepare(session, old)
            middle = QueuedScheduler()
            managed = finish(session, middle)
            old = middle
        try:
            with ThreadPoolExecutor(1) as workers:
                work = workers.submit(old.run)
                try:
                    assert ready.wait(5), state(session, project_id)
                    session.expire_all()
                    original = deepcopy(
                        repo.brief(
                            project_id=project_id, ticket_key="second"
                        ).ticket.completion_evidence_json["automatic_delivery"]
                    )
                    execution = original[phase]["execution"]
                    assert execution["process_identity"]["pid"] == processes[0].pid
                    assert execution["process_identity"]["started"]
                    if control != "surviving":
                        processes[0].terminate()
                        processes[0].wait(timeout=3)
                    if control == "missing-session":
                        changed = deepcopy(original)
                        changed["sessions"].pop(phase)
                        # Exercise the session check, beyond the evidence-integrity fence.
                        task_delivery._save_evidence(repo, project_id, "second", changed)
                    elif control == "authority":
                        repo.update_ticket(
                            project_id=project_id,
                            ticket_key="second",
                            patch_json={"context_json": {"contract_revision": 2}},
                        )
                    elif control == "settings":
                        agents = deepcopy(state(session, project_id)["agents"])
                        agents["delivery_agent"]["instructions"] = "Changed frozen instructions"
                        task_delivery._update_delivery(repo, project_id, "deliver", agents=agents)
                    elif control == "missing-owner":
                        changed = deepcopy(original)
                        changed[phase]["execution"]["process_identity"] = None
                        task_delivery._save_evidence(repo, project_id, "second", changed)
                    elif control == "stop":
                        task_delivery._update_delivery(
                            repo, project_id, "deliver", status="stopped", reason="Operator Stop"
                        )
                    elif control in {"failed", "exhausted"}:
                        changed = deepcopy(original)
                        if control == "failed":
                            changed[phase]["error"] = "Native approval denied"
                        else:
                            changed["repair_count"] = 3
                        task_delivery._save_evidence(repo, project_id, "second", changed)
                    # A fresh daemon has no prior in-memory invocation registry.
                    # Keep the old callback to exercise late-result fencing below.
                    with service._active_invocations_lock:
                        service._active_invocations.pop(execution["invocation_id"])
                    if control == "shared":
                        (root / "notes").write_text("while interrupted")
                    startup(session, new)
                    startup(session, new)
                    if control in {"retired", "dirty", "shared", "managed"}:
                        assert len(new.jobs) == 1, state(session, project_id)
                        if control == "shared":
                            assert (
                                "worktree_snapshot"
                                not in state(session, project_id)["continuation_intent"]
                            )
                            (root / "notes").write_text("while requeued")
                        pending = repo.brief(project_id=project_id, ticket_key="second").ticket
                        assert (
                            "owned_work"
                            not in pending.completion_evidence_json["automatic_delivery"]
                        )
                        new.run()
                        if control == "shared":
                            assert (root / "notes").read_text() == "while requeued"
                        current = repo.brief(project_id=project_id, ticket_key="second").ticket
                        assert current.status == "complete", state(session, project_id).get(
                            "reason"
                        )
                        result = current.completion_evidence_json["automatic_delivery"]
                        assert result["attempt"] == original["attempt"]
                        assert result["repair_count"] == 2
                        receipts = invocation_receipts({"automatic_delivery": result})
                        assert len(receipts) == len(calls)
                        assert execution["invocation_id"] in {
                            r["execution"]["invocation_id"] for r in receipts
                        }
                        assert result["sessions"] == original["sessions"] or phase == "delivery"
                        assert (phase, f"retained-{phase}") in calls
                        if phase == "review":
                            assert [p for p, _ in calls] == ["delivery", "review", "review"]
                            assert result["delivery"] == original["delivery"]
                        if managed:
                            from stackos.repositories.managed_upgrades import (
                                ManagedUpgradeRepository,
                            )

                            upgraded = ManagedUpgradeRepository(session).status(
                                managed["upgrade_id"],
                                daemon_generation=task_delivery._admission_id(new),
                            )
                            assert upgraded["checkpoint_refs"] == managed["checkpoint_refs"]
                            assert upgraded["checkpoints"][0]["continuation_state"] == "settled"
                            assert not upgraded["recovery_required"]
                            finish(session, new, revision=managed["revision"])
                            assert not new.jobs
                    else:
                        assert not new.jobs
                        assert state(session, project_id)["status"] == "stopped"
                        assert state(session, project_id)["reason"]
                        if control in {"surviving", "missing-owner"}:
                            assert (
                                task_delivery.delivery_capacity(session, new)["projects"][0][
                                    "running_count"
                                ]
                                == 1
                            )
                            later = QueuedScheduler()
                            startup(session, later)
                            assert not later.jobs
                            assert (
                                task_delivery.delivery_capacity(session, later)["projects"][0][
                                    "running_count"
                                ]
                                == 1
                            )
                            with pytest.raises(Exception, match="still retiring"):
                                task_delivery._retain_reservation(state(session, project_id))
                            if control == "surviving":
                                processes[0].terminate()
                                processes[0].wait(timeout=3)
                                # Only an explicit later handoff can reconcile
                                # this exact, now-retired owner; no auto retry.
                                task_delivery._retain_reservation(state(session, project_id))
                                assert not later.jobs
                    before_late = deepcopy(
                        repo.brief(
                            project_id=project_id, ticket_key="second"
                        ).ticket.completion_evidence_json
                    )
                finally:
                    for child in processes:
                        if child.poll() is None:
                            child.terminate()
                            child.wait(timeout=3)
                    release.set()
                work.result(timeout=5)
            session.expire_all()
            assert (
                repo.brief(
                    project_id=project_id, ticket_key="first"
                ).ticket.completion_evidence_json
                == accepted
            )
            if control != "stop":
                assert (
                    repo.brief(
                        project_id=project_id, ticket_key="second"
                    ).ticket.completion_evidence_json
                    == before_late
                )
        finally:
            release.set()


@pytest.mark.parametrize(
    ("observations", "expected_baselines", "expected_total", "expected_final"),
    [
        ((1,), (15,), 45, "measured"),
        ((1, 2), (15, 30), 60, "measured"),
        ((None, 2), (None, None), 15, "missing_baseline"),
        ((1, None), (15, None), 30, "missing_baseline"),
    ],
)
def test_runtime_resume_history_and_usage_survive_projection_rebuild(
    delivery_engine,
    project_id,
    tmp_path,
    monkeypatch,
    observations,
    expected_baselines,
    expected_total,
    expected_final,
):
    """Real restart producer -> preceding usage -> ticket/task/project readers."""
    root = tmp_path / "source"
    root.mkdir()
    git(root, "init")
    git(root, "config", "user.name", "Fixture")
    git(root, "config", "user.email", "fixture@example.test")
    git(root, "commit", "--allow-empty", "-m", "baseline")
    pauses = len(observations)
    ready, release = [Event() for _ in observations], Event()
    children, resumed_baselines, interrupted_ids = [], [], []
    review_calls = 0
    current_usage = None
    attach = task_delivery._record_native_session
    run = service.run_agent

    def attach_usage(factory, call, **kwargs):
        attach(factory, call, **kwargs)
        if call.scope.phase == "review" and review_calls <= pauses and current_usage is not None:
            service._observe_usage(call, current_usage)
            task_delivery._record_execution_transition(
                factory, call, True, handoff_id=kwargs["handoff_id"]
            )

    def observe_resume(*args, **kwargs):
        if kwargs.get("resume_thread_id"):
            resumed_baselines.append(deepcopy(kwargs.get("previous_usage")))
        return run(*args, **kwargs)

    def native(_dir, _instructions, prompt, _schema, *, on_session, process_control, **kwargs):
        nonlocal review_calls, current_usage
        phase = json.loads(prompt)["phase"]
        thread = f"measured-{phase}"
        if phase == "delivery":
            on_session(thread)
            git(root, "commit", "--allow-empty", "-m", "delivered candidate")
            measured = usage_snapshot("runtime-fixture", "session", 10, 5)
        else:
            review_calls += 1
            factor = observations[review_calls - 1] if review_calls <= pauses else review_calls
            current_usage = (
                usage_snapshot("runtime-fixture", "session", factor * 10, factor * 5)
                if factor is not None
                else None
            )
            if review_calls <= pauses:
                child = process_control.spawn(
                    [
                        sys.executable,
                        "-c",
                        "import time; print('ready', flush=True); time.sleep(30)",
                    ],
                    stdout=subprocess.PIPE,
                    text=True,
                )
                children.append(child)
                assert child.stdout.readline().strip() == "ready"
                child.stdout.close()
                on_session(thread)
                ready[review_calls - 1].set()
                assert release.wait(15)
                child.wait(timeout=3)
                return AgentRunResult(
                    child.returncode, thread_id=thread, error="Interrupted fixture"
                )
            assert kwargs["resume_thread_id"] == thread
            on_session(thread)
            measured = current_usage
        return AgentRunResult(
            0,
            thread_id=thread,
            usage=measured,
            result=generic_result(outputs={"commit_sha": git(root, "rev-parse", "HEAD")}),
        )

    use_codex_native(monkeypatch, native)
    monkeypatch.setattr(task_delivery, "run_agent", observe_resume)
    monkeypatch.setattr(task_delivery, "_record_native_session", attach_usage)
    with Session(delivery_engine) as session:
        prepared_task(session, project_id)
        repo = TrackerRepository(session)
        scheduler = QueuedScheduler()
        submit(session, project_id, root, scheduler)
        predecessor = {"accepted": "independent predecessor"}
        repo.update_ticket(
            project_id=project_id,
            ticket_key="first",
            patch_json={"status": "complete", "completion_evidence_json": predecessor},
        )
        repo.update_ticket(
            project_id=project_id,
            ticket_key="second",
            patch_json={"completion_evidence_json": {"automatic_delivery": {"repair_count": 2}}},
        )
        with ThreadPoolExecutor(max_workers=pauses + 1) as workers:
            futures = [workers.submit(scheduler.run)]
            try:
                for index, announced in enumerate(ready):
                    assert announced.wait(5)
                    session.expire_all()
                    automatic = repo.brief(
                        project_id=project_id, ticket_key="second"
                    ).ticket.completion_evidence_json["automatic_delivery"]
                    execution = automatic["review"]["execution"]
                    interrupted_ids.append(execution["invocation_id"])
                    assert automatic["attempt"] == 1 and automatic["repair_count"] == 2
                    children[index].terminate()
                    children[index].wait(timeout=3)
                    with service._active_invocations_lock:
                        service._active_invocations.pop(execution["invocation_id"])
                    scheduler = QueuedScheduler()
                    startup(session, scheduler)
                    startup(session, scheduler)
                    assert len(scheduler.jobs) == 1
                    futures.append(workers.submit(scheduler.run))
                futures[-1].result(timeout=5)
                session.expire_all()
                evidence = deepcopy(
                    repo.brief(
                        project_id=project_id, ticket_key="second"
                    ).ticket.completion_evidence_json
                )
            finally:
                for child in children:
                    if child.poll() is None:
                        child.terminate()
                        child.wait(timeout=3)
                release.set()
            for future in futures:
                future.result(timeout=5)
        automatic = evidence["automatic_delivery"]
        assert automatic["attempt"] == 1 and automatic["repair_count"] == 2
        assert len(automatic["runtime_interruptions"]) == pauses
        receipts = invocation_receipts(evidence)
        ids = [r["execution"]["invocation_id"] for r in receipts]
        assert len(ids) == len(set(ids)) == pauses + 2
        assert set(interrupted_ids) <= set(ids)
        assert [u["snapshot"]["total"] if u else None for u in resumed_baselines] == list(
            expected_baselines
        )
        final_usage = automatic["review"]["usage"]
        assert (
            final_usage["status"] if final_usage["status"] == "measured" else final_usage["reason"]
        ) == expected_final

        # Overlapping archive/current/retained copies must not add an invocation.
        copied = deepcopy(evidence)
        copied["automatic_delivery"]["attempts"] = [
            {"attempt": 1, "delivery": automatic["delivery"], "review": automatic["review"]}
        ]
        copied["automatic_delivery"]["upgrade_interruptions"] = deepcopy(
            automatic["runtime_interruptions"]
        )
        repo.update_ticket(
            project_id=project_id,
            ticket_key="second",
            patch_json={"completion_evidence_json": copied},
        )
        assert len(invocation_receipts(copied)) == pauses + 2

        def read_consumers():
            with Session(delivery_engine) as reader:
                fresh_repo = TrackerRepository(reader)
                brief = fresh_repo.brief(project_id=project_id, ticket_key="second")
                assert brief.ticket.status == "complete"
                assert brief.ticket.completion_evidence_json == copied
                assert (
                    fresh_repo.brief(
                        project_id=project_id, ticket_key="first"
                    ).ticket.completion_evidence_json
                    == predecessor
                )
                metrics = [
                    brief.ticket.agent_stats,
                    brief.task.agent_stats,
                    fresh_repo.agent_stats(project_id=project_id).totals,
                ]
                for item in metrics:
                    assert item.launch_attempts == pauses + 2
                    assert item.reported_usage.total == expected_total
                refresh = usage_refresh(reader, project_id, None, task_key="deliver")
                assert (
                    next(t for t in refresh["tickets"] if t["key"] == "second")["agent_stats"][
                        "reported_usage"
                    ]["total"]
                    == expected_total
                )
                return [item.model_dump() for item in metrics]

        before = read_consumers()
        for _ in range(2):
            initialize_receipt_projection(session.connection())
            session.commit()
            assert read_consumers() == before
