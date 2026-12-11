"""StackOS plugin/catalog REST routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from stackos.api.deps import get_execution_context
from stackos.api.envelopes import WriteResponse, write_response
from stackos.execution_context import ExecutionContext
from stackos.repositories.plugins import (
    ActionOut,
    CapabilityOut,
    CatalogOut,
    PluginCatalogOut,
    PluginOut,
    PluginRepository,
    ProjectPluginOut,
    ProviderOut,
)

router = APIRouter(prefix="/api/v1", tags=["plugins"])


class PluginEnableRequest(BaseModel):
    """Local-admin setup body for enabling a plugin on a project."""

    model_config = ConfigDict(json_schema_extra={"example": {"config_json": {}}})

    config_json: dict[str, Any] | None = None


def _head_json_response() -> Response:
    """Return an empty-body HEAD response without a misleading Content-Length: 0."""
    response = Response(status_code=status.HTTP_200_OK, media_type="application/json")
    if "content-length" in response.headers:
        del response.headers["content-length"]
    return response


@router.get("/plugins", response_model=list[PluginOut])
async def list_plugins(
    project_id: int | None = Query(default=None),
    compact: bool = Query(default=False),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> list[PluginOut]:
    """List installed plugins, optionally annotated with project enablement."""
    return await run_in_threadpool(
        PluginRepository(ctx).list_plugins,
        project_id=project_id,
        compact=compact,
    )


@router.head("/plugins", include_in_schema=False)
async def head_list_plugins(
    project_id: int | None = Query(default=None),
    compact: bool = Query(default=False),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> Response:
    await list_plugins(project_id=project_id, compact=compact, ctx=ctx)
    return _head_json_response()


@router.get("/plugins/{plugin_slug}", response_model=PluginOut)
async def get_plugin(
    plugin_slug: str,
    project_id: int | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> PluginOut:
    """Describe one installed plugin."""
    return PluginRepository(ctx).get_plugin(plugin_slug, project_id=project_id)


@router.head("/plugins/{plugin_slug}", include_in_schema=False)
async def head_get_plugin(
    plugin_slug: str,
    project_id: int | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> Response:
    await get_plugin(plugin_slug=plugin_slug, project_id=project_id, ctx=ctx)
    return _head_json_response()


@router.get("/catalog", response_model=CatalogOut)
async def list_catalog(
    project_id: int | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> CatalogOut:
    """Return the full installed plugin catalog."""
    return PluginRepository(ctx).catalog(project_id=project_id)


@router.head("/catalog", include_in_schema=False)
async def head_list_catalog(
    project_id: int | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> Response:
    await list_catalog(project_id=project_id, ctx=ctx)
    return _head_json_response()


@router.get("/catalog/{plugin_slug}", response_model=PluginCatalogOut)
async def describe_catalog(
    plugin_slug: str,
    project_id: int | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> PluginCatalogOut:
    """Return one plugin's catalog contribution."""
    catalog = PluginRepository(ctx).catalog(plugin_slug=plugin_slug, project_id=project_id)
    if not catalog.plugins:
        raise HTTPException(status_code=404, detail=f"plugin {plugin_slug!r} is disabled")
    return catalog.plugins[0]


@router.head("/catalog/{plugin_slug}", include_in_schema=False)
async def head_describe_catalog(
    plugin_slug: str,
    project_id: int | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> Response:
    await describe_catalog(plugin_slug=plugin_slug, project_id=project_id, ctx=ctx)
    return _head_json_response()


@router.get("/capabilities", response_model=list[CapabilityOut])
async def list_capabilities(
    plugin_slug: str | None = Query(default=None),
    project_id: int | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> list[CapabilityOut]:
    """List registered capabilities."""
    return PluginRepository(ctx).list_capabilities(
        plugin_slug=plugin_slug,
        project_id=project_id,
    )


@router.head("/capabilities", include_in_schema=False)
async def head_list_capabilities(
    plugin_slug: str | None = Query(default=None),
    project_id: int | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> Response:
    await list_capabilities(plugin_slug=plugin_slug, project_id=project_id, ctx=ctx)
    return _head_json_response()


@router.get("/capabilities/{capability_key}", response_model=CapabilityOut)
async def describe_capability(
    capability_key: str,
    plugin_slug: str | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> CapabilityOut:
    """Describe one capability; pass plugin_slug if the key is ambiguous."""
    return PluginRepository(ctx).get_capability(key=capability_key, plugin_slug=plugin_slug)


@router.get("/providers", response_model=list[ProviderOut])
async def list_providers(
    plugin_slug: str | None = Query(default=None),
    project_id: int | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> list[ProviderOut]:
    """List registered providers."""
    return PluginRepository(ctx).list_providers(plugin_slug=plugin_slug, project_id=project_id)


@router.head("/providers", include_in_schema=False)
async def head_list_providers(
    plugin_slug: str | None = Query(default=None),
    project_id: int | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> Response:
    await list_providers(plugin_slug=plugin_slug, project_id=project_id, ctx=ctx)
    return _head_json_response()


@router.get("/providers/{provider_key}", response_model=ProviderOut)
async def describe_provider(
    provider_key: str,
    plugin_slug: str | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> ProviderOut:
    """Describe one provider; pass plugin_slug if the key is ambiguous."""
    return PluginRepository(ctx).get_provider(key=provider_key, plugin_slug=plugin_slug)


@router.get("/actions", response_model=list[ActionOut])
async def list_actions(
    plugin_slug: str | None = Query(default=None),
    project_id: int | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> list[ActionOut]:
    """List registered action schemas."""
    return PluginRepository(ctx).list_actions(plugin_slug=plugin_slug, project_id=project_id)


@router.head("/actions", include_in_schema=False)
async def head_list_actions(
    plugin_slug: str | None = Query(default=None),
    project_id: int | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> Response:
    await list_actions(plugin_slug=plugin_slug, project_id=project_id, ctx=ctx)
    return _head_json_response()


@router.get("/actions/{action_key}", response_model=ActionOut)
async def describe_action(
    action_key: str,
    plugin_slug: str | None = Query(default=None),
    project_id: int | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> ActionOut:
    """Describe one action schema; pass plugin_slug if the key is ambiguous."""
    return PluginRepository(ctx).get_action(
        key=action_key,
        plugin_slug=plugin_slug,
        project_id=project_id,
    )


@router.head("/actions/{action_key}", include_in_schema=False)
async def head_describe_action(
    action_key: str,
    plugin_slug: str | None = Query(default=None),
    project_id: int | None = Query(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> Response:
    await describe_action(
        action_key=action_key,
        plugin_slug=plugin_slug,
        project_id=project_id,
        ctx=ctx,
    )
    return _head_json_response()


@router.post(
    "/projects/{project_id}/plugins/{plugin_slug}/enable",
    status_code=status.HTTP_200_OK,
    response_model=WriteResponse[ProjectPluginOut],
)
async def enable_project_plugin(
    project_id: int,
    plugin_slug: str,
    body: PluginEnableRequest | None = Body(default=None),
    ctx: ExecutionContext = Depends(get_execution_context),
) -> WriteResponse[ProjectPluginOut]:
    """Local-admin setup route for enabling a plugin on a project."""
    env = PluginRepository(ctx).enable(
        project_id=project_id,
        plugin_slug=plugin_slug,
        config_json=body.config_json if body is not None else None,
    )
    return write_response(env)


@router.post(
    "/projects/{project_id}/plugins/{plugin_slug}/disable",
    status_code=status.HTTP_200_OK,
    response_model=WriteResponse[ProjectPluginOut],
)
async def disable_project_plugin(
    project_id: int,
    plugin_slug: str,
    ctx: ExecutionContext = Depends(get_execution_context),
) -> WriteResponse[ProjectPluginOut]:
    """Local-admin setup route for disabling a plugin on a project."""
    env = PluginRepository(ctx).disable(project_id=project_id, plugin_slug=plugin_slug)
    return write_response(env)


__all__ = ["router"]
