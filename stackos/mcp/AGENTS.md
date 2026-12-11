# MCP Agent Notes

Read with the [root guide](../../AGENTS.md),
[operations ownership notes](../operations/AGENTS.md),
[architecture](../../docs/architecture.md),
[operations contract](../../docs/operations.md), and
[bridge failure diagnostics](../../docs/bridge-failure-diagnostics.md).

## Responsibility & Ownership Map

`stackos/mcp/` is the MCP transport, permission, and stdio-bridge adapter over
StackOS operations:

- [`server.py`](server.py) mounts the Streamable HTTP MCP transport at `/mcp`
  and wires `ToolRegistry` and `MCPDispatcher`.
- [`dispatcher.py`](dispatcher.py) adapts MCP `tools/call` envelopes into
  `OperationDispatcher`, preserving structured error payloads and `ExecutionContext`.
- [`permissions.py`](permissions.py) enforces run-plan step grants, admin-only
  boundaries, and operation scope checks (`check_call_grant`).
- [`context.py`](context.py), [`contract.py`](contract.py),
  [`errors.py`](errors.py), [`streaming.py`](streaming.py), and
  [`tool_registry.py`](tool_registry.py) define `MCPContext`, `MCPInput`,
  `WriteEnvelope`, envelope invariants, and progress emission.
- [`bridge/`](bridge/) owns the local stdio `mcp-bridge` process exposed to host
  clients (`workspace.startSession`, `workspace.resolve`, browser lifecycle tools,
  `toolbox.describe`, `toolbox.call`), workspace binding, project-id injection,
  file upload/download handoff, and compact response shaping.
- [`tools/`](tools/) registers daemon-side MCP tool surfaces generated from
  `OperationSpec` definitions.

## Invariants & Non-Goals

- MCP is an adapter, not a separate policy brain. Register callable behavior once
  as an `OperationSpec` and expose it through MCP from that contract.
- The agent-facing bridge exposes only generic StackOS primitives and the scoped
  toolbox (`toolbox.describe` / `toolbox.call`); provider actions always route
  through `action.run` or granted `action.execute`.
- Workspace bindings are immutable once established in a session; global startup
  (`global_session=true`) creates no default project and requires explicit
  `project_id` on every project-scoped call.
- Never place daemon tokens, provider secrets, or raw auth files into tool
  arguments, prompts, or bridge diagnostics.

## Focused Verification

- [`tests/unit/test_mcp_bridge.py`](../../tests/unit/test_mcp_bridge.py)
- [`tests/unit/test_mcp_permissions.py`](../../tests/unit/test_mcp_permissions.py)
- [`tests/unit/test_mcp_contract.py`](../../tests/unit/test_mcp_contract.py)
- [`tests/integration/test_mcp/test_mcp_ownership.py`](../../tests/integration/test_mcp/test_mcp_ownership.py)
- [`tests/integration/test_mcp/test_mcp_tool_grants.py`](../../tests/integration/test_mcp/test_mcp_tool_grants.py)
