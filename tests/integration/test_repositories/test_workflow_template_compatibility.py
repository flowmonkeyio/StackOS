"""Active project extensions survive template changes or fail before activation."""

from __future__ import annotations

from pathlib import Path

import pytest
from sqlmodel import Session, select

from stackos.db.models import (
    RunPlan,
    TrackerTask,
    TrackerTicket,
    WorkflowTemplate,
    WorkflowTemplateVersion,
)
from stackos.repositories.base import ConflictError, NotFoundError, ValidationError
from stackos.repositories.run_plans import RunPlanRepository
from stackos.workflows import template_loader
from stackos.workflows.template_loader import WorkflowTemplateLoader
from stackos.workflows.template_schema import WorkflowTemplateSpec

KEY = "example.review"
NOTE = "Report open questions separately."


def _spec(step: str, version: str) -> WorkflowTemplateSpec:
    return WorkflowTemplateSpec.model_validate(
        {
            "schema_version": "stackos.workflow-template.v1",
            "key": KEY,
            "name": f"Review {version}",
            "version": version,
            "inputs": [{"key": "goal", "type": "string", "required": True}],
            "steps": [{"id": step, "title": "Review", "input_refs": ["goal"]}],
        }
    )


def _override(step: str) -> dict:
    return {step: {"extra_instructions": [NOTE]}}


@pytest.mark.parametrize("source", ["project", "user"])
def test_active_save_and_reactivation_preserve_overlay_and_frozen_plan(
    session: Session, project_id: int, source: str
) -> None:
    loader = WorkflowTemplateLoader(session)
    plans = RunPlanRepository(session)
    original = _spec("review", "0.1.0")
    renamed = _spec("assess", "0.2.0")
    loader.save_project_template(project_id=project_id, spec=original, source=source)
    extension = loader.upsert_extension(
        project_id=project_id,
        workflow_key=KEY,
        step_overrides_json=_override("review"),
        input_defaults_json={"goal": "Audit"},
        selected_context_json={"audience": "internal"},
        template_overrides_json={"description": "Local review"},
    ).data
    frozen = plans.create(project_id=project_id, template_key=KEY).data
    assert frozen.steps[0].instructions_json == [NOTE]

    def reject(candidate: WorkflowTemplateSpec, step: str) -> None:
        before = loader.describe_template(project_id=project_id, key=KEY)
        versions = session.exec(select(WorkflowTemplateVersion.id)).all()
        draft = candidate.model_dump(mode="json")
        assert loader.validate_template(template_json=draft).valid
        preflight = loader.validate_template(template_json=draft, project_id=project_id)
        assert not preflight.valid
        error = preflight.errors[0]
        assert (error.code, error.path) == ("unknown_step", f"step_overrides_json.{step}")
        with pytest.raises(ValidationError) as exc:
            loader.save_project_template(project_id=project_id, spec=candidate, source=source)
        assert exc.value.data["errors"] == [error.model_dump()]
        assert not session.dirty and not session.new
        session.expire_all()
        assert session.exec(select(WorkflowTemplateVersion.id)).all() == versions
        assert loader.describe_template(project_id=project_id, key=KEY) == before

    reject(renamed, "review")
    with pytest.raises(ConflictError):
        loader.save_project_template(
            project_id=project_id, spec=_spec("assess", "0.1.0"), source=source
        )
    compatible = _spec("review", "0.1.1")
    checked = loader.validate_template(
        template_json=compatible.model_dump(mode="json"), project_id=project_id
    )
    assert checked.valid and checked.template == compatible
    loader.save_project_template(project_id=project_id, spec=compatible, source=source)
    updated = plans.create(project_id=project_id, template_key=KEY).data
    assert updated.steps[0].instructions_json == [NOTE]
    assert updated.selected_context_json == extension.selected_context_json

    loader.upsert_extension(project_id=project_id, workflow_key=KEY, enabled=False)
    loader.save_project_template(project_id=project_id, spec=renamed, source=source)
    with pytest.raises(ValidationError):
        loader.upsert_extension(project_id=project_id, workflow_key=KEY, enabled=True)
    loader.upsert_extension(
        project_id=project_id,
        workflow_key=KEY,
        enabled=True,
        step_overrides_json=_override("assess"),
    )
    reject(original, "assess")
    current = plans.create(project_id=project_id, template_key=KEY).data
    assert current.template_version == "0.2.0"
    assert current.steps[0].instructions_json == [NOTE]
    historical = plans.get(frozen.id, project_id=project_id)
    assert historical.template_snapshot_json == frozen.template_snapshot_json
    assert historical.workflow_contract and historical.workflow_contract.status == "mismatch"
    # The live comparison changes with the installed version, the stored step does not.
    assert historical.steps[0].model_dump(exclude={"workflow_contract"}) == frozen.steps[
        0
    ].model_dump(exclude={"workflow_contract"})


@pytest.mark.parametrize(
    ("fallback", "extension_enabled"),
    [("assess", True), ("review", True), ("assess", False), (None, True)],
)
def test_disabling_active_template_checks_only_newly_selected_fallback(
    session: Session,
    project_id: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    fallback: str | None,
    extension_enabled: bool,
) -> None:
    if fallback:
        path = tmp_path / "example" / "workflows" / "review.yaml"
        path.parent.mkdir(parents=True)
        path.write_text(_spec(fallback, "0.1.0").model_dump_json())
    monkeypatch.setattr(template_loader, "_clone_plugins_root", lambda: tmp_path)
    loader = WorkflowTemplateLoader(session)
    plans = RunPlanRepository(session)
    original = _spec("review", "0.2.0")
    loader.save_project_template(project_id=project_id, spec=original)
    loader.upsert_extension(
        project_id=project_id,
        workflow_key=KEY,
        enabled=extension_enabled,
        step_overrides_json=_override("review"),
        input_defaults_json={"goal": "Audit"},
    )
    # Storing or revising a disabled draft does not switch the current selection.
    for version in ("0.1.0", "0.2.0"):
        loader.save_project_template(
            project_id=project_id, spec=_spec("draft", version), source="user", enabled=False
        )
    before = loader.describe_template(project_id=project_id, key=KEY)
    assert before.summary.source == "project"
    if extension_enabled and fallback == "assess":
        versions = session.exec(select(WorkflowTemplateVersion.id)).all()
        with pytest.raises(ValidationError) as exc:
            loader.save_project_template(
                project_id=project_id, spec=_spec("review", "0.3.0"), enabled=False
            )
        assert exc.value.data["errors"][0]["path"] == "step_overrides_json.review"
        assert loader.describe_template(project_id=project_id, key=KEY) == before
        assert session.exec(select(WorkflowTemplateVersion.id)).all() == versions
    else:
        loader.save_project_template(project_id=project_id, spec=original, enabled=False)
        if not fallback:
            with pytest.raises(NotFoundError):
                loader.describe_template(project_id=project_id, key=KEY)
            return
        assert loader.describe_template(project_id=project_id, key=KEY).summary.source == "plugin"
    result = plans.validate_plan(
        project_id=project_id,
        template_key=KEY,
        inputs_json={"goal": "Audit"},
        enforce_required_inputs=True,
    )
    assert result.valid and result.plan
    assert result.plan.steps[0].instructions == ([NOTE] if extension_enabled else [])


def test_effective_steps_and_fork_boundary(session: Session, project_id: int) -> None:
    loader = WorkflowTemplateLoader(session)
    plans = RunPlanRepository(session)
    loader.save_project_template(project_id=project_id, spec=_spec("review", "0.1.0"))
    extension = loader.upsert_extension(
        project_id=project_id,
        workflow_key=KEY,
        template_overrides_json={
            "description": "Local review",
            "steps": [{"id": "custom", "title": "Check"}],
        },
        input_defaults_json={"goal": "Audit"},
        selected_context_json={"audience": "internal"},
        required_input_keys_json=["scope"],
        step_overrides_json=_override("custom"),
    ).data
    assert [issue.code for issue in extension.warnings] == ["extension_only_required_input"]
    loader.save_project_template(project_id=project_id, spec=_spec("assess", "0.2.0"))
    original = plans.create(
        project_id=project_id, template_key=KEY, inputs_json={"scope": "Q2"}
    ).data
    assert original.steps[0].instructions_json == [NOTE]
    fork = loader.fork_template(project_id=project_id, key=KEY, new_key="example.fork").data
    assert fork.spec.based_on and fork.spec.based_on.key == KEY
    assert fork.spec.description == "Local review" and fork.spec.steps[0].id == "custom"
    assert loader.get_extension(project_id=project_id, workflow_key=fork.spec.key) is None
    missing = plans.validate_plan(
        project_id=project_id, template_key=fork.spec.key, enforce_required_inputs=True
    )
    assert not missing.valid and "goal" in missing.errors[0].message
    fresh = plans.create(
        project_id=project_id, template_key=fork.spec.key, inputs_json={"goal": "Inspect"}
    ).data
    assert not fresh.selected_context_json and not fresh.steps[0].instructions_json


def test_plugin_drift_rejects_new_plans_and_shadow_save_until_repaired(
    session: Session, project_id: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "example" / "workflows" / "review.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(_spec("review", "0.1.0").model_dump_json())
    monkeypatch.setattr(template_loader, "_clone_plugins_root", lambda: tmp_path)
    loader = WorkflowTemplateLoader(session)
    plans = RunPlanRepository(session)
    loader.upsert_extension(
        project_id=project_id,
        workflow_key=KEY,
        step_overrides_json=_override("review"),
        input_defaults_json={"goal": "Audit"},
    )
    path.write_text(_spec("assess", "0.2.0").model_dump_json())
    assert loader.describe_template(project_id=project_id, key=KEY).spec.version == "0.2.0"
    preview = loader.validate_template(project_id=project_id, key=KEY)
    assert not preview.valid
    issue = preview.errors[0]
    assert issue.path == "step_overrides_json.review" and issue.code == "unknown_step"
    for strict in (False, True):
        result = plans.validate_plan(
            project_id=project_id, template_key=KEY, enforce_required_inputs=strict
        )
        assert not result.valid and result.errors[0].model_dump() == issue.model_dump()
    with pytest.raises(ValidationError) as exc:
        plans.create(project_id=project_id, template_key=KEY)
    assert exc.value.data["errors"] == [issue.model_dump()]
    explicit = {
        "key": "manual.review",
        "title": "Review",
        "template_key": KEY,
        "steps": [{"id": "assess", "title": "Check"}],
    }
    planned = plans.validate_plan(project_id=project_id, run_plan_json=explicit)
    assert not planned.valid and planned.errors[0].model_dump() == issue.model_dump()
    with pytest.raises(ValidationError):
        plans.create(project_id=project_id, run_plan_json=explicit)
    with pytest.raises(ValidationError):
        loader.save_project_template(project_id=project_id, spec=_spec("assess", "0.2.0"))
    for model in (WorkflowTemplate, WorkflowTemplateVersion, RunPlan, TrackerTask, TrackerTicket):
        assert not session.exec(select(model)).all()
    disabled = loader.upsert_extension(project_id=project_id, workflow_key=KEY, enabled=False).data
    assert disabled.step_overrides_json == _override("review")
    assert plans.validate_plan(project_id=project_id, template_key=KEY).valid
    fixed = loader.upsert_extension(
        project_id=project_id,
        workflow_key=KEY,
        enabled=True,
        clear_fields_json=["step_overrides_json"],
    ).data
    assert not fixed.step_overrides_json and fixed.input_defaults_json == {"goal": "Audit"}
    assert (
        plans.create(project_id=project_id, template_key=KEY).data.steps[0].instructions_json == []
    )


def test_plugin_drift_in_atomic_override_keeps_diagnostics_and_recovery_available(
    session: Session, project_id: int, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "example" / "workflows" / "review.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(_spec("review", "0.1.0").model_dump_json())
    monkeypatch.setattr(template_loader, "_clone_plugins_root", lambda: tmp_path)
    loader = WorkflowTemplateLoader(session)
    plans = RunPlanRepository(session)
    patch = {
        "agent_requirements": [
            {
                "role": "reviewer",
                "agent_preset_ref": "example.reviewer",
                "applies_to_steps": ["review"],
            }
        ]
    }
    loader.upsert_extension(project_id=project_id, workflow_key=KEY, template_overrides_json=patch)
    updated = _spec("assess", "0.2.0")
    with pytest.raises(ValidationError):
        loader.save_project_template(project_id=project_id, spec=updated)
    path.write_text(updated.model_dump_json())
    listed = loader.list_templates(project_id=project_id)
    summary = next(item for item in listed.templates if item.key == KEY)
    assert summary.warnings and "workflowExtension.get" in summary.warnings[0]
    stored = loader.get_extension(project_id=project_id, workflow_key=KEY)
    assert stored and stored.template_overrides_json == patch
    invalid = plans.validate_plan(project_id=project_id, template_key=KEY)
    assert not invalid.valid and invalid.errors[0].path == "template_overrides_json"
    with pytest.raises(ValidationError) as exc:
        plans.create(project_id=project_id, template_key=KEY)
    assert exc.value.data["errors"] == [invalid.errors[0].model_dump()]
    loader.upsert_extension(project_id=project_id, workflow_key=KEY, enabled=False)
    assert plans.validate_plan(project_id=project_id, template_key=KEY).valid


def test_extending_workflow_yaml_validates(session: Session) -> None:
    text = (Path(__file__).parents[3] / "docs" / "extending.md").read_text()
    yaml = text.split("## Add A Workflow Template", 1)[1].split("```yaml", 1)[1].split("```", 1)[0]
    result = WorkflowTemplateLoader(session).validate_template(template_yaml=yaml)
    assert result.valid, result.errors
