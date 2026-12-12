"""Engineering criterion evidence passes the real repository and secret boundary."""

from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from sqlmodel import Session, select

from stackos.db.models import RunPlanStep, RunPlanStepStatus, TrackerItemStatus, TrackerTicket
from stackos.repositories.base import ValidationError
from stackos.repositories.run_plans import RunPlanRepository


@pytest.fixture(scope="module")
def contracts() -> dict:
    workflow = yaml.safe_load(
        (
            Path(__file__).parents[3] / "plugins/engineering/workflows/tracked-delivery.yaml"
        ).read_text()
    )
    return {
        row["key"]: {"type": row["type"], "required": row["required"], "schema_json": row["schema"]}
        for row in workflow["outputs"]
    }


@pytest.mark.parametrize(
    "key,invalid",
    [
        ("design_review", {"disposition": "block"}),
        ("design_review", {"blockers": ["Missing proof"]}),
        ("design_review", {"evidence_refs": []}),
        ("review_summary", {"verdict": "repair"}),
        ("review_summary", {"required_repairs": ["Missing proof"]}),
        ("review_summary", {"evidence_refs": [" "]}),
        ("tracker_audit", {"disposition": "block"}),
        ("tracker_audit", {"discrepancies": ["Unverified ticket"]}),
        ("tracker_audit", {"evidence_check": {}}),
        ("test_plan", {"automated_checks": []}),
        ("test_plan", {"acceptance_evidence": {}}),
        ("tracker_plan", {"task_ref": " "}),
        ("tracker_plan", {"tickets": []}),
        ("tracker_plan", {"evidence_expectations": {}}),
        ("design_summary", {"chosen_design": {}}),
        ("design_summary", {"canonical_owner": " "}),
    ],
)
def test_engineering_success_only_contracts(session, project_id, contracts, key, invalid):
    payloads = {
        "design_review": dict(
            disposition="approve",
            reason="Ready",
            blockers=[],
            repairs=["Added the missing verification owner"],
            residual_risk=[],
            evidence_refs=["scope-v2"],
        ),
        "review_summary": dict(
            verdict="approve",
            findings=["Nonblocking followup"],
            required_repairs=[],
            residual_risks=[],
            evidence_refs=["review-v2"],
        ),
        "tracker_audit": dict(
            disposition="pass",
            reason="Verified",
            task_ref="task",
            ticket_statuses={"one": "complete"},
            dependency_check={"ready": True},
            evidence_check={"one": "review-v2"},
            discrepancies=[],
            deferred_items=[],
        ),
        "test_plan": dict(
            risks=[],
            automated_checks=["A: verify export"],
            e2e_scenarios=[],
            manual_scenarios=[],
            fixtures=[],
            commands=[],
            acceptance_evidence={"A": "CSV receipt"},
        ),
        "tracker_plan": dict(
            task_ref="task",
            tickets=["one"],
            dependencies=[],
            evidence_expectations={"one": "proof"},
            approval_gates=[],
        ),
        "design_summary": dict(
            chosen_design={"format": "CSV"},
            canonical_owner="export",
            alternatives=[],
            invariants=[],
            interfaces=[],
            migration_or_removal={},
            risk_controls=[],
        ),
    }
    repo = RunPlanRepository(session)
    plan = repo.create(
        project_id=project_id,
        run_plan_json={
            "schema_version": "stackos.run-plan.v1",
            "key": "proof.fixture",
            "title": "Proof",
            "steps": [{"id": "gate", "title": "Gate", "expected_outputs": {key: contracts[key]}}],
        },
    ).data
    run = repo.start(plan.id, project_id=project_id).data
    ref = dict(run_plan_id=plan.id, run_id=run.run_id, step_id="gate")
    repo.claim_step(**ref)
    result = {key: payloads[key] | invalid}
    with pytest.raises(ValidationError) as err:
        repo.record_step(**ref, status=RunPlanStepStatus.SUCCESS, result_json=result)
    assert err.value.data["code"] == "step_output_validation"
    step = repo.get_step(plan.id, "gate")
    assert step.status == RunPlanStepStatus.RUNNING and step.result_json is None
    ticket = session.exec(
        select(TrackerTicket).where(TrackerTicket.key == f"workflow-{plan.id}-gate")
    ).one()
    assert ticket.status == TrackerItemStatus.IN_PROGRESS
    if "disposition" in invalid or "verdict" in invalid:
        status = RunPlanStepStatus.BLOCKED if "disposition" in invalid else RunPlanStepStatus.FAILED
        repo.record_step(**ref, status=status, result_json=result)
        step = repo.get_step(plan.id, "gate")
        assert step.status == status and step.result_json == result
    else:
        accepted = repo.record_step(
            **ref, status=RunPlanStepStatus.SUCCESS, result_json={key: payloads[key]}
        )
        assert accepted.data.status == "completed"


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "reuse",
        "accepted-na",
        "duplicate-current",
        "retired",
        "omitted",
        "invented-na",
        "invalid",
        "gaps",
        "missing-evidence",
        "failed",
        "blocked",
        "stale",
        "unexecuted",
        "permission-missing",
        "permission-exhausted",
    ],
)
def test_engineering_evidence_roundtrip(
    session: Session, project_id: int, case: str, contracts
) -> None:
    criterion = {
        "id": "AC1",
        "kind": "acceptance_case",
        "status": "current",
        "statement": "Prove the accepted outcome",
        "source": "operator-request",
        "applicability": "required",
        "acceptance_kind": "technical",
        "permission_required": True,
        "approval_ref": "decision-fixture-scope",
    }
    if case == "accepted-na":
        criterion.update(applicability="not_applicable", authority_basis="accepted-scope-decision")
    requirements = {
        key: []
        for key in [
            "goals",
            "users",
            "acceptance_conditions",
            "constraints",
            "edge_cases",
            "unresolved_decisions",
            "contradictions",
        ]
    }
    requirements["effective_contract"] = [criterion]
    if case in {"duplicate-current", "retired"}:
        requirements["effective_contract"].append(
            dict(
                criterion,
                statement="Old scope",
                status="retired" if case == "retired" else "current",
            )
        )
    check = {
        "criterion": deepcopy(criterion),
        "check_id": "AC1-proof",
        "kind": "automated",
        "required": True,
        "status": "passed",
        "executed": True,
        "scope": ["fixture"],
        "checked_at": "2026-12-09T00:00:00Z",
        "evidence_refs": ["fixture-test-result"],
        "lifecycle_state": "current",
        "repository_fingerprint": {"commit_sha": "fixture"},
        "environment_snapshot": {"ref": "isolated-db"},
        "reuse_basis": "current execution",
        "permission_context": {
            "disposition": "valid_at_execution",
            "consumed": {"attempts": 1},
            "remaining": {"attempts": 0},
        },
    }
    report = {
        "checks": [check],
        "failed_checks": [],
        "required_unexecuted": [],
        "coverage_gaps": [],
        "validity_status": "valid",
    }
    if case == "reuse":
        check["reuse_basis"] = "Same accepted candidate, scope and environment; original permission"
    elif case == "accepted-na":
        check.update(required=False, status="not_applicable", executed=False)
    elif case == "omitted":
        report["checks"] = []
    elif case == "invented-na":
        check["criterion"].update(applicability="not_applicable", authority_basis="self-issued")
        check.update(required=False, status="not_applicable", executed=False)
    elif case == "invalid":
        report["validity_status"] = "invalid"
    elif case == "gaps":
        report["coverage_gaps"] = ["missing criterion"]
    elif case == "missing-evidence":
        check["evidence_refs"] = []
    elif case in {"failed", "blocked"}:
        check["status"] = case
    elif case == "stale":
        check["lifecycle_state"] = "historical"
    elif case == "unexecuted":
        check["executed"] = False
    elif case == "permission-missing":
        check.pop("permission_context")
    elif case == "permission-exhausted":
        check["permission_context"]["disposition"] = "exhausted"
        # Unused implementation repairs cannot grant test permission.
        check["repair_count"] = 0

    repo = RunPlanRepository(session)
    plan = repo.create(
        project_id=project_id,
        run_plan_json={
            "schema_version": "stackos.run-plan.v1",
            "key": "coverage.fixture",
            "title": "Coverage",
            "steps": [
                {
                    "id": "define-requirements",
                    "title": "Requirements",
                    "expected_outputs": {
                        "requirements_brief": contracts["requirements_brief"],
                    },
                },
                {"id": "middle", "title": "Middle", "depends_on": ["define-requirements"]},
                {
                    "id": "verify-delivery",
                    "title": "Verify",
                    "depends_on": ["middle"],
                    "expected_outputs": {"verification_summary": contracts["verification_summary"]},
                },
            ],
        },
    ).data
    started = repo.start(plan.id, project_id=project_id).data
    for step_id, result in [
        ("define-requirements", {"requirements_brief": requirements}),
        ("middle", {}),
    ]:
        repo.claim_step(run_plan_id=plan.id, run_id=started.run_id, step_id=step_id)
        if case == "duplicate-current":
            with pytest.raises(ValidationError) as err:
                repo.record_step(
                    run_plan_id=plan.id,
                    run_id=started.run_id,
                    step_id=step_id,
                    status=RunPlanStepStatus.SUCCESS,
                    result_json=result,
                )
            assert err.value.data["issues"][0]["code"] == "coverage_identity"
            assert repo.get_step(plan.id, step_id).status == RunPlanStepStatus.RUNNING
            return
        repo.record_step(
            run_plan_id=plan.id,
            run_id=started.run_id,
            step_id=step_id,
            status=RunPlanStepStatus.SUCCESS,
            result_json=result,
        )
    repo.claim_step(run_plan_id=plan.id, run_id=started.run_id, step_id="verify-delivery")
    record = dict(
        run_plan_id=plan.id,
        run_id=started.run_id,
        step_id="verify-delivery",
        status=RunPlanStepStatus.SUCCESS,
        result_json={"verification_summary": report},
    )
    if case in {"valid", "reuse", "accepted-na", "retired"}:
        assert repo.record_step(**record).data.status == "completed"
    else:
        with pytest.raises(ValidationError) as rejected:
            repo.record_step(**record)
        assert rejected.value.data["code"] == "step_output_validation"
        step = session.exec(
            select(RunPlanStep).where(
                RunPlanStep.run_plan_id == plan.id,
                RunPlanStep.step_id == "verify-delivery",
            )
        ).one()
        ticket = session.exec(
            select(TrackerTicket).where(
                TrackerTicket.key == f"workflow-{plan.id}-verify-delivery",
            )
        ).one()
        assert step.status == RunPlanStepStatus.RUNNING
        assert step.result_json is None
        assert ticket.status == TrackerItemStatus.IN_PROGRESS
