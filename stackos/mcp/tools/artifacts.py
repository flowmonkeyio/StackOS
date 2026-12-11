"""MCP tool registration and compatibility re-exports for ``artifacts`` operations."""

from __future__ import annotations

from stackos.artifacts.json_path import select_json_path
from stackos.mcp.server import ToolRegistry
from stackos.operations.handlers.artifacts import (
    ArtifactArchiveInput,
    ArtifactCreateInput,
    ArtifactGetInput,
    ArtifactQueryInput,
    ArtifactReadInput,
    ArtifactSupersedeInput,
    ArtifactUpdateInput,
    _artifact_archive,
    _artifact_create,
    _artifact_get,
    _artifact_query,
    _artifact_read,
    _artifact_supersede,
    _artifact_update,
    _is_json_artifact,
    _is_text_artifact,
)


def register(registry: ToolRegistry) -> None:
    from stackos.operations.adapters.mcp import register_mcp_operation_names

    register_mcp_operation_names(
        registry,
        (
            "artifact.create",
            "artifact.update",
            "artifact.archive",
            "artifact.supersede",
            "artifact.get",
            "artifact.read",
            "artifact.query",
        ),
    )


__all__ = [
    "ArtifactArchiveInput",
    "ArtifactCreateInput",
    "ArtifactGetInput",
    "ArtifactQueryInput",
    "ArtifactReadInput",
    "ArtifactSupersedeInput",
    "ArtifactUpdateInput",
    "_artifact_archive",
    "_artifact_create",
    "_artifact_get",
    "_artifact_query",
    "_artifact_read",
    "_artifact_supersede",
    "_artifact_update",
    "_is_json_artifact",
    "_is_text_artifact",
    "register",
    "select_json_path",
]
