"""Pure Pydantic output contracts for workflow template loading and extensions."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from stackos.repositories.base import ValidationError
from stackos.workflows import workflow_extension_policy
from stackos.workflows.template_schema import (
    WorkflowTemplateIssue,
    WorkflowTemplateSpec,
)


class WorkflowTemplateSummaryOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    key: str
    name: str
    version: str
    description: str = ""
    domain: str | None = None
    source: str
    precedence: int
    plugin_slug: str | None = None
    project_id: int | None = None
    origin_path: str | None = None
    template_id: int | None = None
    version_id: int | None = None
    shadowed_by: str | None = None
    project_extension_id: int | None = None
    project_extension_enabled: bool = False
    warnings: list[str] = Field(default_factory=list, exclude_if=lambda value: not value)


class WorkflowTemplateExtensionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    workflow_key: str
    enabled: bool
    input_defaults_json: dict[str, Any] = Field(default_factory=dict)
    selected_context_json: dict[str, Any] = Field(default_factory=dict)
    required_input_keys_json: list[str] = Field(default_factory=list)
    guardrails_json: dict[str, Any] = Field(default_factory=dict)
    step_overrides_json: dict[str, Any] = Field(default_factory=dict)
    template_overrides_json: dict[str, Any] = Field(default_factory=dict)
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime

    def require_compatible_steps(self, spec: WorkflowTemplateSpec) -> None:
        if self.enabled:
            issues = workflow_extension_policy.step_override_issues(spec, self.step_overrides_json)
            if issues:
                raise IncompatibleWorkflowExtension(spec.key, issues)


class WorkflowTemplateExtensionUpsertOut(WorkflowTemplateExtensionOut):
    update_mode: str = "merge"
    changed_fields: list[str] = Field(default_factory=list)
    preserved_fields: list[str] = Field(default_factory=list)
    cleared_fields: list[str] = Field(default_factory=list)
    warnings: list[WorkflowTemplateIssue] = Field(default_factory=list)


class WorkflowTemplateExtensionListOut(BaseModel):
    extensions: list[WorkflowTemplateExtensionOut]


class WorkflowTemplateExtensionGetOut(BaseModel):
    extension: WorkflowTemplateExtensionOut | None = None


class WorkflowTemplateExtensionDeleteOut(BaseModel):
    deleted: WorkflowTemplateExtensionOut


class WorkflowTemplateExtensionValidationOut(BaseModel):
    valid: bool
    extension: WorkflowTemplateExtensionOut | None = None
    errors: list[WorkflowTemplateIssue] = Field(default_factory=list)
    warnings: list[WorkflowTemplateIssue] = Field(default_factory=list)


class IncompatibleWorkflowExtension(ValidationError):
    """Keep the same project-scoped diagnostics through save and plan derivation."""

    def __init__(self, workflow_key: str, issues: list[WorkflowTemplateIssue]) -> None:
        self.issues = issues
        super().__init__(
            f"Enabled workflow extension is incompatible with {workflow_key!r}.",
            data={
                "workflow_key": workflow_key,
                "errors": [item.model_dump(mode="json") for item in issues],
                "next_action": (
                    "Inspect workflowExtension.get. Preserve the current setup or, with "
                    "authority, disable the extension before switching versions. Validate "
                    "the repaired overrides with enabled=true and upsert before creating a run."
                ),
            },
        )


class LoadedWorkflowTemplate(BaseModel):
    summary: WorkflowTemplateSummaryOut
    spec: WorkflowTemplateSpec
    project_extension: WorkflowTemplateExtensionOut | None = None

    def require_compatible_steps(self) -> None:
        if self.project_extension is not None:
            self.project_extension.require_compatible_steps(self.spec)


class WorkflowTemplateListOut(BaseModel):
    templates: list[WorkflowTemplateSummaryOut]
    include_shadowed: bool = False


__all__ = [
    "IncompatibleWorkflowExtension",
    "LoadedWorkflowTemplate",
    "WorkflowTemplateExtensionDeleteOut",
    "WorkflowTemplateExtensionGetOut",
    "WorkflowTemplateExtensionListOut",
    "WorkflowTemplateExtensionOut",
    "WorkflowTemplateExtensionUpsertOut",
    "WorkflowTemplateExtensionValidationOut",
    "WorkflowTemplateListOut",
    "WorkflowTemplateSummaryOut",
]
