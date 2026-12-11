"""Protocol-neutral operation dispatcher."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from contextlib import ExitStack, suppress
from dataclasses import dataclass
from typing import Any, Literal, cast, get_origin

from pydantic import BaseModel
from pydantic import ValidationError as PydanticValidationError
from sqlmodel import Session

from stackos.config import Settings
from stackos.execution_context import (
    ExecutionContext,
    _session_info_matches_context,
    bind_execution_context,
    resolve_session_and_context,
)
from stackos.logging import get_logger, project_id_var
from stackos.mcp.context import bind_context, build_context, context_target
from stackos.mcp.contract import WriteEnvelope
from stackos.mcp.errors import ToolNotGrantedError
from stackos.mcp.permissions import check_call_grant
from stackos.mcp.streaming import ProgressEmitter
from stackos.operations.access_policy import OperationAccessEvaluator
from stackos.operations.registry import OperationRegistry
from stackos.operations.responses import resolve_response_mode, shape_operation_response
from stackos.repositories.base import (
    ConflictError,
    IdempotencyReplayError,
    NotFoundError,
    RepositoryError,
    ValidationError,
)
from stackos.repositories.project_access import (
    authorize_operation,
    is_system_maintenance,
)
from stackos.repositories.runs import IdempotencyKeyRepository
from stackos.validation_errors import safe_validation_errors
from stackos.workflows.run_plan_grants import RUN_PLAN_OWNER_TOOL_NAMES

_log = get_logger("stackos.operations")

DispatchOutcome = Literal["ok", "replayed", "denied", "failed", "aborted"]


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
        session: Session | ExecutionContext,
        surface: str,
        client_surface: str | None = None,
        settings: Settings | None = None,
        trusted_local_admin: bool = False,
        auth_scope: str | None = None,
    ) -> OperationDispatchResult:
        dispatch_started = time.perf_counter()
        emitted = False
        handler_completed = False

        def emit_terminal(
            outcome: DispatchOutcome,
            *,
            error_code: int | None = None,
            error_type: str | None = None,
            post_handler: bool | None = None,
        ) -> None:
            nonlocal emitted
            if emitted:
                return
            emitted = True
            duration_ms = int((time.perf_counter() - dispatch_started) * 1000)
            is_post_handler = handler_completed if post_handler is None else post_handler
            fields: dict[str, Any] = {
                "operation": name,
                "surface": surface,
                "outcome": outcome,
                "duration_ms": duration_ms,
            }
            if is_post_handler and outcome != "ok":
                fields["post_handler"] = True
            if error_code is not None:
                fields["error_code"] = error_code
            if error_type is not None:
                fields["error_type"] = error_type
            if outcome in {"ok", "replayed"}:
                _log.info("operation.dispatch", **fields)
            elif outcome in {"denied", "aborted"}:
                _log.warning("operation.dispatch", **fields)
            else:
                _log.error("operation.dispatch", **fields)

        def mark_logged(exc: BaseException) -> None:
            with suppress(AttributeError, TypeError):
                cast(Any, exc)._operation_dispatch_logged = True

        db_session, existing_ctx = resolve_session_and_context(session)
        session_info = getattr(db_session, "info", None)
        raw_prior_session_ctx = (
            session_info.get("execution_context") if isinstance(session_info, dict) else None
        )
        prior_session_ctx = (
            raw_prior_session_ctx if isinstance(raw_prior_session_ctx, ExecutionContext) else None
        )
        dispatched_exec_ctx: ExecutionContext | None = None
        try:
            if trusted_local_admin and surface != "rest":
                raise ValueError("trusted local-admin dispatch is REST-only")
            if is_system_maintenance(session):
                raise ToolNotGrantedError("system maintenance context cannot invoke operations")
            if existing_ctx is not None and existing_ctx.actor.kind in {
                "webhook_ingress",
                "public_auth",
            }:
                raise ToolNotGrantedError(
                    f"{existing_ctx.actor.kind} context cannot invoke operations"
                )
            spec = self._registry.get(name, surface=surface)
            response_surface = client_surface or surface
            response_mode = resolve_response_mode(spec, arguments, surface=response_surface)
            raw_arguments = arguments if isinstance(arguments, dict) else {}
            OperationAccessEvaluator(self._registry).preflight_raw_arguments(
                name,
                raw_arguments,
                session_or_ctx=session,
                settings=settings,
            )
            try:
                parsed = spec.input_model.model_validate(arguments or {})
            except PydanticValidationError as exc:
                raise ValidationError(
                    "operation input validation failed",
                    data={"operation": name, "errors": safe_validation_errors(exc.errors())},
                ) from exc

            if settings is not None and settings.process_role == "server":
                db_session.info["server_environment_id"] = settings.environment_id
            ctx = build_context(arguments, session)
            dispatched_exec_ctx = ctx.execution_context
            ctx.extras["surface"] = surface
            ctx.extras["client_surface"] = response_surface
            ctx.extras["trusted_local_admin"] = trusted_local_admin
            ctx.extras["auth_scope"] = auth_scope
            ctx.extras["operation_registry"] = self._registry
            if settings is not None:
                ctx.extras["settings"] = settings
                if settings.process_role == "server" and ctx.principal is None:
                    raise ToolNotGrantedError("server operations require a verified user principal")
            # A permanent-delete handler can purge this very Run. Keep scope as
            # immutable request data rather than refreshing an expired ORM row later.
            run_project_id = ctx.run.project_id if ctx.run is not None else None
            with bind_context(ctx), ExitStack() as scope_stack:
                try:
                    project_id = authorize_operation(
                        ctx.target,
                        spec.name,
                        parsed.model_dump(),
                        run=ctx.run,
                        registry=self._registry,
                    )
                    if project_id is not None:
                        if "project_id" not in type(parsed).model_fields:
                            raise ToolNotGrantedError(
                                "operation input cannot carry an owned project scope"
                            )
                        # Carry the verified persisted scope into the actual query, not
                        # just the guard. Global counts and empty pages cannot be made
                        # private by inspecting the handler's response afterward.
                        parsed = parsed.model_copy(update={"project_id": project_id})
                        ctx.project_id = project_id
                        if ctx.execution_context is not None:
                            ctx.execution_context = ctx.execution_context.with_scope(
                                project_id=project_id
                            )
                            scope_stack.enter_context(bind_execution_context(ctx.execution_context))
                        else:
                            proj_token = project_id_var.set(project_id)
                            scope_stack.callback(project_id_var.reset, proj_token)
                    if ctx.principal is not None and trusted_local_admin:
                        raise ToolNotGrantedError(
                            "verified users do not have local-admin authority"
                        )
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
                    if not trusted_local_admin or spec.name in RUN_PLAN_OWNER_TOOL_NAMES:
                        check_call_grant(spec.name, ctx, parsed)
                    if (
                        not spec.read_only
                        and ctx.project_id is not None
                        and name not in {"project.delete", "project.reconcileFileOwnership"}
                    ):
                        from stackos.repositories.projects import ProjectRepository

                        ProjectRepository(ctx.target).require_available(ctx.project_id)
                    if (
                        spec.idempotency_policy == "dispatcher"
                        and not spec.read_only
                        and ctx.idempotency_key is not None
                        and ctx.project_id is not None
                    ):
                        cached = self._idempotency_check(spec.name, ctx, parsed)
                        if cached is not None:
                            shaped = shape_operation_response(
                                spec,
                                cached,
                                response_mode=response_mode,
                                idempotency_replay=True,
                            )
                            emit_terminal("replayed")
                            return OperationDispatchResult(payload=shaped, duration_ms=0)
                    try:
                        started = time.perf_counter()
                        result = await spec.handler(parsed, ctx, ProgressEmitter(None, None))
                        handler_completed = True
                        duration_ms = int((time.perf_counter() - started) * 1000)
                    except asyncio.CancelledError:
                        # Cancellation during an awaited handler has an uncertain external
                        # outcome: roll back unfinished DB mutations on the shared session,
                        # and retain the idempotency reservation rather than deleting it.
                        ctx.session.rollback()
                        emit_terminal("aborted", error_type="CancelledError")
                        raise
                    except RepositoryError as exc:
                        ctx.session.rollback()
                        if (
                            spec.idempotency_policy == "dispatcher"
                            and not spec.read_only
                            and ctx.idempotency_key is not None
                            and ctx.project_id is not None
                        ):
                            self._idempotency_forget(spec.name, ctx)
                        emit_terminal(
                            "denied" if isinstance(exc, ToolNotGrantedError) else "failed",
                            error_code=exc.code,
                            error_type=type(exc).__name__,
                        )
                        mark_logged(exc)
                        raise
                    except Exception as exc:
                        ctx.session.rollback()
                        if (
                            spec.idempotency_policy == "dispatcher"
                            and not spec.read_only
                            and ctx.idempotency_key is not None
                            and ctx.project_id is not None
                        ):
                            self._idempotency_forget(spec.name, ctx)
                        emit_terminal(
                            "failed",
                            error_code=RepositoryError.code,
                            error_type=type(exc).__name__,
                        )
                        wrapped = RepositoryError(
                            "operation handler failed",
                            data={"operation": name, "error_type": type(exc).__name__},
                        )
                        mark_logged(wrapped)
                        raise wrapped from exc

                    payload = _result_to_json(result)
                    if run_project_id is not None:
                        seen = _find_mismatched_project_id(payload, run_project_id)
                        if seen is not None:
                            ctx.session.rollback()
                            if (
                                spec.idempotency_policy == "dispatcher"
                                and not spec.read_only
                                and ctx.idempotency_key is not None
                                and ctx.project_id is not None
                            ):
                                self._idempotency_forget(spec.name, ctx)
                            if ctx.principal is not None:
                                raise NotFoundError("project or child not found")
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
                        self._idempotency_record(spec.name, ctx, parsed, payload)
                    shaped = shape_operation_response(spec, payload, response_mode=response_mode)
                    emit_terminal("ok")
                    return OperationDispatchResult(payload=shaped, duration_ms=duration_ms)
                except asyncio.CancelledError:
                    emit_terminal("aborted", error_type="CancelledError")
                    raise
                except ToolNotGrantedError as exc:
                    emit_terminal("denied", error_code=exc.code, error_type=type(exc).__name__)
                    mark_logged(exc)
                    raise
                except RepositoryError as exc:
                    emit_terminal("failed", error_code=exc.code, error_type=type(exc).__name__)
                    mark_logged(exc)
                    raise
                except Exception as exc:
                    emit_terminal("failed", error_type=type(exc).__name__)
                    mark_logged(exc)
                    raise
        except asyncio.CancelledError:
            emit_terminal("aborted", error_type="CancelledError")
            raise
        except ToolNotGrantedError as exc:
            emit_terminal("denied", error_code=exc.code, error_type=type(exc).__name__)
            mark_logged(exc)
            raise
        except RepositoryError as exc:
            emit_terminal("failed", error_code=exc.code, error_type=type(exc).__name__)
            mark_logged(exc)
            raise
        except Exception as exc:
            emit_terminal("failed", error_type=type(exc).__name__)
            mark_logged(exc)
            raise
        finally:
            if isinstance(session_info, dict):
                if prior_session_ctx is not None:
                    if _session_info_matches_context(session_info, prior_session_ctx):
                        session_info["execution_context"] = prior_session_ctx
                elif dispatched_exec_ctx is not None:
                    current_session_ctx = session_info.get("execution_context")
                    if (
                        isinstance(current_session_ctx, ExecutionContext)
                        and current_session_ctx.actor == dispatched_exec_ctx.actor
                    ):
                        session_info.pop("execution_context", None)

    def _idempotency_check(
        self,
        operation_name: str,
        ctx: Any,
        parsed: Any,
    ) -> dict[str, Any] | None:
        repo = IdempotencyKeyRepository(context_target(ctx))
        assert ctx.project_id is not None
        assert ctx.idempotency_key is not None
        request_digest = _operation_request_digest(operation_name, parsed)
        try:
            repo.check_or_create(
                project_id=ctx.project_id,
                tool_name=operation_name,
                idempotency_key=ctx.idempotency_key,
                run_id=ctx.run_id,
                request_digest=request_digest,
            )
        except IdempotencyReplayError as exc:
            cached = exc.data.get("response_json")
            if cached is not None and isinstance(cached, dict):
                if operation_name in RUN_PLAN_OWNER_TOOL_NAMES:
                    from stackos.operations.runs import validate_owner_replay

                    return validate_owner_replay(operation_name, parsed, ctx, cached)
                if operation_name in _PROJECT_SETUP_REPLAY_OPERATIONS:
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
        IdempotencyKeyRepository(context_target(ctx)).forget(
            project_id=ctx.project_id,
            run_id=ctx.run_id,
            tool_name=operation_name,
            key=ctx.idempotency_key,
        )

    def _idempotency_record(
        self,
        operation_name: str,
        ctx: Any,
        parsed: Any,
        payload: dict[str, Any],
    ) -> None:
        assert ctx.project_id is not None
        assert ctx.idempotency_key is not None
        request_digest = _operation_request_digest(operation_name, parsed)
        if operation_name in _PROJECT_SETUP_REPLAY_OPERATIONS:
            from stackos.operations.project_setup_state import (
                SETUP_REPLAY_DIGEST_FIELD,
                setup_request_digest,
            )

            payload = {**payload, SETUP_REPLAY_DIGEST_FIELD: setup_request_digest(parsed)}
        IdempotencyKeyRepository(context_target(ctx)).update_response(
            project_id=ctx.project_id,
            tool_name=operation_name,
            idempotency_key=ctx.idempotency_key,
            response_json=payload,
            request_digest=request_digest,
        )


_PROJECT_SETUP_REPLAY_OPERATIONS: frozenset[str] = frozenset(
    {
        "projectSetup.start",
        "projectSetup.report",
        "projectSetup.answer",
        "projectSetup.continue",
        "projectSetup.cancel",
    }
)


def _operation_request_digest(operation_name: str, parsed: Any) -> str | None:
    """Compute a deterministic SHA-256 digest of normalized operation arguments."""
    if (
        operation_name in RUN_PLAN_OWNER_TOOL_NAMES
        or operation_name in _PROJECT_SETUP_REPLAY_OPERATIONS
    ):
        return None
    if isinstance(parsed, BaseModel):
        raw: dict[str, Any] = parsed.model_dump(mode="json")
    elif isinstance(parsed, dict):
        raw = dict(parsed)
    else:
        return None
    normalized = {
        key: value for key, value in raw.items() if key not in {"response_mode", "idempotency_key"}
    }
    encoded = json.dumps(
        {"operation": operation_name, "arguments": normalized},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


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


__all__ = [
    "OperationDispatchResult",
    "OperationDispatcher",
    "_operation_request_digest",
    "is_write_envelope",
]
