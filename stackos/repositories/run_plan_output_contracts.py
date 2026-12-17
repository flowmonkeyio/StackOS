"""Pure validation for frozen run-plan step output contracts."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any

from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError
from pydantic import ValidationError as SchemaValidationError

from stackos.db.models import RunPlanStep, RunPlanStepStatus
from stackos.repositories.base import ValidationError
from stackos.workflows.template_schema import OutputCoverageSpec

_MAX_ISSUES = 20


def _json_equal(left: Any, right: Any) -> bool:
    # Python equality conflates JSON booleans and numbers (True == 1).
    try:
        return json.dumps(left, sort_keys=True, allow_nan=False) == json.dumps(
            right, sort_keys=True, allow_nan=False
        )
    except (TypeError, ValueError):
        return False


def _at_path(value: Any, path: list[str]) -> Any:
    for key in path:
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value


def _coverage_records(
    result: Any, relation: OutputCoverageSpec
) -> dict[str, Any] | tuple[str, str]:
    records = _at_path(result, [relation.source_output, *relation.source_path])
    if not isinstance(records, list):
        return "coverage_shape", "coverage source path must contain an array"
    selected = [
        record
        for record in records
        if isinstance(record, dict)
        and all(
            key in record and _json_equal(record[key], value)
            for key, value in relation.where.items()
        )
    ]
    if not selected:
        return "coverage_empty", "coverage source must select at least one record"
    accepted: dict[str, Any] = {}
    for record in selected:
        identity = record.get(relation.identity_field)
        if not isinstance(identity, str) or not identity.strip() or identity in accepted:
            return "coverage_identity", "source identities must be nonblank and unique"
        accepted[identity] = record
    return accepted


def _coverage_issue(
    step: RunPlanStep,
    output: Any,
    relation: OutputCoverageSpec,
    steps: Sequence[RunPlanStep],
) -> tuple[str, str] | None:
    same_plan = {item.step_id: item for item in steps if item.run_plan_id == step.run_plan_id}
    pending = list(step.depends_on_json or [])
    ancestors: set[str] = set()
    while pending:
        key = pending.pop()
        if key in ancestors or key == step.step_id:
            continue
        ancestors.add(key)
        ancestor = same_plan.get(key)
        if ancestor is not None:
            pending.extend(ancestor.depends_on_json or [])
    source = same_plan.get(relation.source_step)
    if (
        source is None
        or source.step_id not in ancestors
        or source.status != RunPlanStepStatus.SUCCESS
    ):
        return "coverage_source", "coverage requires a successful same-run ancestor"
    accepted = _coverage_records(source.result_json, relation)
    if isinstance(accepted, tuple):
        return accepted
    reported = _at_path(output, relation.result_path)
    if not isinstance(reported, list):
        return "coverage_shape", "coverage result path must contain an array"
    seen: set[str] = set()
    for row in reported:
        reported_record = row.get(relation.record_field) if isinstance(row, dict) else None
        identity = (
            reported_record.get(relation.identity_field)
            if isinstance(reported_record, dict)
            else None
        )
        if not isinstance(identity, str) or not identity.strip() or identity in seen:
            return "coverage_identity", "reported identities must be nonblank and unique"
        seen.add(identity)
        if identity not in accepted:
            return "coverage_extra", "reported identity is absent from accepted source"
        if not _json_equal(reported_record, accepted[identity]):
            return "coverage_record", "reported record differs from current accepted source"
    if seen != accepted.keys():
        return "coverage_missing", "result omits accepted source records"
    return None


def _output_schema(contract: dict[str, Any]) -> dict[str, Any]:
    raw_schema = contract.get("schema_json")
    schema = dict(raw_schema) if isinstance(raw_schema, dict) else {}
    output_type = contract.get("type")
    if "type" not in schema and isinstance(output_type, str) and output_type:
        schema["type"] = output_type
    return schema


def _source_coverage_issues(
    step: RunPlanStep, result: dict[str, Any], steps: Sequence[RunPlanStep]
) -> list[dict[str, str]]:
    """Enforce only relations whose frozen consumer opts in to early validation."""
    issues: list[dict[str, str]] = []
    for consumer in steps:
        if consumer.run_plan_id != step.run_plan_id or consumer.step_id == step.step_id:
            continue
        for contract in (consumer.expected_outputs_json or {}).values():
            if len(issues) >= _MAX_ISSUES:
                return issues
            if not isinstance(contract, dict):
                continue
            declaration = _at_path(contract, ["schema_json", "x-stackos-coverage"])
            if (
                not isinstance(declaration, dict)
                or declaration.get("validate_source", False) is False
                or declaration.get("source_step") != step.step_id
            ):
                continue
            try:
                relation = OutputCoverageSpec.model_validate(declaration)
            except SchemaValidationError:
                issues.append(
                    {
                        "path": "$",
                        "code": "invalid_output_coverage",
                        "message": "frozen coverage declaration is invalid",
                    }
                )
                continue
            records = _coverage_records(result, relation)
            if isinstance(records, tuple):
                path = ".".join(["$", relation.source_output, *relation.source_path])
                issues.append({"path": path, "code": records[0], "message": records[1]})
    return issues


def _schema_error_path(output_key: str, error: Any) -> str:
    path = f"$.{output_key}"
    for part in error.absolute_path:
        path += f"[{part}]" if isinstance(part, int) else f".{part}"
    if (
        error.validator == "required"
        and isinstance(error.instance, dict)
        and isinstance(error.validator_value, list)
    ):
        missing = [
            key
            for key in error.validator_value
            if isinstance(key, str) and key not in error.instance
        ]
        if len(missing) == 1:
            path += f".{missing[0]}"
    return path


def _schema_error_message(error: Any) -> str:
    validator = str(error.validator or "schema")
    if validator == "required":
        return "required field is missing"
    if validator == "type":
        return f"expected type {error.validator_value!r}"
    if validator == "enum":
        return "value is not one of the allowed enum values"
    if validator == "const":
        return "value does not match the required constant"
    return f"value does not satisfy {validator}"


def validate_step_expected_outputs(
    step: RunPlanStep,
    result_json: dict[str, Any] | None,
    *,
    steps: Sequence[RunPlanStep] = (),
) -> None:
    """Validate a step result against its frozen expected-output contracts."""

    contracts = step.expected_outputs_json or {}
    result = result_json or {}
    issues = _source_coverage_issues(step, result, steps)
    required_output_keys: list[str] = []
    for output_key, raw_contract in contracts.items():
        if not isinstance(output_key, str) or not isinstance(raw_contract, dict):
            issues.append(
                {
                    "path": f"$.{output_key}",
                    "code": "invalid_output_contract",
                    "message": "frozen output contract is invalid",
                }
            )
            continue
        required = raw_contract.get("required") is True
        if required:
            required_output_keys.append(output_key)
        schema = _output_schema(raw_contract)
        relation = None
        if "x-stackos-coverage" in schema:
            try:
                relation = OutputCoverageSpec.model_validate(schema["x-stackos-coverage"])
            except SchemaValidationError:
                issues.append(
                    {
                        "path": f"$.{output_key}",
                        "code": "invalid_output_coverage",
                        "message": "frozen coverage declaration is invalid",
                    }
                )
                continue
        if output_key not in result:
            if required:
                issues.append(
                    {
                        "path": f"$.{output_key}",
                        "code": "required_output",
                        "message": "required output is missing",
                    }
                )
            continue
        if not schema:
            continue
        try:
            Draft202012Validator.check_schema(schema)
        except SchemaError:
            issues.append(
                {
                    "path": f"$.{output_key}",
                    "code": "invalid_output_schema",
                    "message": "frozen output schema is invalid",
                }
            )
            continue
        validator = Draft202012Validator(schema)
        if relation is not None:
            issue = _coverage_issue(step, result[output_key], relation, steps)
            if issue:
                issues.append({"path": f"$.{output_key}", "code": issue[0], "message": issue[1]})
        schema_errors = sorted(
            validator.iter_errors(result[output_key]),
            key=lambda item: (_schema_error_path(output_key, item), str(item.validator)),
        )
        for schema_error in schema_errors:
            issues.append(
                {
                    "path": _schema_error_path(output_key, schema_error),
                    "code": f"schema_{schema_error.validator or 'validation'}",
                    "message": _schema_error_message(schema_error),
                }
            )
            if len(issues) >= _MAX_ISSUES:
                break
        if len(issues) >= _MAX_ISSUES:
            break
    if issues:
        raise ValidationError(
            "run plan step result does not satisfy expected outputs",
            data={
                "code": "step_output_validation",
                "run_plan_id": step.run_plan_id,
                "step_id": step.step_id,
                "issues": issues[:_MAX_ISSUES],
                "required_output_keys": sorted(required_output_keys),
                "next_operations": ["runPlan.getStep", "runPlan.recordStep"],
                "repair": (
                    "Read runPlan.getStep for this run_plan_id and step_id. Check "
                    "expected_outputs_json and place each required key directly in result_json "
                    "with its declared shape. Avoid an undeclared outputs wrapper. Correct only "
                    "the rejected result while the step is running."
                ),
            },
        )


__all__ = ["validate_step_expected_outputs"]
