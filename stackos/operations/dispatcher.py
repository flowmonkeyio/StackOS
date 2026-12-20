"""Protocol-neutral operation dispatcher."""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass
from typing import Any, cast, get_origin

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError
from sqlalchemy import delete
from sqlmodel import Session

from stackos.config import Settings
from stackos.db.models import IdempotencyKey
from stackos.mcp.context import MCPContext, bind_context, build_context
from stackos.mcp.contract import WriteEnvelope
from stackos.mcp.errors import ToolNotGrantedError
from stackos.mcp.permissions import (
    RUN_PLAN_CONTROLLER_SKILL,
    active_run_plan_step,
    check_call_grant,
)
from stackos.mcp.streaming import ProgressEmitter
from stackos.operations.registry import OperationRegistry
from stackos.operations.responses import resolve_response_mode, shape_operation_response
from stackos.repositories.base import (
    ConflictError,
    IdempotencyReplayError,
    RepositoryError,
    ValidationError,
)
from stackos.repositories.runs import IdempotencyKeyRepository, effect_replay_conflict
from stackos.validation_errors import safe_validation_errors
from stackos.workflows.run_plan_grants import (
    DELIVERY_CONTROL_TOOLS,
    INBOX_WRITE_TOOLS,
    NOTE_WRITE_TOOLS,
    RUN_PLAN_OWNER_TOOL_NAMES,
)

_EFFECT_OPERATIONS = frozenset(
    {
        *NOTE_WRITE_TOOLS,
        *DELIVERY_CONTROL_TOOLS,
        "action.run",
        "action.execute",
        "communication.send",
        "communication.sendBatch",
        "communication.reply",
    }
)
_EFFECT_DIGEST_FIELD = "_effect_request_digest"


def _effect_request_digest(name: str, parsed: BaseModel, ctx: MCPContext) -> str:
    """Bind the parsed request to the authorized occurrence, independent of presentation."""
    scope = {"operation": name, "run_id": ctx.run_id}
    if ctx.skill_name == RUN_PLAN_CONTROLLER_SKILL and name not in DELIVERY_CONTROL_TOOLS:
        plan, step = active_run_plan_step(ctx, name)
        scope.update(
            run_plan_id=plan.id,
            run_plan_step_id=step.id,
            claimed_at=step.claimed_at.isoformat() if step.claimed_at else None,
        )
    request = parsed.model_dump(
        mode="json", exclude={"idempotency_key", "response_mode", "verbose", "run_token"}
    )
    body = json.dumps({"scope": scope, "request": request}, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def _effect_replay(name: str, cached: dict[str, Any], expected: str) -> dict[str, Any]:
    saved = cached.get(_EFFECT_DIGEST_FIELD)
    if saved != expected:
        conflict = effect_replay_conflict(unavailable=not saved)
        if name in NOTE_WRITE_TOOLS:
            conflict.data["hint"] = (
                "No note was changed. Inspect the current revision with note.search or note.get."
            )
        raise conflict from None
    return {key: value for key, value in cached.items() if key != _EFFECT_DIGEST_FIELD}


@dataclass(frozen=True)
class OperationDispatchResult:
    payload: dict[str, Any]
    duration_ms: int


class OperationDispatcher:
    """Validate, authorize, and execute one operation call."""

    def __init__(self, registry: OperationRegistry) -> None:
        self._registry = registry

    async def dispatch(
        self,
        name: str,
        arguments: dict[str, Any] | None,
        *,
        session: Session,
        surface: str,
        client_surface: str | None = None,
        settings: Settings | None = None,
        trusted_local_admin: bool = False,
        auth_scope: str | None = None,
    ) -> OperationDispatchResult:
        if trusted_local_admin and surface != "rest":
            raise ValueError("trusted local-admin dispatch is REST-only")
        spec = self._registry.get(name, surface=surface)
        response_surface = client_surface or surface
        response_mode = resolve_response_mode(spec, arguments, surface=response_surface)
        try:
            parsed = spec.input_model.model_validate(arguments or {})
        except PydanticValidationError as exc:
            raise ValidationError(
                "operation input validation failed",
                data={"operation": name, "errors": safe_validation_errors(exc.errors())},
            ) from exc

        ctx = build_context(arguments, session)
        ctx.extras["surface"] = surface
        ctx.extras["client_surface"] = response_surface
        ctx.extras["trusted_local_admin"] = trusted_local_admin
        ctx.extras["auth_scope"] = auth_scope
        if settings is not None:
            ctx.extras["settings"] = settings
        # A permanent-delete handler can purge this very Run. Keep scope as
        # immutable request data rather than refreshing an expired ORM row later.
        run_project_id = ctx.run.project_id if ctx.run is not None else None
        with bind_context(ctx):
            if (
                ctx.run is not None
                and ctx.project_id is not None
                and ctx.run.project_id is not None
                and ctx.project_id != ctx.run.project_id
            ):
                raise ToolNotGrantedError(
                    "run_token is not scoped to this project",
                    data={
                        "operation": spec.name,
                        "run_id": ctx.run_id,
                        "run_project_id": ctx.run.project_id,
                        "requested_project_id": ctx.project_id,
                    },
                )
            if (
                not trusted_local_admin
                or spec.name in RUN_PLAN_OWNER_TOOL_NAMES
                or spec.name in NOTE_WRITE_TOOLS
                or spec.name in INBOX_WRITE_TOOLS
                or spec.name in DELIVERY_CONTROL_TOOLS
            ):
                check_call_grant(spec.name, ctx, parsed)
            if (
                not spec.read_only
                and ctx.project_id is not None
                and name not in {"project.delete", "project.reconcileFileOwnership"}
            ):
                from stackos.repositories.projects import ProjectRepository

                ProjectRepository(session).require_available(ctx.project_id)
            effect_digest = None
            if (
                spec.idempotency_policy == "dispatcher"
                and not spec.read_only
                and ctx.idempotency_key is not None
                and ctx.project_id is not None
            ):
                if spec.name in _EFFECT_OPERATIONS:
                    effect_digest = _effect_request_digest(spec.name, parsed, ctx)
                cached = self._idempotency_check(spec.name, ctx, parsed, effect_digest)
                if cached is not None:
                    shaped = shape_operation_response(
                        spec,
                        cached,
                        response_mode=response_mode,
                        idempotency_replay=True,
                    )
                    return OperationDispatchResult(payload=shaped, duration_ms=0)
            try:
                started = time.perf_counter()
                result = await spec.handler(parsed, ctx, ProgressEmitter(None, None))
                duration_ms = int((time.perf_counter() - started) * 1000)
            except RepositoryError:
                if (
                    spec.idempotency_policy == "dispatcher"
                    and not spec.read_only
                    and ctx.idempotency_key is not None
                    and ctx.project_id is not None
                ):
                    self._idempotency_forget(spec.name, ctx)
                raise
            except Exception as exc:
                if (
                    spec.idempotency_policy == "dispatcher"
                    and not spec.read_only
                    and ctx.idempotency_key is not None
                    and ctx.project_id is not None
                ):
                    self._idempotency_forget(spec.name, ctx)
                raise RepositoryError(
                    "operation handler failed",
                    data={"operation": name, "error": f"{type(exc).__name__}: {exc}"},
                ) from exc

            payload = _result_to_json(result)
            if run_project_id is not None:
                seen = _find_mismatched_project_id(payload, run_project_id)
                if seen is not None:
                    raise ToolNotGrantedError(
                        "run_token cannot access data from another project",
                        data={
                            "operation": spec.name,
                            "run_id": ctx.run_id,
                            "run_project_id": run_project_id,
                            "result_project_id": seen,
                        },
                    )
            if (
                spec.idempotency_policy == "dispatcher"
                and not spec.read_only
                and ctx.idempotency_key is not None
                and ctx.project_id is not None
            ):
                self._idempotency_record(spec.name, ctx, parsed, payload, effect_digest)
            shaped = shape_operation_response(spec, payload, response_mode=response_mode)
            return OperationDispatchResult(payload=shaped, duration_ms=duration_ms)

    def _idempotency_check(
        self,
        operation_name: str,
        ctx: Any,
        parsed: Any,
        effect_digest: str | None,
    ) -> dict[str, Any] | None:
        repo = IdempotencyKeyRepository(ctx.session)
        assert ctx.project_id is not None
        assert ctx.idempotency_key is not None
        try:
            repo.check_or_create(
                project_id=ctx.project_id,
                tool_name=operation_name,
                idempotency_key=ctx.idempotency_key,
                run_id=ctx.run_id,
            )
        except IdempotencyReplayError as exc:
            cached = exc.data.get("response_json")
            if cached is not None and isinstance(cached, dict):
                if effect_digest is not None:
                    return _effect_replay(operation_name, cached, effect_digest)
                if operation_name in RUN_PLAN_OWNER_TOOL_NAMES:
                    from stackos.operations.runs import validate_owner_replay

                    return validate_owner_replay(operation_name, parsed, ctx, cached)
                if operation_name in {
                    "projectSetup.start",
                    "projectSetup.report",
                    "projectSetup.answer",
                    "projectSetup.continue",
                    "projectSetup.cancel",
                }:
                    from stackos.operations.project_setup_state import validate_setup_replay

                    return validate_setup_replay(operation_name, parsed, ctx, cached)
                return cached
            raise ConflictError(
                "idempotency key is already in-flight",
                data={
                    "idempotency_key": ctx.idempotency_key,
                    "run_id": exc.data.get("run_id"),
                    "tool_name": operation_name,
                    "project_id": ctx.project_id,
                    "replay": True,
                    "in_flight": True,
                },
            ) from exc
        return None

    def _idempotency_forget(self, operation_name: str, ctx: Any) -> None:
        assert ctx.project_id is not None
        assert ctx.idempotency_key is not None
        ctx.session.exec(
            delete(IdempotencyKey).where(
                cast(Any, IdempotencyKey.project_id) == ctx.project_id,
                cast(Any, IdempotencyKey.tool_name) == operation_name,
                cast(Any, IdempotencyKey.idempotency_key) == ctx.idempotency_key,
            )
        )
        ctx.session.commit()

    def _idempotency_record(
        self,
        operation_name: str,
        ctx: Any,
        parsed: Any,
        payload: dict[str, Any],
        effect_digest: str | None,
    ) -> None:
        assert ctx.project_id is not None
        assert ctx.idempotency_key is not None
        if effect_digest is not None:
            payload = {**payload, _EFFECT_DIGEST_FIELD: effect_digest}
        elif operation_name in {
            "projectSetup.start",
            "projectSetup.report",
            "projectSetup.answer",
            "projectSetup.continue",
            "projectSetup.cancel",
        }:
            from stackos.operations.project_setup_state import (
                SETUP_REPLAY_DIGEST_FIELD,
                setup_request_digest,
            )

            payload = {**payload, SETUP_REPLAY_DIGEST_FIELD: setup_request_digest(parsed)}
        IdempotencyKeyRepository(ctx.session).update_response(
            project_id=ctx.project_id,
            tool_name=operation_name,
            idempotency_key=ctx.idempotency_key,
            response_json=payload,
        )


def _result_to_json(result: Any) -> dict[str, Any]:
    if isinstance(result, BaseModel):
        return result.model_dump(mode="json", by_alias=True)
    if isinstance(result, list):
        return {"items": [_item_to_json(item) for item in result]}
    if isinstance(result, dict):
        return {
            key: (_result_to_json(value) if isinstance(value, BaseModel) else value)
            for key, value in result.items()
        }
    return {"value": result}


def _item_to_json(item: Any) -> Any:
    if isinstance(item, BaseModel):
        return item.model_dump(mode="json", by_alias=True)
    if isinstance(item, dict):
        return {
            key: (_item_to_json(value) if not _is_scalar(value) else value)
            for key, value in item.items()
        }
    if isinstance(item, list):
        return [_item_to_json(value) for value in item]
    return item


def _is_scalar(value: Any) -> bool:
    return isinstance(value, str | int | float | bool | type(None))


def _find_mismatched_project_id(value: Any, expected: int) -> int | None:
    """Return a mismatched object owner while treating ``*_json`` as opaque."""
    if isinstance(value, dict):
        raw = value.get("project_id")
        if isinstance(raw, int) and raw != expected:
            return raw
        for key, child in value.items():
            if key == "project_id" or key.endswith("_json"):
                continue
            found = _find_mismatched_project_id(child, expected)
            if found is not None:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_mismatched_project_id(child, expected)
            if found is not None:
                return found
    return None


def is_write_envelope(tp: Any) -> bool:
    origin = get_origin(tp) or tp
    if origin is WriteEnvelope:
        return True
    try:
        return isinstance(origin, type) and issubclass(origin, WriteEnvelope)
    except TypeError:
        return False


__all__ = ["OperationDispatchResult", "OperationDispatcher", "is_write_envelope"]
