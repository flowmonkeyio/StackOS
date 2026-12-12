"""Plugin package smoke tests."""

from __future__ import annotations

import json
import re
from pathlib import Path

import jsonschema
import yaml

from stackos.mcp.bridge.catalog import _bridge_toolbox_specs
from stackos.operations.registry import build_operation_registry
from stackos.operations.responses import resolve_response_mode

ROOT = Path(__file__).resolve().parents[2]
PLUGIN = ROOT / "plugins" / "stackos"


def test_codex_plugin_manifest_points_to_local_assets() -> None:
    manifest = json.loads((PLUGIN / ".codex-plugin" / "plugin.json").read_text())

    assert manifest["name"] == "stackos"
    assert manifest["skills"] == "./skills/"
    assert manifest["mcpServers"] == "./.mcp.json"


def test_plugin_mcp_uses_local_bridge_not_project_env() -> None:
    config = json.loads((PLUGIN / ".mcp.json").read_text())
    server = config["mcpServers"]["stackos"]

    assert server == {
        "command": "stackos",
        "args": ["mcp-bridge", "--runtime", "codex"],
    }


def test_plugin_skill_preserves_repo_local_files_by_default() -> None:
    text = (PLUGIN / "skills" / "stackos" / "SKILL.md").read_text()

    assert text.startswith("---\n"), "Packaged skill must have YAML frontmatter"
    frontmatter, separator, _body = text[4:].partition("\n---\n")
    assert separator, "Packaged skill frontmatter must have a closing delimiter"
    metadata = yaml.safe_load(frontmatter)
    assert isinstance(metadata, dict), "Packaged skill frontmatter must be a mapping"
    assert metadata["name"] == "stackos"
    assert isinstance(metadata["description"], str) and metadata["description"].strip()

    assert "Do not create `.env`, `.mcp.json`, `AGENTS.md`, `CLAUDE.md`" in text
    assert "workspace.connect" in text
    assert "secret.set" in text
    assert '{"$secret_ref":"secret_..."}' in text
    assert "do not create or select another Connection" in text


def test_plugin_exposes_only_root_stackos_skill() -> None:
    skill_dirs = sorted(path.name for path in (PLUGIN / "skills").iterdir() if path.is_dir())

    assert skill_dirs == ["stackos"]


def test_plugin_skill_examples_match_bridge_and_operation_contracts() -> None:
    skill = PLUGIN / "skills" / "stackos" / "SKILL.md"
    text = skill.read_text()
    examples = [json.loads(raw) for raw in re.findall(r"`(\{[^\n`]+\})`", text)]
    schemas = {spec["name"]: spec["inputSchema"] for spec in _bridge_toolbox_specs()}
    registry = build_operation_registry()

    startup = next(item for item in examples if "global_session" in item)
    registry.get("workspace.startSession").input_model.model_validate(startup)
    selection = next(item for item in examples if "tool_names" in item)
    jsonschema.validate(selection, schemas["toolbox.describe"])
    assert len(set(selection["tool_names"])) > 1 and "include_schemas" not in selection
    for name in selection["tool_names"]:
        assert registry.get(name).surfaces.mcp.enabled

    calls = {item["tool_name"]: item for item in examples if "tool_name" in item}
    for name, call in calls.items():
        jsonschema.validate(call, schemas["toolbox.call"])
        spec = registry.get(name)
        assert spec.surfaces.mcp.enabled
        spec.input_model.model_validate(call["arguments"])
        resolve_response_mode(spec, call["arguments"], surface="mcp")

    assert calls["workflowTemplate.list"]["arguments"]["project_id"] == startup["project_id"]
    assert calls["operation.list"]["arguments"]["mode"] == "grouped"
    claim, read = calls["runPlan.claimStep"], calls["runPlan.getStep"]
    assert claim["run_id"] > 0 and "run_token" not in claim["arguments"]
    assert claim["arguments"]["response_mode"] == "compact"
    assert "run_id" not in read and read["arguments"]["response_mode"] == "raw"
    for key in ("run_plan_id", "step_id"):
        assert read["arguments"][key] == claim["arguments"][key]
