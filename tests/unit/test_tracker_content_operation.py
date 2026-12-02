from __future__ import annotations

import pytest

from stackos.mcp.context import MCPContext
from stackos.mcp.streaming import ProgressEmitter
from stackos.operations.registry import build_operation_registry
from stackos.operations.tracker.schemas import TrackerUpdateTaskContentInput
from stackos.operations.tracker.write_handlers import tracker_update_task_content
from stackos.repositories.base import NotFoundError, ValidationError


def test_task_content_operation_is_a_narrow_local_console_contract():
    registry = build_operation_registry()
    spec = registry.get("tracker.updateTaskContent", surface="rest")
    assert spec.surfaces.rest.browser_safe is True
    assert spec.surfaces.rest.path == "/api/v1/operations/tracker.updateTaskContent/call"
    assert spec.surfaces.mcp.enabled is False
    assert spec.surfaces.cli.enabled is True
    assert spec.grant_policy == "direct-human-content-write"
    assert spec.idempotency_policy == "handler"
    assert spec.response_policy.allowed_modes == ("raw",)
    assert spec.response_policy.ack_safe is False
    with pytest.raises(NotFoundError):
        registry.get("tracker.updateTaskContent", surface="mcp")


@pytest.mark.asyncio
async def test_task_content_handler_rejects_forged_non_console_context():
    inp = TrackerUpdateTaskContentInput(
        project_id=1,
        task_key="task",
        expected_updated_at="2026-10-28T00:00:00",
        idempotency_key="intent",
        description="Content",
    )
    for extras in ({}, {"surface": "mcp", "trusted_local_admin": True}, {"surface": "rest"}):
        ctx = MCPContext(request_id="test", session=None, extras=extras)
        with pytest.raises(ValidationError, match="authenticated local console"):
            await tracker_update_task_content(inp, ctx, ProgressEmitter(None, None))


@pytest.mark.parametrize(
    "change",
    [
        {"surface": "mcp"},
        {"auth_scope": "local-runtime"},
        {"auth_scope": "recovery"},
        {"run_token": "granted-run"},
        {"principal": None},
        {"environment_id": "other"},
        {"process_role": "standalone"},
        {"runtime_connection": 1},
    ],
)
def test_content_human_grant_cannot_be_impersonated(settings, change):
    from types import SimpleNamespace

    from stackos.auth import UserPrincipal
    from stackos.mcp.errors import ToolNotGrantedError
    from stackos.mcp.permissions import check_call_grant

    principal = UserPrincipal("owner", "environment")
    selected = settings.model_copy(
        update={
            "process_role": change.get("process_role", "server"),
            "environment_id": change.get("environment_id", "environment"),
        }
    )
    session = SimpleNamespace(
        info={"user_principal": principal, "server_environment_id": "environment"}
    )
    if "runtime_connection" in change:
        session.info["local_runtime_connection_id"] = change["runtime_connection"]
    ctx = MCPContext(
        request_id="test",
        session=session,
        principal=change.get("principal", principal),
        run_token=change.get("run_token"),
        extras={
            "surface": change.get("surface", "rest"),
            "auth_scope": change.get("auth_scope", "verified-user"),
            "settings": selected,
        },
    )
    with pytest.raises(ToolNotGrantedError):
        check_call_grant("tracker.updateTaskContent", ctx)
