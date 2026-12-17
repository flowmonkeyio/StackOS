"""Exercise the real stdio writer, including a second call in the same process."""

import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from stackos.config import Settings
from stackos.mcp.bridge.protocol import BRIDGE_MAX_RESPONSE_BYTES, bounded_stdio_response

READ_CATALOG = {
    name: {"annotations": {"readOnlyHint": True}}
    for name in ("tracker.get", "runPlan.get", "action.list", "agentPreset.resolveForWorkflow")
}


def test_final_wire_boundary_counts_unicode_escape_and_newline():
    request = {
        "jsonrpc": "2.0",
        "id": 7,
        "method": "tools/call",
        "params": {
            "name": "toolbox.call",
            "arguments": {"tool_name": "tracker.get", "arguments": {}},
        },
    }
    base = json.dumps({"jsonrpc": "2.0", "id": 7, "result": {"value": ""}})
    exact = base.replace(
        '"value": ""',
        '"value": "' + "x" * (BRIDGE_MAX_RESPONSE_BYTES - len(base.encode()) - 1) + '"',
    )
    assert bounded_stdio_response(exact, request_payload=request) == exact
    large = exact.replace('"value": "x', '"value": "😀')
    reply = json.loads(
        bounded_stdio_response(large, request_payload=request, tool_catalog=READ_CATALOG)
    )
    repair = reply["result"]["structuredContent"]
    assert repair["actual_bytes"] == len(large.encode()) + 1
    assert repair["execution_may_have_occurred"] is False
    assert "detail_field" in repair["hint"]
    assert "next_offset_bytes as detail_offset_bytes" in repair["hint"]
    assert "sha256 as detail_sha256" in repair["hint"]


def test_oversized_plan_recovery_keeps_record_outcome_uncertain():
    large = json.dumps({"jsonrpc": "2.0", "id": 8, "result": {"data": "x" * 600_000}})
    for name in ("runPlan.get", "runPlan.recordStep"):
        request = {
            "method": "tools/call",
            "id": 8,
            "params": {
                "name": "toolbox.call",
                "arguments": {"tool_name": name, "arguments": {"run_plan_id": 42}},
            },
        }
        reply = bounded_stdio_response(large, request_payload=request, tool_catalog=READ_CATALOG)
        repair = json.loads(reply)["result"]["structuredContent"]
        assert repair["correlation"] == {"run_plan_id": 42}
        assert repair["auto_retry"] is False
        if name == "runPlan.get":
            assert not repair["execution_may_have_occurred"]
            assert all(
                term in repair["hint"] for term in ("runPlan.getStep", "run_plan_id", "step_id")
            )
        else:
            assert repair["execution_may_have_occurred"]
            assert "durable receipts" in repair["hint"]


def test_oversized_action_inventory_suggests_supported_filters_without_replaying():
    request = {
        "jsonrpc": "2.0",
        "id": 8,
        "method": "tools/call",
        "params": {
            "name": "toolbox.call",
            "arguments": {
                "tool_name": "action.list",
                "arguments": {"include_unavailable_integrations": True, "query": "private-search"},
            },
        },
    }
    large = json.dumps({"jsonrpc": "2.0", "id": 8, "result": {"items": ["x" * 600_000]}})
    reply = json.loads(
        bounded_stdio_response(large, request_payload=request, tool_catalog=READ_CATALOG)
    )
    repair = reply["result"]["structuredContent"]
    assert repair["tool_name"] == "action.list"
    assert repair["reason"] == "response_too_large"
    assert repair["execution_may_have_occurred"] is repair["auto_retry"] is False
    assert "private-search" not in str(repair)
    assert "provider_key" in repair["hint"] and "plugin_slug" in repair["hint"]
    assert "query" in repair["hint"] and "action.describe" in repair["hint"]
    assert "include_unavailable_integrations" in repair["hint"]
    assert "cursor" not in repair["hint"]


def test_oversized_error_preserves_safe_request_correlation_and_no_replay():
    request = {
        "jsonrpc": "2.0",
        "id": "request",
        "method": "tools/call",
        "params": {
            "name": "toolbox.call",
            "arguments": {
                "tool_name": "action.run",
                "arguments": {"intent_id": "intent-7", "run_id": 7},
            },
        },
    }
    original = json.dumps(
        {
            "jsonrpc": "2.0",
            "id": "request",
            "error": {"code": -1, "message": "x" * BRIDGE_MAX_RESPONSE_BYTES},
        }
    )
    result = json.loads(bounded_stdio_response(original, request_payload=request))["result"]
    assert result["isError"]
    assert result["structuredContent"]["correlation"] == {"intent_id": "intent-7", "run_id": 7}
    assert result["structuredContent"]["execution_may_have_occurred"]
    assert result["structuredContent"]["auto_retry"] is False


def test_oversized_reply_keeps_real_bridge_usable_without_replay(tmp_path, monkeypatch):
    monkeypatch.setenv("STACKOS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("STACKOS_STATE_DIR", str(tmp_path / "state"))
    settings = Settings()
    settings.ensure_dirs()
    settings.token_path.write_text("synthetic-fixture-token")
    calls = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append(request["method"])
            value = {"value": '😀\n\\"' * 100_000} if request["id"] == 2 else {"ok": True}
            result = {
                "content": [{"type": "text", "text": json.dumps(value)}],
                "structuredContent": value,
                "isError": False,
            }
            body = json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    # A fake daemon method counts side effects without involving a real project.
    requests = [
        {"jsonrpc": "2.0", "id": i, "method": method, "params": {}}
        for i, method in [(1, "ping"), (2, "fixture/mutate"), (3, "ping")]
    ]
    try:
        process = subprocess.Popen(
            [sys.executable, "-m", "stackos", "mcp-bridge", "--port", str(server.server_port)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=os.environ.copy(),
        )
        stdout, stderr = process.communicate(
            "".join(json.dumps(request) + "\n" for request in requests), timeout=20
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(2)
        if "process" in locals() and process.poll() is None:
            process.kill()
            process.communicate(timeout=5)
    assert process.returncode == 0, stderr
    lines = stdout.splitlines(keepends=True)
    assert len(lines) == 3
    assert all(len(line.encode()) <= 512 * 1024 for line in lines)
    replies = [json.loads(line) for line in lines]
    assert [reply["id"] for reply in replies] == [1, 2, 3]
    error = replies[1]["result"]["structuredContent"]
    assert replies[1]["result"]["isError"] is True
    assert error["reason"] == "response_too_large"
    assert error["execution_may_have_occurred"] is True
    assert error["auto_retry"] is False
    assert replies[2]["result"]["structuredContent"] == {"ok": True}
    assert calls == ["ping", "fixture/mutate", "ping"]


def test_oversized_preset_resolution_directs_to_individual_roles():
    request = {
        "jsonrpc": "2.0",
        "id": 9,
        "method": "tools/call",
        "params": {
            "name": "toolbox.call",
            "arguments": {
                "tool_name": "agentPreset.resolveForWorkflow",
                "arguments": {
                    "workflow_key": "engineering.tracked-delivery",
                    "response_mode": "raw",
                },
            },
        },
    }
    large = json.dumps(
        {"jsonrpc": "2.0", "id": 9, "result": {"data": "x" * BRIDGE_MAX_RESPONSE_BYTES}}
    )
    repair = json.loads(
        bounded_stdio_response(large, request_payload=request, tool_catalog=READ_CATALOG)
    )["result"]["structuredContent"]
    assert "compact" in repair["hint"]
    assert "agentPreset.describe" in repair["hint"] and "skillPreset.describe" in repair["hint"]
    assert not repair["execution_may_have_occurred"]
