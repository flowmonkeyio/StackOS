"""MCP tool registration and compatibility re-exports for ``workspaces`` operations."""

from __future__ import annotations

from stackos.mcp.server import ToolRegistry
from stackos.operations.handlers.workspaces import (
    WorkspaceBootstrapInput,
    WorkspaceConnectInput,
    WorkspaceListBindingsInput,
    WorkspaceResolveInput,
    WorkspaceStartSessionInput,
    WorkspaceUpdateProfileInput,
    _loopback_base_url,
    _ui_health,
    _ui_urls,
    _with_candidate_urls,
    _with_ui_context,
    _with_workspace_candidate_urls,
    _workspace_bootstrap,
    _workspace_connect,
    _workspace_list_bindings,
    _workspace_resolve,
    _workspace_start_session,
    _workspace_update_profile,
)


def register(registry: ToolRegistry) -> None:
    from stackos.operations.adapters.mcp import register_mcp_operation_names

    register_mcp_operation_names(
        registry,
        (
            "workspace.resolve",
            "workspace.connect",
            "workspace.bootstrap",
            "workspace.listBindings",
            "workspace.updateProfile",
            "workspace.startSession",
        ),
    )


__all__ = [
    "WorkspaceBootstrapInput",
    "WorkspaceConnectInput",
    "WorkspaceListBindingsInput",
    "WorkspaceResolveInput",
    "WorkspaceStartSessionInput",
    "WorkspaceUpdateProfileInput",
    "_loopback_base_url",
    "_ui_health",
    "_ui_urls",
    "_with_candidate_urls",
    "_with_ui_context",
    "_with_workspace_candidate_urls",
    "_workspace_bootstrap",
    "_workspace_connect",
    "_workspace_list_bindings",
    "_workspace_resolve",
    "_workspace_start_session",
    "_workspace_update_profile",
    "register",
]
