"""A workflow's explicit preset references also appear in filtered discovery."""

import pytest

from .conftest import MCPClient


@pytest.mark.parametrize(
    "workflow,agent,skill",
    [
        ("marketing.campaign-production", "branding.voice-reviewer", None),
        ("seo.content-refresh", "branding.voice-reviewer", None),
        ("gtm.crm-export-handoff", None, "stackos.workflow-orchestrator"),
        ("gtm.customer-follow-up", None, "stackos.workflow-orchestrator"),
        ("gtm.marketing-program-lifecycle", None, "stackos.workflow-orchestrator"),
        (
            "support.internal-diagnostics",
            "stackos.workflow.project-memory-review",
            "stackos.workflow-orchestrator",
        ),
    ],
)
def test_reverse_discovery_includes_declared_cross_plugin_presets(
    mcp_client: MCPClient, workflow: str, agent: str | None, skill: str | None
) -> None:
    args = {"workflow_key": workflow}
    for operation, key in (("agentPreset.list", agent), ("skillPreset.list", skill)):
        if not key:
            continue
        listing = mcp_client.call_tool_structured(operation, args)["data"]
        keys = [item["key"] for item in listing["presets"]]
        assert keys.count(key) == 1
        if operation == "agentPreset.list":
            assert "stackos.workflow.workflow-author" in keys


def test_preset_plugin_filter_does_not_select_the_workflow_owner(mcp_client: MCPClient) -> None:
    args = {
        "workflow_key": "seo.content-refresh",
        "plugin_slug": "branding",
        "response_mode": "raw",
    }
    rows = mcp_client.call_tool_structured("agentPreset.list", args)["presets"]
    assert [row["key"] for row in rows] == ["branding.voice-reviewer"]
    assert rows[0]["plugin_slug"] == "branding"
    source = mcp_client.call_tool_structured(
        "agentPreset.describe", {"key": "branding.voice-reviewer", "response_mode": "raw"}
    )
    assert rows[0]["applies_to_workflows"] == source["preset"]["summary"]["applies_to_workflows"]
