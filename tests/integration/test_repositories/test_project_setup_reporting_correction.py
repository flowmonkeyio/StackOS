"""Malformed emitted reports recover through the real managed task owner.

Only the native adapter is synthetic. Admission, receipts, validation, recovery
and setup acceptance use their production owners in an isolated database.
"""

# ruff: noqa: F811

import json
from copy import deepcopy

import pytest
from sqlmodel import Session

from stackos import task_delivery
from stackos.db.models import AgentRequest
from stackos.host_mcp.result import AgentRunResult
from stackos.repositories.project_setup import ProjectSetupRepository
from stackos.repositories.run_plans import RunPlanRepository
from stackos.repositories.tracker import TrackerRepository
from tests.helpers.native_task_routes import native_route_defaults  # noqa: F401
from tests.integration.test_repositories.test_managed_setup import (
    install_native,
    managed,  # noqa: F401
    native_lifetime,  # noqa: F401
    task_receipts,
)
from tests.integration.test_repositories.test_project_setup import verified_result
from tests.integration.test_repositories.test_project_setup_workflow import prepare_report
from tests.integration.test_repositories.test_task_delivery import generic_result

KEY = "engineering.tracked-delivery"
DIGEST_PATH = [
    "setup_report",
    "workflow_results",
    0,
    "result",
    "verification",
    "local_adaptations",
    0,
    "digest",
]


def report_outputs(factory, project, opened):
    with factory() as owner:
        result = verified_result(ProjectSetupRepository(owner), project)
    result.attempt_ref = opened.attempt.attempt_ref
    report = {
        "status": "success",
        "progress": {"message": "Prepared", "evidence_ref": "fixture/prepared"},
        "workflow_results": [
            {"workflow_key": KEY, "expected_revision": 0, "result": result.model_dump(mode="json")}
        ],
    }
    for source in report["workflow_results"][0]["result"]["verification"]["sources"]:
        source.pop("content")
    return {"setup_report": report}


def verification(outputs):
    return outputs["setup_report"]["workflow_results"][0]["result"]["verification"]


def test_managed_report_corrects_malformed_digest_once_in_same_session(
    managed, session, monkeypatch
):
    execution, project, scheduler, factory = managed
    calls, emitted = [], []

    def native(root, instructions, prompt, schema, *, on_session, **kwargs):
        packet = json.loads(prompt)
        calls.append(packet)
        on_session("retained-setup-report")
        if len(calls) == 1:
            good = report_outputs(factory, project, opened)
            bad = deepcopy(good)
            verification(bad)["local_adaptations"][0]["digest"] += "a"
            emitted.extend([bad, good])
        else:
            assert len(calls) == 2
            assert kwargs["resume_thread_id"] == "retained-setup-report"
            assert "No tools" in packet["assignment"]
            assert "existing evidence" in packet["assignment"]
            assert packet["reporting_correction"]["kind"] == "report_structure"
            assert packet["reporting_correction"]["paths"] == [DIGEST_PATH]
            assert "input" not in json.dumps(packet["reporting_correction"])
            with Session(session.get_bind()) as check:
                _, receipts = task_receipts(check, project, opened.task_key)
                evidence = receipts[f"{opened.task_key}-prepare"]
                correction = evidence["reporting_corrections"][-1]
                assert correction["allowance_used"] is True
                assert correction["status"] == "consumed"
                assert correction["setup_revision"] == {
                    "request_id": opened.attempt.request_id,
                    "expected_revision": 1,
                }
                assert json.loads(correction["original_receipt"]["result"]["outputs"]) == emitted[0]
                assert ProjectSetupRepository(check).get(project).configured_count == 0
                assert (
                    RunPlanRepository(check).get_step(opened.run_plan_id, "prepare").status.value
                    == "running"
                )
        return AgentRunResult(
            0,
            thread_id="retained-setup-report",
            result=generic_result(outputs=emitted[len(calls) - 1]),
        )

    install_native(monkeypatch, native)
    opened = execution.start_managed(
        project_id=project,
        session_factory=factory,
        scheduler=scheduler,
        mode="setup",
        requested_scope="infrastructure_only",
        workflow_keys=[KEY],
        preferences={"host_key": "codex"},
    )
    scheduler.run()
    task, receipts = task_receipts(session, project, opened.task_key)
    assert len(calls) == 2, task.metadata_json["delivery"].get("reason")
    assert task.metadata_json["delivery"]["status"] == "complete"
    evidence = receipts[f"{opened.task_key}-prepare"]
    assert len(evidence["reporting_corrections"]) == 1
    correction = evidence["reporting_corrections"][0]
    assert correction["status"] == "accepted"
    assert (
        correction["original_receipt"]["execution"]["invocation_id"]
        != evidence["delivery"]["execution"]["invocation_id"]
    )
    assert evidence["sessions"]["delivery"]["thread_id"] == "retained-setup-report"
    assert "repair_count" not in evidence
    assert json.loads(evidence["delivery"]["result"]["outputs"]) == emitted[1]
    state = ProjectSetupRepository(session).get(project)
    assert state.current_attempt.status == "success"
    assert state.configured_count == 1
    assert (
        RunPlanRepository(session).get_step(opened.run_plan_id, "prepare").result_json == emitted[1]
    )


@pytest.mark.parametrize(
    "failure",
    [
        "second-digest",
        "changed-proof",
        "changed-summary",
        "changed-session",
        "changed-state",
        "changed-revision",
        "before-resume-revision",
        "second-secret",
        "second-interrupted",
        "incomplete-checks",
        "initial-other-error",
        "initial-secret",
    ],
)
def test_managed_digest_correction_fails_closed_and_cannot_retry(
    managed, session, monkeypatch, failure
):
    execution, project, scheduler, factory = managed
    calls = []
    good = None

    def native(root, instructions, prompt, schema, *, on_session, **kwargs):
        nonlocal good
        calls.append(json.loads(prompt))
        correcting = len(calls) == 2
        assert len(calls) <= 2
        thread = "retained-digest-report"
        on_session(thread)
        if good is None:
            good = report_outputs(factory, project, opened)
            if failure == "incomplete-checks":
                verification(good)["checks"]["syntax"] = {
                    "status": "failed",
                    "evidence_ref": "fixture/syntax-failed",
                }
        outputs = deepcopy(good)
        if not correcting or failure == "second-digest":
            verification(outputs)["local_adaptations"][0]["digest"] += "a"
        if not correcting:
            if failure == "initial-other-error":
                verification(outputs)["activation"] = "unsupported"
            elif failure == "initial-secret":
                outputs["body"] = "Bearer synthetic-private-digest-material"
        else:
            assert kwargs["resume_thread_id"] == thread
            if failure == "changed-proof":
                verification(outputs)["checks"]["behavior"]["evidence_ref"] = "invented/proof"
            elif failure == "changed-session":
                thread = "different-native-session"
            elif failure == "changed-state":
                with factory() as owner:
                    TrackerRepository(owner).update_ticket(
                        project_id=project,
                        ticket_key=f"{opened.task_key}-prepare",
                        patch_json={"context_json": {"changed_authority": True}},
                    )
            elif failure == "changed-revision":
                with factory() as owner:
                    row = owner.get(AgentRequest, opened.attempt.request_id)
                    metadata = deepcopy(row.metadata_json)
                    metadata["project_setup"]["revision"] += 1
                    row.metadata_json = metadata
                    owner.add(row)
                    owner.commit()
            elif failure == "second-secret":
                outputs["body"] = "Bearer synthetic-private-digest-material"
            elif failure == "second-interrupted":
                raise RuntimeError("Fixture controller stopped after durable allowance")
        value = generic_result(outputs=outputs)
        if correcting and failure == "changed-summary":
            value["summary"] = "Changed the factual claims"
        return AgentRunResult(0, thread_id=thread, result=value)

    install_native(monkeypatch, native)
    if failure == "before-resume-revision":
        prepare = task_delivery._prepare_report_correction

        def change_revision(*args, **kwargs):
            correction = prepare(*args, **kwargs)
            with factory() as owner:
                row = owner.get(AgentRequest, opened.attempt.request_id)
                metadata = deepcopy(row.metadata_json)
                metadata["project_setup"]["revision"] += 1
                row.metadata_json = metadata
                owner.add(row)
                owner.commit()
            return correction

        monkeypatch.setattr(task_delivery, "_prepare_report_correction", change_revision)
    opened = execution.start_managed(
        project_id=project,
        session_factory=factory,
        scheduler=scheduler,
        mode="setup",
        requested_scope="infrastructure_only",
        workflow_keys=[KEY],
        preferences={"host_key": "codex"},
    )
    scheduler.run()
    task, receipts = task_receipts(session, project, opened.task_key)
    assert task.metadata_json["delivery"]["status"] == "stopped"
    evidence = receipts[f"{opened.task_key}-prepare"]
    expected = not failure.startswith("initial-")
    expected_calls = 2 if expected and failure != "before-resume-revision" else 1
    assert len(calls) == expected_calls, task.metadata_json["delivery"].get("reason")
    state = ProjectSetupRepository(session).get(project)
    assert state.configured_count == 0
    assert state.current_attempt.adopted_delivery_digest is None
    assert state.current_attempt.applied_workflow_results == {}
    assert RunPlanRepository(session).get_step(opened.run_plan_id, "prepare").status.value in {
        "blocked",
        "failed",
    }
    assert "synthetic-private-digest-material" not in json.dumps(receipts)
    if expected:
        correction = evidence["reporting_corrections"][0]
        assert correction["allowance_used"] is True
        assert correction["status"] != "accepted"
        # The canonical setup continuation reclaims the same work, but cannot
        # replay its report or reset the already consumed correction allowance.
        execution.continue_managed(
            project,
            opened.attempt.request_id,
            expected_revision=state.current_attempt.revision,
            session_factory=factory,
            scheduler=scheduler,
        )
        scheduler.run()
        task, retained = task_receipts(session, project, opened.task_key)
        retained = retained[f"{opened.task_key}-prepare"]
        assert len(calls) == expected_calls
        assert retained["reporting_corrections"] == evidence["reporting_corrections"]
        assert retained["sessions"] == evidence["sessions"]
        assert "allowance already consumed" in task.metadata_json["delivery"]["reason"]
    else:
        assert not evidence.get("reporting_corrections")


def test_partial_digest_correction_advances_to_separate_native_verification(
    managed, session, monkeypatch
):
    execution, project, scheduler, factory = managed
    calls = []
    prepared = None

    def native(root, instructions, prompt, schema, *, on_session, **kwargs):
        nonlocal prepared
        packet = json.loads(prompt)
        calls.append(packet)
        if packet["workflow_step"]["step_id"] == "prepare":
            on_session("prepare-digest-thread")
            if prepared is None:
                with factory() as owner:
                    repo = ProjectSetupRepository(owner)
                    prepared = prepare_report(
                        (project, None, repo), owner, opened.attempt
                    ).model_dump(mode="json")
                for source in prepared["workflow_results"][0]["result"]["verification"]["sources"]:
                    source.pop("content")
            outputs = {"setup_report": deepcopy(prepared)}
            assert verification(outputs)["checks"]["behavior"]["status"] == "unknown"
            assert (
                outputs["setup_report"]["workflow_results"][0]["result"]["status"] == "unfinished"
            )
            if len(calls) == 1:
                verification(outputs)["local_adaptations"][0]["digest"] += "a"
            else:
                assert len(calls) == 2
                assert kwargs["resume_thread_id"] == "prepare-digest-thread"
            return AgentRunResult(
                0, thread_id="prepare-digest-thread", result=generic_result(outputs=outputs)
            )

        assert len(calls) == 3
        assert "new bounded marker" in instructions
        assert kwargs.get("resume_thread_id") is None
        on_session("verify-digest-thread")
        final = deepcopy(prepared)
        final.update(status="success", adoption_proposal=None, workflow_checks={})
        final["workflow_results"][0]["expected_revision"] = 1
        final["workflow_results"][0]["result"]["status"] = "success"
        outputs = {
            "setup_report": final,
            "setup_activation_checks": [
                {
                    "claims": ["saved_defaults", "native_consumption", "reviewer_verification"],
                    "status": "passed",
                    "environment_ref": "fixture/isolated",
                    "evidence_ref": "fixture/check-output",
                }
            ],
        }
        proof = verification(outputs)
        proof["checks"]["behavior"] = {"status": "passed", "evidence_ref": "fixture/check-output"}
        proof["activation_proof"]["status"] = "verified"
        proof["activation"] = "verified_loaded"
        return AgentRunResult(
            0, thread_id="verify-digest-thread", result=generic_result(outputs=outputs)
        )

    install_native(monkeypatch, native)
    opened = execution.start_managed(
        project_id=project,
        session_factory=factory,
        scheduler=scheduler,
        mode="setup",
        workflow_keys=[KEY],
        preferences={"host_key": "codex"},
    )
    scheduler.run()
    task, receipts = task_receipts(session, project, opened.task_key)
    assert task.metadata_json["delivery"]["status"] == "complete", task.metadata_json[
        "delivery"
    ].get("reason")
    assert len(calls) == 3
    prepare = receipts[f"{opened.task_key}-prepare"]
    verified = receipts[f"{opened.task_key}-activate-verify"]
    assert prepare["reporting_corrections"][0]["status"] == "accepted"
    assert verified["review"]["selected_role"] == "review_agent"
    repo = ProjectSetupRepository(session)
    state = repo.get(project)
    assert state.current_attempt.status == "success"
    assert state.current_attempt.requested_scope == "ready_to_use"
    checks = repo._row(project, KEY).successful_json["verification"]["activation_proof"]["checks"]
    assert (
        checks[0]["reference"]["invocation_id"] == verified["review"]["execution"]["invocation_id"]
    )
    assert (
        checks[0]["reference"]["invocation_id"] != prepare["delivery"]["execution"]["invocation_id"]
    )
