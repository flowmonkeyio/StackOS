"""Small helpers for operation-spec modules."""

from __future__ import annotations

from copy import deepcopy
from importlib import import_module
from typing import Any, Literal

from stackos.mcp.contract import MCPInput
from stackos.operations.spec import (
    OperationExample,
    OperationHandler,
    OperationResponsePolicy,
    OperationSpec,
    OperationSurface,
    OperationSurfaces,
)


def lazy_handler(module_name: str, attr_name: str, **bound_kwargs: Any) -> OperationHandler:
    """Defer importing an operation handler implementation module until invocation."""

    async def _invoke(payload: Any, ctx: Any, emitter: Any) -> Any:
        target = getattr(import_module(module_name), attr_name)
        return await target(payload, ctx, emitter, **bound_kwargs)

    _invoke.__name__ = attr_name
    _invoke.__qualname__ = attr_name
    return _invoke


def operation_spec(
    *,
    name: str,
    summary: str,
    input_model: type[MCPInput],
    output_model: Any,
    handler: OperationHandler,
    purpose: str,
    grant_policy: str,
    mutating: bool | None = None,
    rest_path: str | None = None,
    cli_command: str | None = None,
    when_to_use: tuple[str, ...] = (),
    prerequisites: tuple[str, ...] = (),
    returns: tuple[str, ...] = (),
    examples: tuple[OperationExample, ...] = (),
    secret_policy: str = "no-secret-output",
    category: str | None = None,
    response_policy: OperationResponsePolicy | None = None,
    browser_safe: bool = False,
    idempotency_policy: Literal["dispatcher", "handler"] = "dispatcher",
) -> OperationSpec:
    # Use the model's documented payload when the operation has no additional
    # scenarios. Keep operation.describe and the advertised input in sync.
    if not examples:
        extra = input_model.model_config.get("json_schema_extra")
        example = extra.get("example") if isinstance(extra, dict) else None
        if isinstance(example, dict):
            examples = (OperationExample(title=summary, arguments=deepcopy(example)),)
    return OperationSpec(
        name=name,
        summary=summary,
        input_model=input_model,
        output_model=output_model,
        handler=handler,
        surfaces=OperationSurfaces(
            mcp=OperationSurface(enabled=True),
            rest=OperationSurface(
                enabled=True,
                browser_safe=browser_safe,
                path=rest_path or f"/api/v1/operations/{name}/call",
            ),
            cli=OperationSurface(enabled=True, command=cli_command or f"ops call {name}"),
        ),
        purpose=purpose,
        when_to_use=when_to_use,
        prerequisites=prerequisites,
        returns=returns,
        examples=examples,
        mutating=mutating,
        grant_policy=grant_policy,
        secret_policy=secret_policy,
        category=category,
        response_policy=response_policy,
        idempotency_policy=idempotency_policy,
    )


__all__ = ["lazy_handler", "operation_spec"]
