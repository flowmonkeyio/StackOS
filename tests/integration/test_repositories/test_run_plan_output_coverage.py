"""Engineering criterion evidence passes the real repository and secret boundary."""

from copy import deepcopy
from pathlib import Path

import pytest
import yaml
from sqlmodel import Session, select

from stackos.db.models import RunPlanStep, RunPlanStepStatus, TrackerItemStatus, TrackerTicket
from stackos.repositories.base import ValidationError
from stackos.repositories.run_plans import RunPlanRepository


@pytest.mark.parametrize(
    "case",
    [
        "valid",
        "reuse",
        "accepted-na",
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
def test_engineering_evidence_roundtrip(session: Session, project_id: int, case: str) -> None:
    workflow = yaml.safe_load(
        (
            Path(__file__).parents[3] / "plugins/engineering/workflows/tracked-delivery.yaml"
        ).read_text()
    )
    contracts = {
        item["key"]: {
            "type": item["type"],
            "required": item["required"],
            "schema_json": item["schema"],
        }
        for item in workflow["outputs"]
        if item["key"]
        in {
            "requirements_brief",
            "verification_summary",
        }
    }
    criterion = {
        "id": "AC1",
        "kind": "acceptance_case",
        "status": "current",
        "statement": "Prove the accepted outcome",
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
    if case in {"valid", "reuse", "accepted-na"}:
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
