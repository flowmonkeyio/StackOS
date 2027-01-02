"""Claude Code MCP lifecycle adapter."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from stackos import claude_mcp
from stackos.host_mcp.agent_execution import ManagedProcessControl, execute_json_agent, json_object
from stackos.host_mcp.bridge import (
    MCP_SERVER_NAME,
    is_stackos_bridge_command,
    resolve_bridge_command,
)
from stackos.host_mcp.discovery import subprocess_env_for_cli, unattended_env
from stackos.host_mcp.progress import MessagesStream
from stackos.host_mcp.result import (
    AgentRunResult,
    AgentSandbox,
    HostMcpResult,
    ModelObservation,
    looks_secretish,
    usage_snapshot,
)
from stackos.host_mcp.toml_config import read_mcp_config_ref

HOST_KEY = "claude-code"
SURFACE = "cli"


def run_agent(
    project_dir: Path,
    instructions: str,
    prompt: str,
    output_schema: dict[str, Any],
    *,
    sandbox: AgentSandbox = "workspace-write",
    model: str | None = None,
    model_reasoning_effort: str | None = None,
    provider: str | None = None,
    profile: str | None = None,
    resume_thread_id: str | None = None,
    process_control: ManagedProcessControl | None = None,
    on_session: Callable[[str], None] | None = None,
    on_usage: Callable[[dict[str, Any] | None], None] | None = None,
    on_model: Callable[[ModelObservation], None] | None = None,
    mcp_config_ref: dict[str, str] | None = None,
    mcp_route_identity: dict[str, str] | None = None,
    unattended: bool = False,
) -> AgentRunResult:
    cli = claude_mcp.resolve_claude_bin()
    if cli is None:
        return AgentRunResult(None, error="No Claude Code CLI was found by host discovery.")
    env = {**subprocess_env_for_cli(cli), "STACKOS_WORKSPACE_ROOT": str(project_dir.resolve())}
    publication_root = process_control.publication_root if process_control else None
    scoped = publication_root is not None and not unattended
    if unattended:
        if mcp_config_ref is not None or mcp_route_identity is not None:
            return AgentRunResult(None, error="An unattended run cannot have an MCP route.")
        env = unattended_env(env, project_dir)
    try:
        if publication_root is not None and publication_root.resolve() != project_dir.resolve():
            raise ValueError("Claude publication controls target another directory")
        if scoped:
            from stackos.host_mcp.service import task_mcp_route

            verified = task_mcp_route(HOST_KEY, project_dir, mcp_config_ref, profile=profile)
            if mcp_route_identity is not None and verified != mcp_route_identity:
                raise ValueError("Frozen Claude MCP route changed before native launch")
            mcp_route_identity = verified
        routed = (
            task_mcp_config(project_dir, mcp_config_ref)
            if mcp_config_ref is not None or mcp_route_identity is not None
            else None
        )
        if mcp_route_identity is not None:
            digest = hashlib.sha256(json.dumps(routed, sort_keys=True).encode()).hexdigest()
            if digest != mcp_route_identity.get("route_digest"):
                raise ValueError("Frozen Claude MCP route changed before native launch")
        if scoped:
            # Check the full frozen route before projecting it to the step's bridge.
            if routed is None or MCP_SERVER_NAME not in routed:
                raise ValueError("Claude requires the StackOS bridge for this worktree")
            routed = {MCP_SERVER_NAME: routed[MCP_SERVER_NAME]}
    except ValueError as exc:
        return AgentRunResult(None, error=str(exc))
    if model_reasoning_effort is not None:
        inherited = env.get("CLAUDE_CODE_EFFORT_LEVEL")
        if inherited is not None and inherited != model_reasoning_effort:
            return AgentRunResult(
                None,
                error="CLAUDE_CODE_EFFORT_LEVEL overrides the selected reasoning effort; "
                "remove it from the host environment or select the same level.",
            )
    command = [
        cli,
        "-p",
        "--output-format",
        "stream-json",
        "--verbose",
        "--json-schema",
        json.dumps(output_schema),
        "--append-system-prompt",
        instructions,
        # Rebuild the native default prompt with this invocation's selected role;
        # otherwise exact resume reuses the conversation's initial prompt text.
        "--system-prompt-snapshot",
        "off",
        "--permission-mode",
        "auto" if sandbox == "workspace-write" else "dontAsk",
    ]
    if sandbox == "read-only":
        command += ["--tools", "Read,Glob,Grep"]
    if scoped:
        command += ["--disallowedTools", "mcp__stackos__browser_*"]
    elif sandbox == "read-only" or unattended:
        command += ["--disallowedTools", "mcp__*"]
    if model is not None:
        command += ["--model", model]
    if model_reasoning_effort is not None:
        command += ["--effort", model_reasoning_effort]
    if resume_thread_id is not None:
        command += ["--resume", resume_thread_id]
    if mcp_config_ref is not None or unattended or scoped:
        servers = {"mcpServers": routed or {}}
        command += ["--mcp-config", json.dumps(servers), "--strict-mcp-config"]
    native_version = _native_version(cli, project_dir)

    def decode(stdout: str) -> AgentRunResult:
        return _agent_result(stdout, native_version=native_version)

    stream = MessagesStream(
        HOST_KEY, decode, on_session=on_session, on_usage=on_usage, on_model=on_model
    )
    return execute_json_agent(
        command,
        project_dir,
        prompt,
        output_schema,
        "Claude Code",
        lambda stdout: _decode_stream(stdout, decode),
        env,
        process_control=process_control,
        on_output_line=stream.feed
        if on_session is not None or on_usage is not None or on_model is not None
        else None,
    )


def _decode_stream(stdout: str, decode: Callable[[str], AgentRunResult]) -> AgentRunResult:
    """Correlate native quota and assistant errors within the validated session."""
    reset: int | None = None
    rate_limited = False

    def observe(event: dict[str, Any]) -> None:
        nonlocal reset, rate_limited
        kind = event.get("type")
        if kind == "rate_limit_event":
            info = event.get("rate_limit_info")
            reset = None
            if (
                isinstance(info, dict)
                and info.get("status") == "rejected"
                and not info.get("errorCode")
                and not info.get("isUsingOverage")
                and type(info.get("resetsAt")) is int
            ):
                reset = info["resetsAt"]
        elif kind in ("user", "assistant"):
            rate_limited = (
                kind == "assistant"
                and event.get("parent_tool_use_id") is None
                and event.get("error") == "rate_limit"
            )
            if not rate_limited:
                reset = None
        elif kind == "result" and (
            event.get("is_error") is not True
            or event.get("subtype") != "success"
            or event.get("permission_denials")
            or event.get("errors")
            or event.get("structured_output") is not None
        ):
            reset = None

    stream = MessagesStream(HOST_KEY, decode, on_session_event=observe)
    result = stream.decode_output(stdout)
    if stream.error or stream.terminal is None or not rate_limited or not result.error:
        return result
    return replace(result, quota_reset_at=reset)


def task_mcp_config(project_dir: Path, reference: dict[str, str] | None) -> dict[str, Any]:
    """Translate route leaves over Claude's existing effective stdio entries.

    Never write native configuration or move raw credentials into a per-call
    payload. Native environment references remain references.
    """
    from stackos.host_mcp.bridge import default_home
    from stackos.host_mcp.json_config import read_json_object

    routes = read_mcp_config_ref(reference)[1] if reference is not None else {MCP_SERVER_NAME: {}}
    loaded = read_json_object(default_home() / ".claude.json")
    project = read_json_object(project_dir / ".mcp.json")
    if not loaded.ok or not project.ok:
        raise ValueError("Cannot read Claude native MCP configuration safely")
    try:
        roots = {str(project_dir.resolve())}
        # Claude also uses the common repository's project settings for Git
        # worktrees. An explicit disabled server there remains disabled here.
        if (project_dir / ".git").exists():
            common = subprocess.run(
                ["git", "rev-parse", "--git-common-dir"],
                cwd=project_dir,
                capture_output=True,
                text=True,
                timeout=5,
                check=False,
            )
            if common.returncode != 0:
                raise ValueError("Cannot inspect Claude native repository routing")
            roots.add(str((project_dir / common.stdout.strip()).resolve().parent))
        projects = loaded.data.get("projects", {})
        if any(
            name in projects.get(root, {}).get("disabledMcpServers", [])
            for root in roots
            for name in routes
        ):
            raise ValueError("Required Claude MCP server is disabled in native project settings")
        local = loaded.data.get("projects", {}).get(str(project_dir), {}).get("mcpServers", {})
        servers = {
            **loaded.data.get("mcpServers", {}),
            **project.data.get("mcpServers", {}),
            **local,
        }
        result = {}
        for name, route in routes.items():
            entry = servers[name]
            if (
                not isinstance(entry, dict)
                or entry.get("type", "stdio") != "stdio"
                or not isinstance(entry.get("command"), str)
                or not entry["command"]
                or set(entry) - {"type", "command", "args", "cwd", "env"}
                or looks_secretish(entry)
            ):
                raise ValueError("Claude task routes require existing safe native stdio servers")
            result[name] = {**entry, **route}
            if "env" in route:
                result[name]["env"] = {**entry.get("env", {}), **route["env"]}
    except (OSError, subprocess.SubprocessError):
        raise ValueError("Cannot inspect Claude native project routing") from None
    except (KeyError, TypeError, AttributeError):
        raise ValueError("Claude task routes require existing safe native stdio servers") from None
    return result


def _native_version(cli: str, project_dir: Path, env: dict[str, str] | None = None) -> str | None:
    """Optional evidence from the selected executable; never an execution gate."""
    try:
        process = subprocess.run(
            [cli, "--version"],
            cwd=project_dir,
            env=subprocess_env_for_cli(cli) if env is None else env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError, UnicodeError):
        return None
    return process.stdout if process.returncode == 0 and isinstance(process.stdout, str) else None


def _agent_result(stdout: str, *, native_version: str | None = None) -> AgentRunResult:
    value = json_object(stdout)
    error = None
    if value.get("is_error") or str(value.get("subtype", "")).startswith("error"):
        error = str(value.get("errors") or value.get("result") or "Claude Code failed.")
    elif value.get("permission_denials"):
        error = "Claude Code denied required tool permissions."
    return AgentRunResult(
        0,
        thread_id=value.get("session_id"),
        result=value.get("structured_output"),
        error=error,
        usage=_agent_usage(value, native_version),
    )


def _agent_usage(value: dict[str, Any], native_version: str | None) -> dict[str, Any] | None:
    # Official cost-tracking contract: stable 2.1 releases before 277 report
    # per-call totals; 277+ restore session totals. Other versions are unproven.
    # The terminal JSON has no documented version field; trust only the probe.
    version = re.fullmatch(
        r"2\.1\.([0-9]{1,6})(?: \(Claude Code\))?", (native_version or "").strip()
    )
    if version is None:
        return None
    basis = "session" if int(version[1]) >= 277 else "invocation"
    # usage is narrower (main loop only); never mix it with modelUsage.
    models = value.get("modelUsage")
    if (
        not isinstance(models, dict)
        or not models
        or value.get("subtype") == "error_during_execution"
    ):
        return None
    inputs = outputs = 0
    cache_read = cache_write = 0
    reasoning: int | None = 0
    for row in models.values():
        if not isinstance(row, dict):
            return None
        counts: list[Any] = [
            row.get(k)
            for k in (
                "inputTokens",
                "cacheReadInputTokens",
                "cacheCreationInputTokens",
                "outputTokens",
            )
        ]
        if any(type(n) is not int or n < 0 for n in counts):
            return None
        inputs += sum(counts[:3])
        outputs += counts[3]
        cache_read += counts[1]
        cache_write += counts[2]
        # A partial model subtotal is not a full-scope reasoning measurement.
        thinking = row.get("thinkingTokens")
        if reasoning is not None and type(thinking) is int and 0 <= thinking <= counts[3]:
            reasoning += thinking
        else:
            reasoning = None
    # A versioned scope cannot reuse an older, unproven cumulative baseline.
    return usage_snapshot(
        "claude.model-usage.v2.1",
        basis,
        inputs,
        outputs,
        cache_read=cache_read,
        cache_write=cache_write,
        reasoning=reasoning,
    )


def inspect(home: Path, *, server_name: str = MCP_SERVER_NAME) -> HostMcpResult:
    result = claude_mcp.inspect(
        home=home,
        expected_command=resolve_bridge_command(runtime=HOST_KEY),
        server_name=server_name,
    )
    return _convert(result)


def register(home: Path, *, server_name: str = MCP_SERVER_NAME) -> HostMcpResult:
    result = claude_mcp.register(
        home=home,
        bridge_command=resolve_bridge_command(runtime=HOST_KEY),
        server_name=server_name,
    )
    return _convert(result)


def remove(home: Path, *, server_name: str = MCP_SERVER_NAME) -> HostMcpResult:
    result = claude_mcp.remove(home=home, server_name=server_name)
    return _convert(result)


def _convert(result: claude_mcp.ClaudeMcpResult) -> HostMcpResult:
    absent = result.status == "claude_absent"
    ok = result.ok
    blocking = not ok and not absent
    status = {
        "healthy": "registered_current",
        "registered": "registered",
        "removed": "removed",
        "claude_absent": "absent",
        "unsupported_cli": "unsupported_host_version",
        "missing": "available_unregistered",
        "stale": "registered_stale",
        "unsafe": "registered_unsafe",
        "registration_failed": "register_failed",
        "token_missing": "token_missing",
    }.get(result.status, "register_failed")
    selected = result.status in {"healthy", "registered", "stale", "unsafe"}
    managed = result.status in {"healthy", "registered"} or (
        result.status == "stale" and is_stackos_bridge_command(result.command)
    )
    if result.status == "unsafe":
        managed = False
    elif result.status == "stale" and not managed:
        status = "registered_unsafe" if looks_secretish(result.command) else "registered_unmanaged"
    return HostMcpResult(
        host_key=HOST_KEY,
        surface=SURFACE,
        status=status,  # type: ignore[arg-type]
        message=result.message,
        ok=ok,
        available=not absent,
        advisory=absent,
        blocking=blocking,
        command=list(result.command),
        repair=result.repair,
        warnings=[warning for warning in [result.legacy_json_error] if warning],
        selected=selected,
        managed=managed,
        _cli=(result.claude_bin, None) if result.claude_bin else None,
    )
