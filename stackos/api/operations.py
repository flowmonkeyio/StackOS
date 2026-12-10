"""Generic StackOS operation REST adapter."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from pydantic import ValidationError as PydanticValidationError
from sqlmodel import Session

from stackos.api.deps import get_operation_registry, get_session, get_settings
from stackos.config import Settings
from stackos.logging import get_logger
from stackos.mcp.errors import ToolNotGrantedError
from stackos.operations.dispatcher import OperationDispatcher
from stackos.operations.registry import OperationRegistry
from stackos.operations.spec import OperationDescribeOut, OperationListOut
from stackos.repositories.base import ValidationError
from stackos.validation_errors import safe_validation_errors

router = APIRouter(prefix="/api/v1/operations", tags=["operations"])


class OperationCallIn(BaseModel):
    """Generic operation-call envelope for REST and CLI clients."""

    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "arguments": {
                    "project_id": 1,
                    "action_ref": "utils.sitemap.fetch",
                    "input_json": {"urls": ["https://example.com/sitemap.xml"]},
                }
            }
        }
    )

    arguments: dict[str, Any] = Field(default_factory=dict)


@router.get("", response_model=OperationListOut)
async def list_operations(
    surface: str | None = None,
    registry: OperationRegistry = Depends(get_operation_registry),
) -> OperationListOut:
    """List registered StackOS operations with surface and policy metadata."""
    return registry.list_out(surface=surface)


@router.get("/{operation_name}", response_model=OperationDescribeOut)
async def describe_operation(
    operation_name: str,
    registry: OperationRegistry = Depends(get_operation_registry),
) -> OperationDescribeOut:
    """Describe one operation with schemas, examples, and agent guidance."""
    return registry.get(operation_name).describe_out()


@router.post("/{operation_name}/call")
async def call_operation(
    operation_name: str,
    payload: OperationCallIn,
    request: Request,
    client_surface: str | None = Header(default=None, alias="X-StackOS-Client-Surface"),
    session: Session = Depends(get_session),
    settings: Settings = Depends(get_settings),
    registry: OperationRegistry = Depends(get_operation_registry),
) -> JSONResponse:
    """Call one REST-enabled operation through the shared dispatcher."""
    spec = registry.get(operation_name, surface="rest")
    normalized_client_surface = (
        client_surface.strip().lower() if isinstance(client_surface, str) else None
    )
    if normalized_client_surface not in {"cli"}:
        normalized_client_surface = None
    auth_scope = getattr(request.state, "auth_scope", None)
    if operation_name == "plugin.enable" and "config_json" in payload.arguments:
        if str(auth_scope).startswith("ui-"):
            raise ToolNotGrantedError(
                "UI plugin enablement cannot change plugin configuration",
                data={"operation": operation_name, "auth_scope": auth_scope},
            )
        if auth_scope == "verified-user":
            raise ToolNotGrantedError(
                "verified user plugin enablement cannot change plugin configuration",
                data={"operation": operation_name, "auth_scope": auth_scope},
            )
    if operation_name == "localAgentChat.createMessage" and str(auth_scope).startswith("ui-"):
        # Validate the browser-owned intent before a possible generic replay.
        from stackos.operations.communications import (
            LocalAgentChatCreateMessageInput,
            validate_console_chat,
        )

        try:
            parsed = LocalAgentChatCreateMessageInput.model_validate(payload.arguments)
        except PydanticValidationError as exc:
            raise ValidationError(
                "operation input validation failed",
                data={"operation": operation_name, "errors": safe_validation_errors(exc.errors())},
            ) from None
        payload.arguments = validate_console_chat(parsed).model_dump(mode="json")
    generic_operation_path = f"/api/v1/operations/{operation_name}/call"
    console_contract = (
        spec.surfaces.rest.browser_safe
        and not spec.surfaces.mcp.enabled
        and (
            (
                spec.name == "tracker.updateTaskContent"
                and spec.grant_policy == "direct-human-content-write"
            )
            or (spec.grant_policy == "local-admin-console-write" and not spec.read_only)
            or (spec.grant_policy == "local-admin-console-read" and spec.read_only)
        )
    )
    trusted_local_admin = bool(
        (
            spec.grant_policy
            in {
                "local-admin-auth-write",
                "local-admin-backup-read",
                "local-admin-backup-write",
            }
            or (
                console_contract
                and (
                    spec.name != "tracker.updateTaskContent"
                    or settings.process_role == "standalone"
                )
            )
            or (
                spec.name
                in {
                    "maintenance.upgradeStatus",
                    "maintenance.prepareUpgrade",
                    "maintenance.finishUpgrade",
                }
                and spec.grant_policy == "local-admin-maintenance"
                and not spec.surfaces.mcp.enabled
                and not spec.surfaces.rest.browser_safe
                and auth_scope == "daemon-admin"
            )
            or (
                settings.process_role == "standalone"
                and spec.name == "plugin.enable"
                and spec.grant_policy == "local-admin-plugin-write"
                and spec.surfaces.rest.browser_safe
            )
            or (
                settings.process_role == "standalone"
                and spec.name == "plugin.disable"
                and spec.grant_policy == "local-admin-plugin-write"
                and not spec.surfaces.rest.browser_safe
                and auth_scope == "daemon-admin"
            )
            or (
                spec.name == "project.reconcileFileOwnership"
                and not spec.surfaces.mcp.enabled
                and not spec.surfaces.rest.browser_safe
                and auth_scope == "daemon-admin"
            )
        )
        and spec.surfaces.rest.path == generic_operation_path
    )
    result = await OperationDispatcher(registry).dispatch(
        operation_name,
        payload.arguments,
        session=session,
        surface="rest",
        client_surface=normalized_client_surface,
        settings=settings,
        trusted_local_admin=trusted_local_admin,
        auth_scope=auth_scope,
    )
    if result.duration_ms >= 100:
        get_logger("stackos.api.operations").warning(
            "operation.request.slow",
            operation=operation_name,
            duration_ms=result.duration_ms,
            response_mode=(payload.arguments or {}).get("response_mode"),
        )
    return JSONResponse(
        content=jsonable_encoder(result.payload),
        headers={
            "Server-Timing": f"stackos-operation;dur={result.duration_ms}",
            "X-StackOS-Operation-Duration-Ms": str(result.duration_ms),
            **(
                {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
                if console_contract
                else {}
            ),
        },
    )


__all__ = ["router"]
