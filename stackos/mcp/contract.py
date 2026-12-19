"""MCP tool input/output contract — base classes and verb-prefix logic.

``MCPInput`` rejects extra fields so a typo in a tool argument surfaces as
a validation error (-32602). At registration,
``stackos.mcp.tool_registry.assert_envelope_discipline`` requires each
mutating tool to declare ``WriteEnvelope[...]`` as its output.

The operation's explicit ``mutating`` setting takes precedence.
``verb_is_mutating`` supplies a default when no setting is given.
"""

from __future__ import annotations

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

T = TypeVar("T")


# ---------------------------------------------------------------------------
# Mutating-verb defaults.
# ---------------------------------------------------------------------------


# See ``verb_is_mutating`` for read-only exceptions and CamelCase boundaries.
MUTATING_VERBS: frozenset[str] = frozenset(
    {
        # CRUD verbs.
        "create",
        "update",
        "set",
        "mark",
        "add",
        "remove",
        "revoke",
        "upsert",
        "toggle",
        "approve",
        "reject",
        "pause",
        "resume",
        "cancel",
        "apply",
        "dismiss",
        "enable",
        "disable",
        "save",
        "send",
        "reply",
        "forward",
        "react",
        "respond",
        "continuePrivately",
        "patch",
        "pick",
        "connect",
        "bootstrap",
        # Bulk verbs.
        "bulkCreate",
        "bulkUpdate",
        "bulkApply",
        "bulkUpdateStatus",
        "bulkSet",
        "bulkRecord",
        # Lifecycle / orchestration verbs.
        "run",
        "claim",
        "prepareRunPlan",
        "release",
        "link",
        "complete",
        "ignore",
        "snapshot",
        "ingest",
        "bulkIngest",
        "test",
        "validate",
        "abort",
        "fork",
        "claimStep",
        "execute",
        "recordStepCall",
        "recordStep",
        "record",
        "rotate",
        "refresh",
        "reapStale",
        "rollup",
        "repair",
        "delete",
        "start",
        "finish",
        "heartbeat",
        "insertStep",
        "suggest",
        "diff",
    }
)

# Read prefixes — kept here so unit tests can assert they are *not*
# classified as mutating. The registration check uses ``MUTATING_VERBS``
# only; this set is documentation + test harness fuel.
READ_VERBS: frozenset[str] = frozenset(
    {
        "get",
        "list",
        "query",
        "score",
        "cost",
        "enums",
        "listVariants",
        "listVersions",
        "children",
        "status",
        "preview",
        "queryProject",
        "queryAll",
        "getReport",
        "lookup",
        "fetch",
    }
)

READ_ONLY_TOOL_NAMES: frozenset[str] = frozenset(
    {
        # D06 template validation is pure schema checking; it saves no state.
        # D07 run-plan validation is also pure schema/template resolution.
        # Action validation is schema/connector validation only; execution is
        # the separate mutating action.execute path.
        "action.validate",
        "runPlan.validate",
        "tracker.execute",
        "workflowExtension.validate",
        "workflowTemplate.validate",
    }
)


def verb_is_mutating(name: str) -> bool:
    """Return ``True`` if a tool name's verb component is mutating.

    Tool names are dotted: ``namespace.verb`` (e.g. ``resource.upsert``).
    The verb after the last dot is matched against
    ``MUTATING_VERBS``. Names without a dot are treated as bare verbs so
    test fixtures can stress the helper without inventing namespaces.
    """
    if name in READ_ONLY_TOOL_NAMES:
        return False
    verb = name.rsplit(".", 1)[-1]
    if verb in MUTATING_VERBS:
        return True
    # CamelCase verbs inherit the base mutating prefix. Require an uppercase
    # boundary so read-ish verbs stay controlled by the explicit read registry.
    return any(
        verb.startswith(prefix) and len(verb) > len(prefix) and verb[len(prefix)].isupper()
        for prefix in MUTATING_VERBS
        if prefix.islower()
    )


# ---------------------------------------------------------------------------
# Pydantic base classes.
# ---------------------------------------------------------------------------


class MCPInput(BaseModel):
    """Common base for every tool's input schema.

    Input models reject undeclared fields by default. Each operation
    that accepts project scope declares ``project_id`` on its own model
    so global tools can omit it.
    """

    model_config = ConfigDict(extra="forbid")

    # These optional fields are shared across operations.
    idempotency_key: str | None = None
    """24h dedup token for mutating tools."""

    run_token: str | None = None
    """Active-run correlation token returned by ``run.start`` or ``runPlan.start``.

    The server resolves it via ``permissions.resolve_run_token`` to enforce
    the tool-grant matrix and link audit rows to the right ``runs.id``.
    """

    expected_etag: str | None = None
    """Optimistic-concurrency token for mutating tools that support it."""

    response_mode: Literal["compact", "raw", "ack", "standard", "verbose"] | None = Field(
        default=None,
        description=(
            "Agent response shape. compact returns next-call-sufficient refs, raw returns "
            "the full redacted payload, and ack returns a minimal success envelope for "
            "safe internal writes. standard aliases raw; verbose aliases raw with any "
            "operation-specific diagnostics."
        ),
    )
    """Optional response-shaping hint. Errors always return structured repair context."""


class MCPOutput(BaseModel):
    """Common base for read-tool outputs.

    Bare data — no envelope. Pydantic ``model_config`` is left default so
    each output model can pick its own field semantics.
    """


class WriteEnvelope(BaseModel, Generic[T]):  # noqa: UP046 — explicit Generic for SDK schema gen
    """Mutating-tool result with the fields of ``stackos.repositories.base.Envelope``."""

    data: T
    run_id: int | None = None
    project_id: int | None = None


__all__ = [
    "MUTATING_VERBS",
    "READ_ONLY_TOOL_NAMES",
    "READ_VERBS",
    "MCPInput",
    "MCPOutput",
    "WriteEnvelope",
    "verb_is_mutating",
]
