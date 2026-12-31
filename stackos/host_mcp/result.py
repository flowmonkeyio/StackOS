"""Shared host MCP registration result contracts."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any, Literal, NotRequired, TypedDict

AgentSandbox = Literal["read-only", "workspace-write", "normal"]
ModelObservationSource = Literal[
    "codex.turn_context", "claude.messages", "grok.messages", "hermes.usage-file.v0.23.3"
]


class ModelObservation(TypedDict):
    """Native evidence for one invocation, separate from requested launch.model.

    Ambiguous evidence never permits selection fallback or allocation of mixed
    totals. Absence permits selection-only attribution, without claiming native
    observation. Unsupported hosts leave this absent.
    """

    status: Literal["observed", "ambiguous"]
    model: str | None
    source: ModelObservationSource
    session_id: str
    provider: NotRequired[str]


class NativeDiagnostic(TypedDict):
    """Bounded host observations, not agent output or invocation failure."""

    code: Literal["tool_permission_denied", "permission_notice"]
    source: Literal["antigravity.tool", "antigravity.stderr"]
    count: int


def normalize_native_diagnostics(value: Any) -> list[NativeDiagnostic]:
    """Retain only known machine-authored codes and capped observation counts.

    Never copy native messages, commands, paths or arbitrary metadata into receipts.
    Duplicate observations aggregate into at most one entry per known code/source.
    """
    if not isinstance(value, (list, tuple)):
        return []
    sources: dict[
        Literal["tool_permission_denied", "permission_notice"],
        Literal["antigravity.tool", "antigravity.stderr"],
    ] = {
        "tool_permission_denied": "antigravity.tool",
        "permission_notice": "antigravity.stderr",
    }
    counts: dict[str, int] = {}
    for item in value[:32]:
        if not isinstance(item, dict):
            continue
        code, source, count = item.get("code"), item.get("source"), item.get("count")
        if (
            not isinstance(code, str)
            or code not in sources
            or source != sources[code]
            or type(count) is not int
            or count <= 0
        ):
            continue
        counts[code] = min(1_000_000, counts.get(code, 0) + count)
    return [
        {"code": code, "source": source, "count": counts[code]}
        for code, source in sources.items()
        if code in counts
    ]


def normalize_model_observation(
    value: Any, *, session_id: str | None, host_key: str | None
) -> ModelObservation | None:
    """Allowlist structured evidence only; a requested model cannot supply it."""
    sources: dict[str, ModelObservationSource] = {
        "codex": "codex.turn_context",
        "claude-code": "claude.messages",
        "grok": "grok.messages",
        "hermes": "hermes.usage-file.v0.23.3",
    }
    if (
        not isinstance(value, dict)
        or host_key not in sources
        or not session_id
        or value.get("session_id") != session_id
        or value.get("source") != sources[host_key]
        or value.get("status") not in ("observed", "ambiguous")
    ):
        return None
    model = value.get("model")
    if value["status"] == "observed":
        if (
            not isinstance(model, str)
            or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}", model) is None
            or looks_secretish(model)
        ):
            return None
    elif model is not None:
        return None
    observation: ModelObservation = {
        "status": value["status"],
        "model": model,
        "source": sources[host_key],
        "session_id": session_id,
    }
    if host_key == "hermes":
        provider = value.get("provider")
        if (
            isinstance(provider, str)
            and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/@+\-]{0,199}", provider)
            and not looks_secretish(provider)
        ):
            observation["provider"] = provider
    return observation


@dataclass(frozen=True)
class AgentRunResult:
    """One host process result; the caller interprets the agent's decision."""

    exit_code: int | None
    thread_id: str | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    usage: dict[str, Any] | None = None
    model_observation: ModelObservation | None = None
    diagnostics: list[NativeDiagnostic] = field(default_factory=list)
    # Unvalidated stdout for in-process evidence checks. Receipts never store it.
    raw_text: str | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "diagnostics", normalize_native_diagnostics(self.diagnostics))

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and self.error is None and self.result is not None


def validate_agent_result(
    result: AgentRunResult, schema: dict[str, Any], host: str
) -> AgentRunResult:
    """All native adapters enforce the same caller-supplied result contract."""
    if result.result is None and (result.error is not None or result.exit_code != 0):
        return result
    from jsonschema import ValidationError, validate

    try:
        validate(result.result, schema)
    except ValidationError as exc:
        detail = f"Invalid {host} result: {exc}"
        return replace(
            result, result=None, error=f"{result.error}\n{detail}" if result.error else detail
        )
    return result


def usage_snapshot(
    scope: Any,
    basis: Any,
    input_count: Any,
    output_count: Any,
    total: Any = None,
    *,
    cache_read: Any = None,
    cache_write: Any = None,
    reasoning: Any = None,
) -> dict[str, Any] | None:
    """Safe native counters, independent of the agent-authored result contract."""
    if not isinstance(basis, str) or basis not in {"invocation", "session"}:
        return None
    if not isinstance(scope, str) or not scope:
        return None
    if any(type(n) is not int or n < 0 for n in (input_count, output_count)):
        return None
    if total is None:
        total = input_count + output_count
    if type(total) is not int or total != input_count + output_count:
        return None
    # Details are subsets, independently available from the valid parent counts.
    details = {"cache_read": cache_read, "cache_write": cache_write, "reasoning": reasoning}
    for key, count in details.items():
        parent = output_count if key == "reasoning" else input_count
        if type(count) is not int or not 0 <= count <= parent:
            details[key] = None
    if (
        details["cache_read"] is not None
        and details["cache_write"] is not None
        and details["cache_read"] + details["cache_write"] > input_count
    ):
        details["cache_read"] = details["cache_write"] = None
    return {
        "unit": "tokens",
        "scope": scope,
        "basis": basis,
        "snapshot": {"input": input_count, "output": output_count, "total": total, **details},
    }


def normalize_usage(
    usage: Any, *, session_id: str | None, resumed: bool, previous: Any = None
) -> dict[str, Any]:
    """Measure one invocation; cumulative counters require a compatible baseline.

    Only measured is additive. A missing legacy baseline still retains a usable
    snapshot for the next same-session delta. Never bridge an unobserved call.
    """
    unavailable = {"status": "unavailable", "reason": "missing_or_unsupported", "measured": None}
    if not isinstance(usage, dict):
        return unavailable
    snapshot = usage.get("snapshot")
    if not isinstance(snapshot, dict) or type(snapshot.get("total")) is not int:
        return {**unavailable, "reason": "malformed"}
    safe = usage_snapshot(
        usage.get("scope"),
        usage.get("basis"),
        snapshot.get("input"),
        snapshot.get("output"),
        snapshot.get("total"),
        cache_read=snapshot.get("cache_read"),
        cache_write=snapshot.get("cache_write"),
        reasoning=snapshot.get("reasoning"),
    )
    if safe is None or usage.get("unit") != "tokens":
        return {**unavailable, "reason": "malformed"}
    measured = safe["snapshot"].copy()
    reason = None
    if safe["basis"] == "session":
        if not isinstance(session_id, str) or not session_id.strip():
            reason = "missing_session"
        elif resumed:
            if not isinstance(previous, dict) or any(
                previous.get(key) != value
                for key, value in {
                    **{k: safe[k] for k in ("unit", "basis", "scope")},
                    "session_id": session_id,
                }.items()
            ):
                reason = "missing_baseline"
            else:
                baseline = previous.get("snapshot")
                if not isinstance(baseline, dict) or any(
                    type(baseline.get(k)) is not int or baseline[k] < 0
                    for k in ("input", "output", "total")
                ):
                    reason = "missing_baseline"
                else:
                    prior = usage_snapshot(
                        safe["scope"],
                        safe["basis"],
                        baseline["input"],
                        baseline["output"],
                        baseline["total"],
                        cache_read=baseline.get("cache_read"),
                        cache_write=baseline.get("cache_write"),
                        reasoning=baseline.get("reasoning"),
                    )
                    if prior is None:
                        reason = "invalid_delta"
                    else:
                        counts = {
                            k: n - prior["snapshot"][k]
                            if n is not None and prior["snapshot"][k] is not None
                            else None
                            for k, n in measured.items()
                        }
                        delta = usage_snapshot(
                            safe["scope"],
                            safe["basis"],
                            counts["input"],
                            counts["output"],
                            counts["total"],
                            cache_read=counts["cache_read"],
                            cache_write=counts["cache_write"],
                            reasoning=counts["reasoning"],
                        )
                        if delta is None:
                            reason = "invalid_delta"
                        else:
                            measured = delta["snapshot"]
    return {
        **safe,
        "session_id": session_id,
        "status": "unavailable" if reason else "measured",
        "reason": reason,
        "measured": None if reason else measured,
    }


@dataclass(frozen=True)
class AgentCapabilities:
    """Native execution facts attached to the existing host registry."""

    sandboxes: tuple[AgentSandbox, ...] = ()
    review_sandbox: AgentSandbox | None = None
    models: tuple[str, ...] = ()
    recommended_model: str | None = None
    # Only verified model/effort pairs. Unknown/custom/native-default models
    # retain native reasoning rather than guessing their capabilities. Existing
    # Codex source settings have a separate native syntax contract; this map
    # constrains new explicit selections, not legacy source-file parsing.
    reasoning_efforts: dict[str, tuple[str, ...]] = field(default_factory=dict)
    custom_models: bool = False
    provider_selection: bool = False
    profile_selection: bool = False
    requires_provider_model: bool = False
    # CLI availability alone does not establish ownership of accepted native work.
    managed_execution: bool = False
    mcp_routing: Literal["unsupported", "per-call", "workspace", "profile"] = "unsupported"
    # Raw fork syntax does not prove safe replacement of inherited role authority.
    preparation_context_reuse: Literal["unsupported"] = "unsupported"
    auth_status_command: tuple[str, ...] = ()
    notes: str = "Headless agent execution is unsupported."
    sources: tuple[str, ...] = ()
    checked_on: str = "2026-11-05"
    runnable: Literal["available", "unavailable", "unknown", "unsupported"] = "unknown"
    cli_version: str | None = None
    catalog_source: Literal["packaged", "native"] = "packaged"
    probe_status: Literal["not_checked", "observed", "failed", "stale"] = "not_checked"
    runtime_checked_at: str | None = None


HostMcpStatus = Literal[
    "absent",
    "available_unregistered",
    "registered_current",
    "registered",
    "registered_stale",
    "registered_unsafe",
    "registered_unmanaged",
    "shadowed",
    "unsupported_host_version",
    "config_unreadable",
    "register_failed",
    "remove_failed",
    "removed",
    "restart_required",
    "token_missing",
]

HostMcpConnectionState = Literal[
    "connected",
    "available",
    "repair_needed",
    "review_required",
    "update_required",
    "restart_required",
    "unavailable",
    "error",
]

HostMcpSetupPolicy = Literal["automatic", "explicit"]


@dataclass(frozen=True)
class HostMcpResult:
    host_key: str
    surface: str
    status: HostMcpStatus
    message: str
    ok: bool
    available: bool
    advisory: bool = False
    blocking: bool = False
    needs_restart: bool = False
    command: list[str] = field(default_factory=list)
    config_path: str | None = None
    repair: str | None = None
    warnings: list[str] = field(default_factory=list)
    display_name: str | None = None
    connection_state: HostMcpConnectionState | None = None
    status_label: str | None = None
    selected: bool | None = None
    managed: bool | None = None
    repairable: bool = False
    setup_policy: HostMcpSetupPolicy | None = None
    target: dict[str, str] | None = None
    targets: list[dict[str, str]] = field(default_factory=list)
    agent_execution: dict[str, Any] = field(default_factory=dict)
    # Resolved executable and any version already checked by this inspection.
    # Private facts are never retained across refreshes or exposed by to_info.
    _cli: tuple[str, str | None] | None = field(default=None, repr=False, compare=False)
    # Refresh-local witness; deliberately excluded from public to_info output.
    _execution_basis: tuple[str, tuple[int, ...]] | None = field(
        default=None, repr=False, compare=False
    )

    def to_info(self) -> dict[str, object]:
        return {
            "host_key": self.host_key,
            "agent_execution": self.agent_execution,
            "surface": self.surface,
            "status": self.status,
            "message": self.message,
            "ok": self.ok,
            "available": self.available,
            "advisory": self.advisory,
            "blocking": self.blocking,
            "needs_restart": self.needs_restart,
            "command": redact_command(self.command),
            "config_path": self.config_path,
            "repair": self.repair,
            "warnings": self.warnings,
            "display_name": self.display_name or self.host_key,
            "connection_state": self.connection_state,
            "status_label": self.status_label,
            "selected": bool(self.selected),
            "managed": bool(self.managed),
            "repairable": self.repairable,
            "setup_policy": self.setup_policy,
            "target": self.target,
            "targets": self.targets,
        }


def looks_secretish(value: object) -> bool:
    lowered = str(value).lower()
    return any(
        token in lowered
        for token in (
            "token",
            "secret",
            "password",
            "authorization",
            "bearer ",
            "api_key",
            "apikey",
            "access_key",
        )
    )


def redact_command(command: list[str]) -> list[str]:
    if looks_secretish(command):
        return ["<redacted: secret-like MCP command>"]
    return command
