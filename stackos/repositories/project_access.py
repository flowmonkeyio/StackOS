"""Shared persisted project ownership for authenticated server consumers.

This supplements existing project/run grants. Unadapted operations fail closed;
payload JSON is data and can never select an owner or grant authority.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import UnboundExecutionError
from sqlmodel import Session, col

from stackos.db.connection import engine_server_environment_id
from stackos.db.models import (
    ActionCall,
    Artifact,
    ContextSnapshot,
    Experiment,
    Learning,
    Project,
    ResourceRecord,
    Run,
    RunPlan,
    RunPlanStep,
    RunStep,
    ScheduledJob,
    TrackerTask,
    TrackerTicket,
)
from stackos.execution_context import ExecutionContext, resolve_session_and_context
from stackos.mcp.errors import ToolNotGrantedError
from stackos.repositories.base import NotFoundError, ValidationError

if TYPE_CHECKING:
    from stackos.auth import UserPrincipal
    from stackos.operations.registry import OperationRegistry


def server_environment_id(session_or_ctx: Session | ExecutionContext) -> str | None:
    """Resolve the active server environment ID from engine bind, session info, or ctx.

    Fails closed if multiple sources disagree on the environment identity.
    """
    session, ctx = resolve_session_and_context(session_or_ctx)
    get_bind = getattr(session, "get_bind", None)
    if callable(get_bind):
        try:
            bind = get_bind()
        except UnboundExecutionError:
            bind = None
    else:
        bind = None
    bind_env = engine_server_environment_id(bind)
    info = getattr(session, "info", None)
    raw_info_env = info.get("server_environment_id") if isinstance(info, dict) else None
    if raw_info_env is not None and (not isinstance(raw_info_env, str) or not raw_info_env.strip()):
        raise ToolNotGrantedError("verified environment principal required")
    info_env: str | None = raw_info_env
    ctx_env: str | None = (
        ctx.actor.environment_id if ctx is not None and ctx.actor.process_role == "server" else None
    )
    distinct = {env for env in (bind_env, info_env, ctx_env) if env is not None}
    if len(distinct) > 1:
        raise ToolNotGrantedError("verified environment principal required")
    resolved = bind_env or info_env or ctx_env
    if bind_env is not None and isinstance(info, dict):
        info.setdefault("server_environment_id", bind_env)
    return resolved


def is_system_maintenance(session_or_ctx: Session | ExecutionContext) -> bool:
    """Whether ``session_or_ctx`` carries an explicit ``system_worker`` authority."""
    _session, ctx = resolve_session_and_context(session_or_ctx)
    if ctx is None or ctx.actor.kind != "system_worker":
        return False
    env_id = server_environment_id(session_or_ctx)
    if env_id is not None and (
        ctx.actor.process_role != "server" or ctx.actor.environment_id != env_id
    ):
        raise ToolNotGrantedError("verified environment principal required")
    return True


def system_environment_id(session_or_ctx: Session | ExecutionContext) -> str | None:
    """Return the server environment ID when running under explicit system maintenance."""
    if not is_system_maintenance(session_or_ctx):
        return None
    return server_environment_id(session_or_ctx)


def user_principal(session_or_ctx: Session | ExecutionContext) -> UserPrincipal | None:
    from stackos.auth import UserPrincipal

    session, ctx = resolve_session_and_context(session_or_ctx)
    env_id = server_environment_id(session_or_ctx)
    info = getattr(session, "info", None)
    session_info = info if isinstance(info, dict) else {}
    principal = ctx.actor.principal if ctx is not None else session_info.get("user_principal")
    if ctx is not None:
        session_principal = session_info.get("user_principal")
        if session_principal is not None and session_principal != principal:
            raise ToolNotGrantedError("verified user principal required")
    if principal is not None and not isinstance(principal, UserPrincipal):
        raise ToolNotGrantedError("verified user principal required")
    if env_id is not None:
        if is_system_maintenance(session_or_ctx):
            if principal is not None:
                raise ToolNotGrantedError("verified environment principal required")
            return None
        if principal is None or principal.environment_id != env_id:
            raise ToolNotGrantedError("verified environment principal required")
    return principal


def project_owner_filter(session_or_ctx: Session | ExecutionContext) -> Any:
    principal = user_principal(session_or_ctx)
    if principal is not None:
        return (col(Project.owner_user_id) == principal.user_id) & (
            col(Project.environment_id) == principal.environment_id
        )
    sys_env = system_environment_id(session_or_ctx)
    if sys_env is not None:
        return col(Project.environment_id) == sys_env
    return True  # Existing standalone/local-admin repository usage.


_MAX_DB_INT32 = 2**31 - 1


def require_project(
    session_or_ctx: Session | ExecutionContext,
    project_id: int | None,
) -> Project:
    session, _ctx = resolve_session_and_context(session_or_ctx)
    principal = user_principal(session_or_ctx)
    sys_env = system_environment_id(session_or_ctx)
    row = (
        session.get(Project, project_id)
        if type(project_id) is int and 0 < project_id <= _MAX_DB_INT32
        else None
    )
    if (
        row is None
        or (
            principal is not None
            and (
                row.owner_user_id != principal.user_id
                or row.environment_id != principal.environment_id
            )
        )
        or (sys_env is not None and row.environment_id != sys_env)
    ):
        # Foreign and absent identifiers have the same observable failure.
        raise NotFoundError("project or child not found")
    return row


_CHILD_MODELS: dict[str, type[Any]] = {
    "job_id": ScheduledJob,
    "schedule_id": ScheduledJob,
    "artifact_id": Artifact,
    "replacement_artifact_id": Artifact,
    "superseded_by_artifact_id": Artifact,
    "resource_record_id": ResourceRecord,
    "action_call_id": ActionCall,
    "run_id": Run,
    "parent_run_id": Run,
    "run_plan_id": RunPlan,
    "record_id": ResourceRecord,
    "experiment_id": Experiment,
    "learning_id": Learning,
    "supersedes_learning_id": Learning,
    "source_snapshot_id": ContextSnapshot,
    "snapshot_id": ContextSnapshot,
    "context_snapshot_id": ContextSnapshot,
    "task_id": TrackerTask,
    "ticket_id": TrackerTicket,
}


def authorize_project_refs(
    session_or_ctx: Session | ExecutionContext,
    values: dict[str, Any],
    *,
    run: Run | None = None,
) -> int:
    """Resolve all admitted control identifiers, including a guessed child alone.

    Every supplied child must belong to the selected project even when the same
    user owns both projects. Existing run grants remain an additional boundary.
    """
    session, _ctx = resolve_session_and_context(session_or_ctx)
    projects: set[int] = set()
    if values.get("project_id") is not None:
        projects.add(_identifier(values["project_id"]))
    if run is not None:
        if run.project_id is None:
            raise NotFoundError("project or child not found")
        projects.add(run.project_id)
    for key, value in values.items():
        if value is None or key in {
            "project_id",
            "after_id",
            "after",
            "step_id",
            "intent_id",
            "external_id",
        }:
            continue
        model = _CHILD_MODELS.get(key)
        if model is not None:
            row = session.get(model, _identifier(value))
            if row is None or row.project_id is None:
                raise NotFoundError("project or child not found")
            projects.add(row.project_id)
        elif key in {"run_step_id", "run_plan_step_id"}:
            model, parent_model, parent_key = (
                (RunStep, Run, "run_id")
                if key == "run_step_id"
                else (RunPlanStep, RunPlan, "run_plan_id")
            )
            step = session.get(model, _identifier(value))
            parent_id = getattr(step, parent_key) if step is not None else None
            parent = session.get(parent_model, parent_id) if parent_id is not None else None
            parent_project_id = getattr(parent, "project_id", None)
            if parent_project_id is None:
                raise NotFoundError("project or child not found")
            if values.get(parent_key) is not None and _identifier(values[parent_key]) != parent_id:
                raise NotFoundError("project or child not found")
            projects.add(parent_project_id)
        elif key == "ticket_ids":
            for ticket_id in value:
                ticket = session.get(TrackerTicket, _identifier(ticket_id))
                if ticket is None:
                    raise NotFoundError("project or child not found")
                projects.add(ticket.project_id)
        elif key.endswith("_id"):
            raise ToolNotGrantedError("identifier requires an adapted owner boundary")
    if not projects:
        raise ToolNotGrantedError("an owned project scope is required")
    for project_id in projects:
        require_project(session_or_ctx, project_id)
    if len(projects) != 1:
        raise NotFoundError("project or child not found")
    return projects.pop()


def _identifier(value: Any) -> int:
    if isinstance(value, bool):
        raise ValidationError("invalid project or child identifier")
    try:
        result = int(value)
    except (ValueError, TypeError):
        raise ValidationError("invalid project or child identifier") from None
    if result <= 0 or result > _MAX_DB_INT32:
        raise ValidationError("invalid project or child identifier")
    return result


def __getattr__(name: str) -> Any:
    """Lazily expose canonical policy sets without creating an import cycle."""
    if name in {
        "_PROJECT_DISCOVERY",
        "_PROJECT_OPERATIONS",
        "PLUGIN_ACTIVATION_OPERATIONS",
        "PROJECT_PREPARATION_OPERATIONS",
    }:
        from stackos.operations.access_policy import (
            PLUGIN_ACTIVATION_OPERATIONS,
            PROJECT_DISCOVERY_OPERATIONS,
            PROJECT_PREPARATION_OPERATIONS,
            PROJECT_SCOPED_OPERATIONS,
        )

        if name == "_PROJECT_DISCOVERY":
            return set(PROJECT_DISCOVERY_OPERATIONS)
        if name == "_PROJECT_OPERATIONS":
            return PROJECT_SCOPED_OPERATIONS | frozenset(
                {"tracker.updateTaskContent", "tracker.startDelivery"}
            )
        if name == "PLUGIN_ACTIVATION_OPERATIONS":
            return PLUGIN_ACTIVATION_OPERATIONS
        return PROJECT_PREPARATION_OPERATIONS
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _authorize_setup_refs(
    session_or_ctx: Session | ExecutionContext,
    name: str,
    values: dict[str, Any],
    project_id: int,
) -> None:
    """Preflight the actual nested control fields, never arbitrary business JSON.

    Tracker bulk producers may commit entries individually. Check every target
    before the first mutation, including source_json.run_plan_id, which the
    tracker consumes as a workflow binding. Other JSON remains inert data.
    """

    def check(control: dict[str, Any]) -> None:
        authorize_project_refs(session_or_ctx, {**control, "project_id": project_id})

    def source(record: dict[str, Any]) -> None:
        provenance = record.get("source_json")
        if isinstance(provenance, dict) and provenance.get("run_plan_id") is not None:
            check({"run_plan_id": provenance["run_plan_id"]})

    if name in {"runPlan.create", "runPlan.validate"}:
        plan = values.get("run_plan_json")
        if isinstance(plan, dict) and plan.get("context_snapshot_id") is not None:
            check({"context_snapshot_id": plan["context_snapshot_id"]})
    if not name.startswith("tracker."):
        return
    if name == "tracker.createTask" and values.get("source_kind") == "workflow":
        # Workflow task keys/provenance are interpreted as plan bindings by
        # tracker lifecycle consumers. Their sole writer is RunPlanRepository,
        # which creates mirrors internally after validating the owned plan.
        raise ToolNotGrantedError("workflow tasks are created by runPlan.create")
    source(values)
    patch = values.get("patch_json")
    if isinstance(patch, dict):
        source(patch)
        if name == "tracker.patch":
            for kind in ("tasks", "tickets"):
                collection = patch.get(kind)
                if not isinstance(collection, dict):
                    continue  # Preserve the producer's malformed-patch error.
                for item in collection.values():
                    if isinstance(item, dict):
                        source(item)
    for field in ("tickets_json", "updates_json"):
        for item in values.get(field) or []:
            if not isinstance(item, dict):
                continue  # The existing producer reports malformed entries.
            check(
                {
                    key: item[key]
                    for key in ("ticket_id", "run_plan_id", "run_plan_step_id")
                    if key in item
                }
            )
            source(item)
            update = item.get("patch_json", item.get("patch"))
            if isinstance(update, dict):
                source(update)


def authorize_operation(
    session_or_ctx: Session | ExecutionContext,
    name: str,
    values: dict[str, Any],
    *,
    run: Run | None = None,
    registry: OperationRegistry | None = None,
) -> int | None:
    """Delegate server-mode operation ownership checks to ``OperationAccessEvaluator``."""
    from stackos.operations.access_policy import OperationAccessEvaluator

    resolved_registry = registry
    if resolved_registry is None:
        session, _ctx = resolve_session_and_context(session_or_ctx)
        info = getattr(session, "info", None)
        candidate = info.get("operation_registry") if isinstance(info, dict) else None
        if candidate is not None:
            resolved_registry = candidate
        elif user_principal(session_or_ctx) is not None:
            from stackos.operations.registry import build_operation_registry

            resolved_registry = build_operation_registry()
    return OperationAccessEvaluator(resolved_registry).authorize_operation_scope(
        session_or_ctx, name, values, run=run
    )
