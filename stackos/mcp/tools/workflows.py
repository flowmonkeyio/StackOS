"""MCP tool registration and compatibility re-exports for ``workflows`` operations."""

from __future__ import annotations

from stackos.mcp.server import ToolRegistry
from stackos.operations.adapters.mcp import register_mcp_operation_names, register_mcp_operations
from stackos.operations.handlers.workflows import (
    _TEMPLATE_SOURCE_DESCRIPTION,
    _TEMPLATE_SOURCE_PATTERN,
    WorkflowExtensionDeleteInput,
    WorkflowExtensionGetInput,
    WorkflowExtensionListInput,
    WorkflowExtensionUpsertInput,
    WorkflowExtensionValidateInput,
    WorkflowTemplateAuthoringGuideInput,
    WorkflowTemplateDescribeInput,
    WorkflowTemplateForkInput,
    WorkflowTemplateListInput,
    WorkflowTemplateSaveInput,
    WorkflowTemplateValidateInput,
    _extension_delete,
    _extension_get,
    _extension_list,
    _extension_upsert,
    _extension_validate,
    _parse_input_template,
    _template_authoring_guide,
    _template_describe,
    _template_fork,
    _template_list,
    _template_save,
    _template_validate,
)
from stackos.operations.registry import OperationRegistry, build_operation_registry


def _run_plan_operations() -> OperationRegistry:
    operations = OperationRegistry()
    all_operations = build_operation_registry()
    for name in (
        "runPlan.validate",
        "runPlan.create",
        "runPlan.start",
        "runPlan.get",
        "runPlan.getStep",
        "runPlan.checkConsistency",
        "runPlan.list",
        "runPlan.update",
        "runPlan.abort",
        "runPlan.recover",
        "runPlan.reopen",
        "runPlan.claimStep",
        "runPlan.recordStep",
    ):
        operations.register(all_operations.get(name))
    return operations


def register(registry: ToolRegistry) -> None:
    register_mcp_operation_names(
        registry,
        (
            "workflowExtension.list",
            "workflowExtension.get",
            "workflowExtension.delete",
            "workflowExtension.validate",
            "workflowExtension.upsert",
            "workflowTemplate.authoringGuide",
            "workflowTemplate.list",
            "workflowTemplate.describe",
            "workflowTemplate.validate",
            "workflowTemplate.save",
            "workflowTemplate.fork",
        ),
    )
    register_mcp_operations(registry, _run_plan_operations())


__all__ = [
    "_TEMPLATE_SOURCE_DESCRIPTION",
    "_TEMPLATE_SOURCE_PATTERN",
    "WorkflowExtensionDeleteInput",
    "WorkflowExtensionGetInput",
    "WorkflowExtensionListInput",
    "WorkflowExtensionUpsertInput",
    "WorkflowExtensionValidateInput",
    "WorkflowTemplateAuthoringGuideInput",
    "WorkflowTemplateDescribeInput",
    "WorkflowTemplateForkInput",
    "WorkflowTemplateListInput",
    "WorkflowTemplateSaveInput",
    "WorkflowTemplateValidateInput",
    "_extension_delete",
    "_extension_get",
    "_extension_list",
    "_extension_upsert",
    "_extension_validate",
    "_parse_input_template",
    "_template_authoring_guide",
    "_template_describe",
    "_template_fork",
    "_template_list",
    "_template_save",
    "_template_validate",
    "register",
]
