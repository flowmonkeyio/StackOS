# Host MCP & Agent Execution Agent Notes

Read with the [root guide](../../AGENTS.md),
[setup contract](../../docs/setup.md),
[upgrade contract](../../docs/upgrade.md),
[task delivery ownership notes](../delivery/AGENTS.md), and
[local runtime ownership notes](../local_runtime/AGENTS.md).

## Responsibility & Ownership Map

`stackos/host_mcp/` is the single lifecycle surface for external host MCP
registration, native host account switching/enrollment, subscription quota
probes, and managed native agent execution:

- [`service.py`](service.py) owns host inspection/registration/repair/removal,
  active invocation registry (`ActiveInvocation`, `AgentExecutionScope`),
  managed agent execution orchestration (`run_agent`, cancellation/retirement),
  and aggregated host capability/subscription status.
- [`adapters/`](adapters/) owns per-host registration, account, and execution
  adapters (`codex`, `claude_code`, `claude_desktop`, `antigravity`, `grok`,
  `hermes`, plus retired cleanup).
- [`agent_execution.py`](agent_execution.py) owns `ManagedProcessControl` and
  `managed_launch_lock` for safe process-group launch and cancellation.
- [`bridge.py`](bridge.py), [`discovery.py`](discovery.py),
  [`json_config.py`](json_config.py), [`toml_config.py`](toml_config.py), and
  [`restart_state.py`](restart_state.py) own stdio `mcp-bridge` command matching,
  CLI discovery, atomic config patching, and restart detection.
- [`accounts.py`](accounts.py) and `adapters/*_accounts.py` own native host
  account adoption, selection, and enrollment cleanup.
- [`project_agents.py`](project_agents.py), [`progress.py`](progress.py),
  [`result.py`](result.py), and `subscription_*.py` own project-local agent
  resolution, native token/progress counters, normalized `AgentRunResult` /
  `ModelObservation` contracts, and read-only subscription quota probes.

## Invariants & Non-Goals

- All supported hosts (Codex CLI, Claude Code, Claude Desktop, Antigravity,
  Grok, Hermes) must go through the shared service/adapters and result contract;
  never add host-specific install logic that bypasses `stackos.host_mcp`.
- Saved MCP commands must invoke the local stdio `mcp-bridge` with the host's
  `--runtime` flag and preserve non-default host/port/data-dir/state-dir flags;
  stale paths must be repaired rather than reported healthy.
- Lock ordering with task delivery is fixed: `managed_launch_lock` ->
  `InvocationExchange._lock`; never acquire `managed_launch_lock` inside
  `InvocationExchange._lock`.
- Never log or persist native OAuth tokens, API keys, or raw credential files
  outside host-managed storage; unsupported host/model selections fail closed
  without silent fallback.

## Focused Verification

- [`tests/unit/test_host_mcp.py`](../../tests/unit/test_host_mcp.py)
- [`tests/unit/test_host_agent_execution.py`](../../tests/unit/test_host_agent_execution.py)
- [`tests/unit/test_host_agent_cancellation.py`](../../tests/unit/test_host_agent_cancellation.py)
- [`tests/unit/test_host_account_switch.py`](../../tests/unit/test_host_account_switch.py)
- [`tests/unit/test_project_agents.py`](../../tests/unit/test_project_agents.py)
