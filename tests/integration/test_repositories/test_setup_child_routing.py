"""Exercise setup's ordinary children through the canonical native task owner."""

# ruff: noqa: F811

import json
from copy import deepcopy

import pytest

from stackos.db.models import TrackerTask
from stackos.host_mcp.result import AgentRunResult
from stackos.repositories.project_setup import ProjectSetupRepository
from stackos.repositories.projects import ProjectRepository
from stackos.repositories.tracker import TrackerRepository
from tests.helpers.native_task_routes import native_route_defaults  # noqa: F401
from tests.integration.test_repositories.test_managed_setup import (
    install_native,
    managed,  # noqa: F401
    native_lifetime,  # noqa: F401
    task_receipts,
)
from tests.integration.test_repositories.test_project_setup_workflow import prepare_report
from tests.integration.test_repositories.test_task_delivery import generic_result

KEY = "engineering.tracked-delivery"


@pytest.fixture
def multi_role_setup(managed, monkeypatch):
    execution, project, scheduler, factory = managed
    calls = []
    prepared = None

    def native(root, instructions, prompt, schema, *, on_session, **kwargs):
        nonlocal prepared
        packet = json.loads(prompt)
        calls.append(packet)
        key = packet["brief"]["ticket"]["key"]
        phase = packet["phase"]
        thread = f"{key}-{phase}"
        on_session(thread)
        if key.endswith("-prepare"):
            with factory() as owner:
                prepared = prepare_report(
                    (project, None, ProjectSetupRepository(owner)), owner, opened.attempt
                ).model_dump(mode="json")
            check = prepared["workflow_checks"][KEY][0]
            check["claims"] = ["reviewer_verification"]
            prepared["workflow_checks"][KEY].insert(
                0,
                {**check, "role": "main_agent", "claims": ["saved_defaults", "native_consumption"]},
            )
            outputs = {"setup_report": deepcopy(prepared)}
        elif key.endswith("-check-main-agent"):
            requests = packet["brief"]["ticket"]["context_json"]["setup_checks"]
            role = "review_agent" if phase == "review" else "main_agent"
            outputs = {
                "setup_activation_checks": [
                    {
                        **{k: check[k] for k in ("claims", "environment_ref", "evidence_ref")},
                        "status": "passed",
                    }
                    for check in requests
                    if check["role"] == role
                ]
            }
        else:
            assert key.endswith("-activate-verify")
            completed = packet["project_setup"]["completed_check_references"]
            assert len(completed) == 2
            final = deepcopy(prepared)
            final.update(status="success", adoption_proposal=None, workflow_checks={})
            result = final["workflow_results"][0]
            result["expected_revision"] = 1
            result["result"]["status"] = "success"
            proof = result["result"]["verification"]
            proof["activation_proof"].update(
                status="verified", missing_claims=[], checks=[item["check"] for item in completed]
            )
            proof["activation"] = "verified_loaded"
            proof["checks"]["behavior"] = {
                "status": "passed",
                "evidence_ref": "fixture/check-output",
            }
            outputs = {
                "setup_report": final,
                "setup_activation_checks": [
                    {
                        "claims": ["saved_defaults", "native_consumption"],
                        "status": "passed",
                        "environment_ref": "fixture/isolated",
                        "evidence_ref": "fixture/check-output",
                    }
                ],
            }
        return AgentRunResult(0, thread_id=thread, result=generic_result(outputs=outputs))

    install_native(monkeypatch, native)
    opened = execution.start_managed(
        project_id=project,
        session_factory=factory,
        scheduler=scheduler,
        mode="setup",
        workflow_keys=[KEY],
        preferences={"host_key": "codex"},
    )
    return opened, calls


def test_multi_role_setup_runs_selected_child_review_and_verifier(
    managed, multi_role_setup, session
):
    _, project, scheduler, _ = managed
    opened, calls = multi_role_setup
    scheduler.run()
    task, receipts = task_receipts(session, project, opened.task_key)
    assert task.metadata_json["delivery"]["status"] == "complete", task.metadata_json[
        "delivery"
    ].get("reason")
    child = f"{opened.task_key}-check-main-agent"
    assert [(call["brief"]["ticket"]["key"], call["phase"]) for call in calls] == [
        (f"{opened.task_key}-prepare", "delivery"),
        (child, "delivery"),
        (child, "review"),
        (f"{opened.task_key}-activate-verify", "delivery"),
    ]
    assert receipts[child]["delivery"]["selected_role"] == "main_agent"
    assert receipts[child]["review"]["selected_role"] == "review_agent"
    assert receipts[child]["delivery"]["thread_id"] != receipts[child]["review"]["thread_id"]
    assert ProjectSetupRepository(session).get(project).current_attempt.status == "success"


def test_late_child_canonical_key_collision_preserves_existing_ticket(
    managed, multi_role_setup, session
):
    _, project, scheduler, _ = managed
    opened, calls = multi_role_setup
    repo = TrackerRepository(session)
    existing = repo.create_ticket(
        project_id=project,
        task_key=opened.task_key,
        key=f"{opened.task_key}-check-main-agent",
        title="Existing work with the canonical key",
        parent_ticket_key=f"{opened.task_key}-activate-verify",
        run_plan_id=opened.run_plan_id,
        run_plan_step_id=repo.brief(
            project_id=project, ticket_key=f"{opened.task_key}-activate-verify"
        ).ticket.run_plan_step_id,
    ).data.ticket
    scheduler.run()
    task, _ = task_receipts(session, project, opened.task_key)
    retained = repo.brief(project_id=project, ticket_key=existing.key).ticket
    assert (retained.id, retained.title) == (existing.id, existing.title)
    assert len(calls) == 1
    assert task.metadata_json["delivery"]["status"] == "stopped"
    assert "tracker ticket key already exists" in task.metadata_json["delivery"]["reason"]
    assert existing.key not in task.metadata_json["delivery"]["agent_assignments"]
    assert ProjectSetupRepository(session).get(project).current_attempt.status != "success"


@pytest.mark.parametrize(
    "change, reason",
    [
        ("missing", "missing_assignment"),
        ("unbound", "missing_role_binding"),
        ("unknown_key", "unknown_ticket"),
        ("missing_reviewer", "missing_role_binding"),
        ("reviewer_alias", "ordinary_delivery_requires_distinct_role"),
        ("same_identity", "ordinary_delivery_requires_independent_reviewer"),
    ],
)
def test_late_assignment_errors_stop_with_structured_diagnostics_before_native(
    managed, multi_role_setup, session, monkeypatch, change, reason
):
    execution, project, scheduler, _ = managed
    opened, calls = multi_role_setup
    original = execution.bind_verification

    def invalid_bind(owner, project_id, task, attempt):
        original(owner, project_id, task, attempt)
        task = owner.get(TrackerTask, task.id)
        metadata = deepcopy(task.metadata_json)
        state = metadata["delivery"]
        key = f"{task.key}-check-main-agent"
        if change == "missing":
            state["agent_assignments"].pop(key)
        elif change == "unbound":
            state["agent_assignments"][key] = "unbound_agent"
        elif change == "unknown_key":
            state["agent_assignments"]["not-a-ticket"] = "main_agent"
        elif change == "missing_reviewer":
            state["agents"].pop("review_agent")
        elif change == "reviewer_alias":
            state["agent_assignments"][key] = "review_agent"
        else:
            state["agents"]["main_agent"] = deepcopy(state["agents"]["review_agent"])
        task.metadata_json = metadata
        owner.add(task)
        owner.flush()

    monkeypatch.setattr(execution, "bind_verification", invalid_bind)
    scheduler.run()
    task, receipts = task_receipts(session, project, opened.task_key)
    state = task.metadata_json["delivery"]
    assert len(calls) == 1
    assert state["status"] == "stopped"
    assert state["stop_context"]["code"] == "workflow_changed"
    error = receipts[f"{task.key}-check-main-agent"]["assignment_error"]
    assert error["code"] == "invalid_agent_assignment"
    assert error["reason"] == reason
    assert "reconcile" in state["reason"]


def test_dynamic_ordinary_child_uses_admitted_delivery_default(managed, session, monkeypatch):
    from tests.integration.test_repositories.test_task_delivery import submit

    _, project, scheduler, factory = managed
    repo = TrackerRepository(session)
    repo.create_task(project_id=project, key="deliver", title="Ordinary dynamic work")
    repo.create_ticket(project_id=project, task_key="deliver", key="first", title="Materialize")
    calls = []

    def native(root, instructions, prompt, schema, *, on_session, **kwargs):
        packet = json.loads(prompt)
        key, phase = packet["brief"]["ticket"]["key"], packet["phase"]
        calls.append((key, phase))
        thread = f"{key}-{phase}"
        on_session(thread)
        if (key, phase) == ("first", "delivery"):
            with factory() as owner:
                TrackerRepository(owner).create_ticket(
                    project_id=project,
                    task_key="deliver",
                    key="late-child",
                    title="Declared ordinary child",
                    dependency_keys=["first"],
                )
        return AgentRunResult(0, thread_id=thread, result=generic_result())

    install_native(monkeypatch, native)
    submit(
        session,
        project,
        ProjectRepository(session).get(project).project_dir,
        scheduler,
        host_key="claude-code",
        delivery_agent={"name": "project-builder", "instructions": "Build the ticket."},
        review_agent={"name": "project-reviewer", "instructions": "Review the ticket."},
    )
    scheduler.run()
    task, receipts = task_receipts(session, project, "deliver")
    assert task.metadata_json["delivery"]["status"] == "complete", task.metadata_json[
        "delivery"
    ].get("reason")
    assert calls == [
        ("first", "delivery"),
        ("first", "review"),
        ("late-child", "delivery"),
        ("late-child", "review"),
    ]
    assert receipts["late-child"]["delivery"]["selected_role"] == "delivery_agent"
