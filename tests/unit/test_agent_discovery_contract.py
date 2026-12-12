"""End-to-end inventory checks across OperationSpec, MCP and bridge discovery."""

from __future__ import annotations

import json
from copy import deepcopy
from typing import Any

import pytest
from jsonschema import Draft202012Validator
from typer.testing import CliRunner

import stackos.cli.daemon_commands as cli
from stackos.cli import app
from stackos.config import Settings
from stackos.mcp.bridge import constants
from stackos.mcp.bridge.protocol import BRIDGE_MAX_RESPONSE_BYTES
from stackos.mcp.bridge.proxy import AgentBridgeProxy
from stackos.mcp.bridge.response import _bridge_forward_arguments
from stackos.mcp.bridge.toolbox import _bridge_toolbox_describe
from stackos.mcp.tool_registry import ToolRegistry, _to_tool
from stackos.mcp.tools import register_all
from stackos.operations.registry import build_operation_registry
from stackos.operations.responses import resolve_response_mode, shape_operation_response


@pytest.fixture(scope="module")
def catalog() -> dict[str, Any]:
    tools = ToolRegistry()
    register_all(tools, operation_registry=build_operation_registry())
    return {
        tool.name: _to_tool(tool).model_dump(mode="json", by_alias=True, exclude_none=True)
        for tool in tools.all()
    }


def _describe(catalog, names, *, full=False, runtime=None, grants=None):
    result = json.loads(
        _bridge_toolbox_describe(
            1,
            catalog=catalog,
            arguments={"tool_names": names, "include_schemas": full},
            run_id=7 if grants else None,
            allowed_by_run={7: grants} if grants else {},
            injected_fields={"project_id"},
            runtime=runtime,
        )
    )["result"]
    assert result["isError"] is False
    return result["structuredContent"]


def test_operation_examples_survive_discovery_and_validate(catalog):
    registry = build_operation_registry()
    describe = registry.get("operation.describe")
    for operation in registry.all():
        raw = operation.describe_out().model_dump(mode="json")
        compact = shape_operation_response(describe, raw, response_mode="compact")["data"]
        assert compact["surfaces"] == [k for k, v in raw["surfaces"].items() if v["enabled"]]
        policy = compact["response_policy"]
        assert policy["allowed_modes"] == raw["response_policy"]["allowed_modes"]
        if "examples_recovery" in compact:
            assert "examples" not in compact
            assert compact["examples_recovery"] == {
                "tool_name": "operation.describe",
                "arguments": {"name": operation.name, "response_mode": "raw"},
            }
        else:
            assert compact.get("examples", []) == raw["examples"], operation.name
        samples = [item.arguments for item in operation.examples]
        if operation.name in catalog:
            assert samples, operation.name
            schema = catalog[operation.name]["inputSchema"]
            if "example" in schema:
                samples.append(schema["example"])
            samples.extend(schema.get("examples", []))
            mode = schema["properties"]["response_mode"]
            assert mode == raw["input_schema"]["properties"]["response_mode"]
            assert "anyOf" not in mode
            assert mode["default"] == policy["default_mode"]
            assert ("ack" in mode["enum"]) == policy["ack_safe"]
            for option in mode["enum"]:
                assert (
                    resolve_response_mode(operation, {"response_mode": option}, surface="mcp")
                    in policy["allowed_modes"]
                )
        for arguments in samples:
            operation.input_model.model_validate(arguments)
            if operation.name in catalog:
                Draft202012Validator(catalog[operation.name]["inputSchema"]).validate(arguments)
            resolve_response_mode(operation, arguments, surface="mcp")


def test_every_mcp_operation_has_one_explained_access_path(catalog):
    registry = build_operation_registry()
    assert set(catalog) == {op.name for op in registry.by_surface("mcp")}
    groups = registry.list_out(surface="mcp", mode="grouped").groups
    grouped = [name for group in groups for name in group.operation_names]
    assert len(grouped) == len(set(grouped)) == len(catalog)
    assert set(grouped) == set(catalog)
    original = deepcopy(catalog)
    default_size = diagnostic_size = 0
    for name in grouped:
        brief = _describe(catalog, [name, name])
        assert len(brief["tool_statuses"]) == 1
        status = brief["tool_statuses"][0]
        assert status["operation"]["name"] == name
        assert "discovery" not in brief and "visible_tool_names" not in brief
        if not status["allowed"]:
            assert brief["denied_tool_names"] == [name]
            assert status["repair"]
            assert not brief["described_tools"]
            if status["reason_code"] == "local_admin_required":
                continue
            assert name in (
                constants._AGENT_STEP_GATED_TOOL_NAMES | constants._AGENT_RUN_PLAN_GATED_TOOL_NAMES
            )
            assert _describe(catalog, [name], grants={name})["tool_statuses"][0]["allowed"]
            continue
        full = _describe(catalog, [name], full=True)
        default_size += len(json.dumps(brief))
        diagnostic_size += len(json.dumps(full))
        (tool,) = brief["described_tools"]
        (diagnostic,) = full["described_tools"]
        assert tool["annotations"]["readOnlyHint"] == registry.get(name).read_only
        schema = diagnostic["inputSchema"]
        for key, prop in schema["properties"].items():
            if isinstance(prop, dict) and prop.get("title") == key.replace("_", " ").title():
                prop.pop("title")
        assert tool["inputSchema"] == schema
        assert "project_id" not in schema.get("required", [])
        assert "project_id" not in schema.get("example", {})
        assert status["operation"]["grant_policy"] == registry.get(name).grant_policy
    assert default_size < diagnostic_size * 0.65
    assert catalog == original


def test_grouped_discovery_follows_the_bridge_surface_and_host(catalog):
    def forward(args):
        return _bridge_forward_arguments(
            catalog=catalog, tool_name="operation.list", arguments=args, response_mode="compact"
        )

    assert forward({})["surface"] == "mcp"
    for explicit in ("rest", "cli", None):
        assert forward({"surface": explicit})["surface"] == explicit
    result = _describe(catalog, ["not.a.tool", "operation.list"], runtime="antigravity")
    unknown, known = result["tool_statuses"]
    (repair,) = unknown["repair"]["next_actions"]
    assert repair["tool"] == known["call_via"] == "toolbox_call"
    assert repair["arguments"]["tool_name"] == "operation.list"
    assert result["described_tools"][0]["inputSchema"]["properties"]["surface"]["default"] == "mcp"


@pytest.mark.parametrize("scope", ["bound", "global", "pending"])
def test_projected_examples_work_in_the_advertised_scope(catalog, scope):
    from stackos.mcp.bridge.catalog import _bridge_agent_tool_schema

    proxy = AgentBridgeProxy(
        url="http://daemon/mcp",
        headers={},
        runtime="codex",
        cwd="/tmp/example" if scope == "bound" else None,
    )
    proxy.tool_catalog = catalog
    proxy.global_session = {"bound": False, "global": True, "pending": None}[scope]
    proxy.scoped_project_id = 7 if scope == "bound" else None
    for name, tool in catalog.items():
        schema = _bridge_agent_tool_schema(
            tool, injected_fields=proxy._injected_fields(), global_session=scope == "global"
        )["inputSchema"]
        for example in ([schema["example"]] if "example" in schema else []) + schema.get(
            "examples", []
        ):
            Draft202012Validator(schema).validate(example)
            _, error = proxy._scope_workspace_arguments(name, example)
            assert error is None, (name, error)
            if scope != "pending":
                assert proxy._scope_visibility_error(name, example) is None, name


def test_run_discovery_honors_active_grants_for_dual_use_operations(catalog):
    names = sorted(constants._AGENT_BASE_TOOLBOX_NAMES & constants._AGENT_RUN_PLAN_GATED_TOOL_NAMES)
    assert "communication.send" in names and "browser.session.list" in names
    direct = _describe(catalog, names)
    assert all(row["allowed"] for row in direct["tool_statuses"])
    denied = _describe(catalog, names, grants={"resource.upsert"})
    assert not denied["described_tools"]
    assert denied["denied_tool_names"] == names
    assert all(
        row["reason_code"] == "not_granted_to_active_step" for row in denied["tool_statuses"]
    )
    granted = _describe(catalog, names, grants=set(names))
    assert [t["name"] for t in granted["described_tools"]] == names
    assert all(row["reason_code"] == "active_step_granted" for row in granted["tool_statuses"])


@pytest.mark.parametrize(
    "runtime,route", [("codex", "toolbox.call"), ("antigravity", "toolbox_call")]
)
def test_browser_grants_require_outer_run_context(catalog, runtime, route):
    names = sorted(constants._AGENT_VISIBLE_TOOL_NAMES & constants._AGENT_RUN_PLAN_GATED_TOOL_NAMES)
    assert "browser.session.list" in names
    direct = _describe(catalog, names, runtime=runtime)
    assert all(row["call_via"] == f"direct_or_{route}" for row in direct["tool_statuses"])
    granted = _describe(catalog, names, grants=set(names), runtime=runtime)
    for row in granted["tool_statuses"]:
        assert row["allowed"] and row["call_via"] == route
        assert row["requires_run_id"]
    for tool in granted["described_tools"]:
        assert "run_id" not in tool["inputSchema"]["properties"]


def test_dual_use_dispatch_never_downgrades_supplied_run_scope(catalog, monkeypatch):
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    proxy.scoped_project_id = 7
    proxy.tool_catalog = catalog
    calls = []

    def request_daemon(client, body):
        params = json.loads(body)["params"]
        calls.append(params)
        return json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"structuredContent": {}}})

    def invoke(name, inner, **outer):
        request = {
            "jsonrpc": "2.0",
            "method": "tools/call",
            "id": 1,
            "params": {
                "name": "toolbox.call",
                "arguments": {"tool_name": name, "arguments": inner, **outer},
            },
        }
        return json.loads(
            proxy.handle(None, payload=request, line=json.dumps(request), request_id=1)
        )["result"]

    monkeypatch.setattr(proxy, "request_daemon", request_daemon)
    names = sorted(constants._AGENT_BASE_TOOLBOX_NAMES & constants._AGENT_RUN_PLAN_GATED_TOOL_NAMES)
    # Stop at daemon dispatch. Even the communication operations have no provider here.
    for name in names:
        assert not invoke(name, {}).get("isError"), name
        assert calls[-1]["name"] == name and "run_token" not in calls[-1]["arguments"]
        assert invoke(name, {"run_token": "orphan"})["isError"]
        assert invoke(name, {}, run_id="invalid")["isError"]
        assert invoke(name, {}, run_plan_id=12)["isError"]
        assert invoke(name, {"run_plan_id": "invalid"})["isError"]
    assert [call["name"] for call in calls] == names

    def refresh(client, run_id, **kwargs):
        proxy.allowed_by_run[run_id] = set(names)
        proxy.projects_by_run[run_id] = 7
        proxy.tokens_by_run[run_id] = "fixture"
        return run_id, None

    monkeypatch.setattr(proxy, "_refresh_run_context", refresh)
    assert invoke("browser.profile.create", {"run_token": "foreign"}, run_id=1)["isError"]
    assert len(calls) == len(names)
    assert not invoke("browser.profile.create", {"run_token": None}, run_id=1).get("isError")
    assert calls[-1]["arguments"]["run_token"] == "fixture"


def test_antigravity_oversize_uses_dispatched_operation_and_real_annotations(
    catalog, tmp_path, monkeypatch
):
    settings = Settings(data_dir=tmp_path / "data", state_dir=tmp_path / "state")
    settings.ensure_dirs()
    settings.token_path.write_text("synthetic-fixture-token")
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "_mcp_bridge_workspace_hints", lambda *_a, **_kw: {})
    calls = []

    def request_daemon(self, client, body):
        request = json.loads(body)
        name = request["params"]["name"]
        calls.append(name)
        result = {"structuredContent": {"data": "x" * BRIDGE_MAX_RESPONSE_BYTES}}
        return json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result})

    def bound_proxy(**kwargs):
        proxy = AgentBridgeProxy(**kwargs)
        proxy.scoped_project_id = 7
        proxy.tool_catalog = catalog
        return proxy

    monkeypatch.setattr(cli, "AgentBridgeProxy", bound_proxy)
    monkeypatch.setattr(AgentBridgeProxy, "request_daemon", request_daemon)
    names = ["agentPreset.resolveForWorkflow", "action.run", "browser.profile.list"]
    requests = []
    for index, name in enumerate(names):
        args = {"response_mode": "raw"}
        if name == "action.run":
            args["intent_id"] = "fixture-7"
        params = (
            {"name": "browser_profile_list", "arguments": args}
            if name == "browser.profile.list"
            else {"name": "toolbox_call", "arguments": {"tool_name": name, "arguments": args}}
        )
        requests.append({"jsonrpc": "2.0", "id": index, "method": "tools/call", "params": params})
    result = CliRunner().invoke(
        app,
        ["mcp-bridge", "--runtime", "antigravity"],
        input="".join(json.dumps(request) + "\n" for request in requests),
        catch_exceptions=False,
    )
    assert result.exit_code == 0
    assert calls == names
    replies = [
        json.loads(line)["result"]["structuredContent"] for line in result.stdout.splitlines()
    ]
    assert [reply["tool_name"] for reply in replies] == names
    assert all(
        reply["reason"] == "response_too_large" and not reply["auto_retry"] for reply in replies
    )
    assert [reply["execution_may_have_occurred"] for reply in replies] == [False, True, False]
    assert "agentPreset.describe" in replies[0]["hint"]
    assert replies[1]["correlation"] == {"intent_id": "fixture-7"}
