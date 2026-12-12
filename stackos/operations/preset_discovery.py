"""Reverse discovery of presets referenced by one effective workflow."""

from typing import Literal

from stackos.mcp.context import MCPContext
from stackos.repositories.base import NotFoundError
from stackos.workflows.template_loader import WorkflowTemplateLoader


def workflow_preset_refs(
    ctx: MCPContext,
    *,
    kind: Literal["agent", "skill"],
    workflow_key: str | None,
    project_id: int | None,
    repo_root: str | None,
) -> frozenset[str]:
    if workflow_key is None:
        return frozenset()
    # The list's plugin_slug filters the preset owner. A workflow may refer to
    # a different plugin's preset, or be a project/repo override itself.
    try:
        workflow = WorkflowTemplateLoader(ctx.session, sync_plugins=False).describe_template(
            key=workflow_key,
            project_id=project_id if project_id is not None else ctx.project_id,
            repo_root=repo_root,
        )
    except NotFoundError as exc:
        # Unknown workflow names still match generic and explicitly applicable
        # presets. An invalid project must fail rather than fall back to global.
        if exc.data.get("key") != workflow_key:
            raise
        return frozenset()
    if kind == "agent":
        return frozenset(req.agent_preset_ref for req in workflow.spec.agent_requirements)
    return frozenset(req.skill_preset_ref for req in workflow.spec.skill_preset_requirements)
