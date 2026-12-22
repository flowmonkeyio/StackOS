"""Pure Pydantic output contracts for workspace bindings and agent sessions."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from stackos.repositories.projects import ProjectOut


class WorkspaceBindingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    repo_fingerprint: str
    git_remote_url: str | None
    normalized_repo_name: str | None
    last_known_root: str | None
    framework: str | None
    content_model_json: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime
    last_seen_at: datetime | None
    binding_kind: str = "directory"
    workspace_alias: str | None = None


class NamedWorkspaceCandidateOut(BaseModel):
    workspace_alias: str
    binding_id: int
    project_id: int
    project_slug: str
    project_name: str
    ui_paths: dict[str, str]
    ui_urls: dict[str, str] = Field(default_factory=dict)


class WorkspaceProjectCandidateOut(BaseModel):
    id: int
    slug: str
    name: str
    domain: str
    is_active: bool
    ui_paths: dict[str, str]
    ui_urls: dict[str, str] = Field(default_factory=dict)


class AgentSessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int | None
    workspace_binding_id: int | None
    runtime: str
    cwd: str | None
    repo_fingerprint: str | None
    git_remote_url: str | None
    thread_id: str | None
    client_session_id: str | None
    created_at: datetime
    last_seen_at: datetime
    needs_connect: bool = False
    auto_bootstrap: bool = False
    global_session: bool = False
    inbox_unread_count: int | None = None
    project_setup: dict[str, Any] | None = None
    project_was_created: bool | None = None
    binding_was_created: bool | None = None
    candidate_workspaces: list[NamedWorkspaceCandidateOut] = Field(default_factory=list)
    candidate_projects: list[WorkspaceProjectCandidateOut] = Field(default_factory=list)
    repo_hints: dict[str, Any] = Field(default_factory=dict)
    ui_paths: dict[str, str] = Field(default_factory=dict)
    ui_urls: dict[str, str] = Field(default_factory=dict)
    ui_health: dict[str, Any] = Field(default_factory=dict)
    setup_state: dict[str, Any] = Field(default_factory=dict)
    next_step: dict[str, Any] | None = None


class WorkspaceResolutionOut(BaseModel):
    """Result returned when a bridge asks which project owns a workspace."""

    binding: WorkspaceBindingOut | None
    project_id: int | None
    needs_connect: bool
    candidate_workspaces: list[NamedWorkspaceCandidateOut] = Field(default_factory=list)
    candidate_projects: list[WorkspaceProjectCandidateOut] = Field(default_factory=list)
    repo_hints: dict[str, Any] = Field(default_factory=dict)
    ui_paths: dict[str, str] = Field(default_factory=dict)
    ui_urls: dict[str, str] = Field(default_factory=dict)
    ui_health: dict[str, Any] = Field(default_factory=dict)
    setup_state: dict[str, Any] = Field(default_factory=dict)
    next_step: dict[str, Any] | None = None


class WorkspaceBootstrapOut(BaseModel):
    """Explicit bootstrap result for ensuring one project per workspace root."""

    project_id: int
    project: ProjectOut
    binding: WorkspaceBindingOut
    project_was_created: bool
    binding_was_created: bool
    needs_connect: bool = False
    repo_hints: dict[str, Any] = Field(default_factory=dict)
    ui_paths: dict[str, str] = Field(default_factory=dict)
    ui_urls: dict[str, str] = Field(default_factory=dict)
    ui_health: dict[str, Any] = Field(default_factory=dict)
    setup_state: dict[str, Any] = Field(default_factory=dict)
    next_step: dict[str, Any] | None = None


__all__ = [
    "AgentSessionOut",
    "NamedWorkspaceCandidateOut",
    "WorkspaceBindingOut",
    "WorkspaceBootstrapOut",
    "WorkspaceProjectCandidateOut",
    "WorkspaceResolutionOut",
]
