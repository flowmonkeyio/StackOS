"""Server lifecycle over authenticated REST and the finite computer transport.

Only Supabase HTTP and native outcomes are substituted here. Actual native and
local Supabase proof is retained separately by the lifecycle delivery receipt.
"""

import json
import time
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy

import pytest
from sqlmodel import Session, select

from stackos.local_runtime.exchange import InvocationExchange, InvocationReport
from stackos.repositories.tracker import TrackerRepository

pytest_plugins = [
    "tests.integration.test_routes.test_local_runtime_exchange",
    "tests.integration.test_routes.test_project_privacy",
]


@pytest.mark.parametrize("retired", [False, True])
def test_finished_known_report_waits_for_controller_release(connected, retired):
    from tests.integration.test_routes.test_local_runtime_exchange import offer, terminal

    exchange, connection, invocation, _, _ = offer(connected)
    exchange.poll(connection, None)
    exchange.report(connection, InvocationReport.model_validate(terminal(invocation)))
    invocation.finished = True
    if retired:
        invocation.retired.set()
    observed = exchange.poll(connection, invocation.invocation_id)
    assert observed["state"] == "completed"
    assert observed["needs_attention"] is False
    assert "launch" not in observed
    assert exchange.snapshot(connection)["needs_attention"] is False
    exchange.release(connection, invocation)


def prepare(connected, monkeypatch):
    client, settings, identity = connected
    jobs = []
    monkeypatch.setattr(
        client.app.state.scheduler, "add_job", lambda fn, **kw: jobs.append((fn, kw))
    )
    with Session(client.app.state.engine) as session:
        repo = TrackerRepository(session)
        repo.create_task(project_id=identity["project_id"], key="connected", title="Connected")
        repo.create_ticket(
            project_id=identity["project_id"], task_key="connected", key="build", title="Build"
        )
    computer = client.headers.pop("Authorization")
    login = client.post(
        "/api/v1/auth/login", json={"email": "owner@example.test", "password": "password123"}
    )
    assert login.status_code == 200
    client.headers["X-CSRF-Token"] = login.json()["csrf_token"]
    args = identity | {
        "task_key": "connected",
        "base_commit_sha": "a" * 40,
        "delivery_agent": {"name": "builder", "instructions": "Build", "model": "gpt-6.1-sol"},
        "review_agent": {"name": "reviewer", "instructions": "Review", "model": "gpt-6.1-sol"},
    }
    return client, settings, identity, computer, args, jobs


def start(client, args):
    return client.post("/api/v1/operations/tracker.startDelivery/call", json={"arguments": args})


def poll(client, identity, computer):
    return client.post(
        "/api/v1/operations/localRuntime.poll/call",
        json={"arguments": identity},
        headers={"Authorization": computer},
    )


def test_disconnected_computer_refuses_handoff(connected, monkeypatch):
    client, _, identity, computer, args, jobs = prepare(connected, monkeypatch)
    response = start(client, args)
    assert response.status_code == 409, response.text
    assert not jobs
    assert poll(client, identity, computer).json()["state"] == "idle"
    assert start(client, args | {"project_dir": "/server/path"}).status_code == 422


def _run_connected_scenario(connected, monkeypatch, mode):
    unknown = mode == "unknown"
    client, _, identity, computer, args, jobs = prepare(connected, monkeypatch)
    assert poll(client, identity, computer).json()["state"] == "idle"
    response = start(client, args)
    assert response.status_code == 200, response.text
    assert len(jobs) == 1
    assert start(client, args).status_code == 200
    assert len(jobs) == 1
    fn, job = jobs[0]
    with ThreadPoolExecutor() as pool:
        future = pool.submit(fn, **job["kwargs"])
        phases = (
            ["delivery"]
            if unknown or mode == "archives"
            else ["delivery", "review", "delivery"]
            if mode == "archive-repair"
            else ["delivery", "review"] * (2 if mode == "repair" else 1)
        )
        for index, phase in enumerate(phases):
            deadline = time.monotonic() + 10
            while True:
                received = poll(client, identity, computer).json()
                if received["state"] == "launch":
                    break
                assert not future.done(), future.exception()
                assert time.monotonic() < deadline, received
                time.sleep(0.01)
            assert received["scope"]["phase"] == phase
            if index >= 2:
                assert received["launch"]["resume_thread_id"] == phase + "-session"
                assert received["launch"]["candidate"]["base_commit_sha"] == "b" * 40
            assert "project_dir" not in received["launch"]
            duplicate = poll(client, identity, computer).json()
            assert duplicate["needs_attention"] and "launch" not in duplicate
            outcome = {
                "exit_code": 0,
                "thread_id": ("delivery" if mode == "same-session" else phase) + "-session",
                "result": {
                    "status": "repair"
                    if mode in {"repair", "archive-repair"} and index == 1
                    else "success",
                    "summary": "Checked",
                    "outputs": json.dumps(
                        {
                            "commit_sha": (
                                "c"
                                if index >= 2 or (mode == "wrong-sha" and phase == "review")
                                else "b"
                            )
                            * 40
                        }
                    ),
                    "followups": [],
                },
            }
            if mode == "archives" or (mode == "archive-repair" and index == 2):
                outcome["result"]["outputs"] = json.dumps(
                    {
                        "candidate": {
                            "kind": "archives",
                            "source": {
                                "path": "source.tar.gz",
                                "sha256": "a" * 64,
                                "root": "source",
                                "exclude": [],
                            },
                            "build": {
                                "path": "build.tar.gz",
                                "sha256": "b" * 64,
                                "root": "build",
                                "exclude": [],
                            },
                        }
                    }
                )
            report = {
                "invocation_id": received["invocation_id"],
                "attempt": received["scope"]["attempt"],
                "state": "unknown" if unknown else "completed",
            }
            if not unknown:
                report["outcome"] = outcome
            result = client.post(
                "/api/v1/operations/localRuntime.report/call",
                json={"arguments": identity | {"report": report}},
                headers={"Authorization": computer},
            )
            assert result.status_code == 200, result.text
        future.result(timeout=10)
    with Session(client.app.state.engine) as session:
        snapshot = TrackerRepository(session).get(
            project_id=identity["project_id"], task_key="connected"
        )
        ticket = snapshot.tickets[0]
        assert ticket.status == (
            "failed"
            if mode in {"unknown", "wrong-sha", "same-session", "archives", "archive-repair"}
            else "complete"
        )
        evidence = ticket.completion_evidence_json["automatic_delivery"]
        assert evidence["repair_count"] == (1 if mode in {"repair", "archive-repair"} else 0)
        assert len(evidence["sessions"]) == (
            0 if unknown else 1 if mode in {"same-session", "archives"} else 2
        )
    if unknown:
        assert poll(client, identity, computer).json()["state"] == "unknown"
        assert start(client, args).status_code == 409
        client.app.state.operation_services["local_invocations"] = InvocationExchange()
        assert poll(client, identity, computer).json()["state"] == "unknown"
        assert start(client, args).status_code == 409
    return client, identity, computer, args, jobs


@pytest.mark.parametrize("mode", ["success", "unknown", "repair", "wrong-sha", "same-session"])
def test_server_accepts_review_once_and_unknown_stops_admission(connected, monkeypatch, mode):
    _run_connected_scenario(connected, monkeypatch, mode)


@pytest.mark.parametrize("mode", ["archives", "archive-repair"])
def test_connected_archives_stop_with_failed_receipt_without_server_io(
    connected, monkeypatch, mode
):
    def unexpected_io(*args, **kwargs):
        pytest.fail("Connected archives must reject before server archive/Git access")

    monkeypatch.setattr("stackos.task_delivery._git", unexpected_io)
    monkeypatch.setattr("stackos.task_delivery.archive_candidate", unexpected_io)
    monkeypatch.setattr("stackos.task_delivery.archive_source_digest", unexpected_io)
    client, identity, computer, _args, jobs = _run_connected_scenario(connected, monkeypatch, mode)
    assert len(jobs) == 1
    assert poll(client, identity, computer).json()["state"] == "idle"
    with Session(client.app.state.engine) as session:
        snapshot = TrackerRepository(session).get(
            project_id=identity["project_id"], task_key="connected"
        )
        state = snapshot.tasks[0].metadata_json["delivery"]
        evidence = snapshot.tickets[0].completion_evidence_json["automatic_delivery"]
        assert state["status"] == "stopped"
        assert state["stop_context"]["code"] == "candidate_validation"
        assert evidence["delivery"]["validated_outcome"] is None
        assert evidence["delivery"]["exit_code"] == 0
        assert (
            "Archive candidates are not supported for connected computers"
            in (evidence["delivery"]["validation_error"])
        )
        assert evidence["delivery"]["result"]["status"] == "success"
        assert evidence["candidate"].get("kind") != "archives"
        assert evidence["sessions"]["delivery"]["thread_id"] == "delivery-session"
        if mode == "archive-repair":
            assert evidence["repair_count"] == 1
            assert len(evidence["attempts"]) == 1
            prior = evidence["attempts"][0]
            assert prior["delivery"]["validated_outcome"] == "success"
            assert prior["review"]["validated_outcome"] == "repair"
            assert prior["candidate"]["commit_sha"] == "b" * 40
            assert evidence["candidate"]["base_commit_sha"] == "b" * 40
            assert evidence["sessions"]["review"]["thread_id"] == "review-session"


def test_connected_archive_reconciliation_rejects_without_mutation(connected, monkeypatch):
    client, identity, computer, args, jobs = _run_connected_scenario(
        connected, monkeypatch, "wrong-sha"
    )

    def unexpected_io(*args, **kwargs):
        pytest.fail("Connected reconciliation must reject before server archive/Git access")

    monkeypatch.setattr("stackos.task_delivery._git", unexpected_io)
    monkeypatch.setattr("stackos.task_delivery.archive_candidate", unexpected_io)
    monkeypatch.setattr("stackos.task_delivery.archive_source_digest", unexpected_io)
    with Session(client.app.state.engine) as session:
        before = (
            TrackerRepository(session)
            .get(project_id=identity["project_id"], task_key="connected")
            .model_dump(mode="json")
        )
    request = {
        "ticket_key": "build",
        "expected_attempt": 1,
        "expected_repair_count": 0,
        "expected_delivery_thread_id": "delivery-session",
        "expected_review_thread_id": "review-session",
        "expected_backend_commit_sha": "b" * 40,
        "expected_delivery_receipt_digest": "a" * 64,
        "candidate": {
            "kind": "archives",
            **{
                key: {"path": key + ".tar.gz", "sha256": "a" * 64, "root": key, "exclude": []}
                for key in ("source", "build")
            },
        },
        "reason": "Explicit fixture reconciliation request",
    }
    recovery_args = {k: v for k, v in args.items() if k not in {"delivery_agent", "review_agent"}}
    response = start(client, recovery_args | {"reconcile_candidate": request})
    assert response.status_code == 422, response.text
    assert "Archive candidates are not supported for connected computers" in response.text
    assert len(jobs) == 1
    with Session(client.app.state.engine) as session:
        after = (
            TrackerRepository(session)
            .get(project_id=identity["project_id"], task_key="connected")
            .model_dump(mode="json")
        )
    assert after == before
    assert poll(client, identity, computer).json()["state"] == "idle"


@pytest.mark.parametrize("evidence_only", [False, True])
def test_connected_retry_retains_sessions_without_server_git(connected, monkeypatch, evidence_only):
    git_calls = []

    def unexpected_git(*args):
        git_calls.append(args)
        raise AssertionError("Connected delivery must not inspect the server filesystem")

    monkeypatch.setattr("stackos.task_delivery._git", unexpected_git)
    client, identity, computer, args, jobs = _run_connected_scenario(
        connected, monkeypatch, "wrong-sha"
    )
    with Session(client.app.state.engine) as session:
        repo = TrackerRepository(session)
        ticket = repo.brief(project_id=identity["project_id"], ticket_key="build").ticket
        original = deepcopy(ticket.completion_evidence_json["automatic_delivery"])
        assert original["candidate"]["commit_sha"] == "b" * 40
        patch = {"status": "in-progress"}
        if evidence_only:
            patch["context_json"] = {
                **(ticket.context_json or {}),
                "correction": {
                    "work_intent": "evidence_only",
                    "candidate_commit_sha": "b" * 40,
                    "target_attempt": original["attempt"] + 1,
                },
            }
        repo.update_ticket(project_id=identity["project_id"], ticket_key="build", patch_json=patch)
        repo.update_ticket(
            project_id=identity["project_id"],
            ticket_key="build",
            patch_json={"status": "not-started"},
        )

    assert poll(client, identity, computer).json()["state"] == "idle"
    response = start(client, args)
    assert response.status_code == 200, response.text
    assert len(jobs) == 2
    fn, job = jobs[-1]
    with ThreadPoolExecutor() as pool:
        future = pool.submit(fn, **job["kwargs"])
        if not evidence_only:
            for phase in ("delivery", "review"):
                deadline = time.monotonic() + 10
                while True:
                    received = poll(client, identity, computer).json()
                    if received["state"] == "launch":
                        break
                    assert not future.done(), future.exception()
                    assert time.monotonic() < deadline, received
                    time.sleep(0.01)
                assert received["scope"]["phase"] == phase
                assert received["scope"]["attempt"] == original["attempt"] + 1
                assert received["launch"]["resume_thread_id"] == phase + "-session"
                assert (
                    received["launch"]["candidate"]["commit_sha"]
                    == ("b" if phase == "delivery" else "c") * 40
                )
                assert "project_dir" not in received["launch"]
                report = client.post(
                    "/api/v1/operations/localRuntime.report/call",
                    json={
                        "arguments": identity
                        | {
                            "report": {
                                "invocation_id": received["invocation_id"],
                                "attempt": received["scope"]["attempt"],
                                "state": "completed",
                                "outcome": {
                                    "exit_code": 0,
                                    "thread_id": phase + "-session",
                                    "result": {
                                        "status": "success",
                                        "summary": "Verified descendant candidate",
                                        "outputs": json.dumps({"commit_sha": "c" * 40}),
                                        "followups": [],
                                    },
                                },
                            }
                        }
                    },
                    headers={"Authorization": computer},
                )
                assert report.status_code == 200, report.text
        future.result(timeout=10)
    assert not git_calls
    assert poll(client, identity, computer).json()["state"] == "idle"
    with Session(client.app.state.engine) as session:
        ticket = (
            TrackerRepository(session)
            .brief(project_id=identity["project_id"], ticket_key="build")
            .ticket
        )
        evidence = ticket.completion_evidence_json["automatic_delivery"]
        assert evidence["sessions"] == original["sessions"]
        assert evidence["repair_count"] == original["repair_count"] == 0
        assert evidence["attempts"][-1]["delivery"] == original["delivery"]
        assert evidence["attempts"][-1]["review"] == original["review"]
        if evidence_only:
            assert ticket.status == "failed"
            assert (
                "Evidence-only continuation is not supported for connected computers"
                in ticket.outcome
            )
            assert "delivery" not in evidence and "review" not in evidence
            assert evidence["candidate"] == original["candidate"]
        else:
            assert ticket.status == "complete"
            assert evidence["candidate"]["commit_sha"] == "c" * 40
            assert evidence["review"]["validated_outcome"] == "success"


@pytest.mark.parametrize("prior_mode", ["unknown", "success"])
def test_connection_admission_honors_prior_task_outcome_after_transport_restart(
    connected, monkeypatch, prior_mode
):
    client, identity, computer, args, jobs = _run_connected_scenario(
        connected, monkeypatch, prior_mode
    )
    with Session(client.app.state.engine) as session:
        repo = TrackerRepository(session)
        original = repo.get(project_id=identity["project_id"], task_key="connected")
        state = original.tasks[0].metadata_json["delivery"]
        history = original.tickets[0].completion_evidence_json
        assert state["status"] == ("stopped" if prior_mode == "unknown" else "complete")
        assert bool(state.get("uncertain_invocation")) == (prior_mode == "unknown")
        repo.create_task(project_id=identity["project_id"], key="other", title="Other")
        repo.create_ticket(
            project_id=identity["project_id"], task_key="other", key="other-build", title="Other"
        )

    # A fresh transport and authenticated poll cannot erase durable uncertainty.
    client.app.state.operation_services["local_invocations"] = InvocationExchange()
    assert poll(client, identity, computer).json()["state"] == (
        "unknown" if prior_mode == "unknown" else "idle"
    )
    other_args = args | {"task_key": "other"}
    queued_before = len(jobs)
    response = start(client, other_args)
    expected_status = 409 if prior_mode == "unknown" else 200
    assert response.status_code == expected_status, response.text
    assert len(jobs) == queued_before + (prior_mode == "success")

    if prior_mode == "unknown":
        # The fence belongs to this connection, not every computer/project task.
        issued = client.post(
            "/api/v1/operations/localRuntime.authorize/call",
            json={"arguments": {"project_id": identity["project_id"]}},
        )
        assert issued.status_code == 200, issued.text
        other_identity = identity | {"connection_id": issued.json()["connection_id"]}
        other_computer = "Bearer " + issued.json()["credential"]
        assert poll(client, other_identity, other_computer).json()["state"] == "idle"
        response = start(client, other_args | other_identity)
        assert response.status_code == 200, response.text
        assert len(jobs) == queued_before + 1

    with Session(client.app.state.engine) as session:
        original = TrackerRepository(session).get(
            project_id=identity["project_id"], task_key="connected"
        )
        assert original.tasks[0].metadata_json["delivery"] == state
        assert original.tickets[0].completion_evidence_json == history


def test_postgres_dialect_compilation_for_json_expressions_and_task_results():
    from sqlalchemy import JSON, String, and_, column, select
    from sqlalchemy.dialects import postgresql, sqlite

    from stackos.db.json_expressions import (
        json_array_members,
        json_kind,
        json_object_members,
        json_scalar_text,
    )
    from stackos.db.models import Experiment, ProjectEvent, TrackerTask
    from stackos.repositories.tracker.board import valid_delivery_json
    from stackos.repositories.tracker.events import tracker_batch_task_filter

    runs = json_array_members(Experiment.linked_run_ids_json).table_valued(
        column("value", JSON), column("type", String)
    )
    exp_stmt = select(Experiment.id).where(
        and_(
            json_kind(Experiment.linked_run_ids_json) == "array",
            select(1)
            .select_from(runs)
            .where(runs.c.type == "integer", json_scalar_text(runs.c.value).in_(["7", "9"]))
            .exists(),
        )
    )
    pg_exp_sql = str(exp_stmt.compile(dialect=postgresql.dialect()))
    sqlite_exp_sql = str(exp_stmt.compile(dialect=sqlite.dialect()))
    assert "FROM LATERAL (SELECT value, (CASE json_typeof(value)" in pg_exp_sql
    assert "THEN 'integer' ELSE 'real' END" in pg_exp_sql
    assert "json_typeof(value) AS type" not in pg_exp_sql
    assert "(anon_1.value #>> '{}') IN" in pg_exp_sql
    assert "json_each(" not in pg_exp_sql and "json_type(" not in pg_exp_sql
    assert "CAST(anon_1.value AS TEXT) IN" in sqlite_exp_sql

    pg_events_sql = str(
        select(ProjectEvent.id)
        .where(tracker_batch_task_filter(task_key="task-a", task_id=1))
        .compile(dialect=postgresql.dialect())
    )
    assert "FROM LATERAL (SELECT value, (CASE json_typeof(value)" in pg_events_sql

    pg_board_sql = str(
        select(TrackerTask.id)
        .where(valid_delivery_json(TrackerTask.metadata_json))
        .compile(dialect=postgresql.dialect())
    )
    assert "FROM LATERAL (SELECT key, value, (CASE json_typeof(value)" in pg_board_sql

    obj_members = json_object_members(TrackerTask.metadata_json).table_valued(
        column("key", String), column("value", JSON), column("type", String)
    )
    pg_obj_sql = str(
        select(TrackerTask.id)
        .where(select(1).select_from(obj_members).where(obj_members.c.type == "integer").exists())
        .compile(dialect=postgresql.dialect())
    )
    assert "FROM LATERAL (SELECT key, value, (CASE json_typeof(value)" in pg_obj_sql


def test_server_mode_work_operations_owner_foreign_runtime_and_actor_boundaries(
    private_api, monkeypatch
):
    from stackos.db.models import Experiment, ProjectEvent, Run, TrackerRevision
    from stackos.operations.dispatcher import OperationDispatcher
    from stackos.repositories.run_plans import RunPlanRepository
    from tests.integration.test_routes.test_project_privacy import create_project

    client, selected, users, login = private_api
    trusted_flags: list[tuple[str, bool]] = []
    original_dispatch = OperationDispatcher.dispatch

    async def spy_dispatch(self, name, arguments, **kwargs):
        trusted_flags.append((name, bool(kwargs.get("trusted_local_admin"))))
        return await original_dispatch(self, name, arguments, **kwargs)

    monkeypatch.setattr(OperationDispatcher, "dispatch", spy_dispatch)

    login("u1")
    owned_project = create_project(client, "u1")
    expected_actor = f"server-user:{selected.environment_id}:{users['u1']}"

    # 1. tracker.createTask derives server-user actor (never trusts caller created_by).
    created = client.post(
        "/api/v1/operations/tracker.createTask/call",
        json={
            "arguments": {
                "project_id": owned_project,
                "key": "alpha",
                "title": "Alpha",
                "created_by": "spoofed-actor",
                "response_mode": "raw",
            }
        },
    )
    assert created.status_code == 200, created.text
    alpha = created.json()["data"]["task"]
    assert alpha["created_by"] == expected_actor

    second = client.post(
        "/api/v1/operations/tracker.createTask/call",
        json={
            "arguments": {
                "project_id": owned_project,
                "key": "beta",
                "title": "Beta",
                "created_by": "spoofed-2",
                "response_mode": "raw",
            }
        },
    )
    assert second.status_code == 200, second.text

    # 2. Board edits: updateTaskPriority, reorderTask, placeTask.
    prio = client.post(
        "/api/v1/operations/tracker.updateTaskPriority/call",
        json={
            "arguments": {
                "project_id": owned_project,
                "task_key": "alpha",
                "expected_status": alpha["status"],
                "expected_updated_at": alpha["updated_at"],
                "idempotency_key": "prio-1",
                "priority_key": "p0",
                "response_mode": "raw",
            }
        },
    )
    assert prio.status_code == 200, prio.text
    alpha = prio.json()["data"]["task"]
    assert alpha["priority_key"] == "p0"

    reorder = client.post(
        "/api/v1/operations/tracker.reorderTask/call",
        json={
            "arguments": {
                "project_id": owned_project,
                "task_key": "alpha",
                "expected_status": alpha["status"],
                "expected_updated_at": alpha["updated_at"],
                "idempotency_key": "move-1",
                "anchor_task_key": "beta",
                "placement": "before",
                "response_mode": "raw",
            }
        },
    )
    assert reorder.status_code == 200, reorder.text
    alpha = reorder.json()["data"]["task"]

    place = client.post(
        "/api/v1/operations/tracker.placeTask/call",
        json={
            "arguments": {
                "project_id": owned_project,
                "task_key": "alpha",
                "expected_status": alpha["status"],
                "expected_updated_at": alpha["updated_at"],
                "idempotency_key": "place-1",
                "board_column": "backlog",
                "response_mode": "raw",
            }
        },
    )
    assert place.status_code == 200, place.text
    assert place.json()["data"]["task"]["board_column"] == "backlog"

    with Session(client.app.state.engine) as session:
        board_revs = session.exec(
            select(TrackerRevision).where(
                TrackerRevision.project_id == owned_project,
                TrackerRevision.change_kind == "board",
            )
        ).all()
        assert len(board_revs) >= 2
        assert all(rev.actor == expected_actor for rev in board_revs)
        assert all("authenticated_identity" not in (rev.patch_json or {}) for rev in board_revs)
        create_rev = session.exec(
            select(TrackerRevision).where(
                TrackerRevision.project_id == owned_project,
                TrackerRevision.change_kind == "create",
                TrackerRevision.entity_key == "alpha",
            )
        ).one()
        assert create_rev.actor == expected_actor
        board_events = session.exec(
            select(ProjectEvent).where(
                ProjectEvent.project_id == owned_project,
                ProjectEvent.event_type.in_(["tracker.task.changed", "tracker.tasks.changed"]),
            )
        ).all()
        assert board_events and all(
            (evt.metadata_json or {}).get("actor") == expected_actor for evt in board_events
        )

        # Seed a linked run + Experiment (plus malformed non-integer lookalikes) for taskResults.
        run = Run(project_id=owned_project, kind="run-plan", status="running")
        session.add(run)
        session.flush()
        run_id = run.id
        assert run_id is not None
        TrackerRepository(session).create_ticket(
            project_id=owned_project,
            task_key="alpha",
            key="alpha-work",
            title="Alpha work",
        )
        from stackos.db.models import TrackerTicket

        ticket_row = session.exec(
            select(TrackerTicket).where(
                TrackerTicket.project_id == owned_project, TrackerTicket.key == "alpha-work"
            )
        ).one()
        ticket_row.run_id = run_id
        session.add(ticket_row)
        good_exp = Experiment(
            project_id=owned_project,
            hypothesis="Valid integer run link",
            linked_run_ids_json=[run_id],
        )
        str_exp = Experiment(
            project_id=owned_project,
            hypothesis="String lookalike must be excluded",
            linked_run_ids_json=[str(run_id)],  # type: ignore[list-item]
        )
        bool_exp = Experiment(
            project_id=owned_project,
            hypothesis="Bool lookalike must be excluded",
            linked_run_ids_json=[True],  # type: ignore[list-item]
        )
        session.add_all([good_exp, str_exp, bool_exp])
        session.commit()
        good_exp_id = good_exp.id

        # Create a workflow run plan for runPlan.abort verification.
        plan = (
            RunPlanRepository(session)
            .create(
                project_id=owned_project,
                run_plan_json={
                    "schema_version": "stackos.run-plan.v1",
                    "key": "abort-actor-check",
                    "title": "Abort actor check",
                    "steps": [{"id": "work", "title": "Work"}],
                },
            )
            .data
        )
        RunPlanRepository(session).start(plan.id, project_id=owned_project)
        plan_id = plan.id

    # 3. tracker.taskActivity & tracker.taskResults (populated and empty runs).
    activity = client.post(
        "/api/v1/operations/tracker.taskActivity/call",
        json={
            "arguments": {
                "project_id": owned_project,
                "task_key": "alpha",
                "limit": 50,
                "cursor": None,
                "response_mode": "raw",
            }
        },
    )
    assert activity.status_code == 200, activity.text
    assert activity.json()["task_key"] == "alpha"

    results = client.post(
        "/api/v1/operations/tracker.taskResults/call",
        json={
            "arguments": {
                "project_id": owned_project,
                "task_key": "alpha",
                "source_kind": "experiment",
                "response_mode": "raw",
            }
        },
    )
    assert results.status_code == 200, results.text
    assert [item["source_id"] for item in results.json()["items"]] == [good_exp_id]

    empty_results = client.post(
        "/api/v1/operations/tracker.taskResults/call",
        json={
            "arguments": {
                "project_id": owned_project,
                "task_key": "beta",
                "response_mode": "raw",
            }
        },
    )
    assert empty_results.status_code == 200, empty_results.text
    assert empty_results.json()["items"] == []

    # 4. runPlan.abort derives server-user actor (ignoring spoofed actor).
    aborted = client.post(
        "/api/v1/operations/runPlan.abort/call",
        json={
            "arguments": {
                "project_id": owned_project,
                "run_plan_id": plan_id,
                "reason": "Operator aborted",
                "actor": "spoofed-console",
                "response_mode": "raw",
            }
        },
    )
    assert aborted.status_code == 200, aborted.text
    with Session(client.app.state.engine) as session:
        abort_revs = session.exec(
            select(TrackerRevision).where(
                TrackerRevision.project_id == owned_project,
                TrackerRevision.entity_key == f"workflow-{plan_id}",
            )
        ).all()
        assert any(rev.actor == expected_actor for rev in abort_revs)
        assert not any(rev.actor == "spoofed-console" for rev in abort_revs)

    # 5. Computer runtime credential is strictly refused (403) on all Work operations.
    issued = client.post(
        "/api/v1/operations/localRuntime.authorize/call",
        json={"arguments": {"project_id": owned_project}},
    )
    assert issued.status_code == 200, issued.text
    computer_token = issued.json()["credential"]
    conn_id = issued.json()["connection_id"]
    work_calls = [
        (
            "tracker.updateTaskPriority",
            {
                "project_id": owned_project,
                "task_key": "alpha",
                "expected_status": alpha["status"],
                "expected_updated_at": alpha["updated_at"],
                "idempotency_key": "rt-prio",
                "priority_key": "p2",
                "response_mode": "raw",
            },
        ),
        (
            "tracker.reorderTask",
            {
                "project_id": owned_project,
                "task_key": "alpha",
                "expected_status": alpha["status"],
                "expected_updated_at": alpha["updated_at"],
                "idempotency_key": "rt-move",
                "anchor_task_key": "beta",
                "placement": "before",
                "response_mode": "raw",
            },
        ),
        (
            "tracker.placeTask",
            {
                "project_id": owned_project,
                "task_key": "alpha",
                "expected_status": alpha["status"],
                "expected_updated_at": alpha["updated_at"],
                "idempotency_key": "rt-place",
                "board_column": "todo",
                "response_mode": "raw",
            },
        ),
        (
            "tracker.taskActivity",
            {"project_id": owned_project, "task_key": "alpha", "response_mode": "raw"},
        ),
        (
            "tracker.taskResults",
            {"project_id": owned_project, "task_key": "alpha", "response_mode": "raw"},
        ),
        (
            "tracker.createTask",
            {"project_id": owned_project, "key": "rt-task", "title": "RT", "response_mode": "raw"},
        ),
        (
            "localRuntime.reconcile",
            {
                "project_id": owned_project,
                "connection_id": conn_id,
                "task_key": "alpha",
                "handoff_id": "h",
                "invocation_id": None,
                "confirmed_stopped": True,
                "outcome_note": "no",
                "response_mode": "raw",
            },
        ),
    ]
    saved_csrf = client.headers.pop("X-CSRF-Token")
    saved_cookies = dict(client.cookies)
    client.cookies.clear()
    for op_name, op_args in work_calls:
        resp = client.post(
            f"/api/v1/operations/{op_name}/call",
            headers={"Authorization": f"Bearer {computer_token}"},
            json={"arguments": op_args},
        )
        assert resp.status_code == 403, (op_name, resp.status_code, resp.text)

    # 6. Foreign verified user (u2) receives indistinguishable 404 on all operations.
    client.cookies.update(saved_cookies)
    client.headers["X-CSRF-Token"] = saved_csrf
    login("u2")
    for op_name, op_args in work_calls:
        resp = client.post(
            f"/api/v1/operations/{op_name}/call",
            json={"arguments": op_args},
        )
        assert resp.status_code == 404, (op_name, resp.status_code, resp.text)

    # 7. None of the dispatched operations ever set trusted_local_admin=True in server mode.
    assert trusted_flags and all(not flag for _, flag in trusted_flags)


def test_abort_preserves_principal_and_reserve_delivery_never_stops_foreign_tenant(
    private_api, monkeypatch
):
    from stackos import task_delivery
    from stackos.repositories.run_plans import RunPlanRepository
    from tests.integration.test_routes.test_project_privacy import create_project

    client, selected, users, login = private_api
    expected_actor = f"server-user:{selected.environment_id}:{users['u1']}"
    scheduler = client.app.state.scheduler
    monkeypatch.setattr(scheduler, "task_delivery_drain", None, raising=False)
    scheduled_jobs: list[tuple] = []
    monkeypatch.setattr(scheduler, "add_job", lambda fn, **kw: scheduled_jobs.append((fn, kw)))

    # Tenant B (u2) owns a queued connected task waiting for drain.
    login("u2")
    project_b = create_project(client, "u2")
    conn_b = client.post(
        "/api/v1/operations/localRuntime.authorize/call",
        json={"arguments": {"project_id": project_b}},
    ).json()["connection_id"]
    with Session(client.app.state.engine) as session:
        repo = TrackerRepository(session)
        repo.create_task(project_id=project_b, key="tenant-b-queued", title="Tenant B queued")
        task_delivery._update_delivery(
            repo,
            project_b,
            "tenant-b-queued",
            status="queued",
            admission_id=task_delivery._admission_id(scheduler),
            slot_reserved=False,
            handoff_id="handoff-b",
            job_ref="task-delivery:b:handoff-b",
            connection_id=conn_b,
            delivery_agent={"name": "builder", "instructions": "Build"},
            review_agent={"name": "reviewer", "instructions": "Review"},
        )

    # Tenant A (u1) owns a started workflow run plan with a reserved slot.
    login("u1")
    project_a = create_project(client, "u1")
    with Session(client.app.state.engine) as session:
        plan = (
            RunPlanRepository(session)
            .create(
                project_id=project_a,
                run_plan_json={
                    "schema_version": "stackos.run-plan.v1",
                    "key": "tenant-a-abort",
                    "title": "Tenant A abort",
                    "steps": [{"id": "work", "title": "Work"}],
                },
            )
            .data
        )
        started = RunPlanRepository(session).start(plan.id, project_id=project_a).data
        repo = TrackerRepository(session)
        task_delivery._update_delivery(
            repo,
            project_a,
            f"workflow-{plan.id}",
            status="running",
            admission_id=task_delivery._admission_id(scheduler),
            slot_reserved=True,
            handoff_id="handoff-a",
            job_ref="task-delivery:a:handoff-a",
            run_plan_id=plan.id,
            controller_run_id=started.run_id,
            step_id="work",
            delivery_agent={"name": "builder", "instructions": "Build"},
            review_agent={"name": "reviewer", "instructions": "Review"},
        )
        plan_id = plan.id

    aborted = client.post(
        "/api/v1/operations/runPlan.abort/call",
        json={
            "arguments": {
                "project_id": project_a,
                "run_plan_id": plan_id,
                "reason": "Tenant A aborts own workflow",
                "actor": "spoof",
                "response_mode": "raw",
            }
        },
    )
    assert aborted.status_code == 200, aborted.text
    # Tenant A's slot was released under its preserved principal, and Tenant B's
    # queued task was NEVER touched, stopped, or scheduled by Tenant A's drain.
    assert not scheduled_jobs
    with Session(client.app.state.engine) as session:
        from stackos.db.models import TrackerRevision

        repo = TrackerRepository(session)
        task_a = repo.get(project_id=project_a, task_key=f"workflow-{plan_id}").tasks[0]
        assert task_a.metadata_json["delivery"]["slot_reserved"] is False
        revs = session.exec(
            select(TrackerRevision).where(
                TrackerRevision.project_id == project_a,
                TrackerRevision.entity_key == f"workflow-{plan_id}",
            )
        ).all()
        assert any(rev.actor == expected_actor for rev in revs)
        task_b = repo.get(project_id=project_b, task_key="tenant-b-queued").tasks[0]
        assert task_b.metadata_json["delivery"]["status"] == "queued"
        assert task_b.metadata_json["delivery"]["slot_reserved"] is False


def test_unscoped_drain_delivery_binds_connected_job_to_persisted_project_owner(
    connected, monkeypatch
):
    from stackos import task_delivery
    from stackos.db.models import Project

    client, _selected, identity, computer, args, jobs = prepare(connected, monkeypatch)
    assert poll(client, identity, computer).json()["state"] == "idle"
    # Hold drain during start so the task remains queued for the unscoped scheduler drain.
    monkeypatch.setattr(task_delivery, "drain_delivery", lambda **kw: None)
    started = start(client, args)
    assert started.status_code == 200, started.text
    assert not jobs
    monkeypatch.undo()

    # Re-apply scheduler.add_job spy after undo and run unscoped drain_delivery.
    monkeypatch.setattr(
        client.app.state.scheduler, "add_job", lambda fn, **kw: jobs.append((fn, kw))
    )
    task_delivery.drain_delivery(
        session_factory=lambda: Session(client.app.state.engine),
        scheduler=client.app.state.scheduler,
    )
    assert len(jobs) == 1
    fn, job = jobs[0]
    job_factory = job["kwargs"]["session_factory"]
    with Session(client.app.state.engine) as reader:
        project = reader.get(Project, identity["project_id"])
        assert project is not None
        expected_owner = project.owner_user_id
        expected_env = project.environment_id
    with job_factory() as bound:
        assert bound.info["user_principal"].user_id == expected_owner
        assert bound.info["user_principal"].environment_id == expected_env
        assert bound.info["server_environment_id"] == expected_env

    # Prove the bound job_session_factory runs connected delivery end-to-end through poll/report.
    with ThreadPoolExecutor() as pool:
        future = pool.submit(fn, **job["kwargs"])
        for phase in ("delivery", "review"):
            deadline = time.monotonic() + 10
            while True:
                received = poll(client, identity, computer).json()
                if received["state"] == "launch":
                    break
                assert not future.done(), future.exception()
                assert time.monotonic() < deadline, received
                time.sleep(0.01)
            report = client.post(
                "/api/v1/operations/localRuntime.report/call",
                json={
                    "arguments": identity
                    | {
                        "report": {
                            "invocation_id": received["invocation_id"],
                            "attempt": received["scope"]["attempt"],
                            "state": "completed",
                            "outcome": {
                                "exit_code": 0,
                                "thread_id": phase + "-session",
                                "result": {
                                    "status": "success",
                                    "summary": "Verified",
                                    "outputs": json.dumps({"commit_sha": "b" * 40}),
                                    "followups": [],
                                },
                            },
                        }
                    }
                },
                headers={"Authorization": computer},
            )
            assert report.status_code == 200, report.text
        future.result(timeout=10)
    with Session(client.app.state.engine) as session:
        ticket = (
            TrackerRepository(session)
            .brief(project_id=identity["project_id"], ticket_key="build")
            .ticket
        )
        assert ticket.status == "complete"


def test_connected_start_delivery_emits_finite_reviewed_422_literals_without_pydantic_leaks(
    connected, monkeypatch
):
    from stackos import task_delivery
    from stackos.repositories.base import ValidationError

    client, _selected, identity, computer, args, jobs = prepare(connected, monkeypatch)
    assert poll(client, identity, computer).json()["state"] == "idle"
    minimal = {
        k: v
        for k, v in args.items()
        if k not in {"delivery_agent", "review_agent", "agents", "agent_assignments"}
    }

    with Session(client.app.state.engine) as session:
        before_snapshot = (
            TrackerRepository(session)
            .get(project_id=identity["project_id"], task_key="connected")
            .model_dump(mode="json")
        )

    cases = [
        (
            minimal,
            "Selected delivery_agent is missing or invalid; provide name and instructions.",
        ),
        (
            minimal | {"delivery_agent": {"name": "builder"}},
            "Selected delivery_agent is missing or invalid; provide name and instructions.",
        ),
        (
            minimal
            | {
                "delivery_agent": {"name": "builder", "instructions": "Build"},
            },
            "Ordinary tickets require an independent review_agent binding",
        ),
        (
            minimal
            | {
                "delivery_agent": {"name": "builder", "instructions": "Build"},
                "review_agent": {"name": "reviewer"},
            },
            "Selected review_agent is missing or invalid; provide name and instructions.",
        ),
        (
            minimal
            | {
                "delivery_agent": {"name": "same-agent", "instructions": "Build"},
                "review_agent": {"name": "same-agent", "instructions": "Review"},
            },
            "Ordinary delivery and review identities must be independent",
        ),
        (
            minimal
            | {
                "delivery_agent": {"name": "builder", "instructions": "Build"},
                "review_agent": {"name": "reviewer", "instructions": "Review"},
                "agent_assignments": {"build": "review_agent"},
            },
            "An ordinary ticket cannot be delivered by its reviewer",
        ),
        (
            minimal
            | {
                "delivery_agent": {"name": "builder", "instructions": "Build"},
                "review_agent": {"name": "reviewer", "instructions": "Review"},
                "agents": {"custom_worker": {"name": "custom-only"}},
                "agent_assignments": {"build": "custom_worker"},
            },
            "Selected agent role is missing or invalid; provide name and instructions.",
        ),
    ]
    for payload, expected_detail in cases:
        resp = start(client, payload)
        assert resp.status_code == 422, (payload, resp.status_code, resp.text)
        assert resp.json()["detail"] == expected_detail
        assert resp.json()["code"] == -32602
        for forbidden in (
            "errors.pydantic.dev",
            "validation error",
            "TaskDeliveryAgent",
            "https://",
        ):
            assert forbidden not in resp.text

    # Also verify override-schema failure path (TaskDeliveryAgentOverride) emits finite literals.
    with Session(client.app.state.engine) as session:
        for role, expected in (
            (
                "delivery_agent",
                "Selected delivery_agent is missing or invalid; provide name and instructions.",
            ),
            (
                "review_agent",
                "Selected review_agent is missing or invalid; provide name and instructions.",
            ),
            (
                "custom_worker",
                "Selected agent role is missing or invalid; provide name and instructions.",
            ),
        ):
            with pytest.raises(ValidationError) as exc_info:
                task_delivery.resolve_delivery_settings(
                    session,
                    project_id=identity["project_id"],
                    project_dir=None,
                    role_keys={role},
                    agents={role: {"execution_requirements": {"unknown_field": True}}},
                )
            assert str(exc_info.value) == expected
            assert "pydantic" not in str(exc_info.value).lower()
            assert "https://" not in str(exc_info.value)

        after_snapshot = (
            TrackerRepository(session)
            .get(project_id=identity["project_id"], task_key="connected")
            .model_dump(mode="json")
        )
    assert after_snapshot == before_snapshot
    assert jobs == []

    # Retained-selection 422 literal when re-starting after prior admission with changed agent.
    assert start(client, args).status_code == 200
    assert len(jobs) == 1
    with Session(client.app.state.engine) as session:
        task_delivery._update_delivery(
            TrackerRepository(session),
            identity["project_id"],
            "connected",
            status="stopped",
            slot_reserved=False,
        )
    changed_resp = start(
        client,
        args | {"delivery_agent": {"name": "other-builder", "instructions": "Other"}},
    )
    assert changed_resp.status_code == 422, changed_resp.text
    assert changed_resp.json()["detail"] == "Task delivery must retain its admitted agent selection"
    assert len(jobs) == 1
