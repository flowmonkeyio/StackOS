"""Managed upgrade uses real delivery persistence and exact native ownership."""

import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event

import pytest
from sqlmodel import Session

from stackos import task_delivery
from stackos.repositories.base import ConflictError
from stackos.repositories.tracker import TrackerRepository
from tests.integration.test_repositories.test_task_delivery import (
    QueuedScheduler,
    generic_result,
    git,
    git_project,  # noqa: F401 -- real disposable Git baseline
    native_source_fixtures,  # noqa: F401 -- native source admission
    prepared_task,
    submit,
    use_codex_native,
)
from tests.integration.test_repositories.test_task_delivery import (
    delivery_engine as delivery_engine,
)

IDENTITY = dict(
    upgrade_id="fixture-upgrade", source_identity="source-build", target_identity="target-build"
)
NEXT = dict(upgrade_id="next-upgrade", source_identity="target-build", target_identity="next-build")


def prepare(session, scheduler, **kwargs):
    return task_delivery.prepare_managed_upgrade(
        session_factory=lambda: Session(session.get_bind()),
        scheduler=scheduler,
        expected_revision=kwargs.pop("expected_revision", 0),
        **(IDENTITY | kwargs),
    )


def finish(session, scheduler, prepared, **changes):
    return task_delivery.finish_managed_upgrade(
        session_factory=lambda: Session(session.get_bind()),
        scheduler=scheduler,
        upgrade_id=prepared["upgrade_id"],
        target_identity=prepared["target_identity"],
        expected_revision=prepared["revision"],
        postflight={
            "target_identity": prepared["target_identity"],
            "daemon_generation": task_delivery._admission_id(scheduler),
            "health_ok": True,
            "doctor_exit_code": 0,
            "doctor_evidence_ref": "fixture:doctor:exit-0",
            **changes,
        },
    )


def test_prepare_checkpoints_queue_without_changing_lifecycle(session, project_id, tmp_path):
    prepared_task(session, project_id)
    scheduler = QueuedScheduler()
    submit(session, project_id, tmp_path, scheduler)
    stale_callback, options = scheduler.jobs[0]
    repo = TrackerRepository(session)
    before = repo.get(project_id=project_id, task_key="deliver")
    result = prepare(session, scheduler)
    assert result["status"] == "quiesced"
    assert len(result["checkpoint_refs"]) == 1
    session.expire_all()
    after = repo.get(project_id=project_id, task_key="deliver")
    assert after.tasks[0].status == before.tasks[0].status
    assert [(t.key, t.status, t.completion_evidence_json) for t in after.tickets] == [
        (t.key, t.status, t.completion_evidence_json) for t in before.tickets
    ]
    state = after.tasks[0].metadata_json["delivery"]
    checkpoint = state["upgrade_checkpoint"]
    assert state["status"] == "queued" and not state["slot_reserved"]
    assert checkpoint["handoff_id"] == before.tasks[0].metadata_json["delivery"]["handoff_id"]
    assert checkpoint["status"] == "quiesced" and checkpoint["phase"] is None
    assert scheduler.jobs == []
    stale_callback(**options["kwargs"])
    assert prepare(session, scheduler) == result
    with Session(session.get_bind()) as reopened:
        from stackos.repositories.managed_upgrades import ManagedUpgradeRepository

        assert ManagedUpgradeRepository(reopened).status(IDENTITY["upgrade_id"]) == result
    with pytest.raises(ConflictError, match="fenced"):
        (tmp_path / "next").mkdir()
        submit(session, project_id, tmp_path / "next", scheduler, task_key="unrelated")


def test_unknown_running_owner_holds_fence_and_retains_evidence(session, project_id, tmp_path):
    prepared_task(session, project_id)
    scheduler = QueuedScheduler()
    submit(session, project_id, tmp_path, scheduler)
    repo = TrackerRepository(session)
    task_delivery._update_delivery(
        repo, project_id, "deliver", status="running", ticket_key="first"
    )
    retained = {
        "automatic_delivery": {
            "attempt": 2,
            "repair_count": 1,
            "delivery": {"launch": {"agent": "fixture"}},
        }
    }
    repo.update_ticket(
        project_id=project_id,
        ticket_key="first",
        patch_json={"status": "in-progress", "completion_evidence_json": retained},
    )
    before = deepcopy(repo.brief(project_id=project_id, ticket_key="first").ticket)
    with pytest.raises(ConflictError) as held:
        prepare(session, scheduler)
    assert held.value.data["status"] == "held"
    assert "unknown_native_owner" in str(held.value.data)
    session.expire_all()
    after = repo.brief(project_id=project_id, ticket_key="first").ticket
    assert (
        after.status == before.status
        and after.completion_evidence_json == before.completion_evidence_json
    )
    assert (
        repo.get(project_id=project_id, task_key="deliver")
        .tasks[0]
        .metadata_json["delivery"]["status"]
        == "running"
    )


@pytest.mark.parametrize(
    "phase,late",
    [
        ("delivery", "result"),
        ("review", "result"),
        ("mirror", "result"),
        ("delivery", "exception"),
        ("review", "exception"),
        ("mirror", "exception"),
        ("mirror", "legacy-hold"),
        ("delivery", "unconfirmed"),
    ],
)
def test_real_process_checkpoint_and_late_callback_preserve_original_phase(
    delivery_engine, project_id, tmp_path, monkeypatch, phase, late
):
    from stackos.host_mcp import service
    from stackos.host_mcp.result import AgentRunResult
    from stackos.repositories.run_plans import RunPlanRepository

    root = tmp_path / "source"
    root.mkdir()
    git(root, "init")
    git(root, "config", "user.name", "Fixture")
    git(root, "config", "user.email", "fixture@example.test")
    git(root, "commit", "--allow-empty", "-m", "baseline")
    head = git(root, "rev-parse", "HEAD")
    if late == "legacy-hold":
        (root / "local.txt").write_text("pre-existing work")
    scheduler, ready = QueuedScheduler(), Event()
    native, launches = [], []
    if late == "unconfirmed":
        from stackos.host_mcp.agent_execution import ManagedProcessControl

        stop = ManagedProcessControl.stop

        def unconfirmed(control, *args, **kwargs):
            stop(control, *args, **kwargs)
            return "unconfirmed"  # A missing confirmation must remain a hold, even after exit.

        monkeypatch.setattr(ManagedProcessControl, "stop", unconfirmed)

    def execute(
        _directory, _instructions, prompt, _schema, *, on_session, process_control, **_kwargs
    ):
        current = json.loads(prompt)["phase"]
        launches.append(current)
        thread = f"original-{current}"
        on_session(thread)
        if late == "legacy-hold" and len(launches) > 1:
            launches[-1] = (current, _kwargs.get("resume_thread_id"))
            return AgentRunResult(0, thread_id=thread, result=generic_result("blocked"))
        if phase == "review" and current == "delivery":
            return AgentRunResult(
                0, thread_id=thread, result=generic_result(outputs={"commit_sha": head})
            )
        script = (
            "from pathlib import Path; import time; "
            "Path('credentials.txt').write_text('owned fixture contents'); "
            "print('ready', flush=True); time.sleep(30)"
        )
        process = process_control.spawn(
            [sys.executable, "-c", script], cwd=root, stdout=subprocess.PIPE, text=True
        )
        native.append(process)
        assert process.stdout.readline().strip() == "ready"
        process.stdout.close()
        ready.set()
        process.wait(timeout=10)
        if late == "exception":
            raise RuntimeError("controlled late native exception")
        # Simulate a buffered successful payload crossing retirement. It must
        # remain observation, never acceptance of the fenced phase.
        return AgentRunResult(
            0, thread_id=thread, result=generic_result(outputs={"commit_sha": head})
        )

    use_codex_native(monkeypatch, execute)
    with Session(delivery_engine) as session:
        repo = TrackerRepository(session)
        scope = {}
        task_key, ticket_key = "deliver", "first"
        if phase == "mirror":
            plans = RunPlanRepository(session)
            plan = plans.create(
                project_id=project_id,
                run_plan_json={
                    "schema_version": "stackos.run-plan.v1",
                    "key": "upgrade-mirror",
                    "title": "Fixture",
                    "steps": [{"id": "deliver", "title": "Deliver"}],
                },
            ).data
            started = plans.start(plan.id, project_id=project_id)
            plans.claim_step(run_plan_id=plan.id, run_id=started.run_id, step_id="deliver")
            scope = {"run_plan_id": plan.id, "step_id": "deliver"}
            task_key, ticket_key = f"workflow-{plan.id}", f"workflow-{plan.id}-deliver"
        else:
            prepared_task(session, project_id)
        submit(session, project_id, root, scheduler, task_key=task_key, **scope)
        try:
            with ThreadPoolExecutor() as workers:
                running = workers.submit(scheduler.run)
                assert ready.wait(5)
                session.expire_all()
                before = repo.brief(project_id=project_id, ticket_key=ticket_key).ticket
                evidence = deepcopy(before.completion_evidence_json["automatic_delivery"])
                if late == "unconfirmed":
                    with pytest.raises(ConflictError) as held:
                        prepare(session, scheduler)
                    result = held.value.data
                else:
                    result = prepare(session, scheduler)
                running.result(timeout=3)
            assert result["status"] == ("held" if late == "unconfirmed" else "quiesced")
            session.expire_all()
            task = repo.get(project_id=project_id, task_key=task_key).tasks[0]
            checkpoint = task.metadata_json["delivery"]["upgrade_checkpoint"]
            after = repo.brief(project_id=project_id, ticket_key=ticket_key).ticket
            retained = after.completion_evidence_json["automatic_delivery"]
            original_phase = "delivery" if phase == "mirror" else phase
            assert checkpoint["phase"] == original_phase and checkpoint["attempt"] == 1
            if late == "unconfirmed":
                assert checkpoint["issues"] == ["native_retirement_unconfirmed"]
            else:
                assert checkpoint["issues"] == [] and checkpoint["status"] == "quiesced"
                assert "worktree_snapshot" not in checkpoint
                assert "launch_baseline_clean" not in checkpoint
                assert "credentials.txt" not in json.dumps(checkpoint)
            assert "owned fixture contents" not in json.dumps(checkpoint)
            assert retained["sessions"] == evidence["sessions"]
            assert retained.get("repair_count") == evidence.get("repair_count")
            assert retained["candidate"] == evidence["candidate"]
            assert retained[original_phase].get("validated_outcome") is None
            assert not retained[original_phase].get("cancelled")
            assert after.status == before.status == "in-progress"
            assert task.metadata_json["delivery"]["status"] == "running"
            assert not task.metadata_json["delivery"]["slot_reserved"]
            assert native[0].poll() is not None and not service.usage_executions(project_id)
            assert launches == (["delivery", "review"] if phase == "review" else ["delivery"])
            if phase == "review":
                assert retained["delivery"] == evidence["delivery"]
            if phase == "mirror":
                assert plans.get_step(plan.id, "deliver").status == "running"
            if late != "unconfirmed":
                assert prepare(session, scheduler) == result
            if late == "legacy-hold":
                from stackos.repositories.managed_upgrades import ManagedUpgradeRepository

                # Recreate the earlier validator's refusal after confirmed retirement.
                middle = QueuedScheduler()
                with monkeypatch.context() as legacy:

                    def refuse_dirty(_session, _task, _state, original, **_kwargs):
                        original["launch_baseline_clean"] = False
                        original["worktree_snapshot"] = {"head_commit_sha": head}
                        raise task_delivery.ValidationError(
                            "Dirty checkpoint has no attributable delivery baseline"
                        )

                    legacy.setattr(task_delivery, "_validate_upgrade_checkpoint", refuse_dirty)
                    held = finish(session, middle, result)
                assert held["status"] == "partial" and not middle.jobs
                session.expire_all()
                original = repo.get(project_id=project_id, task_key=task_key).tasks[0]
                previous = original.metadata_json["delivery"]["upgrade_checkpoint"]
                (root / "local.txt").write_text("newer outside edit")
                with monkeypatch.context() as check:
                    check.setattr(task_delivery, "quiesce_task_invocations", pytest.fail)
                    check.setattr(middle, "remove_job", pytest.fail)
                    carried = prepare(session, middle, **NEXT)
                    assert prepare(session, middle, **NEXT) == carried
                assert carried["status"] == "quiesced" and carried["fenced"]
                assert carried["checkpoint_refs"] == result["checkpoint_refs"]
                target = QueuedScheduler()
                with pytest.raises(ConflictError, match="postflight"):
                    finish(session, target, carried, doctor_exit_code=1)
                assert not target.jobs
                continued = finish(session, target, carried)
                assert continued["status"] == "continued" and len(target.jobs) == 1
                session.expire_all()
                state = (
                    repo.get(project_id=project_id, task_key=task_key)
                    .tasks[0]
                    .metadata_json["delivery"]
                )
                assert state["upgrade_checkpoint_history"] == [previous]
                assert ManagedUpgradeRepository(session).status(IDENTITY["upgrade_id"]) == held
                target.run()
                assert launches == ["delivery", ("delivery", "original-delivery")]
                session.expire_all()
                resumed = repo.brief(project_id=project_id, ticket_key=ticket_key).ticket
                assert "owned_work" not in resumed.completion_evidence_json["automatic_delivery"]
                assert (root / "local.txt").read_text() == "newer outside edit"
        finally:
            for process in native:
                if process.poll() is None:
                    process.terminate()
                    process.wait(timeout=3)


@pytest.mark.parametrize(
    "damage",
    [
        "authority",
        "slot",
        "native",
        "malformed",
        "live",
        "foreign",
        "stale",
        "source",
        "runtime",
        "postflight",
    ],
)
def test_later_upgrade_requires_proven_retirement_and_original_authority(
    session, project_id, tmp_path, monkeypatch, damage
):
    from stackos.db.models import ManagedUpgrade, TrackerTask
    from stackos.host_mcp import service
    from stackos.repositories.managed_upgrades import ManagedUpgradeRepository

    prepared_task(session, project_id)
    source, middle = QueuedScheduler(), QueuedScheduler()
    root = tmp_path / "first"
    root.mkdir()
    submit(session, project_id, root, source)
    prepared = prepare(session, source)
    ref = prepared["checkpoint_refs"][0]
    original = session.get(TrackerTask, ref["task_id"])
    original.context_json = {"contract_revision": "changed after capture"}
    session.add(original)
    session.commit()
    held = finish(session, middle, prepared)
    assert held["status"] == "partial" and not middle.jobs
    session.expire_all()
    metadata = deepcopy(original.metadata_json)
    state = metadata["delivery"]
    checkpoint = state["upgrade_checkpoint"]
    previous = session.get(ManagedUpgrade, IDENTITY["upgrade_id"])
    if damage == "slot":
        state["slot_reserved"] = True
    elif damage in {"native", "malformed"}:
        cursor = {"phase": "delivery", "attempt": 1, "ticket_key": "first"}
        checkpoint.update(**cursor, invocations=[{"invocation_id": "original", **cursor}])
        checkpoint["retirement"] = {
            "original": None if damage == "malformed" else {"outcome": "stopped", "retired": False}
        }
    elif damage == "live":
        scope = service.AgentExecutionScope(project_id, "deliver", "first", "fixture")
        invocation = service.ActiveInvocation("unexpected", scope, "codex", None, "fixture")
        monkeypatch.setitem(service._active_invocations, "unexpected", invocation)
    elif damage == "foreign":
        previous.checkpoint_refs_json = [{**ref, "task_id": ref["task_id"] + 1}]
    elif damage == "stale":
        del state["upgrade_checkpoint"]
    elif damage == "source":
        previous.target_identity = "other-build"
    elif damage == "runtime":
        middle.managed_upgrade_identity = "different-running-build"
    elif damage == "postflight":
        previous.postflight_json = {}
    original.metadata_json = metadata
    session.add_all([original, previous])
    session.commit()
    other = tmp_path / "second"
    other.mkdir()
    submit(session, project_id, other, middle, task_key="unrelated")
    assert len(middle.jobs) == 1
    if damage != "authority":
        with pytest.raises(ConflictError) as rejected:
            prepare(session, middle, **NEXT)
        if damage == "live":
            assert rejected.value.data["code"] == "uncheckpointed_native_owner"
            assert not invocation.process_control.cancelled.is_set()
        assert len(middle.jobs) == 1
        session.expire_all()
        assert ManagedUpgradeRepository(session).active() is None
        assert original.metadata_json == metadata
        return

    carried = prepare(session, middle, **NEXT)
    assert carried["status"] == "quiesced" and len(carried["checkpoint_refs"]) == 2
    target = QueuedScheduler()
    result = finish(session, target, carried)
    assert result["status"] == "partial" and not result["fenced"]
    blocked = next(item for item in result["checkpoints"] if item["task_id"] == ref["task_id"])
    assert blocked["status"] == "held" and "authorization" in str(blocked["issues"])
    assert len(target.jobs) == 1 and target.jobs[0][1]["kwargs"]["task_key"] == "unrelated"


def test_atomic_cross_project_capture_and_exclusions(session, project_id, tmp_path, monkeypatch):
    from stackos.db.models import ManagedUpgrade
    from stackos.repositories.projects import ProjectRepository

    other = (
        ProjectRepository(session).create(slug="other", name="Other", domain="fixture.test").data.id
    )
    scheduler = QueuedScheduler()
    for identity, name in ((project_id, "one"), (other, "two")):
        prepared_task(session, identity)
        root = tmp_path / name
        root.mkdir()
        submit(session, identity, root, scheduler)
    repo = TrackerRepository(session)
    # Pre-existing manual/stopped/failed work is retained and never captured.
    for name, status in (("manual", None), ("stopped", "stopped"), ("failed", "stopped")):
        repo.create_task(project_id=project_id, key=name, title=name)
        if status:
            task_delivery._update_delivery(repo, project_id, name, status=status, handoff_id=name)
    checkpoint = task_delivery._checkpoint_task
    count = 0

    def fail_second(*args):
        nonlocal count
        count += 1
        if count == 2:
            raise RuntimeError("controlled preparation write failure")
        return checkpoint(*args)

    monkeypatch.setattr(task_delivery, "_checkpoint_task", fail_second)
    with pytest.raises(RuntimeError, match="write failure"):
        prepare(session, scheduler)
    with Session(session.get_bind()) as fresh:
        assert fresh.get(ManagedUpgrade, IDENTITY["upgrade_id"]) is None
        for identity in (project_id, other):
            task = TrackerRepository(fresh).get(project_id=identity, task_key="deliver").tasks[0]
            assert "upgrade_checkpoint" not in task.metadata_json["delivery"]
    assert len(scheduler.jobs) == 2
    monkeypatch.setattr(task_delivery, "_checkpoint_task", checkpoint)
    result = prepare(session, scheduler)
    assert {ref["project_id"] for ref in result["checkpoint_refs"]} == {project_id, other}
    assert scheduler.jobs == []


def test_registration_race_holds_until_exact_callback_acknowledges_retirement(
    delivery_engine, project_id, tmp_path
):
    from stackos.repositories.managed_upgrades import ManagedUpgradeRepository

    entered, release = Event(), Event()

    class Delayed(QueuedScheduler):
        def add_job(self, function, **options):
            entered.set()
            assert release.wait(10)
            super().add_job(function, **options)

    scheduler = Delayed()
    with Session(delivery_engine) as session:
        prepared_task(session, project_id)

    def admit():
        with Session(delivery_engine) as session:
            return submit(session, project_id, tmp_path, scheduler)

    with ThreadPoolExecutor() as workers:
        admission = workers.submit(admit)
        assert entered.wait(5)
        try:
            with Session(delivery_engine) as session:
                with pytest.raises(ConflictError) as held:
                    prepare(session, scheduler)
                assert "callback_retirement_unconfirmed" in str(held.value.data)
                revision = held.value.data["revision"]
                with pytest.raises(ConflictError, match="revision"):
                    prepare(session, scheduler, expected_revision=revision - 1)
        finally:
            release.set()
        admission.result(timeout=3)
    assert scheduler.jobs == []
    with Session(delivery_engine) as session:
        result = prepare(session, scheduler, expected_revision=revision)
        assert result["status"] == "quiesced"
        assert ManagedUpgradeRepository(session).active().revision == revision + 1


def test_terminal_result_winner_is_never_checkpointed(session, project_id, tmp_path, monkeypatch):
    from stackos.host_mcp.result import AgentRunResult

    prepared_task(session, project_id)
    scheduler = QueuedScheduler()
    head = git(tmp_path, "rev-parse", "HEAD")

    def complete(*_args, on_session, **_kwargs):
        thread = f"native-{len(calls)}"
        calls.append(thread)
        on_session(thread)
        return AgentRunResult(
            0, thread_id=thread, result=generic_result(outputs={"commit_sha": head})
        )

    calls = []
    use_codex_native(monkeypatch, complete)
    submit(session, project_id, tmp_path, scheduler)
    scheduler.run()
    session.expire_all()
    before = TrackerRepository(session).get(project_id=project_id, task_key="deliver")
    assert all(ticket.status == "complete" for ticket in before.tickets)
    result = prepare(session, scheduler)
    assert result["status"] == "quiesced" and result["checkpoint_refs"] == []
    after = TrackerRepository(session).get(project_id=project_id, task_key="deliver")
    assert after.model_dump() == before.model_dump()


def test_fence_denies_new_setup_and_continuation_before_any_mutation(session, project_id):
    from sqlmodel import select

    from stackos.db.models import AgentRequest
    from stackos.project_setup_execution import continue_managed, start_managed

    scheduler = QueuedScheduler()
    prepare(session, scheduler)
    common = dict(
        project_id=project_id,
        session_factory=lambda: Session(session.get_bind()),
        scheduler=scheduler,
    )
    for operation in (
        lambda: start_managed(
            **common, mode="setup", workflow_keys=["engineering.tracked-delivery"]
        ),
        lambda: continue_managed(request_id=999, expected_revision=1, **common),
        lambda: continue_managed(
            request_id=999,
            expected_revision=1,
            question_id="pending-question",
            question_revision=1,
            answer="Continue setup",
            **common,
        ),
    ):
        with pytest.raises(ConflictError, match="fenced"):
            operation()
    assert session.exec(select(AgentRequest)).all() == []


def test_preparation_prevents_first_spawn_without_inventing_native_session(
    delivery_engine, project_id, tmp_path, monkeypatch
):
    ready = Event()
    scheduler = QueuedScheduler()

    def execute(*_args, process_control, **_kwargs):
        ready.set()
        assert process_control.cancelled.wait(5)
        process_control.spawn([sys.executable, "-c", "raise SystemExit('must never launch')"])

    use_codex_native(monkeypatch, execute)
    with Session(delivery_engine) as session:
        prepared_task(session, project_id)
        submit(session, project_id, tmp_path, scheduler)
        with ThreadPoolExecutor() as workers:
            running = workers.submit(scheduler.run)
            assert ready.wait(5)
            assert prepare(session, scheduler)["status"] == "quiesced"
            running.result(timeout=3)
        session.expire_all()
        repo = TrackerRepository(session)
        task = repo.get(project_id=project_id, task_key="deliver").tasks[0]
        checkpoint = task.metadata_json["delivery"]["upgrade_checkpoint"]
        assert checkpoint["native_never_spawned"] is True
        assert checkpoint["phase"] == "delivery" and checkpoint["attempt"] == 1
        receipt = repo.brief(project_id=project_id, ticket_key="first").ticket
        assert not receipt.completion_evidence_json["automatic_delivery"].get("sessions")
        assert receipt.status == "in-progress"


@pytest.mark.parametrize("status", ["deferred", "skipped"])
def test_terminal_queued_work_is_not_checkpointed(
    session, project_id, tmp_path, monkeypatch, status
):
    prepared_task(session, project_id)
    scheduler = QueuedScheduler()
    submit(session, project_id, tmp_path, scheduler)
    callback, options = scheduler.jobs[0]
    repo = TrackerRepository(session)
    for key in ("first", "second"):
        repo.update_ticket(
            project_id=project_id,
            ticket_key=key,
            patch_json={"status": status, "blocker_reason": "Explicit fixture decision"},
        )
    assert repo.get(project_id=project_id, task_key="deliver").tasks[0].status == status
    before = repo.brief(project_id=project_id, ticket_key="first").ticket
    assert prepare(session, scheduler)["checkpoint_refs"] == []
    monkeypatch.setattr(
        task_delivery, "run_agent", lambda *_a, **_kw: pytest.fail("terminal callback launched")
    )
    callback(**options["kwargs"])
    session.expire_all()
    assert repo.brief(project_id=project_id, ticket_key="first").ticket == before


@pytest.mark.parametrize("status", ["deferred", "skipped"])
def test_terminal_race_is_settled_not_resumable(session, project_id, tmp_path, monkeypatch, status):
    prepared_task(session, project_id)
    scheduler = QueuedScheduler()
    submit(session, project_id, tmp_path, scheduler)
    checkpoint_task = task_delivery._checkpoint_task
    changed = False

    def terminal_winner(session, task, checkpoint):
        nonlocal changed
        checkpoint_task(session, task, checkpoint)
        if "invocations" in checkpoint and not changed:
            changed = True
            repo = TrackerRepository(session)
            for key in ("first", "second"):
                repo.update_ticket(
                    project_id=project_id,
                    ticket_key=key,
                    patch_json={"status": status, "blocker_reason": "Explicit fixture decision"},
                    commit=False,
                )

    monkeypatch.setattr(task_delivery, "_checkpoint_task", terminal_winner)
    result = prepare(session, scheduler)
    assert result["checkpoints"][0]["status"] == "settled"
    session.expire_all()
    assert (
        TrackerRepository(session).get(project_id=project_id, task_key="deliver").tasks[0].status
        == status
    )


@pytest.mark.parametrize("owner_kind", ["request", "task"])
def test_shared_adapter_error_result_retains_unconfirmed_process(
    session, project_id, tmp_path, monkeypatch, owner_kind
):
    from types import SimpleNamespace

    from stackos.host_mcp import service
    from stackos.host_mcp.agent_execution import execute_json_agent
    from stackos.host_mcp.result import AgentRunResult
    from tests.integration.test_repositories.test_request_execution import launch, owner

    service.shutdown_usage()
    monkeypatch.setattr(service, "_collector", SimpleNamespace())
    controls, children = [], []

    def runner(directory, _instructions, _prompt, schema, *, process_control, **_kwargs):
        controls.append((process_control, process_control.stop))
        spawn = process_control.spawn

        def io_failure(*_args, **_kwargs):
            raise OSError("fixture pipe I/O failure after native spawn")

        def spawn_with_failed_io(*args, **kwargs):
            child = spawn(*args, **kwargs)
            children.append(child)
            monkeypatch.setattr(child, "communicate", io_failure)
            return child

        def unconfirmed(*_args, **_kwargs):
            process_control.cancelled.set()
            process_control.stop_error = "fixture group retirement unconfirmed"
            return "unconfirmed"

        monkeypatch.setattr(process_control, "spawn", spawn_with_failed_io)
        monkeypatch.setattr(process_control, "stop", unconfirmed)
        return execute_json_agent(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            directory,
            "{}",
            schema,
            "shared-adapter-fixture",
            lambda _: AgentRunResult(0),
            process_control=process_control,
        )

    try:
        if owner_kind == "request":
            _repo, request, _claim, execution = owner(session, project_id)
            result = launch(monkeypatch, tmp_path, execution, runner)
            assert result.exit_code is None and result.error
        else:
            prepared_task(session, project_id)
            scheduler = QueuedScheduler()
            use_codex_native(monkeypatch, runner)
            submit(session, project_id, tmp_path, scheduler)
            scheduler.run()
        assert children[0].poll() is None
        retained = service.uncheckpointed_invocations(set())
        with pytest.raises(ConflictError):
            prepare(session, QueuedScheduler())
        assert len(retained) == 1
        calls = (
            service.cancel_request_invocations(project_id, request.id)
            if owner_kind == "request"
            else service.cancel_task_invocations(project_id, "deliver")
        )
        assert len(calls) == 1 and not calls[0].retired.is_set()
        assert calls[0].process_retirement["outcome"] == "unconfirmed"
    finally:
        for control, stop in controls:
            monkeypatch.setattr(control, "stop", stop)
        calls = (
            service.cancel_request_invocations(project_id, request.id)
            if owner_kind == "request"
            else service.cancel_task_invocations(project_id, "deliver")
        )
        for call in calls:
            assert service.retire_invocation(call) == "stopped"
            assert call.retired.is_set()
        # Before the repair there is no retained invocation; clean up only the
        # saved exact controls so the red case cannot leak its owned child.
        for _control, stop in controls:
            assert stop() == "stopped"
        service.shutdown_usage()
        for child in children:
            child.wait(timeout=3)
            for pipe in (child.stdin, child.stdout, child.stderr):
                if pipe:
                    pipe.close()
