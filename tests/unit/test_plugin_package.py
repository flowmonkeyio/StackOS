"""Plugin package smoke tests."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import jsonschema
import yaml

from stackos.mcp.bridge.catalog import _bridge_toolbox_specs
from stackos.mcp.bridge.workspace import _bridge_scoped_arguments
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
    examples = [json.loads(raw) for raw in re.findall(r"`(\{[^\n`]*\})`", text)]
    schemas = {spec["name"]: spec["inputSchema"] for spec in _bridge_toolbox_specs()}
    registry = build_operation_registry()

    startup = next(item for item in examples if "global_session" in item)
    registry.get("workspace.startSession").input_model.model_validate(startup)
    assert {} in examples
    registry.get("workspace.startSession").input_model.model_validate({})
    selection = next(item for item in examples if "tool_names" in item)
    jsonschema.validate(selection, schemas["toolbox.describe"])
    assert len(set(selection["tool_names"])) > 1 and "include_schemas" not in selection
    for name in selection["tool_names"]:
        assert registry.get(name).surfaces.mcp.enabled

    calls: dict[str, list[dict[str, Any]]] = {}
    for call in (item for item in examples if "tool_name" in item):
        name = call["tool_name"]
        calls.setdefault(name, []).append(call)
        jsonschema.validate(call, schemas["toolbox.call"])
        spec = registry.get(name)
        assert spec.surfaces.mcp.enabled
        args = call["arguments"]
        if name == "workflowTemplate.list":
            assert args["project_id"] == startup["project_id"]
        else:
            assert "project_id" not in args and "run_token" not in args
            args, error = _bridge_scoped_arguments(
                catalog={name: {"inputSchema": spec.describe_out().input_schema}},
                tool_name=name,
                arguments=args,
                scoped_project_id=17,
            )
            assert error is None and args is not None
        spec.input_model.model_validate(args)
        resolve_response_mode(spec, args, surface="mcp")

    assert calls["operation.list"][0]["arguments"]["mode"] == "grouped"
    validate = calls["runPlan.validate"][0]["arguments"]
    assert validate["workflow_key"] == calls["readiness.check"][0]["arguments"]["workflow_key"]
    assert validate["enforce_required_inputs"] and validate["response_mode"] == "compact"
    claim, read, record = (
        calls[f"runPlan.{name}"][0] for name in ("claimStep", "getStep", "recordStep")
    )
    assert claim["run_id"] > 0 and "run_token" not in claim["arguments"]
    assert claim["arguments"]["response_mode"] == "compact"
    assert "run_id" not in read and read["arguments"]["response_mode"] == "raw"
    assert record["run_id"] == claim["run_id"] and record["arguments"]["status"] == "success"
    assert isinstance(record["arguments"]["result_json"]["summary"], str)
    for key in ("run_plan_id", "step_id"):
        assert read["arguments"][key] == claim["arguments"][key] == record["arguments"][key]

    create = calls["tracker.createTicket"][0]["arguments"]
    patch = calls["tracker.updateTicket"][0]["arguments"]
    assert create["dry_run"] is True and patch["dry_run"] is True
    (child,) = create["tickets_json"]
    assert child["dependency_keys"] == [f"workflow-{create['run_plan_id']}-{create['step_id']}"]
    assert patch["patch_json"]["add_dependency_keys"] == [child["key"]]
    assert calls["tracker.brief"][0]["arguments"] == {
        "ticket_key": child["key"],
        "response_mode": "raw",
    }
    reads = [call["arguments"] for call in calls["tracker.get"]]
    graphs = {row["response_mode"]: row for row in reads if row["include_graph"]}
    assert graphs["compact"]["run_plan_id"] == create["run_plan_id"]
    assert set(graphs["raw"]["ticket_keys"]) == {
        *child["dependency_keys"],
        child["key"],
        patch["ticket_key"],
    }
    assert any(
        row.get("ticket_keys") == [child["key"]] and row.get("detail_field") for row in reads
    )
