"""Reverse discovery of presets referenced by one effective workflow."""

import sys
from typing import TYPE_CHECKING, Any, Literal

from stackos.mcp.context import MCPContext
from stackos.repositories.base import NotFoundError

if TYPE_CHECKING:
    pass


def __getattr__(name: str) -> Any:
    if name == "WorkflowTemplateLoader":
        from stackos.workflows.template_loader import WorkflowTemplateLoader

        globals()[name] = WorkflowTemplateLoader
        return WorkflowTemplateLoader
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _sym(name: str) -> Any:
    return getattr(sys.modules[__name__], name)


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
        workflow = _sym("WorkflowTemplateLoader")(
            ctx.session, sync_plugins=False
        ).describe_template(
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
