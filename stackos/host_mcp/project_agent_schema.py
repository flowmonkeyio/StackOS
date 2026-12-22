"""Pure Pydantic contracts for project-native Codex agent definitions."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from stackos.host_mcp.adapters.codex_definition import (
    NATIVE_REASONING_EFFORTS,
    AgentFields,
)

MAX_SOURCE_BYTES = 1024 * 1024
MAX_SOURCES = 1000
MAX_SOURCE_PATH_LENGTH = 1000


class AgentSourceRef(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    host_key: Literal["codex"] = "codex"
    native_name: str = Field(min_length=1, max_length=160)
    source_path: str = Field(min_length=1, max_length=MAX_SOURCE_PATH_LENGTH)


class AgentDefinition(BaseModel):
    project_id: int | None = None
    project_dir: str
    source_ref: AgentSourceRef
    digest: str | None = None
    fields: AgentFields | None = None
    native_settings: dict[str, Any] = Field(default_factory=dict)
    native_reasoning_efforts: list[str] = Field(
        default_factory=lambda: list(NATIVE_REASONING_EFFORTS)
    )
    inherited_fields: list[str] = Field(default_factory=list)
    unsupported_fields: list[str] = Field(default_factory=list)
    registration_keys: list[str] = Field(default_factory=list)
    registration_digest: str | None = None
    capabilities: dict[str, bool] = Field(default_factory=dict)
    diagnostics: list[dict[str, Any]] = Field(default_factory=list)


class AgentList(BaseModel):
    project_id: int | None = None
    project_dir: str
    host_key: Literal["codex"] = "codex"
    items: list[AgentDefinition] = Field(default_factory=list)
    native_reasoning_efforts: list[str] = Field(
        default_factory=lambda: list(NATIVE_REASONING_EFFORTS)
    )
    registration_digest: str | None = None
    diagnostics: list[dict[str, Any]] = Field(default_factory=list)


class ProjectAgentError(Exception):
    def __init__(self, code: str, *, source_ref: AgentSourceRef | None = None, **details: Any):
        super().__init__(code)
        self.data = {
            "code": code,
            "repair": {
                "stale_source": "Refresh the definition and reconcile the draft before saving.",
                "referenced_identity": "Reassign saved references before changing the native name.",
                "ambiguous_identity": "Give each source a unique native name before selecting it.",
                "outside_root": "Choose a regular project source without symlinks or traversal.",
                "unsupported_setting": "Use supported fields and reduction-only restrictions.",
                "missing_scope": "Choose an accessible folder bound to this project.",
                "write_failed": "Refresh before retrying; the save was not confirmed.",
            }.get(
                code, "Repair the indicated project source and refresh; no substitute was selected."
            ),
            **details,
        }
        if source_ref:
            self.data["source_ref"] = source_ref.model_dump()


__all__ = [
    "MAX_SOURCES",
    "MAX_SOURCE_BYTES",
    "MAX_SOURCE_PATH_LENGTH",
    "AgentDefinition",
    "AgentList",
    "AgentSourceRef",
    "ProjectAgentError",
]
