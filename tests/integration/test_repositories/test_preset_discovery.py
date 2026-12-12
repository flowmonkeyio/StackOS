"""Preset lists use the effective template without changing project configuration."""

from pathlib import Path

import pytest
from sqlmodel import Session

from stackos.mcp.context import MCPContext
from stackos.mcp.streaming import ProgressEmitter
from stackos.operations.agent_presets import AgentPresetListInput, agent_preset_list
from stackos.operations.skill_presets import SkillPresetListInput, skill_preset_list
from stackos.repositories.base import NotFoundError
from stackos.repositories.plugins import PluginRepository
from stackos.repositories.projects import ProjectRepository
from stackos.workflows.template_loader import WorkflowTemplateLoader
from stackos.workflows.template_schema import WorkflowTemplateSpec


@pytest.mark.asyncio
async def test_reverse_discovery_respects_project_and_repo_precedence(
    session: Session, project_id: int, tmp_path: Path
) -> None:
    key = "company.review"
    agent = "branding.voice-reviewer"
    skill = "stackos.workflow-orchestrator"
    template = WorkflowTemplateSpec.model_validate(
        {
            "schema_version": "stackos.workflow-template.v1",
            "key": key,
            "name": "Review",
            "version": "1.0.0",
            "steps": [{"id": "review", "title": "Review"}],
            "agent_requirements": [
                {"role": "review", "agent_preset_ref": agent, "requirement": "optional"}
            ],
            "skill_preset_requirements": [{"skill_preset_ref": skill}],
        }
    )
    WorkflowTemplateLoader(session).save_project_template(project_id=project_id, spec=template)
    other = (
        ProjectRepository(session)
        .create(slug="other", name="Other", domain="other.invalid", locale="en-US")
        .data.id
    )
    emitter = ProgressEmitter(None, None)

    async def candidates(scope: int, root: str | None = None) -> set[str]:
        ctx = MCPContext(session=session, request_id="fixture", project_id=scope)
        agents = await agent_preset_list(
            AgentPresetListInput(project_id=scope, workflow_key=key, repo_root=root), ctx, emitter
        )
        skills = await skill_preset_list(
            SkillPresetListInput(project_id=scope, workflow_key=key, repo_root=root), ctx, emitter
        )
        return {row.key for row in [*agents.presets, *skills.presets]}

    plugins = PluginRepository(session)
    plugins.enable(project_id=project_id, plugin_slug="branding")
    plugins.disable(project_id=project_id, plugin_slug="branding")
    assert {agent, skill} <= await candidates(project_id)
    assert plugins.get_plugin("branding", project_id=project_id).enabled_for_project is False
    elsewhere = await candidates(other)
    assert not {agent, skill} & elsewhere
    assert "stackos.workflow.workflow-author" in elsewhere
    with pytest.raises(NotFoundError):
        await candidates(other + 1000)

    # A repo override with no preset references supersedes the project template.
    path = tmp_path / ".stackos" / "workflows" / "review.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(
        template.model_dump_json(exclude={"agent_requirements", "skill_preset_requirements"}),
        encoding="utf-8",
    )
    assert not {agent, skill} & await candidates(project_id, str(tmp_path))
    assert {agent, skill} <= await candidates(project_id)
