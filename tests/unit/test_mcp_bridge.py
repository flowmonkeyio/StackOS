"""Plugin MCP bridge surface tests."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from stackos.mcp.bridge import (
    _AGENT_ADMIN_GATED_TOOL_NAMES,
    _AGENT_BASE_TOOLBOX_NAMES,
    _AGENT_GATED_TOOL_NAMES,
    _AGENT_GLOBAL_DISCOVERY_TOOL_NAMES,
    _AGENT_RUN_PLAN_GATED_TOOL_NAMES,
    _AGENT_SETUP_TOOLBOX_NAMES,
    _AGENT_STEP_GATED_TOOL_NAMES,
    _AGENT_VISIBLE_TOOL_NAMES,
    _AGENT_VISIBLE_TOOL_ORDER,
    AgentBridgeProxy,
    _bridge_allowed_tool_names,
    _bridge_cache_controller_run_context,
    _bridge_cache_step_context,
    _bridge_compact_profile,
    _bridge_compact_structured,
    _bridge_filter_tool_list_response,
    _bridge_forward_arguments,
    _bridge_mcp_request_headers,
    _bridge_mcp_request_meta,
    _bridge_tool_result,
    _bridge_toolbox_describe,
)
from stackos.mcp.bridge.catalog import _bridge_toolbox_specs
from stackos.mcp.bridge.response import (
    _bridge_compact_auth_status,
    _bridge_compact_tool_response,
)
from stackos.mcp.contract import verb_is_mutating
from stackos.mcp.permissions import SKILL_TOOL_GRANTS, SYSTEM_SKILL
from stackos.mcp.server import STACKOS_MCP_INSTRUCTIONS, ToolRegistry
from stackos.mcp.streaming import ProgressEmitter
from stackos.mcp.tool_registry import _to_tool
from stackos.mcp.tools import register_all
from stackos.operations.registry import build_operation_registry
from stackos.operations.responses import shape_operation_response


def test_standalone_bridge_import_does_not_load_daemon_server() -> None:
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; import stackos.mcp.bridge; "
            "assert 'stackos.mcp.server' not in sys.modules; "
            "assert 'stackos.operations.registry' not in sys.modules; "
            "assert 'stackos.plugins.manifest' not in sys.modules; "
            "assert 'stackos.workflows.run_plan_schema' not in sys.modules; "
            "from stackos.mcp import register_mcp; "
            "from stackos.mcp.server import register_mcp as canonical; "
            "assert register_mcp is canonical",
        ],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def _tool(
    name: str,
    *,
    operation_name: str | None = None,
    grant_policy: str | None = None,
    response_policy: dict[str, object] | None = None,
) -> dict[str, object]:
    out: dict[str, object] = {
        "name": name,
        "description": f"{name} description",
        "inputSchema": {"type": "object"},
        "outputSchema": {"type": "object"},
    }
    if operation_name is not None or grant_policy is not None or response_policy is not None:
        meta: dict[str, object] = {}
        if operation_name is not None:
            meta["operation_name"] = operation_name
        if grant_policy is not None:
            meta["grant_policy"] = grant_policy
        if response_policy is not None:
            meta["response_policy"] = response_policy
        out["_meta"] = meta
    return out


def _structured(response_text: str) -> dict[str, object]:
    envelope = json.loads(response_text)
    return envelope["result"]["structuredContent"]


def test_stackos_mcp_instructions_match_bridge_project_scope_contract() -> None:
    assert "inject the current `project_id`" in STACKOS_MCP_INSTRUCTIONS
    assert "omit injected fields" in STACKOS_MCP_INSTRUCTIONS
    assert "All project-scoped tools require explicit `project_id`" not in (
        STACKOS_MCP_INSTRUCTIONS
    )


def test_bridge_derives_modern_http_routing_headers() -> None:
    payload = {
        "jsonrpc": "2.0",
        "id": "modern-call",
        "method": "tools/call",
        "params": {
            "name": "meta.enums",
            "arguments": {},
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientCapabilities": {},
            },
        },
    }

    assert _bridge_mcp_request_headers(payload) == {
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": "tools/call",
        "Mcp-Name": "meta.enums",
    }
    assert _bridge_mcp_request_meta(payload) == {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
    }


def test_bridge_generated_tool_results_are_modern_result_envelopes() -> None:
    envelope = json.loads(_bridge_tool_result("modern-call", {"ok": True}, is_error=False))
    result = envelope["result"]

    assert result["resultType"] == "complete"
    assert result["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == ("stackos-agent-bridge")


class _Response:
    def __init__(self, payload: dict[str, Any]) -> None:
        self.text = json.dumps(payload)

    def raise_for_status(self) -> None:
        return None


class _HeaderCapturingClient:
    def __init__(self) -> None:
        self.headers: dict[str, str] = {}

    def post(
        self, _url: str, *, content: str, headers: dict[str, str], timeout: float | None = None
    ) -> _Response:
        body = json.loads(content)
        self.headers = headers
        return _Response({"jsonrpc": "2.0", "id": body.get("id"), "result": {}})


class _LegacyNegotiationClient:
    def __init__(self) -> None:
        self.headers: list[dict[str, str]] = []

    def post(
        self, _url: str, *, content: str, headers: dict[str, str], timeout: float | None = None
    ) -> _Response:
        body = json.loads(content)
        self.headers.append(headers)
        if body.get("method") == "initialize":
            return _Response(
                {
                    "jsonrpc": "2.0",
                    "id": body.get("id"),
                    "result": {"protocolVersion": "2025-11-25"},
                }
            )
        return _Response({"jsonrpc": "2.0", "id": body.get("id"), "result": {}})


class _ModernInternalClient:
    def __init__(self) -> None:
        self.calls: list[tuple[dict[str, Any], dict[str, str]]] = []

    def post(
        self, _url: str, *, content: str, headers: dict[str, str], timeout: float | None = None
    ) -> _Response:
        body = json.loads(content)
        self.calls.append((body, headers))
        if body.get("method") == "tools/call":
            return _Response(
                {
                    "jsonrpc": "2.0",
                    "id": body.get("id"),
                    "result": {
                        "structuredContent": {"project_id": 1},
                        "content": [],
                        "isError": False,
                    },
                }
            )
        return _Response(
            {
                "jsonrpc": "2.0",
                "id": body.get("id"),
                "result": {"tools": []},
            }
        )


def test_bridge_proxy_forwards_modern_routing_headers_without_mutating_base_headers() -> None:
    base_headers = {"Authorization": "Bearer test", "Content-Type": "application/json"}
    proxy = AgentBridgeProxy(url="http://stackos.test/mcp", headers=base_headers)
    client = _HeaderCapturingClient()
    body = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": "modern-list",
            "method": "tools/list",
            "params": {
                "_meta": {
                    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                    "io.modelcontextprotocol/clientCapabilities": {},
                }
            },
        }
    )

    proxy.request_daemon(client, body)

    assert client.headers["Authorization"] == "Bearer test"
    assert client.headers["MCP-Protocol-Version"] == "2026-07-28"
    assert client.headers["Mcp-Method"] == "tools/list"
    assert "Mcp-Name" not in client.headers
    assert base_headers == {"Authorization": "Bearer test", "Content-Type": "application/json"}


def test_bridge_proxy_adds_modern_metadata_to_internal_scope_calls() -> None:
    proxy = AgentBridgeProxy(
        url="http://stackos.test/mcp",
        headers={"Content-Type": "application/json"},
        cwd="/workspace",
    )
    client = _ModernInternalClient()
    payload = {
        "jsonrpc": "2.0",
        "id": "modern-tools",
        "method": "tools/list",
        "params": {
            "_meta": {
                "io.modelcontextprotocol/protocolVersion": "2026-07-28",
                "io.modelcontextprotocol/clientInfo": {
                    "name": "test",
                    "version": "0.1",
                },
                "io.modelcontextprotocol/clientCapabilities": {},
            }
        },
    }

    proxy.handle(
        client,
        payload=payload,
        line=json.dumps(payload),
        request_id="modern-tools",
    )

    internal_body, internal_headers = client.calls[0]
    internal_meta = internal_body["params"]["_meta"]
    assert internal_body["params"]["name"] == "workspace.resolve"
    assert internal_meta["io.modelcontextprotocol/protocolVersion"] == "2026-07-28"
    assert internal_meta["io.modelcontextprotocol/clientInfo"]["name"] == "test"
    assert internal_headers["MCP-Protocol-Version"] == "2026-07-28"
    assert internal_headers["Mcp-Method"] == "tools/call"
    assert internal_headers["Mcp-Name"] == "workspace.resolve"


def test_bridge_proxy_forwards_negotiated_legacy_protocol_version() -> None:
    proxy = AgentBridgeProxy(
        url="http://stackos.test/mcp",
        headers={"Content-Type": "application/json"},
    )
    client = _LegacyNegotiationClient()
    initialize = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": "initialize",
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-11-25",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "0.1"},
            },
        }
    )
    list_tools = json.dumps({"jsonrpc": "2.0", "id": "tools", "method": "tools/list", "params": {}})

    proxy.request_daemon(client, initialize)
    proxy.request_daemon(client, list_tools)

    assert "MCP-Protocol-Version" not in client.headers[0]
    assert client.headers[1]["MCP-Protocol-Version"] == "2025-11-25"


class _FakeClient:
    def __init__(self, *, allowed_tools: list[str] | None = None) -> None:
        self.calls: list[dict[str, Any]] = []
        self.allowed_tools = allowed_tools if allowed_tools is not None else ["resource.upsert"]

    def post(
        self, _url: str, *, content: str, headers: dict[str, str], timeout: float | None = None
    ) -> _Response:
        del headers
        body = json.loads(content)
        self.calls.append(body)
        if body["method"] == "tools/list":
            return _Response(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "tools": [
                            _tool("resource.query"),
                            _tool("budget.set"),
                            _tool("resource.upsert"),
                            _tool(
                                "account.start",
                                operation_name="account.start",
                                grant_policy="local-admin-auth-write",
                            ),
                            _tool("runPlan.get"),
                        ]
                    },
                }
            )
        tool_name = body["params"]["name"]
        if tool_name == "run.get":
            run_id = body["params"]["arguments"]["run_id"]
            return _Response(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "id": run_id,
                            "project_id": 1,
                            "status": "running",
                            "client_session_id": "tok-plan" if run_id == 9 else "tok",
                            "metadata_json": {
                                "skill_name": "stackos/run-plan-controller",
                                "run_plan_id": 3 if run_id == 9 else 17,
                            },
                        }
                    },
                }
            )
        if tool_name == "runPlan.get":
            return _Response(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "data": {
                                "id": body["params"]["arguments"]["run_plan_id"],
                                "run_id": 9
                                if body["params"]["arguments"]["run_plan_id"] == 3
                                else 7,
                                "project_id": 1,
                                "status": "started",
                                "steps": [
                                    {
                                        "step_id": "write",
                                        "status": "running",
                                        "allowed_tools": self.allowed_tools,
                                    }
                                ],
                            },
                            "run_id": 9 if body["params"]["arguments"]["run_plan_id"] == 3 else 7,
                        }
                    },
                }
            )
        return _Response(
            {
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {
                    "structuredContent": {
                        "tool": tool_name,
                        "arguments": body["params"]["arguments"],
                    }
                },
            }
        )


class _RefreshingCatalogClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []
        self.tool_list_calls = 0

    def post(
        self, _url: str, *, content: str, headers: dict[str, str], timeout: float | None = None
    ) -> _Response:
        del headers
        body = json.loads(content)
        self.calls.append(body)
        if body["method"] == "tools/list":
            self.tool_list_calls += 1
            tools = [_tool("budget.set")]
            if self.tool_list_calls > 1:
                tools.append(_tool("agentPreset.resolveForWorkflow"))
            return _Response(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {"tools": tools},
                }
            )
        tool_name = body["params"]["name"]
        return _Response(
            {
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {
                    "structuredContent": {
                        "tool": tool_name,
                        "arguments": body["params"]["arguments"],
                    }
                },
            }
        )


class _RunPlanControllerRefreshClient:
    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def post(
        self, _url: str, *, content: str, headers: dict[str, str], timeout: float | None = None
    ) -> _Response:
        del headers
        body = json.loads(content)
        self.calls.append(body)
        if body["method"] == "tools/list":
            return _Response(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "tools": [
                            _tool("run.get"),
                            _tool("runPlan.claimStep"),
                            _tool("runPlan.get"),
                            _tool("runPlan.list"),
                            _tool("runPlan.recordStep"),
                            _tool("resource.upsert"),
                        ]
                    },
                }
            )
        tool_name = body["params"]["name"]
        arguments = body["params"]["arguments"]
        if tool_name == "run.get":
            if arguments.get("response_mode") != "raw":
                return _Response(
                    {
                        "jsonrpc": "2.0",
                        "id": body["id"],
                        "result": {
                            "structuredContent": {
                                "ok": True,
                                "operation": "run.get",
                                "status": "running",
                                "project_id": 2,
                                "run_id": 78,
                                "data": {"id": 78, "status": "running"},
                            }
                        },
                    }
                )
            return _Response(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "id": 78,
                            "project_id": 2,
                            "status": "running",
                            "client_session_id": "tok-controller",
                            "metadata_json": {
                                "skill_name": "stackos/run-plan-controller",
                                "run_plan_id": 82,
                            },
                        }
                    },
                }
            )
        if tool_name == "runPlan.get":
            assert arguments.get("response_mode") == "raw"
            return _Response(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "data": {
                                "id": 82,
                                "project_id": 2,
                                "run_id": 78,
                                "status": "started",
                                "steps": [
                                    {
                                        "step_id": "verify-delivery",
                                        "status": "pending",
                                        "allowed_tools": [],
                                    }
                                ],
                            },
                            "run_id": 78,
                            "project_id": 2,
                        }
                    },
                }
            )
        return _Response(
            {
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {
                    "structuredContent": {
                        "tool": tool_name,
                        "arguments": arguments,
                    }
                },
            }
        )


class _RunPlanControllerListFallbackClient(_RunPlanControllerRefreshClient):
    def post(
        self, _url: str, *, content: str, headers: dict[str, str], timeout: float | None = None
    ) -> _Response:
        del headers
        body = json.loads(content)
        self.calls.append(body)
        if body["method"] == "tools/list":
            return _Response(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "tools": [
                            _tool("run.get"),
                            _tool("runPlan.claimStep"),
                            _tool("runPlan.get"),
                            _tool("runPlan.list"),
                            _tool("runPlan.recordStep"),
                            _tool("resource.upsert"),
                        ]
                    },
                }
            )
        tool_name = body["params"]["name"]
        arguments = body["params"]["arguments"]
        if tool_name == "run.get":
            assert arguments.get("response_mode") == "raw"
            return _Response(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "id": 78,
                            "project_id": 2,
                            "status": "running",
                            "client_session_id": "tok-step",
                            "metadata_json": {"skill_name": "stackos/run-plan-controller"},
                        }
                    },
                }
            )
        if tool_name == "runPlan.list":
            assert arguments.get("response_mode") == "raw"
            return _Response(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "data": {"items": [{"id": 82, "run_id": 78}]},
                            "run_id": 78,
                            "project_id": 2,
                        }
                    },
                }
            )
        if tool_name == "runPlan.get":
            assert arguments.get("response_mode") == "raw"
            return _Response(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {
                        "structuredContent": {
                            "data": {
                                "id": 82,
                                "project_id": 2,
                                "run_id": 78,
                                "run_token": "tok-step",
                                "status": "started",
                                "steps": [
                                    {
                                        "step_id": "verify-delivery",
                                        "status": "running",
                                        "allowed_tools": ["resource.upsert"],
                                    }
                                ],
                            },
                            "run_id": 78,
                            "project_id": 2,
                        }
                    },
                }
            )
        return _Response(
            {
                "jsonrpc": "2.0",
                "id": body["id"],
                "result": {
                    "structuredContent": {
                        "tool": tool_name,
                        "arguments": arguments,
                    }
                },
            }
        )


def test_bridge_tools_list_hides_daemon_internals() -> None:
    daemon_tools = [
        *[_tool(name) for name in _AGENT_VISIBLE_TOOL_ORDER],
        _tool("account.start"),
        _tool("plugin.enable"),
        _tool("resource.upsert"),
        _tool("agentRequest.create"),
        _tool("artifact.create"),
        _tool("cost.queryProject"),
        _tool("learning.update"),
    ]
    daemon_response = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": daemon_tools}})

    filtered = json.loads(_bridge_filter_tool_list_response(daemon_response))
    names = [tool["name"] for tool in filtered["result"]["tools"]]

    assert names[: len(_AGENT_VISIBLE_TOOL_ORDER)] == list(_AGENT_VISIBLE_TOOL_ORDER)
    assert "toolbox.describe" in names
    assert "toolbox.call" in names
    assert "account.start" not in names
    assert "plugin.enable" not in names
    assert "resource.upsert" not in names
    assert "agentRequest.create" not in names
    assert "artifact.create" not in names
    assert "cost.queryProject" not in names
    assert "learning.update" not in names


@pytest.mark.parametrize("runtime", ["antigravity", "codex", "claude-code", "grok", "hermes"])
def test_bridge_antigravity_aliases_public_tools_only(
    monkeypatch: pytest.MonkeyPatch, runtime: str
) -> None:
    daemon_tools = [_tool(name, operation_name=name) for name in _AGENT_VISIBLE_TOOL_ORDER]
    daemon_response = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"tools": daemon_tools}})
    baseline = json.loads(_bridge_filter_tool_list_response(daemon_response))["result"]["tools"]
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={}, runtime=runtime)
    monkeypatch.setattr(proxy, "request_daemon", lambda _client, _body: daemon_response)
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}

    response = proxy.handle(None, payload=payload, line=json.dumps(payload), request_id=1)
    actual = json.loads(response)["result"]["tools"]
    if runtime == "antigravity":
        for tool in baseline:
            tool["name"] = tool["name"].replace(".", "_")
        assert all(tool["name"].replace("_", "").isalnum() for tool in actual)
    assert actual == baseline  # Only public names change; schemas and metadata stay canonical.
    assert len({tool["name"] for tool in actual}) == len(actual)
    assert proxy.tool_catalog == {tool["name"]: tool for tool in daemon_tools}


@pytest.mark.parametrize("runtime", ["codex", "claude-code", "grok", "hermes"])
def test_bridge_antigravity_alias_is_not_enabled_for_other_hosts(runtime: str) -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={}, runtime=runtime)
    client = _FakeClient()
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "workspace_startSession", "arguments": {}},
    }
    result = json.loads(
        proxy.handle(client, payload=payload, line=json.dumps(payload), request_id=1)
    )
    assert result["result"]["isError"] is True
    assert all(call["method"] == "tools/list" for call in client.calls)


def test_bridge_toolbox_describes_setup_and_current_step_tools_only() -> None:
    catalog = {
        name: _tool(name)
        for name in [
            "account.start",
            "resource.upsert",
            "action.execute",
            "cost.queryProject",
            "artifact.create",
            "learning.update",
            "project.update",
        ]
    }
    catalog["action.execute"] = _tool("action.execute", operation_name="action.execute")
    catalog["project.update"] = _tool(
        "project.update",
        operation_name="project.update",
        grant_policy="local-admin-project-write",
    )
    catalog["resource.upsert"] = _tool("resource.upsert")
    allowed_by_run = {7: {"resource.upsert", "action.execute"}}

    response = _bridge_toolbox_describe(
        42,
        catalog=catalog,
        arguments={
            "run_id": 7,
            "include_schemas": True,
            "tool_names": [
                "account.start",
                "integration.test",
                "resource.upsert",
                "action.execute",
                "cost.queryProject",
                "artifact.create",
                "learning.update",
                "project.update",
                "missing",
            ],
        },
        run_id=7,
        allowed_by_run=allowed_by_run,
    )
    payload = _structured(response)

    assert [tool["name"] for tool in payload["described_tools"]] == [
        "resource.upsert",
        "action.execute",
        "cost.queryProject",
    ]
    assert payload["active_step_tool_names"] == ["action.execute", "resource.upsert"]
    assert payload["tool_categories"]["active_step"] == ["action.execute", "resource.upsert"]
    assert payload["tool_categories"]["operation_backed"] == ["action.execute"]
    assert set(payload["denied_tool_names"]) == {
        "artifact.create",
        "account.start",
        "learning.update",
        "project.update",
    }
    assert payload["unknown_tool_names"] == ["integration.test", "missing"]
    assert "admin_gated_tool_names" not in payload
    statuses = {item["name"]: item for item in payload["tool_statuses"]}
    assert statuses["account.start"]["reason_code"] == "local_admin_required"
    assert statuses["artifact.create"]["reason_code"] == "not_granted_to_active_step"
    assert statuses["project.update"]["reason_code"] == "local_admin_required"
    assert statuses["project.update"]["grant_policy"] == "local-admin-project-write"
    assert statuses["resource.upsert"]["reason_code"] == "active_step_granted"
    assert statuses["action.execute"]["operation"]["name"] == "action.execute"
    assert statuses["missing"]["reason_code"] == "unknown_tool"


def test_bridge_toolbox_exposes_telegram_session_controls_as_agent_setup() -> None:
    catalog = {
        "account.start": _tool(
            "account.start",
            operation_name="account.start",
            grant_policy="local-admin-auth-write",
        ),
        "account.session.status": _tool(
            "account.session.status",
            operation_name="account.session.status",
            grant_policy="direct-read",
        ),
        "account.session.connect": _tool(
            "account.session.connect",
            operation_name="account.session.connect",
            grant_policy="direct-setup-write",
        ),
        "account.session.disconnect": _tool(
            "account.session.disconnect",
            operation_name="account.session.disconnect",
            grant_policy="direct-setup-write",
        ),
    }
    requested = list(catalog)
    response = _bridge_toolbox_describe(
        43,
        catalog=catalog,
        arguments={"tool_names": requested},
        run_id=None,
        allowed_by_run={},
    )
    payload = _structured(response)
    statuses = {item["name"]: item for item in payload["tool_statuses"]}
    for name in requested[1:]:
        assert statuses[name]["reason_code"] == "available"
        assert statuses[name]["call_via"] == "toolbox.call"
    assert statuses["account.start"]["reason_code"] == "local_admin_required"


def test_bridge_toolbox_describe_without_names_returns_discovery_recipe() -> None:
    catalog = {
        "operation.list": _tool("operation.list", operation_name="operation.list"),
        "operation.describe": _tool("operation.describe", operation_name="operation.describe"),
        "tracker.status": _tool("tracker.status", operation_name="tracker.status"),
        "runPlan.create": _tool("runPlan.create", operation_name="runPlan.create"),
    }

    response = _bridge_toolbox_describe(
        42,
        catalog=catalog,
        arguments={},
        run_id=None,
        allowed_by_run={},
    )
    payload = _structured(response)

    assert payload["described_tools"] == []
    assert "available_tool_names" not in payload
    assert payload["discovery"]["next_calls"][0] == {
        "tool": "toolbox.call",
        "arguments": {
            "tool_name": "operation.list",
            "arguments": {
                "surface": "mcp",
                "mode": "grouped",
                "response_mode": "compact",
            },
        },
    }
    assert len(payload["discovery"]["next_calls"]) == 1
    assert "inputSchema" not in json.dumps(payload)


def test_bridge_toolbox_describe_rejects_broad_schema_dump_without_exact_names() -> None:
    catalog = {
        "operation.list": _tool("operation.list", operation_name="operation.list"),
        "tracker.status": _tool("tracker.status", operation_name="tracker.status"),
    }

    response = _bridge_toolbox_describe(
        42,
        catalog=catalog,
        arguments={"include_schemas": True},
        run_id=None,
        allowed_by_run={},
    )
    envelope = json.loads(response)
    payload = envelope["result"]["structuredContent"]

    assert envelope["result"]["isError"] is True
    assert payload["described_tools"] == []
    assert payload["error"]["code"] == "broad_schema_dump_requires_tool_names"
    assert payload["error"]["next_actions"][0]["arguments"]["tool_name"] == "operation.list"
    assert "available_tool_names" not in payload
    assert "inputSchema" not in json.dumps(payload)


def test_bridge_toolbox_describe_virtual_schema_matches_scoped_schema_contract() -> None:
    toolbox = next(tool for tool in _bridge_toolbox_specs() if tool["name"] == "toolbox.describe")
    include_description = toolbox["inputSchema"]["properties"]["include_schemas"]["description"]

    assert "tool_names must contain exact tool" in include_description
    assert "Broad schema dumps are rejected" in include_description
    assert "include all" not in include_description


def test_bridge_toolbox_allows_daemon_registered_direct_operations() -> None:
    catalog = {
        "custom.reopen": _tool(
            "custom.reopen",
            operation_name="custom.reopen",
            grant_policy="direct-tracker-write",
        ),
        "custom.admin": _tool(
            "custom.admin",
            operation_name="custom.admin",
            grant_policy="local-admin-project-write",
        ),
        "custom.step": _tool(
            "custom.step",
            operation_name="custom.step",
            grant_policy="run-plan-step-grant",
        ),
    }

    response = _bridge_toolbox_describe(
        42,
        catalog=catalog,
        arguments={
            "tool_names": [
                "custom.reopen",
                "custom.admin",
                "custom.step",
            ],
        },
        run_id=None,
        allowed_by_run={},
    )
    payload = _structured(response)

    assert [tool["name"] for tool in payload["described_tools"]] == ["custom.reopen"]
    assert set(payload["denied_tool_names"]) == {"custom.admin", "custom.step"}
    statuses = {item["name"]: item for item in payload["tool_statuses"]}
    assert statuses["custom.reopen"]["reason_code"] == "available"
    assert statuses["custom.reopen"]["operation"]["grant_policy"] == "direct-tracker-write"
    assert statuses["custom.admin"]["reason_code"] == "local_admin_required"
    assert statuses["custom.step"]["reason_code"] == "tool_not_available_in_current_bridge_scope"
    assert "custom.reopen" in _bridge_allowed_tool_names(
        None,
        {},
        catalog=catalog,
    )


def test_bridge_forwards_policy_default_response_mode() -> None:
    catalog = {
        "action.run": _tool(
            "action.run",
            operation_name="action.run",
            response_policy={"default_mode": "raw", "allowed_modes": ["raw"]},
        )
    }
    catalog["action.run"]["inputSchema"] = {
        "type": "object",
        "properties": {"response_mode": {"type": "string"}},
    }

    forwarded = _bridge_forward_arguments(
        catalog=catalog,
        tool_name="action.run",
        arguments={},
        response_mode="compact",
    )

    assert forwarded["response_mode"] == "raw"


def test_bridge_compact_connections_keep_only_attached_or_explicit_provider_rows() -> None:
    structured = {
        "project_id": 7,
        "provider_key": None,
        "providers": [
            {
                "key": "mock-provider",
                "name": "Mock Provider",
                "auth_type": "api_key",
            },
            {
                "key": "openai-images",
                "name": "OpenAI Images",
                "auth_type": "api_key",
            },
        ],
        "accounts": [],
    }

    compact = _bridge_compact_auth_status(structured, attached_only=True)
    assert compact["providers"] == []

    targeted = _bridge_compact_auth_status(
        {**structured, "provider_key": "openai-images"},
        attached_only=True,
    )
    assert targeted["accounts"] == []
    assert [provider["key"] for provider in targeted["providers"]] == ["openai-images"]
    assert targeted["providers"][0]["status"] == "missing"
    assert targeted["providers"][0]["setup_required"] is True


@pytest.mark.parametrize("attached_only", [False, True], ids=["accounts", "connections"])
def test_bridge_compact_connections_preserve_failed_verification(attached_only: bool) -> None:
    diagnostic = {
        "ok": False,
        "status": "failed",
        "summary": "Permission denied for this endpoint.",
        "retryable": False,
        "next_action": "Review the provider key permissions.",
        "metadata": {"provider_status_code": 403, "request_id": "req_fixture"},
    }
    compact = _bridge_compact_auth_status(
        {
            "project_id": 7,
            "accounts": [
                {
                    "credential_ref": "cred_fixture",
                    "provider_key": "stripe",
                    "status": "connected",
                    "last_test": diagnostic,
                }
            ],
        },
        attached_only=attached_only,
    )
    assert compact["accounts"][0]["status"] == "connected"
    assert compact["accounts"][0]["last_test"] == diagnostic


@pytest.mark.parametrize("operation_name", ["account.list", "connection.list"])
@pytest.mark.parametrize("tested", [True, False], ids=["tested", "untested"])
def test_bridge_auth_inventory_envelope_preserves_test_result_and_timestamp(
    operation_name: str, tested: bool
) -> None:
    diagnostic = (
        {
            "ok": False,
            "status": "failed",
            "summary": "IMAP certificate verification failed.",
            "retryable": False,
            "next_action": "Configure trust for the mailbox server certificate.",
            "metadata": {"stage": "connect", "reason_code": "tls_certificate_error"},
        }
        if tested
        else None
    )
    tested_at = "2026-09-05T19:30:00Z" if tested else None
    canonical = shape_operation_response(
        build_operation_registry().get(operation_name),
        {
            "project_id": 7,
            "accounts": [
                {
                    "credential_ref": "cred_fixture",
                    "provider_key": "imap",
                    "status": "connected",
                    "last_test": diagnostic,
                    "last_tested_at": tested_at,
                }
            ],
        },
        response_mode="compact",
    )
    canonical_text = json.dumps(canonical, sort_keys=True)
    response = _bridge_compact_tool_response(
        tool_name=operation_name,
        response_text=_bridge_tool_result(42, canonical, is_error=False),
        response_mode="compact",
    )
    envelope = json.loads(response)
    structured = envelope["result"]["structuredContent"]
    account = structured["data"]["accounts"][0]

    assert account["credential_ref"] == "cred_fixture"
    assert account["status"] == "connected"
    assert account["last_tested_at"] == tested_at
    assert account["last_test"] == diagnostic
    assert json.loads(envelope["result"]["content"][0]["text"]) == structured
    assert json.dumps(canonical, sort_keys=True) == canonical_text


def test_bridge_compact_connections_preserve_account_lifecycle_and_metadata_fallback() -> None:
    compact = _bridge_compact_auth_status(
        {
            "project_id": 7,
            "provider_key": None,
            "providers": [
                {
                    "key": "mock-provider",
                    "name": "Mock Provider",
                    "auth_type": "api_key",
                }
            ],
            "accounts": [
                {
                    "credential_ref": "cred_mock_pending",
                    "provider_key": "mock-provider",
                    "display_name": "Pending Mock",
                    "status": "pending",
                    "auth_type": "api_key",
                },
                {
                    "credential_ref": "cred_mock_connected",
                    "provider_key": "mock-provider",
                    "display_name": "Connected Mock",
                    "status": "connected",
                    "auth_type": "api_key",
                },
                {
                    "credential_ref": "cred_local_pending",
                    "provider_key": "project-local",
                    "display_name": "Project Local",
                    "status": "pending",
                    "auth_type": "oauth2",
                },
            ],
        },
        attached_only=True,
    )

    assert [provider["key"] for provider in compact["providers"]] == [
        "mock-provider",
        "project-local",
    ]
    assert compact["providers"][0]["status"] == "connected"
    assert compact["providers"][0]["credential_refs"] == [
        "cred_mock_pending",
        "cred_mock_connected",
    ]
    assert compact["providers"][1]["name"] == "project-local"
    assert compact["providers"][1]["auth_type"] == "oauth2"
    assert compact["providers"][1]["status"] == "pending"
    assert compact["providers"][1]["setup_required"] is False

    for lifecycle in ("pending", "repair-required"):
        projected = _bridge_compact_auth_status(
            {
                "project_id": 7,
                "provider_key": None,
                "providers": [],
                "accounts": [
                    {
                        "credential_ref": f"cred_{lifecycle}",
                        "provider_key": "project-local",
                        "display_name": "Project Local",
                        "status": lifecycle,
                        "auth_type": "oauth2",
                    }
                ],
            },
            attached_only=True,
        )
        assert projected["providers"][0]["status"] == lifecycle


def test_bridge_caches_run_token_and_step_grants() -> None:
    response = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "structuredContent": {
                    "data": {
                        "run_id": 7,
                        "run_token": "tok",
                        "step_id": "write",
                        "allowed_tools": ["resource.upsert", "action.execute", 123, ""],
                    }
                }
            },
        }
    )
    allowed_by_run: dict[int, set[str]] = {}
    tokens_by_run: dict[int, str] = {}

    _bridge_cache_step_context(
        response,
        allowed_by_run=allowed_by_run,
        tokens_by_run=tokens_by_run,
    )

    assert tokens_by_run == {7: "tok"}
    assert allowed_by_run == {
        7: set(_AGENT_STEP_GATED_TOOL_NAMES) | {"action.execute", "resource.upsert"}
    }


def test_bridge_caches_run_plan_controller_grants() -> None:
    response = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "structuredContent": {
                    "data": {
                        "run_id": 9,
                        "run_token": "tok-plan",
                        "plan": {"id": 3},
                    }
                }
            },
        }
    )
    allowed_by_run: dict[int, set[str]] = {}
    tokens_by_run: dict[int, str] = {}
    plans_by_run: dict[int, int] = {}

    _bridge_cache_step_context(
        response,
        allowed_by_run=allowed_by_run,
        tokens_by_run=tokens_by_run,
        plans_by_run=plans_by_run,
    )

    assert tokens_by_run == {9: "tok-plan"}
    assert allowed_by_run == {9: set(_AGENT_STEP_GATED_TOOL_NAMES)}
    assert plans_by_run == {9: 3}


def test_bridge_recovers_controller_grants_from_run_record() -> None:
    response = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "structuredContent": {
                    "id": 9,
                    "project_id": 2,
                    "status": "running",
                    "client_session_id": "tok-resume",
                    "metadata_json": {
                        "skill_name": "stackos/run-plan-controller",
                        "run_plan_id": 22,
                    },
                }
            },
        }
    )
    allowed_by_run: dict[int, set[str]] = {}
    tokens_by_run: dict[int, str] = {}
    plans_by_run: dict[int, int] = {}

    _bridge_cache_controller_run_context(
        response,
        allowed_by_run=allowed_by_run,
        tokens_by_run=tokens_by_run,
        plans_by_run=plans_by_run,
    )

    assert tokens_by_run == {9: "tok-resume"}
    assert allowed_by_run == {9: set(_AGENT_STEP_GATED_TOOL_NAMES)}
    assert plans_by_run == {9: 22}


def test_bridge_caches_claimed_run_plan_step_grants() -> None:
    response = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "structuredContent": {
                    "data": {
                        "step_id": "write",
                        "status": "running",
                        "allowed_tools": ["resource.upsert", 123, ""],
                    },
                    "run_id": 9,
                    "project_id": 1,
                }
            },
        }
    )
    allowed_by_run: dict[int, set[str]] = {}
    tokens_by_run: dict[int, str] = {9: "tok"}

    _bridge_cache_step_context(
        response,
        allowed_by_run=allowed_by_run,
        tokens_by_run=tokens_by_run,
    )

    assert allowed_by_run == {9: set(_AGENT_STEP_GATED_TOOL_NAMES) | {"resource.upsert"}}


def test_bridge_does_not_advertise_step_tools_without_cached_token() -> None:
    response = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "result": {
                "structuredContent": {
                    "data": {
                        "id": 3,
                        "run_id": 9,
                        "steps": [
                            {
                                "step_id": "write",
                                "status": "running",
                                "allowed_tools": ["resource.upsert"],
                            }
                        ],
                    },
                    "run_id": 9,
                }
            },
        }
    )
    allowed_by_run: dict[int, set[str]] = {}
    tokens_by_run: dict[int, str] = {}

    _bridge_cache_step_context(
        response,
        allowed_by_run=allowed_by_run,
        tokens_by_run=tokens_by_run,
    )

    assert allowed_by_run == {}


def test_bridge_base_toolbox_includes_product_state_but_not_vendor_surface() -> None:
    assert set(_AGENT_VISIBLE_TOOL_ORDER) == _AGENT_VISIBLE_TOOL_NAMES
    assert {"workspace.startSession", "workspace.resolve"} <= _AGENT_VISIBLE_TOOL_NAMES
    assert "browser.cli.run" not in _AGENT_VISIBLE_TOOL_NAMES
    assert "operation.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "operation.describe" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "guide.gettingStarted" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "guide.gettingStarted" in _AGENT_GLOBAL_DISCOVERY_TOOL_NAMES
    assert "schema.get" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "workspace.bootstrap" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "project.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "project.get" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "project.create" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "plugin.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "readiness.check" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "action.describe" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "action.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "action.validate" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "action.run" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "actionCall.get" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "secret.set" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "integration.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "agentPreset.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "agentPreset.describe" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "agentPreset.resolveForWorkflow" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "skillPreset.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "skillPreset.describe" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "skillPreset.resolveForWorkflow" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "agentRequest.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "agentRequest.get" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "agentRequest.claim" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "agentRequest.release" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "agentRequest.linkRunPlan" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "agentRequest.prepareRunPlan" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "agentRequest.complete" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "agentRequest.ignore" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "catalog.describe" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "capability.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "provider.describe" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "resource.query" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "artifact.get" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "connection.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "account.test" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationProfile.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationProfile.get" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationProfile.accountUsage" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationProfile.upsert" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communication.send" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communication.reply" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationSurface.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationSurface.upsert" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationContact.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationContact.upsert" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationMembership.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationMembership.upsert" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationTarget.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationTarget.resolve" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationTarget.upsert" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationRoute.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationRoute.upsert" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "communicationContext.query" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "toolProfile.resolve" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "localAgentChat.createMessage" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "context.query" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "context.timeline" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "learning.query" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "experiment.query" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "decision.query" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "workflowExtension.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "workflowExtension.get" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "workflowExtension.delete" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "workflowExtension.validate" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "workflowExtension.upsert" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "workflowTemplate.authoringGuide" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "workflowTemplate.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "workflowTemplate.describe" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "workflowTemplate.validate" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "runPlan.create" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "runPlan.validate" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "runPlan.start" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "runPlan.update" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "runPlan.abort" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "runPlan.checkConsistency" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "runPlan.get" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "runPlan.getStep" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "runPlan.list" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "runPlan.reopen" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "tracker.rejectTask" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "tracker.reopen" in _AGENT_SETUP_TOOLBOX_NAMES
    assert "runPlan.claimStep" in _AGENT_STEP_GATED_TOOL_NAMES
    assert "runPlan.recordStep" in _AGENT_STEP_GATED_TOOL_NAMES
    assert "runPlan.update" not in _AGENT_STEP_GATED_TOOL_NAMES
    assert "action.execute" in _AGENT_RUN_PLAN_GATED_TOOL_NAMES
    assert "agentRequest.create" in _AGENT_RUN_PLAN_GATED_TOOL_NAMES
    assert "communication.send" in _AGENT_RUN_PLAN_GATED_TOOL_NAMES
    assert "communication.reply" in _AGENT_RUN_PLAN_GATED_TOOL_NAMES


def test_bridge_compacts_action_describe_with_capability_metadata() -> None:
    compact = _bridge_compact_structured(
        "action.describe",
        {
            "manifest": {
                "action_ref": "utils.image.generate",
                "plugin_slug": "utils",
                "action_key": "image.generate",
                "provider_key": "openai-images",
                "capability_key": "image-generation",
                "risk_level": "cost",
                "operation": "image.generate",
                "requires_credential": True,
                "input_schema_json": {
                    "type": "object",
                    "required": ["prompt"],
                    "properties": {
                        "prompt": {"type": "string", "maxLength": 32000},
                    },
                },
                "config_json": {
                    "capability_metadata": {
                        "modes": ["text-to-image"],
                        "limits": {"prompt_max_chars": 32000},
                    },
                    "docs": ["https://developers.openai.com/api/docs/guides/image-generation"],
                },
            },
            "availability": {"status": "ready", "executable": True},
            "connector_registered": True,
            "execution_available": True,
            "provider_setup": {
                "provider_key": "openai-images",
                "local_setup_url": (
                    "http://127.0.0.1:5180/projects/1/connections?provider_key=openai-images"
                ),
                "credential_url": "https://platform.openai.com/api-keys",
                "docs_url": "https://developers.openai.com/api/docs/guides/image-generation",
            },
            "execution_context": {
                "decision_rule": "If provider/account scope repeats, use context_ref.",
                "discover": {
                    "operation": "executionContext.discover",
                    "arguments": {
                        "project_id": 1,
                        "action_ref": "utils.image.generate",
                    },
                },
                "pass_context_ref_to": ["action.validate", "action.run", "action.execute"],
            },
        },
    )

    assert compact is not None
    assert compact["capability_metadata"]["modes"] == ["text-to-image"]
    assert compact["capability_metadata"]["limits"]["prompt_max_chars"] == 32000
    assert compact["input"]["properties"]["prompt"] == {"type": "string"}
    assert compact["provider_setup"]["credential_url"] == "https://platform.openai.com/api-keys"
    assert compact["execution_context"]["discover"]["operation"] == "executionContext.discover"
    assert compact["execution_context"]["pass_context_ref_to"] == [
        "action.validate",
        "action.run",
        "action.execute",
    ]


def test_bridge_compacts_communication_profile_without_flat_provider_fields() -> None:
    compact = _bridge_compact_profile(
        {
            "record_id": 12,
            "project_id": 1,
            "profile_ref": "communication-profile:support",
            "key": "support",
            "enabled": True,
            "identity": {"display_name": "Support", "purpose": "Help", "voice": "Calm"},
            "provider_facets": {
                "telegram": {
                    "credential_ref": "cred_telegram_support",
                    "ingress_enabled": True,
                },
                "slack-bot": {
                    "credential_ref": "cred_slack_support",
                    "bot_user_id": "U123",
                },
            },
            "access_policy": {
                "dm_mode": "all",
                "group_mode": "all",
                "user_mode": "allowlist",
                "allowed_user_refs": ["telegram-user:555"],
            },
            "trigger_policy": {"commands": [{"command": "/support"}]},
            "response_policy": {"origin_required": True},
            "send_policy": {"mode": "explicit-targets"},
            "handoff_policy": {"mode": "explicit-targets"},
            "approval_policy": {"mode": "none"},
        }
    )

    assert compact["profile_ref"] == "communication-profile:support"
    assert compact["provider_facets"]["telegram"]["credential_ref"] == "cred_telegram_support"
    assert compact["provider_facets"]["slack-bot"]["credential_ref"] == "cred_slack_support"
    assert compact["send_policy"] == {"mode": "explicit-targets"}
    assert "credential_ref" not in compact
    assert "bot_username" not in compact
    assert "context.query" in _AGENT_RUN_PLAN_GATED_TOOL_NAMES
    assert "resource.upsert" in _AGENT_RUN_PLAN_GATED_TOOL_NAMES
    assert "artifact.create" in _AGENT_RUN_PLAN_GATED_TOOL_NAMES
    assert "artifact.update" in _AGENT_RUN_PLAN_GATED_TOOL_NAMES
    assert "artifact.archive" in _AGENT_RUN_PLAN_GATED_TOOL_NAMES
    assert "artifact.supersede" in _AGENT_RUN_PLAN_GATED_TOOL_NAMES
    assert "integration.set" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "integration.test" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "integration.list" in _AGENT_BASE_TOOLBOX_NAMES
    assert "integration.remove" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "cost.queryProject" in _AGENT_BASE_TOOLBOX_NAMES
    assert "plugin.enable" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "plugin.disable" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "resource.upsert" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "artifact.create" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "artifact.update" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "artifact.archive" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "artifact.supersede" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "action.list" in _AGENT_BASE_TOOLBOX_NAMES
    assert "agentRequest.create" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "account.start" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "account.revoke" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "connection.attach" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "connection.detach" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "project.create" in _AGENT_BASE_TOOLBOX_NAMES
    assert "project.list" in _AGENT_BASE_TOOLBOX_NAMES
    assert "learning.create" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "experiment.recordDecision" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "decision.record" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "workflowTemplate.save" in _AGENT_BASE_TOOLBOX_NAMES
    assert "workflowTemplate.fork" in _AGENT_BASE_TOOLBOX_NAMES
    assert {
        "account.revoke",
        "account.start",
        "connection.attach",
        "connection.detach",
        "plugin.enable",
        "plugin.disable",
    } == _AGENT_ADMIN_GATED_TOOL_NAMES
    assert {
        "action.execute",
        "agentRequest.create",
        "artifact.create",
        "artifact.read",
        "artifact.update",
        "artifact.archive",
        "artifact.supersede",
        "browser.profile.create",
        "browser.profile.list",
        "browser.runtime.status",
        "browser.session.list",
        "browser.session.start",
        "browser.session.status",
        "browser.session.stop",
        "communication.reply",
        "communication.send",
        "communication.sendBatch",
        "context.query",
        "context.snapshot",
        "decision.record",
        "executionContext.artifact.read",
        "experiment.create",
        "experiment.recordDecision",
        "experiment.recordObservation",
        "inbox.archive",
        "inbox.markRead",
        "inbox.send",
        "learning.create",
        "learning.update",
        "note.create",
        "note.update",
        "note.move",
        "note.trash",
        "note.restore",
        "resource.upsert",
        "run.ownerAcquire",
        "run.ownerCheckpoint",
        "run.ownerConsume",
        "run.ownerReassign",
        "run.ownerRecordAttempt",
        "run.ownerStop",
    } == _AGENT_RUN_PLAN_GATED_TOOL_NAMES
    assert _AGENT_GATED_TOOL_NAMES == (
        _AGENT_ADMIN_GATED_TOOL_NAMES | _AGENT_RUN_PLAN_GATED_TOOL_NAMES
    )
    assert "artifact.create" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "artifact.update" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "artifact.archive" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "artifact.supersede" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "learning.update" not in _AGENT_BASE_TOOLBOX_NAMES
    assert "action.execute" not in _AGENT_BASE_TOOLBOX_NAMES


def test_bridge_leaves_tracker_compaction_to_operation_responses() -> None:
    assert _bridge_compact_structured("tracker.status", {"tracker": {"id": 1}}) is None
    assert _bridge_compact_structured("tracker.brief", {"ticket": {"key": "deliver"}}) is None


def test_bridge_setup_surface_covers_core_setup_mutations() -> None:
    core_setup_mutations = {
        "budget.set",
        "budget.update",
        "schedule.remove",
        "schedule.set",
        "schedule.toggle",
    }

    assert core_setup_mutations <= _AGENT_BASE_TOOLBOX_NAMES


def test_bridge_agent_operation_surface_matches_registered_daemon_tools() -> None:
    registry = ToolRegistry()
    register_all(registry)
    registered = set(registry._tools)

    assert registered >= _AGENT_BASE_TOOLBOX_NAMES


def test_daemon_mcp_tools_are_operation_backed_without_expanding_bridge_surface() -> None:
    registry = ToolRegistry()
    register_all(registry)
    operations = {operation.name for operation in build_operation_registry().by_surface("mcp")}

    tool_names = {spec.name for spec in registry.all()}
    assert tool_names == operations
    assert all(spec.operation_name == spec.name for spec in registry.all())


def test_bridge_system_grant_matches_agent_operation_surface() -> None:
    system_tools = SKILL_TOOL_GRANTS[SYSTEM_SKILL]
    assert system_tools >= _AGENT_BASE_TOOLBOX_NAMES
    direct_safe_tools = {
        "context.query",
        "artifact.read",
        "executionContext.artifact.read",
        "communication.reply",
        "communication.send",
        "communication.sendBatch",
        "inbox.archive",
        "inbox.markRead",
        "inbox.send",
        *[name for name in _AGENT_RUN_PLAN_GATED_TOOL_NAMES if name.startswith("browser.")],
    }
    assert (_AGENT_RUN_PLAN_GATED_TOOL_NAMES - direct_safe_tools).isdisjoint(system_tools)
    assert _AGENT_ADMIN_GATED_TOOL_NAMES.isdisjoint(system_tools)


def test_registered_product_mutations_are_agent_reachable() -> None:
    registry = ToolRegistry()
    register_all(registry)
    registered = set(registry._tools)
    catalog = {spec.name: _to_tool(spec).model_dump(by_alias=True) for spec in registry.all()}
    agent_surface = _AGENT_VISIBLE_TOOL_NAMES | _bridge_allowed_tool_names(
        None, {}, catalog=catalog
    )

    hidden_mutations = {
        name
        for name in registered
        if verb_is_mutating(name)
        and name not in agent_surface
        and name not in _AGENT_GATED_TOOL_NAMES
        and name not in _AGENT_STEP_GATED_TOOL_NAMES
        and not name.startswith("project.")
        and not name.startswith(
            (
                "dataforseo.",
                "firecrawl.",
                "googlePaa.",
                "jina.",
                "openaiImages.",
                "reddit.",
                "ahrefs.",
            )
        )
    }

    assert hidden_mutations == set()


@pytest.mark.parametrize("run_id", [None, 7])
def test_registered_board_operations_are_direct_and_keep_grant_denials(run_id: int | None) -> None:
    registry = ToolRegistry()
    register_all(registry)
    catalog = {spec.name: _to_tool(spec).model_dump(by_alias=True) for spec in registry.all()}
    board_operations = {"tracker.updateTaskPriority", "tracker.reorderTask", "tracker.placeTask"}
    allowed_by_run = {7: {"resource.upsert"}}
    allowed = _bridge_allowed_tool_names(run_id, allowed_by_run, catalog=catalog)

    assert board_operations <= allowed
    assert {"project.update", "project.move"} <= allowed
    assert "artifact.create" not in allowed
    assert ("resource.upsert" in allowed) is (run_id is not None)

    response = _bridge_toolbox_describe(
        42,
        catalog=catalog,
        arguments={
            "tool_names": sorted(
                board_operations
                | {
                    "project.update",
                    "artifact.create",
                    "resource.upsert",
                }
            ),
        },
        run_id=run_id,
        allowed_by_run=allowed_by_run,
    )
    payload = _structured(response)
    statuses = {item["name"]: item for item in payload["tool_statuses"]}
    described = {tool["name"] for tool in payload["described_tools"]}
    assert board_operations <= described
    assert payload["unknown_tool_names"] == []
    for name in board_operations:
        assert statuses[name]["allowed"] is True
        assert statuses[name]["call_via"] == "toolbox.call"
        assert statuses[name]["reason_code"] == "available"
        assert statuses[name]["operation"]["grant_policy"] == "direct-tracker-write"
    assert statuses["project.update"]["reason_code"] == "available"
    assert statuses["artifact.create"]["reason_code"] == (
        "run_plan_step_grant_required" if run_id is None else "not_granted_to_active_step"
    )
    assert "project.update" in described
    assert "artifact.create" not in described
    assert statuses["resource.upsert"]["reason_code"] == (
        "run_plan_step_grant_required" if run_id is None else "active_step_granted"
    )


def test_bridge_setup_surface_is_bootstrap_granted() -> None:
    system_tools = SKILL_TOOL_GRANTS[SYSTEM_SKILL]

    assert set(_AGENT_VISIBLE_TOOL_ORDER) <= system_tools
    assert system_tools >= _AGENT_SETUP_TOOLBOX_NAMES


def test_operation_discovery_tools_return_operation_spec_guidance() -> None:
    registry = ToolRegistry()
    register_all(registry)

    list_spec = registry.get("operation.list")
    describe_spec = registry.get("operation.describe")
    schema_spec = registry.get("schema.get")
    assert list_spec.operation_name == "operation.list"
    assert describe_spec.operation_name == "operation.describe"
    assert schema_spec.operation_name == "schema.get"
    assert _to_tool(list_spec).model_dump(by_alias=True)["_meta"]["operation_name"] == (
        "operation.list"
    )
    assert _to_tool(describe_spec).model_dump(by_alias=True)["_meta"]["operation_name"] == (
        "operation.describe"
    )
    assert _to_tool(schema_spec).model_dump(by_alias=True)["_meta"]["operation_name"] == (
        "schema.get"
    )

    listed = asyncio.run(
        list_spec.handler(
            list_spec.input_model.model_validate({"surface": "mcp"}),
            None,  # type: ignore[arg-type]
            ProgressEmitter(None, None),
        )
    )
    listed_names = {
        operation_name for group in listed.groups for operation_name in group.operation_names
    }
    assert listed.items == []
    assert "operation.list" in listed_names
    assert "operation.describe" in listed_names
    assert "schema.get" in listed_names
    assert "communication.send" in listed_names

    described = asyncio.run(
        describe_spec.handler(
            describe_spec.input_model.model_validate(
                {"name": "communication.send", "surface": "mcp"}
            ),
            None,  # type: ignore[arg-type]
            ProgressEmitter(None, None),
        )
    )
    assert described.name == "communication.send"
    assert described.grant_policy == "direct-communication-send"
    assert "properties" in described.input_schema
    assert described.prerequisites

    self_described = asyncio.run(
        describe_spec.handler(
            describe_spec.input_model.model_validate(
                {"name": "operation.describe", "surface": "mcp"}
            ),
            None,  # type: ignore[arg-type]
            ProgressEmitter(None, None),
        )
    )
    assert self_described.name == "operation.describe"
    assert self_described.grant_policy == "direct-read"
    assert "name" in self_described.input_schema["properties"]

    schema = asyncio.run(
        schema_spec.handler(
            schema_spec.input_model.model_validate({"schema_ref": "stackos.action-output.v1"}),
            None,  # type: ignore[arg-type]
            ProgressEmitter(None, None),
        )
    )
    assert schema.schema_ref == "stackos.action-output.v1"
    assert schema.schema_data["properties"]["schema_version"]["const"] == (
        "stackos.action-output.v1"
    )


def test_bridge_proxy_forwards_step_tool_with_cached_run_token() -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    proxy.scoped_project_id = 1
    proxy.tokens_by_run[7] = "tok"
    proxy.allowed_by_run[7] = {"resource.upsert"}
    client = _FakeClient()
    payload = {
        "jsonrpc": "2.0",
        "id": 99,
        "method": "tools/call",
        "params": {
            "name": "toolbox.call",
            "arguments": {
                "tool_name": "resource.upsert",
                "run_id": 7,
                "arguments": {
                    "project_id": 1,
                    "plugin_slug": "core",
                    "resource_key": "learning",
                    "data_json": {"body": "ok"},
                },
            },
        },
    }

    response = proxy.handle(client, payload=payload, line=json.dumps(payload), request_id=99)
    structured = _structured(response)

    assert structured["tool"] == "resource.upsert"
    assert structured["arguments"]["run_token"] == "tok"
    assert [call["params"]["name"] for call in client.calls if call["method"] == "tools/call"] == [
        "run.get",
        "runPlan.get",
        "resource.upsert",
    ]


def test_bridge_records_existing_operator_approval_with_bound_project_before_step() -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    proxy.workspace_scope_checked = True
    proxy.scoped_project_id = 7
    tool = _tool("runPlan.update", grant_policy="direct-run-audit-write")
    tool["inputSchema"] = {
        "type": "object",
        "properties": {"project_id": {"type": "integer"}},
    }
    proxy.tool_catalog = {"runPlan.update": tool}
    client = _FakeClient()
    arguments = {
        "run_plan_id": 42,
        "approval_key": "owner-release",
        "approval_status": "approved",
        "decided_by": "operator:fixture",
        "decision_json": {"evidence_ref": "operator-decision:fixture"},
    }
    payload = {
        "jsonrpc": "2.0",
        "id": 104,
        "method": "tools/call",
        "params": {
            "name": "toolbox.call",
            "arguments": {"tool_name": "runPlan.update", "arguments": arguments},
        },
    }

    response = proxy.handle(client, payload=payload, line=json.dumps(payload), request_id=104)

    assert _structured(response) == {
        "tool": "runPlan.update",
        "arguments": {**arguments, "project_id": 7},
    }
    forwarded = [call["params"]["name"] for call in client.calls if call["method"] == "tools/call"]
    assert forwarded.count("runPlan.update") == 1
    assert forwarded[-1] == "runPlan.update"
    assert set(forwarded[:-1]) <= {"run.get", "runPlan.get", "runPlan.list"}


def test_bridge_proxy_denied_active_step_tool_reports_not_granted_to_step() -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    proxy.scoped_project_id = 1
    proxy.tokens_by_run[7] = "tok"
    proxy.allowed_by_run[7] = {"action.execute"}
    client = _FakeClient(allowed_tools=["action.execute"])
    payload = {
        "jsonrpc": "2.0",
        "id": 100,
        "method": "tools/call",
        "params": {
            "name": "toolbox.call",
            "arguments": {
                "tool_name": "resource.upsert",
                "run_id": 7,
                "arguments": {
                    "project_id": 1,
                    "plugin_slug": "core",
                    "resource_key": "learning",
                    "data_json": {"body": "blocked by active step grant"},
                },
            },
        },
    }

    response = proxy.handle(client, payload=payload, line=json.dumps(payload), request_id=100)
    envelope = json.loads(response)
    data = envelope["result"]["structuredContent"]["data"]

    assert envelope["result"]["isError"] is True
    assert data["reason"] == "not_granted_to_active_step"
    assert set(data["active_step_tool_names"]) == {"action.execute"} | set(
        _AGENT_STEP_GATED_TOOL_NAMES
    )


def test_bridge_proxy_denied_admin_tool_keeps_admin_reason_with_active_step() -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    proxy.scoped_project_id = 1
    proxy.tokens_by_run[7] = "tok"
    proxy.allowed_by_run[7] = {"resource.upsert"}
    client = _FakeClient()
    payload = {
        "jsonrpc": "2.0",
        "id": 102,
        "method": "tools/call",
        "params": {
            "name": "toolbox.call",
            "arguments": {
                "tool_name": "account.start",
                "run_id": 7,
                "arguments": {"project_id": 1},
            },
        },
    }

    response = proxy.handle(client, payload=payload, line=json.dumps(payload), request_id=102)
    envelope = json.loads(response)
    data = envelope["result"]["structuredContent"]["data"]

    assert envelope["result"]["isError"] is True
    assert data["reason"] == "local_admin_required"
    assert "active_step_tool_names" not in data


def test_bridge_proxy_does_not_inject_step_token_for_setup_tool() -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    proxy.scoped_project_id = 1
    client = _FakeClient()
    payload = {
        "jsonrpc": "2.0",
        "id": 101,
        "method": "tools/call",
        "params": {
            "name": "toolbox.call",
            "arguments": {
                "tool_name": "budget.set",
                "run_id": 7,
                "arguments": {
                    "project_id": 1,
                    "kind": "firecrawl",
                    "monthly_budget_usd": 25.0,
                },
            },
        },
    }

    response = proxy.handle(client, payload=payload, line=json.dumps(payload), request_id=101)
    structured = _structured(response)

    assert structured["tool"] == "budget.set"
    assert structured["arguments"] == {
        "project_id": 1,
        "kind": "firecrawl",
        "monthly_budget_usd": 25.0,
    }


def test_bridge_proxy_denied_run_plan_tool_returns_repair_steps() -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    proxy.scoped_project_id = 1
    client = _FakeClient()
    payload = {
        "jsonrpc": "2.0",
        "id": 104,
        "method": "tools/call",
        "params": {
            "name": "toolbox.call",
            "arguments": {
                "tool_name": "resource.upsert",
                "arguments": {
                    "project_id": 1,
                    "plugin_slug": "core",
                    "resource_key": "learning",
                    "data_json": {"body": "ok"},
                },
            },
        },
    }

    response = proxy.handle(client, payload=payload, line=json.dumps(payload), request_id=104)
    envelope = json.loads(response)
    data = envelope["result"]["structuredContent"]["data"]

    assert envelope["result"]["isError"] is True
    assert data["reason"] == "run_context_unavailable"
    assert data["context_issue"] == "run_id_required"
    assert "diagnostic_id" not in data
    assert "runPlan.start" in data["repair"]["steps"][1]
    assert "run_id" in data["repair"]["retry_arguments"]


def test_bridge_proxy_refreshes_controller_run_with_raw_internal_reads() -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    proxy.scoped_project_id = 2
    client = _RunPlanControllerRefreshClient()
    describe_payload = {
        "jsonrpc": "2.0",
        "id": 105,
        "method": "tools/call",
        "params": {
            "name": "toolbox.describe",
            "arguments": {
                "run_id": 78,
                "tool_names": ["runPlan.claimStep", "runPlan.recordStep"],
            },
        },
    }

    describe_response = proxy.handle(
        client,
        payload=describe_payload,
        line=json.dumps(describe_payload),
        request_id=105,
    )
    described = _structured(describe_response)

    call_payload = {
        "jsonrpc": "2.0",
        "id": 106,
        "method": "tools/call",
        "params": {
            "name": "toolbox.call",
            "arguments": {
                "run_id": 78,
                "tool_name": "runPlan.claimStep",
                "arguments": {"run_plan_id": 82, "step_id": "verify-delivery"},
            },
        },
    }
    call_response = proxy.handle(
        client,
        payload=call_payload,
        line=json.dumps(call_payload),
        request_id=106,
    )
    called = _structured(call_response)

    statuses = {item["name"]: item for item in described["tool_statuses"]}
    assert described["run_plan_controller_tool_names"] == [
        "runPlan.claimStep",
        "runPlan.recordStep",
    ]
    assert statuses["runPlan.claimStep"]["allowed"] is True
    assert statuses["runPlan.claimStep"]["reason_code"] == "run_plan_controller"
    assert called["tool"] == "runPlan.claimStep"
    assert called["arguments"]["run_token"] == "tok-controller"
    internal_calls = [
        call["params"]["arguments"]
        for call in client.calls
        if call["method"] == "tools/call" and call["params"]["name"] in {"run.get", "runPlan.get"}
    ]
    assert internal_calls[0]["response_mode"] == "raw"
    assert internal_calls[1]["response_mode"] == "raw"


def test_bridge_proxy_refreshes_step_context_from_raw_list_fallback() -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    proxy.scoped_project_id = 2
    client = _RunPlanControllerListFallbackClient()
    payload = {
        "jsonrpc": "2.0",
        "id": 107,
        "method": "tools/call",
        "params": {
            "name": "toolbox.describe",
            "arguments": {
                "run_id": 78,
                "tool_names": ["resource.upsert"],
            },
        },
    }

    response = proxy.handle(client, payload=payload, line=json.dumps(payload), request_id=107)
    described = _structured(response)

    statuses = {item["name"]: item for item in described["tool_statuses"]}
    assert statuses["resource.upsert"]["allowed"] is True
    assert statuses["resource.upsert"]["reason_code"] == "active_step_granted"
    internal_calls = [
        call["params"]
        for call in client.calls
        if call["method"] == "tools/call"
        and call["params"]["name"] in {"run.get", "runPlan.list", "runPlan.get"}
    ]
    assert [call["name"] for call in internal_calls] == [
        "run.get",
        "runPlan.list",
        "runPlan.get",
    ]
    assert all(call["arguments"].get("response_mode") == "raw" for call in internal_calls)


def test_bridge_proxy_reuses_catalog_and_refreshes_only_a_cached_miss() -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    client = _RefreshingCatalogClient()
    cold = {
        "jsonrpc": "2.0",
        "id": 102,
        "method": "tools/call",
        "params": {"name": "toolbox.describe", "arguments": {"tool_names": ["missing.op"]}},
    }
    result = _structured(proxy.handle(client, payload=cold, line=json.dumps(cold), request_id=102))
    assert result["unknown_tool_names"] == ["missing.op"]
    assert client.tool_list_calls == 1
    assert "budget.set" in proxy.tool_catalog
    payload = {
        "jsonrpc": "2.0",
        "id": 103,
        "method": "tools/call",
        "params": {
            "name": "toolbox.call",
            "arguments": {
                "tool_name": "agentPreset.resolveForWorkflow",
                "arguments": {"workflow_key": "engineering.tracked-delivery"},
            },
        },
    }

    response = proxy.handle(client, payload=payload, line=json.dumps(payload), request_id=103)
    structured = _structured(response)

    assert structured["tool"] == "agentPreset.resolveForWorkflow"
    assert structured["arguments"] == {"workflow_key": "engineering.tracked-delivery"}
    assert [call["method"] for call in client.calls] == [
        "tools/list",
        "tools/list",
        "tools/call",
    ]


def test_bridge_proxy_injects_run_plan_token_for_granted_tool() -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    proxy.scoped_project_id = 1
    proxy.tokens_by_run[9] = "tok-plan"
    proxy.plans_by_run[9] = 3
    client = _FakeClient()
    payload = {
        "jsonrpc": "2.0",
        "id": 102,
        "method": "tools/call",
        "params": {
            "name": "toolbox.call",
            "arguments": {
                "tool_name": "resource.upsert",
                "run_id": 9,
                "arguments": {
                    "project_id": 1,
                    "plugin_slug": "core",
                    "resource_key": "learning",
                    "data_json": {"body": "ok"},
                },
            },
        },
    }

    response = proxy.handle(client, payload=payload, line=json.dumps(payload), request_id=102)
    structured = _structured(response)

    assert structured["tool"] == "resource.upsert"
    assert structured["arguments"]["run_token"] == "tok-plan"


def test_bridge_proxy_rejects_hidden_direct_tool_calls() -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    client = _FakeClient()
    proxy.tool_catalog = {"learning.update": _tool("learning.update")}
    payload = {
        "jsonrpc": "2.0",
        "id": 100,
        "method": "tools/call",
        "params": {
            "name": "learning.update",
            "arguments": {"project_id": 1, "learning_id": 2, "body": "ok"},
        },
    }

    response = proxy.handle(client, payload=payload, line=json.dumps(payload), request_id=100)
    envelope = json.loads(response)

    assert envelope["result"]["isError"] is True
    assert envelope["result"]["structuredContent"]["code"] == -32007
    assert client.calls == []


def _proxy_request(
    proxy: AgentBridgeProxy, client: _FakeClient, name: str, arguments: dict[str, Any]
) -> dict[str, Any]:
    payload = {
        "jsonrpc": "2.0",
        "id": 101,
        "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }
    return json.loads(
        proxy.handle(client, payload=payload, line=json.dumps(payload), request_id=101)
    )["result"]


@pytest.mark.parametrize(
    "runtime,public_call", [("codex", "toolbox.call"), ("antigravity", "toolbox_call")]
)
def test_bridge_proxy_unknown_tool_has_same_repair_on_both_paths(
    runtime: str, public_call: str
) -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={}, runtime=runtime)
    client = _FakeClient()
    direct = _proxy_request(proxy, client, "noop", {})
    result = _proxy_request(proxy, client, public_call, {"tool_name": "noop", "arguments": {}})
    assert direct["structuredContent"] == result["structuredContent"]
    assert result["isError"] is True
    assert result["structuredContent"]["code"] == -32601
    assert result["structuredContent"]["data"]["reason"] == "unknown_tool"
    next_call = result["structuredContent"]["data"]["repair"]["next_actions"][0]
    assert next_call["tool"] == public_call
    assert next_call["arguments"]["tool_name"] == "operation.list"
    assert next_call["arguments"]["arguments"]["mode"] == "grouped"
    assert next_call["arguments"]["arguments"]["response_mode"] == "compact"
    assert "hidden behind" not in result["structuredContent"]["message"]
    assert all(call["method"] == "tools/list" for call in client.calls)


@pytest.mark.parametrize(
    "global_session,project,expected",
    [
        (None, None, "session_required"),
        (False, None, "workspace_binding_required"),
        (None, None, "workspace_scope_failed"),
        (True, None, "project_required"),
        (False, 1, None),
    ],
)
def test_describe_scope_requirements_match_actual_calls_without_extra_reads(
    global_session: bool | None, project: int | None, expected: str | None
) -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    proxy.global_session = global_session
    proxy.scoped_project_id = project
    if expected == "workspace_scope_failed":
        proxy.workspace_scope_error = "workspace.resolve failed"
    client = _FakeClient()
    proxy.tool_catalog = {
        "tracker.status": {
            **_tool("tracker.status"),
            "inputSchema": {
                "type": "object",
                "required": ["project_id"],
                "properties": {"project_id": {"type": "integer"}},
            },
        },
        "operation.list": _tool("operation.list"),
        "workspace.resolve": _tool("workspace.resolve"),
        "resource.upsert": _tool("resource.upsert"),
    }
    discovery = _proxy_request(
        proxy, client, "toolbox.describe", {"tool_names": list(proxy.tool_catalog)}
    )["structuredContent"]
    rows = {item["name"]: item for item in discovery["tool_statuses"]}
    assert rows["tracker.status"]["allowed"]
    assert any(tool["name"] == "tracker.status" for tool in discovery["described_tools"])
    assert "scope_requirement" not in rows["workspace.resolve"]
    assert "scope_requirement" not in rows["resource.upsert"]
    if expected != "workspace_scope_failed":
        assert "scope_requirement" not in rows["operation.list"]
    assert client.calls == []
    result = _proxy_request(
        proxy, client, "toolbox.call", {"tool_name": "tracker.status", "arguments": {}}
    )
    if expected is None:
        assert "scope_requirement" not in rows["tracker.status"]
        assert client.calls[0]["params"]["arguments"]["project_id"] == project
    else:
        requirement = rows["tracker.status"]["scope_requirement"]
        assert requirement["reason"] == expected == result["structuredContent"]["data"]["reason"]
        assert requirement["hint"] == result["structuredContent"]["data"]["hint"]
        assert client.calls == []


@pytest.mark.parametrize("path", ["toolbox.describe", "toolbox.call"])
@pytest.mark.parametrize(
    "issue", ["run_not_running", "run_plan_mismatch", "lookup_failed", "plan_not_started"]
)
def test_failed_run_refresh_guides_read_only_repair_and_returns_safe_receipt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, path: str, issue: str
) -> None:
    log = tmp_path / "bridge.log"
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={}, diagnostic_log_path=log)
    proxy.scoped_project_id = 1
    proxy.tool_catalog = {"resource.upsert": _tool("resource.upsert")}
    proxy.allowed_by_run[9] = {"resource.upsert"}
    proxy.tokens_by_run[9] = "SECRET"
    client = _FakeClient()
    by_plan = issue == "plan_not_started"
    target = "runPlan.get" if by_plan else "run.get"
    ids = {"run_plan_id": 3} if by_plan else {"run_id": 9}

    def read(_client: object, body: str) -> str:
        assert json.loads(body)["params"]["name"] == target
        if issue == "lookup_failed":
            raise RuntimeError("SECRET")
        data = {
            "id": 3 if by_plan else 9,
            "project_id": 2 if issue == "run_plan_mismatch" else 1,
            "status": "draft" if by_plan else "completed",
            "client_session_id": "SECRET",
        }
        return json.dumps({"result": {"structuredContent": data}})

    monkeypatch.setattr(proxy, "request_daemon", read)
    if path == "toolbox.describe":
        arguments = {"tool_names": ["resource.upsert"], **ids}
    elif by_plan:
        arguments = {"tool_name": "resource.upsert", "arguments": ids}
    else:
        arguments = {"tool_name": "resource.upsert", "arguments": {}, **ids}
    result = _proxy_request(proxy, client, path, arguments)
    assert result["isError"]
    data = result["structuredContent"]["data"]
    assert data["reason"] == "run_context_unavailable"
    assert data["context_issue"] == issue
    receipt = json.loads(log.read_text())
    assert data["diagnostic_id"] == receipt["diagnostic_id"]
    assert data["persistence"] == receipt["persistence"]
    assert "SECRET" not in json.dumps(result) + log.read_text()
    assert data["repair"]["next_actions"] == [
        {"tool": "toolbox.call", "arguments": {"tool_name": target, "arguments": ids}}
    ]
    assert "runPlan.start" not in json.dumps(data)
    if not by_plan:
        assert 9 not in proxy.tokens_by_run and 9 not in proxy.allowed_by_run


def test_global_scope_failed_refresh_discards_cached_authority(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    proxy.scoped_project_id = 1
    proxy.tokens_by_run[9] = "old-token"
    proxy.allowed_by_run[9] = {"resource.upsert"}
    proxy.plans_by_run[9] = 3

    def unavailable(*_args, **_kwargs):
        raise RuntimeError("daemon unavailable")

    monkeypatch.setattr(proxy, "request_daemon", unavailable)
    proxy._refresh_run_context(object(), 9)
    assert 9 not in proxy.tokens_by_run
    assert 9 not in proxy.allowed_by_run


def test_diagnostic_refresh_failure_invalidates_stale_discovery(monkeypatch):
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    proxy.tool_catalog = {"tracker.get": _tool("tracker.get")}
    calls = []

    def fail_fetch(client, body):
        request = json.loads(body)
        calls.append(request["method"])
        return json.dumps(
            {
                "jsonrpc": "2.0",
                "id": request["id"],
                "error": {"code": -32603, "message": "internal details"},
            }
        )

    monkeypatch.setattr(proxy, "request_daemon", fail_fetch)
    client = _FakeClient()
    for method, args in (
        ("toolbox.describe", {"tool_names": ["tracker.get"], "include_schemas": True}),
        ("toolbox.call", {"tool_name": "tracker.get", "arguments": {}}),
    ):
        reply = _proxy_request(proxy, client, method, args)
        assert reply["isError"] and "internal details" not in str(reply)
        failure = reply["structuredContent"]["data"]
        assert failure["reason"] == "tool_catalog_unavailable"
        assert failure["side_effect"] == "not_started"
        assert not proxy.tool_catalog
    assert calls == ["tools/list", "tools/list"]


@pytest.mark.parametrize(
    "operation", ["workspace.startSession", "workspace.bootstrap", "workspace.connect"]
)
def test_cold_workspace_setup_resolves_once_then_rechecks_binding(monkeypatch, operation):
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={}, cwd="/tmp/example")
    client = _FakeClient()
    calls = []

    def daemon(client, body):
        request = json.loads(body)
        name = request["params"].get("name", request["method"])
        calls.append(name)
        if name == "tools/list":
            result = {"tools": [_tool(operation)]}
        else:
            result = {
                "structuredContent": {
                    "project_id": 7,
                    "needs_connect": False,
                    "global_session": False,
                    **({"inbox_unread_count": 0} if name == "workspace.startSession" else {}),
                },
                "isError": False,
            }
        return json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result})

    monkeypatch.setattr(proxy, "request_daemon", daemon)
    method, args = (
        (operation, {})
        if operation == "workspace.startSession"
        else ("toolbox.call", {"tool_name": operation, "arguments": {}})
    )
    for _ in range(2):
        result = _proxy_request(proxy, client, method, args)
        assert not result["isError"]
        if operation == "workspace.startSession":
            assert result["structuredContent"]["inbox_unread_count"] == 0
    assert calls == ["workspace.resolve", "tools/list", operation, "workspace.resolve", operation]


@pytest.mark.parametrize(
    "tool", ["tracker.pauseDelivery", "tracker.takeOverDelivery", "tracker.resumeDelivery"]
)
@pytest.mark.parametrize("scope", ["project", "controller", "invalid"])
def test_delivery_control_keeps_explicit_controller_scope(tool, scope):
    proxy = AgentBridgeProxy(url="http://daemon/mcp", headers={})
    proxy.scoped_project_id = 1
    proxy.workspace_scope_checked = True
    proxy.tool_catalog = {
        tool: _tool(tool, grant_policy="direct-tracker-write"),
        "runPlan.get": _tool("runPlan.get"),
    }
    client = _FakeClient(allowed_tools=[])
    args = {"tool_name": tool, "arguments": {"project_id": 1, "task_key": "workflow-17"}}
    if scope == "controller":
        args["run_id"] = 7
    elif scope == "invalid":
        args["run_id"] = "invalid"
    payload = {
        "jsonrpc": "2.0",
        "id": 921,
        "method": "tools/call",
        "params": {"name": "toolbox.call", "arguments": args},
    }
    result = proxy.handle(client, payload=payload, line=json.dumps(payload), request_id=921)
    if scope == "invalid":
        assert json.loads(result)["result"]["isError"] is True
        assert all(c.get("params", {}).get("name") != tool for c in client.calls)
        return
    forwarded = _structured(result)
    assert forwarded["tool"] == tool
    assert forwarded["arguments"].get("run_token") == ("tok" if scope == "controller" else None)
