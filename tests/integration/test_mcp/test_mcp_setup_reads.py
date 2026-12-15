"""Recovery through the escaped, duplicated stdio envelope, including scoped calls."""

import hashlib
import json
from copy import deepcopy

import pytest
from sqlmodel import Session

from stackos.mcp.bridge.protocol import BRIDGE_MAX_RESPONSE_BYTES, bounded_stdio_response
from stackos.repositories.project_setup import ProjectSetupRepository
from tests.integration.test_repositories.test_project_setup import verified_result

from .test_mcp_bridge_agent_path import (
    _initialize,
    _operation_data,
    _rpc,
    _scoped_bridge,
    _structured,
    _tool_call,
)

WORKFLOW = "engineering.tracked-delivery"
SETUP = "projectSetup.get"
PRESETS = "agentPreset.resolveForWorkflow"


@pytest.fixture
def scoped_read(mcp_client, tmp_path):
    mcp_client.call_tool_structured("workspace.bootstrap", {"cwd": str(tmp_path)})
    proxy, client = _scoped_bridge(mcp_client, cwd=str(tmp_path))
    _initialize(proxy, client)
    startup = _operation_data(_structured(_tool_call(proxy, client, "workspace.startSession")))

    def read(name, args, *, rejected=False):
        line = _rpc(
            "tools/call",
            {
                "name": "toolbox.call",
                "arguments": {"tool_name": name, "arguments": args},
            },
        )
        payload = json.loads(line)
        text = proxy.handle(client, payload=payload, line=line, request_id=1)
        read.last_bytes = len(text.encode()) + 1
        bounded = bounded_stdio_response(text, request_payload=payload)
        assert len(bounded.encode()) + 1 <= BRIDGE_MAX_RESPONSE_BYTES
        result = json.loads(bounded)["result"]
        assert result["isError"] is rejected, str(result)[:500]
        return _operation_data(result["structuredContent"])

    return startup["project_id"], read


def _collect(read, args):
    data = bytearray()
    while True:
        page = read(SETUP, args)
        assert page["kind"] == "project_setup_detail"
        assert page["offset_bytes"] == len(data)
        chunk = page["content_part"].encode()
        assert 0 < len(chunk) == page["returned_bytes"]
        data.extend(chunk)
        if not page["has_more"]:
            assert page["next_arguments"] is page["next_offset_bytes"] is None
            assert len(data) == page["total_bytes"]
            assert hashlib.sha256(data).hexdigest() == page["sha256"]
            return json.loads(data)
        args = page["next_arguments"]
        assert args["detail_offset_bytes"] == page["next_offset_bytes"] == len(data)
        assert args["detail_sha256"] == page["sha256"]
        assert args["detail_snapshot"] == page["snapshot"]


def test_setup_sources_and_receipts_survive_wire_limit(scoped_read, mcp_app):
    project, read = scoped_read
    scope = {"workflow_key": WORKFLOW}
    with Session(mcp_app.state.engine) as session:
        repo = ProjectSetupRepository(session)
        proof = verified_result(repo, project)
        expected = [source.model_dump(mode="json") for source in proof.verification.sources]
    too_large = read(SETUP, {**scope, "response_mode": "raw"}, rejected=True)
    assert too_large["reason"] == "response_too_large"
    assert "detail_field" in too_large["hint"] and "source_ref" in too_large["hint"]
    fresh = read(SETUP, scope)["workflows"][0]
    assert fresh["revision"] == 0 and fresh["successful"] is fresh["latest_result"] is None
    identities = [{k: v for k, v in s.items() if k != "content"} for s in expected]
    assert fresh["available_sources"] == identities
    available = {**scope, "detail_field": "available_sources"}
    assert _collect(read, available) == identities
    for source in expected:
        assert _collect(read, {**available, "source_ref": source["ref"]}) == source

    with Session(mcp_app.state.engine) as session:
        repo = ProjectSetupRepository(session)
        repo.record_result(project, WORKFLOW, result=proof, expected_revision=0)
        partial = proof.model_copy(deep=True)
        partial.result_ref = "fixture/partial"
        partial.changes = ["🌍 résumé\n" * 10000]
        partial.status = "unfinished"
        repo.record_result(project, WORKFLOW, result=partial, expected_revision=1)
        stored = repo.get(project, workflow_key=WORKFLOW).workflows[0]
    assert read(SETUP, {**scope, "response_mode": "raw"}, rejected=True)["reason"] == (
        "response_too_large"
    )
    applied = read(SETUP, scope)["workflows"][0]
    assert applied["partial_changes"] and applied["revision"] == 2
    assert applied["available_sources"] == identities
    for field in ("successful", "latest_result"):
        retained = getattr(stored, field)
        assert applied[field]["result_ref"] == retained["result_ref"]
        args = {**scope, "detail_field": field}
        receipt = _collect(read, args)
        assert receipt["verification"]["sources"] == identities
        receipt["verification"]["sources"] = [
            _collect(read, {**args, "source_ref": source["ref"]})
            for source in receipt["verification"]["sources"]
        ]
        assert receipt == retained
    summary = read(SETUP, {**scope, "summary_only": True, "response_mode": "raw"})
    assert summary["summary_only"] is True and summary["workflows"][0]["available_sources"] == []


def test_setup_continuation_binds_scope_revision_and_content(scoped_read, mcp_app, tmp_path):
    project, read = scoped_read
    scope = {"workflow_key": WORKFLOW}
    with Session(mcp_app.state.engine) as session:
        repo = ProjectSetupRepository(session)
        proof = verified_result(repo, project)
        proof.changes = ["🌍" * 100]
        repo.record_result(project, WORKFLOW, result=proof, expected_revision=0)
    args = {**scope, "detail_field": "successful", "detail_max_bytes": 16}
    first = read(SETUP, args)
    assert first["content_part"] == '{"attempt_ref":"'
    continuation = first["next_arguments"]
    assert first["read_revision"] == 1
    for invalid in (
        {"detail_field": "available_sources"},
        {**args, "summary_only": True},
        {**args, "resolve_launch_preferences": True},
        {**args, "source_ref": "missing"},
        {**args, "detail_field": "work"},
        {**scope, "source_ref": "missing"},
        {"workflow_key": "missing.workflow", "detail_field": "available_sources"},
        {**args, "detail_offset_bytes": 1},
        {**continuation, "detail_sha256": "0" * 64},
        {**continuation, "detail_field": "latest_result"},
        {**continuation, "project_id": project + 1},
        {**continuation, "workflow_key": "agency.project-setup"},
    ):
        read(SETUP, invalid, rejected=True)
    page = read(SETUP, {**args, "detail_max_bytes": 1024})
    interior = page["content_part"].encode().index("🌍".encode()) + 1
    read(SETUP, {**continuation, "detail_offset_bytes": interior}, rejected=True)
    cut = read(SETUP, {**args, "detail_max_bytes": interior})
    assert cut["returned_bytes"] == interior - 1
    with Session(mcp_app.state.engine) as session:
        ProjectSetupRepository(session).record_result(
            project, WORKFLOW, result=proof, expected_revision=1
        )
    read(SETUP, continuation, rejected=True)

    # A local override changes the effective source without a receipt write.
    current = {**args, "detail_field": "available_sources"}
    index = read(SETUP, current)
    changed = deepcopy(proof.verification.sources[0].content)
    changed["version"] = "98.0.0"
    path = tmp_path / ".stackos" / "workflows" / "changed.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(changed))
    assert read(SETUP, current)["read_revision"] == index["read_revision"] == 2
    read(SETUP, index["next_arguments"], rejected=True)
    previous = proof.verification.sources[0]
    assert _collect(read, {**scope, "detail_field": "successful", "source_ref": previous.ref}) == (
        previous.model_dump(mode="json")
    )


def test_all_engineering_roles_fit_one_full_resolution(
    scoped_read, mcp_client, record_testsuite_property
):
    project, read = scoped_read
    args = {"workflow_key": WORKFLOW, "include_optional": True}
    raw = mcp_client.call_tool_structured(
        PRESETS, {**args, "project_id": project, "response_mode": "raw"}
    )
    assert "project_adaptations" not in raw
    repair = read(PRESETS, {**args, "response_mode": "raw"}, rejected=True)
    assert "include_contracts" in repair["hint"]
    record_testsuite_property("engineering_raw_wire_bytes", repair["actual_bytes"])
    full = read(PRESETS, {**args, "include_contracts": True})
    record_testsuite_property("engineering_opt_in_wire_bytes", read.last_bytes)
    assert full == read(PRESETS, {**args, "include_contracts": True, "response_mode": "raw"})
    assert len(full["project_adaptations"]) == 2
    (investigator,) = full["optional_agents"]
    assert investigator["preset"]["summary"]["key"] == "stackos.sdlc.rca-investigator"
    assert investigator["applies_to_steps"] == ["discover-impact"]
    _assert_contract_equality(raw, full)


def _assert_contract_equality(raw, full):
    packets = full.pop("project_adaptations")
    for requirement in ("required", "recommended", "optional"):
        for kind in ("agents", "skill_presets"):
            group = f"{requirement}_{kind}"
            for source, row in zip(raw[group], full[group], strict=True):
                packet = packets[row.pop("project_adaptation_ref")]
                assert packet == source.pop("project_adaptation")
                adaptation = source["preset"]["preset"].pop("project_adaptation")
                assert adaptation.pop("required") == packet["adaptation_required"]
                for key, value in adaptation.items():
                    if key.endswith("_refs"):
                        value = [{k: v for k, v in ref.items() if v is not None} for ref in value]
                    assert value == packet[key]
    assert full == raw


def test_shipped_contract_resolution_preserves_non_engineering_roles(
    scoped_read, mcp_client, record_testsuite_property
):
    project, read = scoped_read
    listing = read("workflowTemplate.list", {})
    assert not listing["templates_truncated"]
    keys = {t["key"] for t in listing["templates"]} - {WORKFLOW}
    assert "seo.website-analysis" in keys and "finance.receipt-intake" in keys
    record_testsuite_property("non_engineering_workflows", len(keys))
    for key in sorted(keys):
        args = {"workflow_key": key, "include_optional": True}
        raw = mcp_client.call_tool_structured(
            PRESETS, {**args, "project_id": project, "response_mode": "raw"}
        )
        _assert_contract_equality(raw, read(PRESETS, {**args, "include_contracts": True}))


def test_oversized_local_contracts_recover_one_preset(scoped_read, tmp_path):
    _, read = scoped_read
    key = "stackos.sdlc.planning"
    fixture = read("agentPreset.describe", {"key": key, "response_mode": "raw"})
    local = fixture["preset"]["preset"]
    local["version"] = "95.0.0"
    local["prompt_contract"]["must_do"].append("Keep local evidence. " * 4000)
    local["project_adaptation"]["instruction"] += " Read the project charter."
    path = tmp_path / ".stackos" / "agent-presets" / "planning.yaml"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(local))
    args = {"workflow_key": WORKFLOW, "repo_root": str(tmp_path)}
    rejected = read(PRESETS, {**args, "include_contracts": True}, rejected=True)
    assert "include_contracts=true" not in rejected["hint"]
    assert "agentPreset.describe" in rejected["hint"]
    compact = read(PRESETS, args)
    roles = compact["required_agents"] + compact["recommended_agents"]
    role = next(item for item in roles if item["preset"]["key"] == key)
    assert role["preset"]["version"] == local["version"]
    assert "agentPreset.describe" in role["preset_recovery"]
    recovered = read(
        "agentPreset.describe", {"key": key, "repo_root": str(tmp_path), "response_mode": "raw"}
    )
    assert recovered["preset"]["preset"] == local
