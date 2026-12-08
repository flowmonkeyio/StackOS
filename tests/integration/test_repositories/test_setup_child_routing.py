"""Exercise setup's ordinary children through the canonical native task owner."""

# ruff: noqa: F811

import json
from copy import deepcopy

import pytest

from stackos.db.models import TrackerTask, TrackerTicket
from stackos.host_mcp.result import AgentRunResult
from stackos.repositories.project_setup import ProjectSetupRepository, _digest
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
def multi_role_setup(managed, monkeypatch, request):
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
            outputs = {"setup_report": final}
            fault = getattr(request, "param", None)
            checks = proof["activation_proof"]["checks"]
            main = next(check for check in checks if check["reference"]["phase"] == "delivery")
            review = next(check for check in checks if check["reference"]["phase"] == "review")
            if fault == "outcome":
                main["reference"]["outcome_digest"] = "f" * 64
            elif fault == "foreign":
                main["reference"]["ticket_id"] += 10000
            elif fault == "basis":
                main["basis"]["delivery_digest"] = "f" * 64
            elif fault == "settings":
                review["execution"]["settings_digest"] = "f" * 64
            elif fault == "wrong_role":
                # Generic claims still need the selected role's real observation.
                assert main["execution"] is None
                main["reference"] = deepcopy(review["reference"])
            elif fault in {"missing_observation", "failed", "cancelled", "live"}:
                with factory() as owner:
                    child = owner.get(TrackerTicket, main["reference"]["ticket_id"])
                    evidence = deepcopy(child.completion_evidence_json)
                    delivery = evidence["automatic_delivery"]["delivery"]
                    if fault == "missing_observation":
                        delivery["result"]["outputs"] = json.dumps({"setup_activation_checks": []})
                        main["reference"]["outcome_digest"] = _digest(delivery["result"])
                    else:
                        delivery.update(
                            {
                                "failed": {"exit_code": 1},
                                "cancelled": {"cancelled": True},
                                "live": {"finished_at": None},
                            }[fault]
                        )
                    child.completion_evidence_json = evidence
                    owner.add(child)
                    owner.commit()
            elif fault == "simulated":
                main["origin"] = "simulated"
            elif fault == "missing_claim":
                main["claims"].remove("native_consumption")
            elif fault == "environment":
                main["basis"]["environment_ref"] = "fixture/other-environment"
            elif fault == "evidence":
                main["evidence_ref"] = "fixture/other-evidence"
            elif fault == "fresh_main":
                checks.remove(main)
                outputs["setup_activation_checks"] = [
                    {
                        "claims": main["claims"],
                        "status": "passed",
                        "environment_ref": main["basis"]["environment_ref"],
                        "evidence_ref": main["evidence_ref"],
                    }
                ]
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
    workflow = ProjectSetupRepository(session).get(project).workflows[0]
    checks = workflow.successful["verification"]["activation_proof"]["checks"]
    assert len(checks) == 2
    assert {check["reference"]["phase"] for check in checks} == {"delivery", "review"}
    assert {check["reference"]["ticket_id"] for check in checks} == {
        TrackerRepository(session).brief(project_id=project, ticket_key=child).ticket.id
    }
    final_outputs = json.loads(
        receipts[f"{opened.task_key}-activate-verify"]["delivery"]["result"]["outputs"]
    )
    assert "setup_activation_checks" not in final_outputs


@pytest.mark.parametrize(
    "multi_role_setup, reason",
    [
        ("outcome", "completed task phase outcome"),
        ("foreign", "completed task phase outcome"),
        ("basis", "foreign or stale basis"),
        ("settings", "stale or mismatched native execution"),
        ("wrong_role", "mismatched native role"),
        ("missing_observation", "native bounded-check observation"),
        ("failed", "completed task phase outcome"),
        ("cancelled", "completed task phase outcome"),
        ("live", "completed task phase outcome"),
        ("simulated", "native bounded-check observation"),
        ("missing_claim", "native bounded-check observation"),
        ("environment", "native bounded-check observation"),
        ("evidence", "native bounded-check observation"),
    ],
    indirect=["multi_role_setup"],
)
def test_completed_checks_reject_invalid_reuse(managed, multi_role_setup, session, reason):
    _, project, scheduler, _ = managed
    opened, calls = multi_role_setup
    scheduler.run()
    task, receipts = task_receipts(session, project, opened.task_key)
    assert task.metadata_json["delivery"]["status"] == "stopped"
    assert reason in task.metadata_json["delivery"]["reason"]
    assert len(calls) == 4
    assert (
        receipts[f"{opened.task_key}-check-main-agent"]["review"]["validated_outcome"] == "success"
    )
    setup = ProjectSetupRepository(session).get(project)
    assert setup.current_attempt.status != "success"
    assert setup.current_attempt.observed_receipt_revisions[KEY] == 1
    assert setup.workflows[0].successful is None


@pytest.mark.parametrize("multi_role_setup", ["fresh_main"], indirect=True)
def test_uncovered_selected_check_still_uses_current_native_observation(
    managed, multi_role_setup, session
):
    _, project, scheduler, _ = managed
    opened, calls = multi_role_setup
    scheduler.run()
    task, _ = task_receipts(session, project, opened.task_key)
    assert task.metadata_json["delivery"]["status"] == "complete", task.metadata_json[
        "delivery"
    ].get("reason")
    assert len(calls) == 4
    checks = (
        ProjectSetupRepository(session)
        .get(project)
        .workflows[0]
        .successful["verification"]["activation_proof"]["checks"]
    )
    assert len(checks) == 2
    verifier = (
        TrackerRepository(session)
        .brief(project_id=project, ticket_key=f"{opened.task_key}-activate-verify")
        .ticket
    )
    assert any(check["reference"]["ticket_id"] == verifier.id for check in checks)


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
