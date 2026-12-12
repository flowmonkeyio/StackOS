"""Frozen, domain-neutral coverage relations cannot omit or rewrite accepted records."""

from copy import deepcopy

import pytest
from pydantic import ValidationError as SchemaValidationError

from stackos.db.models import RunPlanStep, RunPlanStepStatus
from stackos.repositories.base import ValidationError
from stackos.repositories.run_plan_output_contracts import validate_step_expected_outputs
from stackos.workflows.run_plan_schema import RunPlanStepSpec
from stackos.workflows.template_schema import TemplateIOSpec


@pytest.fixture
def coverage():
    records = [{"id": "one", "selected": True, "required": True}]
    source = RunPlanStep(
        run_plan_id=1,
        step_id="source",
        title="Source",
        position=0,
        status=RunPlanStepStatus.SUCCESS,
        result_json={"accepted": {"records": records}},
    )
    middle = RunPlanStep(
        run_plan_id=1,
        step_id="middle",
        title="Middle",
        position=1,
        status=RunPlanStepStatus.SUCCESS,
        depends_on_json=["source"],
    )
    target = RunPlanStep(
        run_plan_id=1,
        step_id="target",
        title="Target",
        position=2,
        status=RunPlanStepStatus.RUNNING,
        depends_on_json=["middle"],
        expected_outputs_json={
            "report": {
                "required": True,
                "schema_json": {
                    "type": "object",
                    "x-stackos-coverage": {
                        "source_step": "source",
                        "source_output": "accepted",
                        "source_path": ["records"],
                        "where": {"selected": True},
                        "identity_field": "id",
                        "result_path": ["checks"],
                        "record_field": "record",
                    },
                },
            }
        },
    )
    return source, middle, target, {"report": {"checks": [{"record": deepcopy(records[0])}]}}


def test_transitive_coverage_and_legacy_contracts(coverage):
    source, middle, target, result = coverage
    validate_step_expected_outputs(target, result, steps=[source, middle])
    target.expected_outputs_json["report"]["schema_json"].pop("x-stackos-coverage")
    validate_step_expected_outputs(target, {"report": {}})


def test_early_identity_check_is_frozen_opt_in_and_plan_scoped(coverage):
    source, middle, target, _ = coverage
    source.expected_outputs_json = {"accepted": {"type": "object", "required": True}}
    source.status = RunPlanStepStatus.RUNNING
    source.result_json["accepted"]["records"].append({"id": "one", "selected": True})
    steps = [source, middle, target]
    validate_step_expected_outputs(source, source.result_json, steps=steps)
    relation = target.expected_outputs_json["report"]["schema_json"]["x-stackos-coverage"]
    relation["validate_source"] = False
    validate_step_expected_outputs(source, source.result_json, steps=steps)
    relation["validate_source"] = True
    with pytest.raises(ValidationError) as rejected:
        validate_step_expected_outputs(source, source.result_json, steps=steps)
    assert rejected.value.data["issues"][0]["code"] == "coverage_identity"
    assert rejected.value.data["issues"][0]["path"] == "$.accepted.records"
    target.run_plan_id = 2
    validate_step_expected_outputs(source, source.result_json, steps=steps)


@pytest.mark.parametrize("value", [1, "true", None])
def test_source_validation_requires_a_boolean(coverage, value):
    source, middle, target, _ = coverage
    schema = target.expected_outputs_json["report"]["schema_json"]
    schema["x-stackos-coverage"]["validate_source"] = value
    with pytest.raises(SchemaValidationError):
        TemplateIOSpec(key="report", schema=schema)
    with pytest.raises(ValidationError) as rejected:
        validate_step_expected_outputs(source, source.result_json, steps=[middle, target])
    assert rejected.value.data["issues"][0]["code"] == "invalid_output_coverage"


def test_source_validation_bounds_issues(coverage):
    source, middle, target, _ = coverage
    report = target.expected_outputs_json["report"]
    report["schema_json"]["x-stackos-coverage"]["validate_source"] = True
    target.expected_outputs_json = {str(index): report for index in range(25)}
    with pytest.raises(ValidationError) as rejected:
        validate_step_expected_outputs(
            source, {"accepted": {"records": []}}, steps=[middle, target]
        )
    issues = rejected.value.data["issues"]
    assert len(issues) == 20
    assert all(issue["code"] == "coverage_empty" for issue in issues)


@pytest.mark.parametrize(
    "mutation,code",
    [
        ("omitted", "coverage_missing"),
        ("duplicate", "coverage_identity"),
        ("extra", "coverage_extra"),
        ("empty-id", "coverage_identity"),
        ("source-duplicate", "coverage_identity"),
        ("source-empty-id", "coverage_identity"),
        ("empty-source", "coverage_empty"),
        ("stale-record", "coverage_record"),
        ("boolean-number", "coverage_record"),
        ("strict-predicate", "coverage_empty"),
        ("failed-source", "coverage_source"),
        ("foreign-source", "coverage_source"),
        ("nonancestor", "coverage_source"),
        ("missing-source", "coverage_source"),
        ("missing-path", "coverage_shape"),
    ],
)
def test_coverage_rejects_incomplete_or_unbound_records(coverage, mutation, code):
    source, middle, target, result = coverage
    checks = result["report"]["checks"]
    records = source.result_json["accepted"]["records"]
    steps = [source, middle]
    if mutation == "omitted":
        checks.clear()
    elif mutation == "duplicate":
        checks.append(deepcopy(checks[0]))
    elif mutation == "extra":
        checks[0]["record"]["id"] = "extra"
    elif mutation == "empty-id":
        checks[0]["record"]["id"] = " "
    elif mutation == "source-duplicate":
        records.append(deepcopy(records[0]))
    elif mutation == "source-empty-id":
        records[0]["id"] = " "
    elif mutation == "empty-source":
        records.clear()
    elif mutation == "stale-record":
        checks[0]["record"]["required"] = False
    elif mutation == "boolean-number":
        checks[0]["record"]["required"] = 1
    elif mutation == "strict-predicate":
        records[0]["selected"] = 1
    elif mutation == "failed-source":
        source.status = RunPlanStepStatus.FAILED
    elif mutation == "foreign-source":
        source.run_plan_id = 2
    elif mutation == "nonancestor":
        middle.depends_on_json = []
    elif mutation == "missing-source":
        steps = [middle]
    elif mutation == "missing-path":
        source.result_json = {}
    with pytest.raises(ValidationError) as rejected:
        validate_step_expected_outputs(target, result, steps=steps)
    assert rejected.value.data["issues"][0]["code"] == code


@pytest.mark.parametrize("declaration", [None, [], {}, {"unknown": True}])
def test_malformed_relation_rejected_at_definition_and_output(coverage, declaration):
    source, middle, target, result = coverage
    contract = target.expected_outputs_json["report"]
    contract["schema_json"]["x-stackos-coverage"] = declaration
    with pytest.raises(SchemaValidationError):
        TemplateIOSpec(key="report", schema=contract["schema_json"])
    with pytest.raises(SchemaValidationError):
        RunPlanStepSpec(id="target", title="Target", expected_outputs={"report": contract})
    with pytest.raises(ValidationError) as rejected:
        validate_step_expected_outputs(target, result, steps=[source, middle])
    assert rejected.value.data["issues"][0]["code"] == "invalid_output_coverage"
    contract["required"] = False
    with pytest.raises(ValidationError):
        validate_step_expected_outputs(target, {}, steps=[source, middle])
